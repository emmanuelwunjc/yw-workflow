#!/usr/bin/env python3
"""Read shell text for hooks/no-email-send.py, with the nesting that a shell sees.

read_shell(text) returns each command text on its own: the full text first, then
the body of each $(...), <(...), >(...) and backtick pair. A mark stands in for
each body, and a private character for each operator that is only text (quoted,
escaped or in ${...}). Thus a caller can split a command with shlex, and only a
real operator splits it. expand() puts the bodies and the characters back.

The reader is not a full shell parser. Text that it cannot follow raises
ValueError, and the guard then gives no exemption:
- an unclosed quote or substitution, or nesting below READ_DEPTH
- a heredoc, arithmetic, an array, or `case` in a substitution
- a comment with a quote or an expansion in it
- a ${...} with a quote, a paren, a space or a nested expansion
- a line join after $, < or >, a redirect in SPLIT_REDIRECT, and a $'...' escape
  that is not a character code and not in ANSI_ESCAPES

Pure Python 3.9+ stdlib module. Tests: hooks/tests/no-email-send-selftest.py
"""
import re

READ_DEPTH = 50
MARK = "\ue000"
MARKED = re.compile(MARK + r"(\d+)" + MARK)
OPERATORS = ";&|()<>\n"
LITERAL = {ord(char): 0xE100 + ord(char) for char in OPERATORS}
OPERATOR = {private: char for char, private in LITERAL.items()}
RESERVED = re.compile("[\ue000-\ue1ff]")
WORD_BREAKS = frozenset(OPERATORS + " \t")
SINGLE = re.compile(r"'([^']*)'")
ANSI = re.compile(r"\$'((?:\\.|[^'\\])*)'", re.DOTALL)
# Groups 1 to 3 are a hexadecimal character code. Group 4 is an octal one.
ANSI_ESCAPE = re.compile(
    r"\\(?:x([0-9a-fA-F]{1,2})|u([0-9a-fA-F]{1,4})|U([0-9a-fA-F]{1,8})|([0-7]{1,3})|.)", re.DOTALL
)
ANSI_ESCAPES = {"\\n": " ", "\\t": " ", "\\'": "", '\\"': '"', "\\\\": "\\"}
BACKTICKS = re.compile(r"`((?:\\.|[^`\\])*)`", re.DOTALL)
PARAMETER = re.compile(r"\$\{[^{}()'\"`\\\s$]*\}")
CASE = re.compile(r"(?<![\w-])case\s")
# The word split reads these redirects as a redirect and a separator. zsh reads one redirect.
SPLIT_REDIRECT = re.compile(r"&>>?\||>>\||>&\||<&(?![\d-])")
UNCLEAR_COMMENT = re.compile(r"['\"`\\$<>]")
# A shell and this reader can see these in two ways: a split opener, old arithmetic, and
# a process ID with a quote or an opener after it.
UNCLEAR_OPENER = re.compile(r"[$<>]\\\n|\$\[|\$\$['({\[$\\]")


def _ansi_escape(match):
    if match[0] in ANSI_ESCAPES:
        return ANSI_ESCAPES[match[0]]
    hexadecimal, octal = match[1] or match[2] or match[3], match[4]
    if not hexadecimal and not octal:
        raise ValueError("unclear escape")
    char = chr(int(hexadecimal, 16) if hexadecimal else int(octal, 8))
    if char == "\0" or RESERVED.match(char):
        raise ValueError("reserved character")
    return "" if char == "'" else char


class _Reader:
    def __init__(self, text, commands):
        self.text, self.commands = text, commands
        self.open_comment = False

    def command(self, start, closed, depth):
        """Read one command text. Return (its index, the position after it)."""
        if depth > READ_DEPTH:
            raise ValueError("nested too deep")
        text, index = self.text, len(self.commands)
        self.commands.append(None)
        out, i, parens, fresh = [], start, 0, True
        while i < len(text):
            char, was_fresh, fresh = text[i], fresh, False
            if char == ")" and closed and not parens:
                break
            if char == "#" and was_fresh:
                end = text.find("\n", i)
                end = len(text) if end < 0 else end
                if UNCLEAR_COMMENT.search(text, i, end):
                    raise ValueError("unclear comment")
                self.open_comment = self.open_comment or end == len(text)
                # Keep the words, because an interactive shell can run them.
                out.append(text[i:end])
                i = end
            elif text.startswith("\\\n", i):  # a line join does not end or start a word
                i, fresh = i + 2, was_fresh
            elif char == '"':
                i = self.double_quoted(i + 1, out, depth)
            elif char == "'" or text.startswith("$'", i):
                match = (SINGLE if char == "'" else ANSI).match(text, i)
                if not match:
                    raise ValueError("unclosed quote")
                body = match[1] if char == "'" else ANSI_ESCAPE.sub(_ansi_escape, match[1])
                out.append(f"'{body.translate(LITERAL)}'")
                i = match.end()
            elif text.startswith("<<", i):
                if not text.startswith("<<<", i):
                    raise ValueError("heredoc")
                out.append("<<<")
                i += 3
            else:
                after = self.expansion(i, out, depth)
                if after is None and text.startswith(("<(", ">("), i):
                    after = self.nested(i + 2, out, depth)
                elif after is None:
                    if char == "(" and (out[-1][-1:] in ("(", "=") if out else closed):
                        raise ValueError("arithmetic or an array")
                    parens += {"(": 1, ")": -1}.get(char, 0)
                    out.append(char)
                    after, fresh = i + 1, char in WORD_BREAKS
                i = after
        flat = "".join(out)
        if SPLIT_REDIRECT.search(flat):
            raise ValueError("unclear redirect")
        # A `case` pattern has a paren that opens nothing, so the end is not certain.
        if closed and (i >= len(text) or CASE.search(flat)):
            raise ValueError("unclear end of a substitution")
        self.commands[index] = (flat, depth)
        return index, i + 1

    def nested(self, start, out, depth):
        index, after = self.command(start, True, depth + 1)
        out.append(f"{MARK}{index}{MARK}")
        return after

    def double_quoted(self, i, out, depth):
        """Read to the closing quote. Return the position after it."""
        out.append('"')
        while i < len(self.text):
            if self.text[i] == '"':
                out.append('"')
                return i + 1
            after = self.expansion(i, out, depth, quoted=True)
            if after is None:
                out.append(self.text[i].translate(LITERAL))
                after = i + 1
            i = after
        raise ValueError("unclosed quote")

    def expansion(self, i, out, depth, quoted=False):
        """Read what is special in and out of double quotes. Return None for other text."""
        text = self.text
        if UNCLEAR_OPENER.match(text, i):
            raise ValueError("unclear opener")
        if text[i] == "\\":
            if i + 1 == len(text):
                raise ValueError("unfinished escape")
            if text[i + 1] != "\n":
                out.append(text[i:i + 2].translate(LITERAL))
            return i + 2
        if text.startswith("$$", i):
            out.append("$$")
            return i + 2
        if text.startswith("$(", i):
            return self.nested(i + 2, out, depth)
        if text.startswith("${", i):
            match = PARAMETER.match(text, i)
            if not match:
                raise ValueError("unclear parameter expansion")
            out.append(match[0].translate(LITERAL))
            return match.end()
        if text[i] == "`":
            match = BACKTICKS.match(text, i)
            # Shells do not agree on \" in backticks in double quotes.
            if not match or (quoted and '\\"' in match[1]):
                raise ValueError("unclear backticks")
            body = re.sub(r"\\([$`\\])", r"\1", match[1])
            index, _ = _Reader(body, self.commands).command(0, False, depth + 1)
            out.append(f"{MARK}{index}{MARK}")
            return match.end()
        return None


def read_shell(text):
    """Return ([(command text, depth)], True when the text ends in a comment)."""
    if RESERVED.search(text):
        raise ValueError("reserved character")
    commands = []
    reader = _Reader(text, commands)
    reader.command(0, False, 0)
    return commands, reader.open_comment


def expand(text, commands):
    """Put the body back for each mark, and the operator for each private character."""
    text = MARKED.sub(lambda match: f" {expand(commands[int(match[1])][0], commands)} ", text)
    return text.translate(OPERATOR)
