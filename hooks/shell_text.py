#!/usr/bin/env python3
"""Read simple shell text for hooks/no-email-send.py.

This is an allowlist, and it does not try to follow all of bash. simple_commands()
accepts plain words, quotes, $NAME, $(...) outside quotes, the separators, and the
redirects 2>&1 and >/dev/null. All other text raises ValueError, e.g. a heredoc,
another redirect, a backslash or a comment. The guard then exempts nothing and
checks views() of the full text.

Pure Python 3.9+ stdlib module. Tests: hooks/tests/no-email-send-selftest.py
"""
import re

READ_DEPTH = 50
MARK = "\ue000"
MARKED = re.compile(MARK + r"(\d+)" + MARK)
RESERVED = re.compile("[\ue000-\ue1ff]")
# A quoted operator is only text. It gets a private character, so shlex cannot split there.
LITERAL = {ord(char): 0xE100 + ord(char) for char in ";&|()<>\n"}
OPERATOR = {private: char for char, private in LITERAL.items()}

NAME = r"\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\})"
TOKEN = re.compile(
    r"(?P<redirect>(?<![^\s;&|(])(?:2>&1|[12]?>[ \t]?/dev/null)(?![^\s;&|)]))"
    r"|(?P<plain>[ \t]+|&&|\|\||\|&|[;&|\n]|[\w@%+=:,./~^?*\[\]{}!-]+|" + NAME + ")"
    r"|(?P<quoted>'[^']*'"
    r'|"(?:[^"$`\\]|\\[^\n]|\$(?=["\s|)])|' + NAME + ')*")'
)

QUOTING = re.compile(r"\\\n|\$(?=(?:\\\n)*['\"])|['\"\\]")
ANSI_OPEN = re.compile(r"\$(?:\\\n)*'")
ANSI_CODED = re.compile(r"\\[xuUcCM0-7]")
# Groups 1 and 2 are a byte in hexadecimal, 3 and 4 a character code, 5 a byte in octal.
ANSI_ESCAPE = re.compile(
    r"\\(?:x\{([0-9a-fA-F]+)\}|x([0-9a-fA-F]{1,2})|u([0-9a-fA-F]{1,4})|U([0-9a-fA-F]{1,8})|([0-7]{1,3})|.)",
    re.DOTALL,
)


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
            out.append(match["plain"] or match["quoted"].translate(LITERAL))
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


def _ansi_escape(match):
    byte, code = match[1] or match[2], match[3] or match[4]
    if byte or match[5]:  # bash keeps the low 8 bits
        return chr((int(byte, 16) if byte else int(match[5], 8)) & 0xFF)
    if code:
        return chr(int(code, 16)) if int(code, 16) <= 0x10FFFF else " "
    return " " if match[0][1].isalpha() else match[0][1]


def has_coded_ansi(text):
    """True when a $'...' quote can hide a character."""
    return bool(ANSI_OPEN.search(text) and ANSI_CODED.search(text))


def views(text):
    """Return the text as written, with its $'...' escapes decoded, and both with no quotes."""
    found = [text]
    if ANSI_OPEN.search(text):
        decoded = ANSI_ESCAPE.sub(_ansi_escape, text.replace("\\\n", ""))
        found.append(re.sub("\0[^']*", "", decoded))  # a zero byte ends the string
    return found + [QUOTING.sub("", view) for view in found]
