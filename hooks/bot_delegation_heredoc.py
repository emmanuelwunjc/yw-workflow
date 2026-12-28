#!/usr/bin/env python3
"""Heredoc rules for bot_delegation_lex.py: the operator, the tag, and the closing line (stdlib, 3.9+)."""
import functools
import re
from bisect import bisect_left

TAG_PIECE = r"""\\.|\$'(?:\\.|[^'\\\n])*'|'[^'\n]*'|\$?"(?:\\.|[^"\\\n])*"|\$(?!['"({\[])|[^ \t\n;&|()<>'"\\$`]"""
# dash has no `$'...'` and no `$"..."`. There the `$` is a part of the tag, and the quotes that follow are plain ones.
# It also takes `${a}` and `$[a]` in a tag as they are.
DASH_PIECE = r"""\\.|'[^'\n]*'|"(?:\\.|[^"\\\n])*"|\$(?!\()|[^ \t\n;&|()<>'"\\$`]"""
HEREDOC_OP_RE, DASH_OP_RE = (
    re.compile(rf"<<(?P<dash>-?)[ \t]*(?P<tag>(?:{piece})+)(?=[ \t\n;&|()<>]|\Z)") for piece in (TAG_PIECE, DASH_PIECE)
)
TAG_PIECE_RE, DASH_PIECE_RE = re.compile(TAG_PIECE), re.compile(DASH_PIECE)
# A heredoc tag with `$'` or `$"`, found in the text alone. A string before it can hide it from the other readings.
DOLLAR_TAG_RE = re.compile(rf"""<<-?[ \t]*(?:{DASH_PIECE})*?\$['"]""")
# The start of a tag in any form.
TAG_START_RE = re.compile(r"<<-?[ \t]*[^ \t\n;&|()<>]")
# A tag that only dash can read, e.g. `<<${a}`. It can go on after a continued line.
BRACE_TAG_RE = re.compile(r"(?:<<-?[ \t]*)?[^ \t\n;&|()<>]*(?:\$[{\[]|`)")
DOLLAR_QUOTE_RE = re.compile(r"""\$['"]""")
DOUBLE_ESCAPE_RE = re.compile(r'\\(["\\$`])')
# What counts for bash 3.2 when it looks for the end of an inner command.
JOIN_RE = re.compile(r"\\\n")  # a continued line
ESCAPE_RE = re.compile(r"\\.", re.S)
JOINS = r"(?:\\\n)*"
BASH3_RE = re.compile(rf"""(?:\\\n)+|\\.|(?:\${JOINS})?'|[$<>]{JOINS}\(|\${JOINS}[{{\[]|["`()}}\[\]#]""", re.S)
COMMENT_RE, LINE_RE = re.compile(r"(?:\\\n|[^\n])*"), re.compile(r"[^\n]*")  # a comment, with or without continued lines
ANSI_END_RE = re.compile(r"(?:[^'\\]|\\.)*'?", re.S)  # the rest of a `$'...'`
PAIRS = {"{": "}", "[": "]"}
# The next part of a word for bash 3.2. A part that opens ends at its closing character.
WORD_PART_RE = re.compile(rf"""(?:\\\n)+|\\.|\${JOINS}[({{\['"]|["'`$]|[^ \t\n;&|()<>"'`$\\]+""", re.S)
CLOSERS = {'"': '"', '$"': '"', "`": "`", "$(": ")", "${": "}", "$[": "]"}
LOOSE_OP_RE = re.compile(r"<<-?\s*[\\'\"]?(?P<tag>\w+)")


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
            found, pos, key, bracket = {}, 0, self.KEYS[kind], ")" in kind
            for row in self.text.split("\n"):
                if not bracket or ")" in row:  # a line with no `)` has no key of that kind
                    found.setdefault(key(row), []).append((pos, pos + (row.index(")") if bracket else len(row))))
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


def bash3_ends(text, start, double=False, stop=None, runs=False, closer=")"):
    """Return ({start of each inner command: its `)`}, where the search stopped, the continued lines that it joined,
    the starts that are in double quotes).

    The search is for the inner command at start. bash 3.2 looks for the `)` before it knows of heredocs, so a body is
    code here, and its lines are joined too. An inner command that never closes is not in the result.
    double: in double quotes, where a `#` starts no comment. stop: where the search stops at the latest.
    runs: search as bash 3.2 does when it runs a quoted command. A `#` then also starts a comment in an inner command
    of a string or of backticks, and a backslash does not continue the comment. `$'` is the same as `'`, because the
    first search changed each `$'...'`. So the joined lines have the escaped quotes of these strings too.
    closer: the character that ends the part at start, when that part is no inner command.
    """
    ends, joins, quoted, stack, i = {}, [], set(), [(closer, double, start)], start
    stop = len(text) if stop is None else stop
    while stack:
        found = BASH3_RE.search(text, i, stop)
        if not found:
            return ends, stop, joins, quoted
        at, i = found.start(), found.end()
        part = found[0] if found[0][0] == "\\" and found[0][1] != "\n" else found[0].replace("\\\n", "")
        closer, double, begin = stack[-1]
        if part == "#" and closer == ")" and not double and _starts_word(text, at, begin, joins):
            i = (LINE_RE if runs else COMMENT_RE).match(text, i, stop).end()
        if part != found[0] or part == "#":
            joins += [join.start() for join in JOIN_RE.finditer(text, at, i)]
        if part == closer:
            stack.pop()
            ends[begin] = at
            if double:
                quoted.add(begin)
        elif part[:1] in ("", "\\", "#") or closer == "`" or (closer == '"' and part not in ("`", "$(", "${", "$[")):
            pass  # text
        elif part == "[":
            if closer == "]":  # an index, e.g. `$[a[1]]`
                stack.append(("]", double, None))
        elif part in ("${", "$["):
            if closer in ('"', PAIRS[part[1]]):  # in code only round brackets count, and `${...}` does not count `$[`
                stack.append((PAIRS[part[1]], double, None))
        elif part == "$'" and not runs:
            i = ANSI_END_RE.match(text, i, stop).end()
            joins += _escaped_quotes(text, found.end(), i)
        elif part in ("'", "$'"):
            i = text.find("'", i, stop) + 1 or stop
        elif part in ('"', "`"):
            stack.append((part, not runs, None))
        elif part[-1] == "(" and (closer == ")" or part[0] == "$"):
            stack.append((")", double, i))
    return ends, i, joins, quoted


def _starts_word(text, at, begin, joins):
    """True when a word starts at `at`. The continued lines before it are joined."""
    n = len(joins)
    while n and joins[n - 1] == at - 2:
        n, at = n - 1, at - 2
    return at == begin or text[at - 1] in " \t\n"


@functools.lru_cache(maxsize=256)  # a reader comes back to its text after each inner command
def _searches(text):
    """Return what _first_search() found in this text: {(start, double): (the `)` or None, the joined lines)}."""
    return {}


def _first_search(text, start, double):
    """Return (the `)` of the inner command at start or None, the continued lines of the search that found it).

    One search also finds the inner commands in this one. They are kept, so many of them take linear time.
    """
    known = _searches(text)
    if (start, double) not in known:
        ends, _, joins, quoted = bash3_ends(text, start, double)
        known[start, double] = None, joins
        known.update(((begin, begin in quoted), (end, joins)) for begin, end in ends.items() if begin is not None)
    return known[start, double]


def _escaped_quotes(text, start, end):
    """Return where each escaped quote is in the `$'...'` that starts before start."""
    return [found.start() for found in ESCAPE_RE.finditer(text, start, end) if found[0] == "\\'"]


def _joined(text, joins, start, end):
    """Return text[start:end] without the continued lines at joins. An escaped quote there gets out of its string."""
    pieces, done = [], start
    for at in joins[bisect_left(joins, start):bisect_left(joins, end)]:
        pieces += [text[done:at], "" if text[at + 1] == "\n" else "'\\'$'"]
        done = at + 2
    return "".join(pieces) + text[done:end]


def bash3_command(text, start, double, runs=False):
    """Return (the text of the inner command at start as bash 3.2 keeps it, its `)`), or None if it never closes.

    runs: the text is a word that bash3_word() gave, or a heredoc body. bash 3.2 then looks as it does at run time.
    """
    if runs:
        end = bash3_ends(text, start, runs=True)[0].get(start)
        return None if end is None else (text[start:end], end)
    end, joins = _first_search(text, start, double)
    return None if end is None else (_joined(text, joins, start, end), end)


def bash3_word(text, start):
    """Return (the rest of the word at start as bash 3.2 keeps it, its end), or None if a part of it never closes.

    bash 3.2 looks for each `)` two times. When it reads the line, a `#` starts no comment in double quotes. That gives
    the end of the word, and joins its continued lines. When it runs the word, a `#` does start a comment. So the
    second `)` can come before the first one or after it, but not after the word.
    """
    i, joins = start, []
    while found := WORD_PART_RE.match(text, i):
        at, i = i, found.end()
        part = found[0].replace("\\\n", "")
        if part != found[0]:
            joins += [join.start() for join in JOIN_RE.finditer(text, at, i)]
        if part in CLOSERS:
            begin = i
            ends, i, more, _ = bash3_ends(text, begin, CLOSERS[part] == '"', closer=CLOSERS[part])
            if begin not in ends:
                return None
            joins += more
        elif part == "$'":
            i = ANSI_END_RE.match(text, i).end()
            joins += _escaped_quotes(text, found.end(), i)
        elif part == "'":
            i = text.find("'", i) + 1 or len(text)
    return _joined(text, joins, start, i), i


def bash3_differs(text, ends):
    """True when bash 3.2 can read an inner command in another way. ends: [(its start, its `)` or None)]."""
    if ")" not in text and "\\\n" not in text:  # no inner command closes, in any way
        return False
    ways = ((False, False), (True, False), (False, True))
    for double, runs in ways if "#" in text else ways[:1]:  # the ways differ only at a `#`
        known, done = {}, -1
        for start, end in sorted(ends, key=lambda pair: pair[0]):
            if start >= done:
                found, done, joins, _ = bash3_ends(text, start, double, runs=runs)
                known.update(found)
                if any(text[at + 1] == "\n" for at in joins):
                    return True
            if known.get(start) != end:
                return True
    return False
