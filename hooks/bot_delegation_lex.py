#!/usr/bin/env python3
"""Read command text for bot_delegation_shell.py, as the shell reads it (stdlib, 3.9+).

read_command() gives more than one reading of a command. The guard refuses a write in any of them.
Older rules stay as readings of their own: loose_heredocs(), and each reading with OLD. So a mistake
in a newer rule can never make the guard permit a write that it refused before.
"""
import re

from bot_delegation_heredoc import HEREDOC_OP_RE, Lines, loose_heredocs, tag_text
from bot_delegation_quote import (
    CONTINUED, FOREIGN, NUMBER_RE, QUOTE_RE, SPLIT_RE, JoinedLines, ansi_quote, backtick_commands, hide,
    join_lines, join_word, shell_words, show, show_word,
)

SPECIAL = frozenset("\\'\"`$(){}<>#\n")
PLAIN_RE = re.compile(f"[^{re.escape(''.join(sorted(SPECIAL)))}]+")  # these characters open and close nothing
LAST_SEPARATOR_RE = re.compile(r".*[\n;&|]", re.S)
NEWLINES_RE = re.compile(r"\n*")
CASE_RE = re.compile("case|esac")
BRANCH_RE = re.compile("case|esac|;;&?|;&")  # in a branch, `;;` also ends the branch
# Words that can stand before a command, e.g. `then case`, or before `esac`, e.g. `fi esac`.
LEADS = r"then|do|else|elif|if|while|until|time(?:[ \t]+-p)?|fi|done|!"
WIDE_LEADS = LEADS + r"|coproc|always|(?:repeat|function)[ \t]+[^ \t]+"  # only some shells have the new ones
LEAD_RE, WIDE_LEAD_RE = (re.compile(rf"[ \t]*(?:(?:{words})[ \t]+)*") for words in (LEADS, WIDE_LEADS))
EMPTY_CASE_RE = re.compile(r"(?:.*[ \t\n])?in[ \t\n]+", re.S)
WORD_BREAKS = frozenset(" \t\n;&|()<>`")
BLANKS = frozenset(" \t\n")
OPENERS = frozenset("$<>(\"'")
# What a character means depends on the innermost open part of the text.
CODE, TEXT, DOUBLE, SINGLE = "code", "text", "double", "single"
BODY = "body"  # a heredoc body with a plain tag: `$(...)` runs, and quotes are text
ARITH, NUMBER = "arith", "number"  # `((1))` is a command, and `$((1))` is a part of a word
# The shells, or two parts of one shell, do not agree on these forms, so each reading is tried:
# LEAK: `$(cat <<E)` on one line. bash 5 takes the next lines as the body. Other shells run them.
# NESTED: `((` opens arithmetic or two subshells.
# PATTERN: `$(case a in a)`. bash 3.2 ends the substitution at the `)` of the pattern.
# TAG_END: a line `E)` in a substitution. bash ends the heredoc there. zsh does not.
# ANYWHERE: `case` after a word that is not in WIDE_LEAD_RE, e.g. `coproc NAME case`.
# ZSH: `$'...'` with an escape that zsh and bash read in two ways.
# OLD: the rules before the ones for quoted separators, `$'...'`, continued lines and heredoc bodies.
# IN and BRANCH: the two parts of a `case`. IN holds the word and the patterns, and a `)` ends it.
IN, BRANCH = "in", "esac"
LEAK, NESTED, PATTERN, TAG_END = "leak", "nested", "pattern", "tag end"
ANYWHERE, ZSH, OLD = "anywhere", "zsh", "old"
LEVELS = 5  # analyze_shell() also stops at this depth
SUBSTITUTION, PROCESS = "__SUBST__", " __PROCSUB__ "  # what stands in for a command that is read alone


class _Commands:
    """What the open parts of one command share: `$(...)` has its own, a plain `(...)` has not."""

    def __init__(self, start=0, stand_in=""):
        self.start, self.line = start, start  # where the command and its last line start in the output
        self.stand_in = stand_in
        self.waiting = []  # heredocs that wait for a newline


class _Reader:
    """One pass over a command, for one choice of the forms that have two readings."""

    def __init__(self, text, lines, flips, mode=CODE):
        self.text, self.lines, self.flips, self.new = text, lines, flips, OLD not in flips
        self.out, self.docs, self.nested, self.doubts = [], [], [], set()
        self.bodies = []  # heredoc bodies that the shell expands
        self.continued = self.new and CONTINUED in text
        self.splits, self.removed = 0, 0  # how many words were split over lines, and the characters removed for that
        self.middle = False  # a pattern continues on the next line
        self.stack = [("", mode, _Commands())]  # (closing character, mode, commands)
        self.joined = -1  # a `#` at this index continues a word
        self.command_at = 0  # a command can start at this index
        self.plain_end = 0  # the end of the plain text that was found last
        self.brackets = 0  # how many open parts end at a `)`

    def read(self):
        """Fill out, docs, nested and doubts."""
        i = 0
        while i < len(self.text):
            i = self.step(i)
        return self

    def step(self, i):
        """Read what is at i. Return the index after it."""
        text, (closer, mode, commands) = self.text, self.stack[-1]
        ch, size = text[i], 1
        if ch not in SPECIAL:
            if i >= self.plain_end:
                self.plain_end = PLAIN_RE.match(text, i).end()
            at = self.plain_end
            if self.continued and mode == CODE and text.startswith(CONTINUED, at) and text[at - 1] not in BLANKS:
                return self.splice(i, at)
            return self.plain(i, self.plain_end, mode)
        if ch == closer:
            return self.close_part(i)
        if mode == SINGLE:
            pass
        elif self.continued and ch in OPENERS and (split := SPLIT_RE[mode in (DOUBLE, BODY)].match(text, i)):
            return self.splice(i, split.end())
        elif ch == "\\":
            if self.new and text.startswith("\n", i + 1):
                return self.join(i)
            size = 2
            self.joined = i + size
        elif self.new and ch == "$" and mode in (CODE, TEXT) and text.startswith(("'", '"'), i + 1):
            bash, zsh, end = (text[i + 1] == "'" and ansi_quote(text, i)) or ("", "", i + 1)
            if bash != zsh:
                self.doubts.add(ZSH)
            self.out.append(zsh if ZSH in self.flips else bash)
            return end
        elif ch == "`":
            return self.backtick(i, mode)
        elif ch == ")" and closer in (IN, BRANCH):
            if self.brackets:
                self.doubts.add(PATTERN)
            self.stack[-1] = (BRANCH, CODE, commands)
            self.command_at = i + 1
        elif ch == "(" and closer == IN and text[i - 1] in BLANKS | {";", "&"}:
            pass  # the first bracket of a pattern `(a)`
        elif ch in "{}" and i == self.command_at:
            self.command_at = i + 1
        elif self.new and text.startswith(("$((", "$["), i) and (number := NUMBER_RE.match(text, i)):
            self.joined = number.end()
            self.out.append(SUBSTITUTION)
            return self.joined
        elif ch in OPENERS and self.open_part(i, mode, commands):
            return i + len(self.out[-1])
        elif ch == "#" and mode in (CODE, ARITH, NUMBER) and i != self.joined and (i == 0 or text[i - 1] in WORD_BREAKS):
            if mode == CODE:
                end = text.find("\n", i)
                return len(text) if end < 0 else end
            self.doubts.add(NESTED)
        elif mode == CODE and text.startswith("<<<", i):
            size = 3
        elif ch == "<" and mode in (CODE, ARITH, NUMBER):
            heredoc = HEREDOC_OP_RE.match(text, i)
            if heredoc and mode == CODE:
                commands.waiting.append((tag_text(heredoc["tag"]), heredoc["dash"], bool(QUOTE_RE.search(heredoc["tag"]))))
                return heredoc.end()
            if heredoc:
                self.doubts.add(NESTED)
        elif mode == CODE and ch == "\n":
            return self.newline(i, commands)
        piece = text[i:i + size]
        self.out.append(hide(piece) if self.new and (size == 2 or mode != CODE) and piece != "'" else piece)
        return i + size

    def splice(self, i, at):
        """Join the word at i, which goes on after the continued line at `at`. Return i, to read it again."""
        self.splits += 1
        self.text, size = join_word(self.text, at, self.splits)
        self.removed += size
        self.plain_end = i
        return i

    def join(self, i):
        """Drop a backslash and a newline between two words."""
        if i == self.command_at:
            self.command_at = i + 2
        if i == self.joined or (i and self.text[i - 1] not in WORD_BREAKS):
            self.joined = i + 2
        return i + 2

    def plain(self, i, end, mode):
        """Copy plain text, up to the first word that can open, change or close a `case`."""
        word, closer = None, self.stack[-1][0]
        if mode == CODE and PATTERN not in self.flips:
            word = (BRANCH_RE if closer == BRANCH else CASE_RE).search(self.text, i, end)
        at, end = word.span() if word else (end, end)
        starts = mode == CODE and self.can_start(i, at, closer)
        if word:
            starts = self.case_word(word, closer, starts)
        if starts:
            self.command_at = end
        piece = self.text[i:end]
        self.out.append(hide(piece) if self.new and mode != CODE else piece)
        return end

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

    def open_part(self, i, mode, commands):
        """Open the part that starts at i, if one does."""
        text, frames = self.text, None
        substitution = text.startswith("$(", i)
        if (text.startswith("$((", i) or (mode == CODE and text.startswith("((", i))) and NESTED not in self.flips:
            size = 3 if substitution else 2
            frames = [(")", NUMBER if substitution else ARITH, commands), (")", ARITH, commands)]
            if self.new and substitution:  # the other reading makes it one word
                self.doubts.add(NESTED)
        elif substitution or (mode == CODE and text.startswith(("<(", ">("), i)):
            size = 2
            frames = [(")", CODE, _Commands(len(self.out) + 1, SUBSTITUTION if substitution else PROCESS))]
        elif text.startswith("${", i):
            size, frames = 2, [("}", TEXT if mode in (CODE, TEXT) else DOUBLE, commands)]
        elif text[i] == '"' and mode != BODY:
            size, frames = 1, [('"', DOUBLE, commands)]
        elif text[i] == "'" and mode not in (DOUBLE, BODY):
            size, frames = 1, [("'", SINGLE, commands)]
        elif text[i] == "(" and mode not in (DOUBLE, BODY):
            size, frames = 1, [(")", mode, commands)]
        if frames:
            self.stack += frames
            self.brackets += len(frames) if frames[0][0] == ")" else 0
            self.out.append(text[i:i + size])
            if text[i - 1:i] != "=":  # `a=(` opens a list of words
                self.command_at = i + size
        return bool(frames)

    def close_part(self, i):
        """Close the innermost part. A substitution becomes one word, and its command is read alone."""
        closer, mode, commands = self.stack.pop()
        self.brackets -= closer == ")"
        outer = self.stack[-1][2]
        if commands is outer:
            self.out.append(self.text[i])
            if self.new and mode == ARITH and self.stack[-1][1] in (ARITH, NUMBER) and self.text[i + 1:i + 2] != ")":
                self.doubts.add(NESTED)
            if mode == NUMBER:
                self.joined = i + 1
            elif closer == ")":
                self.command_at = i + 1
            return i + 1
        self.nested.append(self.command(commands.start))
        self.out[commands.start - 1:] = [commands.stand_in]
        if commands.waiting:
            self.doubts.add(LEAK)
            if LEAK in self.flips:
                outer.waiting.extend(commands.waiting)
        self.joined = i + 1
        return i + 1

    def command(self, start):
        """Return the output from start on, as command text."""
        text = "".join(self.out[start:])
        return show(text) if self.new else text

    def backtick(self, i, mode):
        """Read `...`. Its command is read alone."""
        commands, end = backtick_commands(self.text, i, mode == DOUBLE, mode == BODY)
        self.nested += commands
        self.out.append(SUBSTITUTION)
        self.joined = end
        return end

    def newline(self, i, commands):
        """Take the bodies of the heredocs that wait. A heredoc that never closes stays in the text."""
        bodies = []
        for tag, dash, quoted in commands.waiting:
            lines, start = self.lines[not quoted], i + 1 + self.removed
            end = lines.find(dash, tag, start)
            if commands.stand_in:
                sooner = lines.find(dash + ")", tag, start)
                if sooner and (not end or sooner < end):
                    self.doubts.add(TAG_END)
                    end = sooner if TAG_END in self.flips else end
            if end:
                body = self.text[i + 1:end[0] - self.removed]
                if self.new and not quoted:
                    self.bodies.append(body)
                    body = join_lines(body)
                bodies.append(body)
                i = end[1] - self.removed
        if bodies:
            self.docs.append((self.command(commands.line), bodies))
        commands.waiting.clear()
        row = self.text[self.text.rfind("\n", 0, i) + 1:i].strip()
        if row:
            self.middle = self.new and row[-1] in "(|"
        end = NEWLINES_RE.match(self.text, i).end()
        if end > i:  # for the shell, a run of blank lines is the same as one newline
            self.out.append("\n")
            i = end
        commands.line = len(self.out)
        if not (self.middle and self.stack[-1][0] == IN):
            self.command_at = i
        return i


def _readings(text, lines, first):
    """Return first, the usual reading, then a _Reader for each doubt alone, and one for all doubts together."""
    readers, always, mode = [first], first.flips, first.stack[0][1]
    for doubt in sorted(first.doubts):
        readers.append(_Reader(text, lines, always | {doubt}, mode).read())
    doubts = always.union(*(reader.doubts for reader in readers))
    if len(doubts - always) > 1:
        readers.append(_Reader(text, lines, doubts, mode).read())
    return readers


def _new_readings(text, mode=CODE):
    """Return the readings of text by the rules of today."""
    text = text.translate(FOREIGN)
    lines = (Lines(text), JoinedLines(text)) if CONTINUED in text else (Lines(text),) * 2
    return _readings(text, lines, _Reader(text, lines, frozenset(), mode).read())


def read_command(text, extract_subshells, mask_process_subs, tokenize_shell):
    """Return (words of each reading, commands inside the command, [(line before a heredoc, [bodies])])."""
    lines = Lines(text)
    loose, docs = loose_heredocs(text, lines)
    nested, words = list(extract_subshells(loose)), {}
    new = _new_readings(text)
    lines = (lines, lines)
    for reader in _readings(text, lines, _Reader(text, lines, frozenset({OLD})).read()) + new:
        nested += reader.nested
        docs += reader.docs
        clean = "".join(reader.out)
        if clean not in words:
            words[clean] = shell_words(clean, tokenize_shell)
            if reader.new:
                words[clean] = [show_word(word) for word in words[clean]]
    bodies = {body for reader in new for body in reader.bodies}
    for _ in range(LEVELS):  # a body can have a heredoc in a `$(...)`
        inner = [reader for body in bodies for reader in _new_readings(body, BODY)]
        nested += [command for reader in inner for command in reader.nested]
        bodies = {body for reader in inner for body in reader.bodies}
    masked, unclosed = mask_process_subs(loose)
    if unclosed:
        words[None] = ["<("]  # an unknown command
    elif masked not in words or "#" in masked:  # else shell_words() has these words
        words[None] = tokenize_shell(masked)
    return list(words.values()), nested, docs
