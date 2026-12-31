#!/usr/bin/env python3
"""Prepare the text of a command for the tokenizer: its redirections and expansions (stdlib, 3.9+).

The tokenizer splits a command at blanks, quotes and operators, and it does not know expansions. So each sign that is
only text in an expansion gets a stand-in here, before the tokenizer reads the command.
"""
import re

from bot_delegation_quote import UnreadableText, hide, show

OPEN_NAME, CLOSE_NAME = "\ue100", "\ue101"  # around the name of an inner command
# The kind of an inner command. q: in quotes, w: it gives words, f: it is a file, as in `<(...)`.
NAME_RE = re.compile(f"{OPEN_NAME}(\\d+)([qwf]){CLOSE_NAME}")
# In `${...}`, a quoted or escaped one of these is text. It gets a stand-in, because the tokenizer drops the quotes.
# So does a bracket in an index, because the patterns for expansions read an index with no other index in it.
MARKS = {"{": "\3", "}": "\4", "/": "\5", "'": "\7", "[": "\x0e", "]": "\x0f"}
MARK, UNMARK = str.maketrans(MARKS), str.maketrans({mark: sign for sign, mark in MARKS.items()})
IS_TEXT = {**MARK, ord("("): hide("("), ord(")"): hide(")")}  # a parenthesis in `${...}` is text too
BLANKS, ENDS = " \t", ";&|<>\n"  # the shell ends a word at each of these
HIDDEN_ENDS, HIDDEN = hide(ENDS), hide(ENDS + "()")
# The tokenizer keeps the backslash of `"\${x}"`. So `\${` outside quotes starts one too, for a program from quotes.
# `${ a; }` and `${|a; }` of bash 5.3 are commands. `$x[` can start an index of zsh.
PIECE_RE = re.compile(
    rf"\\\$[{{(]|\\?\$[=~^]*(?:\w+|[*@!?$#-])\[|\\.|\$'|\$\{{(?![\s|])|['\"{{}}/()\[\]{BLANKS}{ENDS}{HIDDEN}]", re.S)
SINGLE, BRACES, COMMAND, INDEX = ("'", "$'"), ("${", "\\${"), "\\$(", "$x["  # the kinds of a part, see Marker
# Arithmetic with no inner command in it. It gives a number, and `$?` does that too. `$$[1]` starts with `$$`, a number.
SUM_RE = re.compile(rf"\$(?:\(\((?:[^()\n{OPEN_NAME}]|\([^()\n{OPEN_NAME}]*\))*\)\)|(?<![\\$]\$)\[\w*\])")
# The tokenizer drops the quotes in `a"$x"b`, and the name is `x`.
GLUED_RE = re.compile(r"(?<!\\)\$([A-Za-z_]\w*)(?=(?:[\"']+|\\)\w)")
# `${(f)x}` of zsh. A flag such as `j` has text between two marks, and a parenthesis can be in it, e.g. `${(j:(:)x}`.
FLAGS_RE = re.compile(r"\((?:[^(){}\n]|\([^(){}\n]*\))*\)")  # when it is not clear what the flags are
FLAG_SIGNS, WITH_TEXT = "@#%*^~=+-_ ", {**dict.fromkeys("gIjsZ", 1), **dict.fromkeys("lr", 3)}  # how many texts
OTHER_MARK = {"(": ")", "[": "]", "{": "}", "<": ">"}
FLAG_TEXT_RE = re.compile(r"""\\.|"[^"]*"|'[^']*'|[{}]""", re.S)  # a quoted brace is text
MOST_FLAGS = 100  # of one expansion
MOST_FLAG_TEXT = 10_000  # characters that one command reads to find the ends of flags. This keeps the time linear
HAD_FLAGS = "${["  # `${(f)x}` becomes `${[x}`
START, END = r"(?<![^\s;&|()])", r"(?=[\s;&|()]|$)"  # of a word
PLAIN = START + r"(?<!\\\s)"  # the same, but `\ ` is a part of the word before it
# The only redirections that surely work and do not change where output 1 goes. `2>&-` can make the next one fail.
SAFE_OUTPUT_RE = re.compile(
    rf"{PLAIN}(?:2>(?:&1|[>|]?[ \t]*/dev/(?:null|stdout))|1?>(?:&1|[ \t]*/dev/(?:stdout|fd/1))){END}"
)
OTHER_RE = re.compile(rf"{START}(?:[02-9]|\d{{2,}}|\{{[^\s{{}}]+\}})(?=>)")  # an output that is not output 1
CAN_FAIL = "/dev/stdout"  # the target that plain_redirections() adds
# `<&0`, `<&${x:-0}`, also with the next redirection behind it, e.g. `<&0>/dev/stdout`.
INPUT_AGAIN_RE = re.compile(rf"(?:{PLAIN}(?<![<>]&)\d+)?<&[ \t]*([^\s;&|()<>-][^\s;&|()<>]*?)-?(?=[\s;&|()<>]|$)")
INPUT_NUMBER_RE = re.compile(rf"{PLAIN}0(?=<(?![<(&>]))")  # `0<file`


class Split:
    """An inner command can have no name, e.g. `${x-$(a ${y-(})}`. Then a `(` in `${...}` around it can split words."""

    on = False  # the second reading: each such `(` stays an operator, and the text of an index stays
    differs = False  # the first reading hid a `(` or an index, so the second one is not the same


def refusal_of_either(first, read):
    """Return the verdict `first`, or the one of read() when only that one refuses. So read() cannot hide a write."""
    if first[0] == "deny_write":
        return first
    again = read()
    return again if again[0] == "deny_write" else first


def split_too(read):
    """Return the verdict of read(), with the second reading of Split when it can be different."""
    Split.on = Split.differs = False
    first = read()
    if not Split.differs:
        return first
    Split.on = True
    try:
        return refusal_of_either(first, read)
    finally:
        Split.on = False


def unmarked_too(text, first, read):
    """A program that a command prints can have the stand-ins of that command in it. Read it also with its signs back.

    A typed control character can be the same as a stand-in, so this reading only adds a refusal.
    """
    plain = text.translate(UNMARK)
    return first if plain == text else refusal_of_either(first, lambda: read(plain))


def plain_expansions(text):
    """Return a command where the tokenizer keeps each `${...}` in one piece, but for the blanks in it.

    When a part has two readings, the result is the command in the first one, and on the next line in the second one.
    """
    if "$" not in text:
        return text
    text = SUM_RE.sub("$?", GLUED_RE.sub(r"${\1}", text))
    if "${" not in text and "[" not in text:
        return text
    marker = Marker()
    first = marker.read(text)
    return first + "\n" + Marker(True).read(text) if marker.has_other else first


def plain_redirections(text):
    """Return a command with no redirections that change nothing. Each other one of an output such as 2 can fail.

    split_segments() drops the number, so such a command gets one more target. Then its text is not known.
    `<&0` becomes `</dev/fd/0`, because split_segments() does not know it. This is first, so that its `0` stays.
    """
    text = plain_expansions(text)
    if "<" in text:
        text = INPUT_AGAIN_RE.sub(r" </dev/fd/\1 ", text)
    if ">" in text:
        text = OTHER_RE.sub(f" >{CAN_FAIL} ", SAFE_OUTPUT_RE.sub(" ", text))
    return INPUT_NUMBER_RE.sub(" ", text) if "<" in text else text


def open_braces(text, count=0):
    """Return how many `${` are open after the text. count: how many are open before it."""
    for sign in re.findall(r"\$\{|\}", text):
        count = count + 1 if sign == "${" else max(count - 1, 0)  # a `}` with no `${` is only text
    return count


def _after_flags(text, at):
    """Return (the place behind the flags of zsh in the `(` here, how far it read), e.g. behind `(j:,:)`.

    The place is None when there are no flags. A search that finds no mark reads up to the end of the text.
    """
    unclear = FLAGS_RE.match(text, at)
    other = unclear and unclear.end()
    at += 1
    for _ in range(MOST_FLAGS):
        flag, mark, at = text[at:at + 1], text[at + 1:at + 2], at + 1
        if flag == ")":
            return at, at
        count = WITH_TEXT.get(flag, 0)
        if not (flag.isalnum() or flag and flag in FLAG_SIGNS) or (count and not mark):
            return other, at
        while count and at and text[at:at + 1] == mark:
            at, count = text.find(OTHER_MARK.get(mark, mark), at + 1) + 1, count - 1
        if not at:
            return other, len(text)
    raise UnreadableText


def _goes_out(flags):
    """True when a text goes past the end of the `${` that it starts in. Then it has other commands in it."""
    count = 1
    for sign in FLAG_TEXT_RE.findall(flags):
        count += 1 if sign == "{" else -1 if sign == "}" else 0
        if not count:
            return True
    return not set(ENDS).isdisjoint(flags)  # in a `${...}`, each of ENDS has a stand-in already


class Part:
    """A quote, a `${`, a `\\$(` or a `$x[` that is open, for Marker."""

    def __init__(self, kind, in_quotes, at, first):
        self.kind, self.in_quotes = kind, in_quotes or kind == '"'
        self.at, self.first = at, first  # where it starts in Marker.kept, and in Marker.places
        self.open = {"()": 0, "[]": 0}  # how many are open in it
        self.has_end = False  # one of ENDS is in it
        self.has_flags = False  # the first text in it is the flags


class Marker:
    """One pass over a command. In `${...}` it gives a stand-in to each sign that is only text there."""

    def __init__(self, as_zsh=False):
        self.is_text = {} if Split.on else IS_TEXT
        self.as_zsh = as_zsh  # in an index, zsh reads a `}` as text, and in quotes also a blank or a `;`
        self.has_other = False  # there is one of these, so zsh reads the text in another way
        self.flag_text = 0  # how many characters it read to find the ends of flags
        self.kept = []  # the text up to here
        self.places = []  # the places in it that get a stand-in when the `${` around them ends
        self.second = []  # [(place, its text in the second reading)]
        self.parts = [Part("", False, 0, 0)]  # the open ones, the innermost last
        self.is_unclear = False  # a `${` ended with a `(` open in it. The lexer looks for the `)` after it

    def read(self, text):
        """Return the text with its stand-ins."""
        shown, end = show(text), 0
        while piece := PIECE_RE.search(text, end):
            self.kept += [text[end:piece.start()], piece[0]]
            end = piece.end()
            self.step(piece[0])
            part = self.parts[-1]
            if piece[0] in BRACES and part.at == len(self.kept) and shown.startswith("(", end):  # `\${` in quotes is text
                after, read_to = _after_flags(shown, end)
                self.flag_text += read_to - end
                if self.flag_text > MOST_FLAG_TEXT:
                    raise UnreadableText
                if after and not _goes_out(text[end:after]):
                    part.has_flags = True
                    self.kept.append(text[end:after])
                    self.is_unclear = self.is_unclear or shown.count("(", end, after) != shown.count(")", end, after)
                    end = after
        self.kept.append(text[end:])
        first = "".join(self.kept)
        for at, other in self.second:
            self.kept[at] = other
        return f"{first}\n{''.join(self.kept)}" if self.second else first

    def step(self, found):
        """Read one piece."""
        part = self.parts[-1]
        self.has_other = self.has_other or found == "}" and part.open["[]"] > 0
        while part.kind == INDEX and self.ends_index(part, found):  # the word ends here, so `$x[` is no index
            self.parts.pop()
            part = self.parts[-1]
        if self.is_unclear and found in HIDDEN and not part.kind:  # a text, or the end of a command
            self.second.append((len(self.kept) - 1, show(found)))
        kind = INDEX if found[-1] == "[" and "$" in found else found
        if part.kind in SINGLE and found[-1] == "'" and (part.kind, found) != ("$'", "\\'"):
            self.parts.pop()  # `\'` ends `'a`, and not `$'a`
        elif part.kind in SINGLE or (part.in_quotes and found in (*SINGLE, "\\${", COMMAND)):
            self.places.append(len(self.kept) - 1)
        elif found == part.kind == '"':
            self.parts.pop()
        elif kind in ('"', INDEX, COMMAND, *SINGLE, *BRACES):
            self.parts.append(Part(kind, part.in_quotes, len(self.kept), len(self.places)))
        elif found == "}" and part.kind in BRACES and not (self.as_zsh and part.open["[]"]):
            self.end(part)
        elif found in "()[]" and part.kind != '"':
            self.bracket(part, found)
        elif found in ENDS:
            part.has_end = True
        elif found not in BLANKS + HIDDEN and (found != "/" or part.kind == '"'):
            self.places.append(len(self.kept) - 1)

    def ends_index(self, part, found):
        """True when the text of a `$x[` ends before its `]`."""
        if found == '"' and part.in_quotes:
            return True
        ends = found in "}\n" + HIDDEN_ENDS or (found in BLANKS + ENDS + ")" and not part.open["()"])
        if ends and (found == "}" or part.in_quotes):
            self.has_other = True
            return not self.as_zsh
        return ends

    def end(self, part):
        """End a `${` or a `$x[`. One that never comes here is only text."""
        if part.kind == INDEX:
            self.end_index(part)
        elif part.kind == "\\${" and part.has_end:  # `\${x[0;a;0]}` is three commands, or a word of a program from quotes
            raise UnreadableText
        else:
            for at in self.places[part.first:]:
                Split.differs = Split.differs or "(" in self.kept[at] or hide("(") in self.kept[at]
                self.kept[at] = self.kept[at].translate(self.is_text)
            self.is_unclear = self.is_unclear or part.open["()"] > 0
            if part.has_flags:
                self.end_flags(part.at)
        del self.places[part.first:]
        self.parts.pop()

    def end_flags(self, at):
        """Take the flags at this place away. With an inner command in them, they stay in the first reading."""
        opened = self.kept[at - 1] + "["  # see HAD_FLAGS
        if OPEN_NAME in self.kept[at] or "\\" in self.kept[at]:
            self.second += [(at - 1, opened), (at, "")]
        else:
            self.kept[at - 1:at + 1] = [opened, ""]

    def end_index(self, part):
        """What the index of `$x[` is does not matter, so one with other signs in it becomes `$x[]`."""
        inside = "".join(self.kept[part.at:])
        if "\\" in inside:  # an inner command of a program in quotes can be in it
            self.second += [(at, self.kept[at].translate(self.is_text)) for at in self.places[part.first:]]
        elif len(self.kept) > part.at + 2:
            Split.differs = Split.differs or "(" in inside
            if Split.on:
                return
            self.kept[part.at:] = [*(name[0] for name in NAME_RE.finditer(inside)), "]"]
            while self.second and self.second[-1][0] >= part.at:
                self.second.pop()

    def bracket(self, part, found):
        """Count a bracket or a parenthesis. The last one can end an index or an inner command."""
        pair = "()" if found in "()" else "[]"
        around = part.open[pair]
        if found == pair[0]:
            part.open[pair] += 1
        elif around:
            part.open[pair] -= 1
        elif part.kind == INDEX and found == "]":
            self.end(part)
        elif part.kind == COMMAND and found == ")":
            self.parts.pop()
        if part.kind != COMMAND and (pair == "()" or around > (found == "]")):
            self.places.append(len(self.kept) - 1)
