#!/usr/bin/env python3
"""Heredoc rules for bot_delegation_lex.py: the operator, the tag, and the closing line (stdlib, 3.9+)."""
import re
from bisect import bisect_left

TAG_PIECE = r"""\\.|'[^'\n]*'|"(?:\\.|[^"\\\n])*"|\$(?!['"({\[])|[^ \t\n;&|()<>'"\\$`]"""
HEREDOC_OP_RE = re.compile(rf"<<(?P<dash>-?)[ \t]*(?P<tag>(?:{TAG_PIECE})+)(?=[ \t\n;&|()<>]|\Z)")
TAG_PIECE_RE = re.compile(TAG_PIECE)
DOUBLE_ESCAPE_RE = re.compile(r'\\(["\\$`])')
LOOSE_OP_RE = re.compile(r"<<-?\s*[\\'\"]?(?P<tag>\w+)")


def tag_text(tag):
    """Return the closing line for a heredoc tag as written, with the quotes removed as the shell does."""
    pieces = []
    for piece in TAG_PIECE_RE.findall(tag):
        if piece[0] == "\\":
            piece = piece[1]
        elif piece[0] == "'":
            piece = piece[1:-1]
        elif piece[0] == '"':
            piece = DOUBLE_ESCAPE_RE.sub(r"\1", piece[1:-1])
        pieces.append(piece)
    return "".join(pieces)


def _to_bracket(row):
    """Return the part of a line before its first `)`, or None."""
    before, bracket, _ = row.partition(")")
    return before if bracket else None


class Lines:
    """Find the first closing line of a heredoc. Each index is made once, on its first use."""

    KEYS = {
        "": lambda row: row,
        "-": lambda row: row.lstrip("\t"),
        ")": _to_bracket,
        "-)": lambda row: _to_bracket(row.lstrip("\t")),
        "loose": str.strip,
    }

    def __init__(self, text):
        self.text, self.indexes = text, {}

    def index(self, kind):
        """Return {closing text: [(start of the line, end of the closing text)]}."""
        if kind not in self.indexes:
            found, pos = {}, 0
            for row in self.text.split("\n"):
                end = pos + (row.index(")") if ")" in kind and ")" in row else len(row))
                found.setdefault(self.KEYS[kind](row), []).append((pos, end))
                pos += len(row) + 1
            self.indexes[kind] = found
        return self.indexes[kind]

    def find(self, kind, tag, start):
        """Return (start, end) of the first closing line from `start` on, or None."""
        found = self.index(kind).get(tag, [])
        at = bisect_left(found, (start,))
        return found[at] if at < len(found) else None


def loose_heredocs(text, lines):
    """Return (text with no heredoc bodies, [(line before the operator, [body])]) by the old rules.

    The same result as HEREDOC_RE in bot_delegation_shell.py, except for empty lines, in linear time.
    It knows no quotes and no comments. The tag is one plain word, or the start of one.
    """
    out, docs, done = [], [], 0
    sizes = sorted({len(row) for row in lines.index("loose")}, reverse=True)  # no other tag size can close
    for operator in LOOSE_OP_RE.finditer(text):
        start, tag = operator.start("tag"), operator["tag"]
        end = text.find("\n", operator.end())
        if operator.start() < done or end < 0:
            continue
        for size in sizes:
            close = lines.find("loose", tag[:size], end + 1) if 0 < size <= len(tag) else None
            if close:
                tail = start + size
                tail += text[tail] in "'\""
                head = text[text.rfind("\n", 0, operator.start()) + 1:operator.start()]
                docs.append((head, [text[end + 1:close[0]]]))
                out += [text[done:operator.start()], text[tail:end]]
                done = close[1]
                break
    return "".join(out) + text[done:], docs
