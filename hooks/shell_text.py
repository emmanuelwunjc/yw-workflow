#!/usr/bin/env python3
"""Read shell text for hooks/no-email-send.py, with the nesting that a shell sees.

read_shell(text) returns each command text on its own: the full text first, then
the body of each $(...), <(...), >(...) and backtick pair. A mark stands in for
each body, so a caller can split a command with shlex and no nested quote or
paren can move a boundary. expand() puts the bodies back.

The reader is not a full shell parser. Text that it cannot follow raises
ValueError, and the guard then gives no exemption: an unclosed quote or
substitution, a heredoc, `case` in a substitution, and a ${...} with quotes,
parens or a nested expansion, and nesting below READ_DEPTH.

Pure Python 3.9+ stdlib module. Tests: hooks/tests/no-email-send-selftest.py
"""
import re

MARK = "\ue000"
READ_DEPTH = 50
MARKED = re.compile(MARK + r"(\d+)" + MARK)
WORD_BREAKS = frozenset(" \t\r\n;&|()<>")
SINGLE = re.compile(r"'(?P<plain>[^']*)'|\$'(?P<ansi>(?:\\.|[^'\\])*)'", re.DOTALL)
BACKTICKS = re.compile(r"`((?:\\.|[^`\\])*)`", re.DOTALL)
PARAMETER = re.compile(r"\$\{[^{}()'\"`\\\s$]*\}")
CASE = re.compile(r"(?<![\w-])case\s")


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
            char, was_fresh = text[i], fresh
            if char == ")" and closed and not parens:
                break
            fresh = char in WORD_BREAKS
            if char == "#" and was_fresh:
                end = text.find("\n", i)
                end = len(text) if end < 0 else end
                self.open_comment = self.open_comment or end == len(text)
                # Keep the words, because an interactive shell can run them.
                out.append(re.sub(r"['\"`\\]", "", text[i:end]))
                i = end
            elif text.startswith("\\\n", i):  # a line join does not end or start a word
                i, fresh = i + 2, was_fresh
            elif char == '"':
                i = self.double_quoted(i + 1, out, depth)
            elif char == "'" or text.startswith("$'", i):
                match = SINGLE.match(text, i)
                if not match:
                    raise ValueError("unclosed quote")
                body = match["plain"] if match["ansi"] is None else match["ansi"].replace("\\'", "")
                out.append(f"'{body}'")
                i = match.end()
            elif text.startswith("<<", i):
                if not text.startswith("<<<", i):
                    raise ValueError("heredoc")
                out.append("<<<")
                i += 3
            elif text.startswith(("<(", ">("), i):
                i = self.nested(i + 2, out, depth)
            else:
                after = self.expansion(i, out, depth)
                if after is None:
                    parens += {"(": 1, ")": -1}.get(char, 0)
                    out.append(char)
                    after = i + 1
                i = after
        flat = "".join(out)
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
                out.append(self.text[i])
                after = i + 1
            i = after
        raise ValueError("unclosed quote")

    def expansion(self, i, out, depth, quoted=False):
        """Read what is special in and out of double quotes. Return None for other text."""
        text = self.text
        if text[i] == "\\":
            if i + 1 == len(text):
                raise ValueError("unfinished escape")
            if text[i + 1] != "\n":
                out.append(text[i:i + 2])
            return i + 2
        if text.startswith("$(", i):
            return self.nested(i + 2, out, depth)
        if text.startswith("${", i):
            match = PARAMETER.match(text, i)
            if not match:
                raise ValueError("unclear parameter expansion")
            out.append(match[0])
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
    if MARK in text:
        raise ValueError("reserved character")
    commands = []
    reader = _Reader(text, commands)
    reader.command(0, False, 0)
    return commands, reader.open_comment


def expand(text, commands):
    """Put the body back for each mark."""
    return MARKED.sub(lambda match: f" {expand(commands[int(match[1])][0], commands)} ", text)
