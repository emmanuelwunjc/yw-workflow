#!/usr/bin/env python3
"""The parts of a command that bot_delegation_lex.py keeps while it reads: modes, readings and heredocs (stdlib, 3.9+)."""
import re

from bot_delegation_heredoc import (
    BRACE_TAG_RE, DASH_PIECE_RE, DOLLAR_QUOTE_RE, DOUBLE_ESCAPE_RE, TAG_PIECE_RE, bash3_command, bash3_word,
)
from bot_delegation_quote import HEX, QUOTE_RE, UnreadableText, both_lines, join_lines, show

# What a character means depends on the innermost open part of the text.
CODE, TEXT, DOUBLE, SINGLE = "code", "text", "double", "single"
BODY = "body"  # a heredoc body with a plain tag: `$(...)` runs, and quotes are text
ARITH, NUMBER = "arith", "number"  # `((1))` is a command, and `$((1))` is a part of a word
# The shells, or two parts of one shell, do not agree on these forms, so each reading is tried:
# LEAK: `$(cat <<E)` on one line. bash 5 takes the next lines as the body. Other shells run them.
# NESTED: `((` opens arithmetic or two subshells.
# PATTERN: `$(case a in a)`. bash 3.2 ends the substitution at the `)` of the pattern.
# TAG_END: a line `E)` in a substitution. bash ends the heredoc there. zsh does not.
# BASH3: bash 3.2 looks for the `)` of a substitution before it knows of heredocs, see bash3_ends().
# ANYWHERE: `case` after a word that is not in WIDE_LEAD_RE, e.g. `coproc NAME case`.
# ZSH: `$'...'` with an escape that zsh and bash read in two ways, or a heredoc tag that they read in two ways.
# RUN: when bash 3.2 runs a word, a substitution in it can end at another `)`, see bash3_word().
# DASH: dash has no `$'...'` and no `$"..."`, so their `$` is a plain character, also in a heredoc tag. It has no
#   `((...))` command, so a `<<` in it starts a heredoc.
# OLD: the rules before the ones for quoted separators, `$'...'`, continued lines and heredoc bodies.
# IN and BRANCH: the two parts of a `case`. IN holds the word and the patterns, and a `)` ends it.
IN, BRANCH = "in", "esac"
LEAK, NESTED, PATTERN, TAG_END, BASH3 = "leak", "nested", "pattern", "tag end", "bash 3"
ANYWHERE, ZSH, OLD = "anywhere", "zsh", "old"
RUN, DASH = "run", "dash"
LEVELS = 5  # analyze_shell() also stops at this depth
SUBSTITUTION, PROCESS = "__SUBST__", " __PROCSUB__ "  # what stands in for a command that is read alone

SPECIAL = frozenset("\\'\"`$(){}<>#\n")
PLAIN_RE = re.compile(f"[^{re.escape(''.join(sorted(SPECIAL)))}]+")  # these characters open and close nothing
LAST_SEPARATOR_RE = re.compile(r".*[\n;&|]", re.S)
NEWLINES_RE = re.compile(r"\n*")
WORD_BREAKS = frozenset(" \t\n;&|()<>`")
BLANKS = frozenset(" \t\n")
OPENERS = frozenset("$<>(\"'")
# Where an inner command starts, in quotes and in code.
INNER_RE = {False: re.compile(r"\$\("), True: re.compile(r"[$<>]\(")}
# Where a part of a word starts that can hold an inner command. `$((` has rules of its own.
WORD_RE = re.compile(r'"|\$(?:\{|\((?!\())')


def _sum_re(part):
    """Return the pattern for `((...))` with its brackets in pairs, up to three deep. part: what is not a bracket."""
    inner = rf"(?:{part})*"
    for _ in range(3):
        inner = rf"(?:{part}|\({inner}\))*"
    return re.compile(rf"\$?\(\({inner}\)\)")


# Arithmetic on one line, with its brackets in pairs, e.g. `$((1 << (n + 1)))`. Only dash can read it as
# a command, see DASH.
SUM_RE = _sum_re(r"[^()'\"`#\\;\n]")
# The same with more signs, e.g. `((i = 0; i < ${#a}; i++))`. bash and zsh read it as arithmetic too.
CLEAR_SUM_RE = _sum_re(r"\$\{#|[^()'\"`#\\\n]")
CASE_RE = re.compile("case|esac")
BRANCH_RE = re.compile("case|esac|;;&?|;&")  # in a branch, `;;` also ends the branch
# Words that can stand before a command, e.g. `then case`, or before `esac`, e.g. `fi esac`.
LEADS = r"then|do|else|elif|if|while|until|time(?:[ \t]+-p)?|fi|done|!"
WIDE_LEADS = LEADS + r"|coproc|always|(?:repeat|function)[ \t]+[^ \t]+"  # only some shells have the new ones
LEAD_RE, WIDE_LEAD_RE = (re.compile(rf"[ \t]*(?:(?:{words})[ \t]+)*") for words in (LEADS, WIDE_LEADS))
EMPTY_CASE_RE = re.compile(r"(?:.*[ \t\n])?in[ \t\n]+", re.S)

# An escape in `<<$'...'`: a number, a sign that stands for itself, or a letter with no meaning. Others give "".
TAG_ESCAPE_RE = re.compile(
    rf"""\\(?:x({HEX}{{1,2}})|u({HEX}{{1,4}})|U({HEX}{{1,8}})|([0-7]{{1,3}})|([\\'"?])|([^\W_abcefnrtuvxCEMU])|.)"""
)
# bash adds a character to two of these in a tag, and no shell keeps a zero byte. The shells do not agree on where a tag
# with an expansion in it ends, e.g. `"$(a "b")"`.
UNCLEAR_TAG_RE, DASH_UNCLEAR_RE = re.compile(r"[\0\1\x7f`]|\$[({\[]"), re.compile(r"[\0\1\x7f`]|\$\(")
SHELLS = frozenset({BASH3, ZSH, DASH})  # a reading follows one of these, or the bash of today
LATER = frozenset({RUN, DASH})  # all_readings() tries these last, so it still makes each reading without them


class Commands:
    """What the open parts of one command share: `$(...)` has its own, a plain `(...)` has not."""

    def __init__(self, start=0, stand_in="", at=0):
        self.start, self.line = start, start  # where the command and its last line start in the output
        self.at = at  # where the command starts in the text
        self.stand_in = stand_in
        self.waiting = []  # heredocs that wait for a newline
        self.open = None  # (its first heredoc with no closing line, where that body starts, the line before it)


class CaseWords:
    """The part of the reader that knows where a `case` starts and ends."""

    def can_start(self, i, at, closer):
        """True when a command can start at `at`. The text from i to `at` is plain."""
        text = self.text
        if closer == IN:  # only `esac` counts here, after `in`, after `;;` or on a new line
            return (self.command_at == i and not text[i:at].strip()) or bool(EMPTY_CASE_RE.fullmatch(text, i, at))
        lead = WIDE_LEAD_RE if self.new else LEAD_RE
        found = LAST_SEPARATOR_RE.match(text, i, at)
        last = found.end() - 1 if found else -1
        if last < 0 or (last == i and text[i - 1:i] in (">", "<")):  # `>|` and `>&` need a file name
            return self.command_at == i and bool(lead.fullmatch(text, i, at))
        return bool(lead.fullmatch(text, last + 1, at))

    def case_word(self, word, closer, starts):
        """Open, change or close a `case`. Return True when a command can start after the word."""
        kind, commands, after = word[0], self.stack[-1][2], self.text[word.end():word.end() + 1]
        if kind[0] == ";":
            self.stack[-1] = (IN, CODE, commands)
            return True
        if kind == "case":
            if self.new and not starts and closer != IN and after in BLANKS and self.text[word.start() - 1] in WORD_BREAKS:
                self.doubts.add(ANYWHERE)
                starts = ANYWHERE in self.flips
            if starts and closer != IN and after in BLANKS:
                self.stack.append((IN, CODE, commands))
            return False
        if starts and closer in (IN, BRANCH) and (not after or after in WORD_BREAKS):
            self.stack.pop()
            return True
        return False


class Bash3Parts:
    """The part of the reader that reads inner commands as bash 3.2 does."""

    def bash3_part(self, i, mode):
        """Find the end of the inner command at i, then read it alone. Return the index after it."""
        self.out.append(SUBSTITUTION if self.text[i] == "$" else PROCESS)
        found = bash3_command(self.text, i + 2, mode == DOUBLE, self.runs)
        if not found:  # bash 3.2 runs nothing from here on
            return len(self.text)
        inner, end = found
        self.joined = end + 1
        reader = None
        if self.level < LEVELS:
            reader = type(self)(inner, both_lines(inner), self.flips, CODE, self.level + 1).read()
            self.doubts |= reader.doubts
        self.keep(inner, reader, self.text[i] == "$")
        return end + 1

    def bash3_word(self, i):
        """Read the rest of the word at i as bash 3.2 does when it runs it. Return the index after it."""
        found = bash3_word(self.text, i)
        if not found:
            return len(self.text)
        word, self.joined = found
        reader = type(self)(word, both_lines(word), self.flips, TEXT, self.level).read()
        self.doubts |= reader.doubts
        self.out.append(self.adopt(reader))
        return self.joined

    def adopt(self, reader):
        """Take the commands and heredocs of a part that was read alone. Return its output."""
        self.nested += reader.nested
        self.docs += reader.docs
        self.bodies += reader.bodies
        return "".join(reader.out)

    def keep(self, inner, reader, _substitution):
        """Keep the text of an inner command. reader: None when it is too deep to read."""
        self.nested.append(show(self.adopt(reader)) if reader else inner)


class Heredoc:
    """One heredoc: how it starts, and the text of its body when that is known."""

    def __init__(self, tag, dash, shell):
        self.tag, self.dash = tag_text(tag, shell), dash
        self.quoted = bool(QUOTE_RE.search(tag))
        self.text = ""

    def take(self, text, join=True):
        """Keep the body as the command gets it. The tabs of `<<-` stay. join: join its continued lines."""
        self.text = join_lines(text) if join and not self.quoted else text


def _tag_character(found, shell):
    """Return what one escape in `<<$'...'` gives. The shells do not agree on the escapes that are not here."""
    byte, short, wide, octal, same, letter = found.groups()
    code = short or wide
    if same:
        return same
    if letter:  # not an escape: only bash keeps the backslash
        return letter if shell == ZSH else found[0]
    ch = chr(min(int(byte or code or octal, 8 if octal else 16), 0x7F)) if byte or code or octal else ""
    if not " " <= ch <= "~":
        raise UnreadableText
    return found[0] if code and shell == BASH3 else ch  # bash 3.2 has no `\u` and no `\U`


def tag_text(tag, shell=None):
    """Return the closing line for a heredoc tag as written, with the quotes removed as the shell does.

    shell: ZSH, BASH3, DASH or None for the bash of today.
    """
    if tag.isidentifier():  # letters, digits and `_` stand for themselves in all shells
        return tag
    pieces, found = [], (DASH_PIECE_RE if shell == DASH else TAG_PIECE_RE).findall(tag)
    if "".join(found) != tag:  # this shell reads a part of the tag in a way that is not known here
        raise UnreadableText
    for piece in found:
        if piece[0] == "\\":
            piece = piece[1]
        elif piece[0] == "'":
            piece = piece[1:-1]
        elif piece[:2] == "$'":
            piece = TAG_ESCAPE_RE.sub(lambda found: _tag_character(found, shell), piece[2:-1])
        elif piece[-1] == '"':
            text = DOUBLE_ESCAPE_RE.sub(r"\1", piece.lstrip("$")[1:-1])
            piece = "$" + text if shell == ZSH and piece[0] == "$" else text  # only zsh keeps the `$` of `$"E"`
        pieces.append(piece)
    text = "".join(pieces)
    if (DASH_UNCLEAR_RE if shell == DASH else UNCLEAR_TAG_RE).search(text):
        raise UnreadableText
    return text


def unclear_tag(reader, i, heredoc):
    """True when the shells do not agree on the tag after the `<<` at i. heredoc: the match for it, or None."""
    brace = BRACE_TAG_RE.match(reader.text, i)
    if i < reader.sum_end:  # a shift, but dash can read it as a heredoc
        return bool(brace) and not heredoc and DASH in reader.flips
    return not heredoc or reader.text.startswith("(", heredoc.end()) or (bool(brace) and reader.brackets < 2)


def read_heredoc(tag, dash, flips):
    """Return (the heredoc for the reading with flips, the shells that close this tag in another way than bash does)."""
    if not DOLLAR_QUOTE_RE.search(tag):  # all shells read this tag in the same way, but only dash can read `${a}`
        return Heredoc(tag, dash, DASH if DASH in flips else None), []
    docs = {shell: Heredoc(tag, dash, shell) for shell in (None, BASH3, ZSH)}
    others = [shell for shell in (BASH3, ZSH) if docs[shell].tag != docs[None].tag]
    if DASH in flips:
        return Heredoc(tag, dash, DASH), others
    return docs[ZSH if ZSH in flips else BASH3 if BASH3 in flips else None], others


def all_readings(first, read):
    """Return the readings for the doubts of first, and for the doubts that these find.

    Each doubt is tried alone and together with all others, for each shell that has a reading of its own.
    first: the usual reading. read: makes the reading for a set of doubts.
    """
    always, readers = first.flips, {first.flips: first}

    def add(doubts):
        if always | doubts not in readers:
            readers[always | doubts] = read(always | doubts)

    def found():
        return frozenset().union(*(reader.doubts for reader in readers.values())) - always

    for doubt in sorted(first.doubts - LATER - {BASH3}):
        add({doubt})
    add(found() - LATER - {BASH3})  # up to here, the readings from before the guard knew of bash 3.2
    for not_yet in (LATER, frozenset()):
        size = 0
        while size < len(readers):
            size, doubts = len(readers), found() - not_yet
            others = sorted(doubts - SHELLS)
            for shell in [set(), *({shell} for shell in sorted(doubts & SHELLS))]:
                for some in [set(), *({doubt} for doubt in others), set(others)]:
                    add(shell | some if BASH3 in shell else shell | some - {RUN})  # RUN is a rule of bash 3.2
    return list(readers.values())
