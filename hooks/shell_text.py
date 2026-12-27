#!/usr/bin/env python3
"""Read simple shell text for hooks/no-email-send.py.

This is an allowlist, and it does not try to follow all of bash. simple_commands()
accepts plain words, quotes, $NAME, $(...) outside quotes, the separators, and the
redirects 2>&1 and >/dev/null. All other text raises ValueError, e.g. a heredoc,
another redirect, a brace, a backslash or a comment. The guard then exempts nothing and
checks views() of the full text.

Pure Python 3.9+ stdlib module. Tests: hooks/tests/no-email-send-selftest.py
"""
import re
import sys

READ_DEPTH = 50
MARK = "\ue000"
MARKED = re.compile(MARK + r"(\d+)" + MARK)
RESERVED = re.compile("[\ue000-\ue1ff]")
# A quoted operator or `$` is only text. It gets a private character, so shlex cannot split
# there and EXPANDS does not match it.
LITERAL = {ord(char): 0xE100 + ord(char) for char in ";&|()<>\n$"}
OPERATOR = {private: char for char, private in LITERAL.items()}

NAME = r"\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\})"
# A `$` or a mark that is left in a word can become no word, or more than one word.
EXPANDS = re.compile(rf"[${MARK}]")
QUOTED_PART = re.compile(rf"({NAME})|\\?.", re.DOTALL)
TOKEN = re.compile(
    r"(?P<redirect>(?<![^\s;&|(])(?:2>&1|[12]?>[ \t]?/dev/null)(?![^\s;&|)]))"
    r"|(?P<plain>[ \t]+|&&|\|\||\|&|[;&|\n]|[\w@%+=:,./~^?*\[\]!-]+|" + NAME + ")"
    r"|(?P<quoted>'[^']*'"
    r'|"(?:[^"$`\\]|\\[^\n]|\$(?=["\s|)])|' + NAME + ')*")'
)

QUOTING = re.compile(r"\\\n|\$(?=(?:\\\n)*['\"])|['\"\\]")
ANSI_OPEN = re.compile(r"\$(?:\\\n)*'")
ANSI_CODED = re.compile(r"\\[xuUcCM0-7]")
# Each match is a full escape, so a `'` that is left in the text starts or ends a string.
ANSI_ESCAPE = re.compile(
    r"\\(?:x\{(?P<braced>[0-9a-fA-F]*)\}?|x(?P<byte>[0-9a-fA-F]{1,2})"
    r"|u(?P<short>[0-9a-fA-F]{1,4})|U(?P<long>[0-9a-fA-F]{1,8})|(?P<octal>[0-7]{1,3})"
    r"|c(?P<control>\\.|[^'\\])|(?P<other>.))",
    re.DOTALL,
)
# Escapes that give one control character in bash, and the \C and \M prefixes of zsh.
ANSI_SPACE = "abeEfnrtvCM"
WORD_SPAN = 32  # longer than each word that the guard looks for


def _quoted(text):
    """Replace each operator and each `$` that is only text in one quoted string."""
    if text[0] == "'":
        return text.translate(LITERAL)
    return QUOTED_PART.sub(lambda match: match[1] or match[0].translate(LITERAL), text)


def _read(text, i, closed, depth, commands):
    """Read one command text from i. Return (its index, the position after it)."""
    if depth > READ_DEPTH:
        raise ValueError("nested too deep")
    index, out = len(commands), []
    commands.append(None)
    while i < len(text) and not (closed and text[i] == ")"):
        if text.startswith("$(", i):
            nested, i = _read(text, i + 2, True, depth + 1, commands)
            out.append(f"{MARK}{nested}{MARK}")
            continue
        match = TOKEN.match(text, i)
        if not match:
            raise ValueError("not simple")
        i = match.end()
        if match["redirect"]:
            out.append(" ")
        else:
            out.append(match["plain"] or _quoted(match["quoted"]))
    if closed and i >= len(text):
        raise ValueError("unclosed substitution")
    commands[index] = ("".join(out), depth)
    return index, i + 1


def simple_commands(text):
    """Return [(command text, depth)]: the full text, then the body of each $(...).

    A mark stands in for each body. Raise ValueError when the text is not simple.
    """
    if RESERVED.search(text):
        raise ValueError("reserved character")
    commands = []
    _read(text, 0, False, 0, commands)
    return commands


def expand(text, commands):
    """Put the body back for each mark, and the operator for each private character."""
    text = MARKED.sub(lambda match: f" {expand(commands[int(match[1])][0], commands)} ", text)
    return text.translate(OPERATOR)


def _ansi_code(match):
    if match["braced"] is not None or match["byte"]:  # bash keeps the low 8 bits
        return chr(int("0" + (match["braced"] or match["byte"] or ""), 16) & 0xFF)
    if match["octal"]:
        return chr(int(match["octal"], 8) & 0xFF)
    if match["short"] or match["long"]:
        code = int(match["short"] or match["long"], 16)
        return chr(code) if code <= sys.maxunicode else " "
    if match["control"]:  # bash keeps the low 5 bits of the first byte, and a double backslash is one
        char, rest = match["control"][0], match["control"][1:]
        return chr(char.encode("utf-8", "surrogatepass")[0] & 0x1F) + rest.replace("\\", "")
    if match["other"] == "\n":  # a shell joins the lines
        return ""
    return " " if match["other"] in ANSI_SPACE else match["other"]


def _ansi_escape(match):
    """Return the text of one escape. A `'` becomes `"`, so it does not end the string."""
    return _ansi_code(match).replace("'", '"')


def has_coded_ansi(text):
    """True when a $'...' quote can hide a character."""
    return bool(ANSI_OPEN.search(text) and ANSI_CODED.search(text))


def _cut(decoded):
    """Return two views with no quotes, where a zero byte ends each quoted string.

    The first view drops the text from a zero byte to the end of its string. The second one
    has the dropped text and what follows it, because a `$'` inside another quote opens no string.
    """
    parts = [QUOTING.sub("", part + "'").split("\0") for part in decoded.split("'")]
    kept, dropped, end = "".join(part[0] for part in parts), [], 0
    for first, *rest in parts:
        end += len(first)
        if rest:
            dropped.append(" ".join(rest) + kept[end:end + WORD_SPAN])
    return [kept, "\n".join(dropped)]


def views(text):
    """Return the text as written and with no quotes, and the same with its $'...' escapes decoded."""
    found = [text, QUOTING.sub("", text)]
    if ANSI_OPEN.search(text):
        decoded = ANSI_ESCAPE.sub(_ansi_escape, text)
        found += [decoded, *_cut(decoded)]
    return found
