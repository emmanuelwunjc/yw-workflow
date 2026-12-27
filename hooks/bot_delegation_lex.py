#!/usr/bin/env python3
"""Read command text and options for bot_delegation_shell.py, as the shell reads them (stdlib, 3.9+).

read_command() gives more than one reading of a command. The guard refuses a write in any of them.
One reading is loose_heredocs(), the rules the guard had before this file. So a mistake in the
other readings can never make the guard permit a write that it refused with the old rules.
"""
import re

from bot_delegation_heredoc import DOUBLE_ESCAPE_RE, HEREDOC_OP_RE, Lines, loose_heredocs, tag_text

PLAIN_RE = re.compile(r"""[^\\'"`$(){}<>#\n]+""")  # these characters open and close nothing
BACKTICK_BODY_RE = re.compile(r"(?:[^\\`]|\\.)*", re.S)
BACKTICK_ESCAPE_RE = re.compile(r"\\([\\$`])")
CASE_RE = re.compile("case|esac")
BRANCH_RE = re.compile("case|esac|;;&?|;&")  # in a branch, `;;` also ends the branch
# Words that can stand before a command, e.g. `then case`, or before `esac`, e.g. `fi esac`.
LEAD_RE = re.compile(r"[ \t]*(?:(?:then|do|else|elif|if|while|until|time(?:[ \t]+-p)?|fi|done|!)[ \t]+)*")
EMPTY_CASE_RE = re.compile(r"(?:.*[ \t\n])?in[ \t\n]+", re.S)
WORD_BREAKS = frozenset(" \t\n;&|()<>`")
BLANKS = frozenset(" \t\n")
# What a character means depends on the innermost open part of the text.
CODE, TEXT, DOUBLE, SINGLE = "code", "text", "double", "single"
ARITH, NUMBER = "arith", "number"  # `((1))` is a command, and `$((1))` is a part of a word
# The shells, or two parts of one shell, do not agree on these forms, so each reading is tried:
# LEAK: `$(cat <<E)` on one line. bash 5 takes the next lines as the body. Other shells run them.
# NESTED: `((` opens arithmetic or two subshells.
# PATTERN: `$(case a in a)`. bash 3.2 ends the substitution at the `)` of the pattern.
# TAG_END: a line `E)` in a substitution. bash ends the heredoc there. zsh does not.
# IN and BRANCH: the two parts of a `case`. IN holds the word and the patterns, and a `)` ends it.
IN, BRANCH = "in", "esac"
LEAK, NESTED, PATTERN, TAG_END = "leak", "nested", "pattern", "tag end"
SUBSTITUTION, PROCESS = "__SUBST__", " __PROCSUB__ "  # what stands in for a command that is read alone
# bash also accepts its long options with one dash.
SHELL_LONG = frozenset(
    "debugger dump-po-strings dump-strings help init-file login noediting noprofile norc "
    "posix pretty-print protected rcfile restricted verbose version wordexp".split()
)
LONG_WITH_VALUE = frozenset({"rcfile", "init-file", "emulate", "check-hash-based-pycs"})
VALUE_LETTERS = {"": "WX", "zsh": "o"}  # "" is Python


class _Commands:
    """What the open parts of one command share: `$(...)` has its own, a plain `(...)` has not."""

    def __init__(self, start=0, stand_in=""):
        self.start, self.line = start, start  # where the command and its last line start in the output
        self.stand_in = stand_in
        self.waiting = []  # heredocs that wait for a newline


class _Reader:
    """One pass over a command, for one choice of the forms that have two readings."""

    def __init__(self, text, lines, flips):
        self.text, self.lines, self.flips = text, lines, flips
        self.out, self.docs, self.nested, self.doubts = [], [], [], set()
        self.stack = [("", CODE, _Commands())]  # (closing character, mode, commands)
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
        if i >= self.plain_end:
            plain = PLAIN_RE.match(text, i)
            self.plain_end = plain.end() if plain else i
        if i < self.plain_end:
            return self.plain(i, self.plain_end, mode)
        ch, size = text[i], 1
        if ch == closer:
            return self.close_part(i)
        if mode == SINGLE:
            pass
        elif ch == "\\":
            size = 2
            self.joined = i + size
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
        elif self.open_part(i, mode, commands):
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
                commands.waiting.append((tag_text(heredoc["tag"]), heredoc["dash"]))
                return heredoc.end()
            if heredoc:
                self.doubts.add(NESTED)
        elif mode == CODE and ch == "\n":
            return self.newline(i, commands)
        self.out.append(text[i:i + size])
        return i + size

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
        self.out.append(self.text[i:end])
        return end

    def can_start(self, i, at, closer):
        """True when a command can start at `at`. The text from i to `at` is plain."""
        text = self.text
        if closer == IN:  # only `esac` counts here, after `in`, after `;;` or on a new line
            return (self.command_at == i and not text[i:at].strip()) or bool(EMPTY_CASE_RE.fullmatch(text, i, at))
        last = max(text.rfind(ch, i, at) for ch in "\n;&|")
        if last < 0 or (last == i and text[i - 1:i] in (">", "<")):  # `>|` and `>&` need a file name
            return self.command_at == i and bool(LEAD_RE.fullmatch(text, i, at))
        return bool(LEAD_RE.fullmatch(text, last + 1, at))

    def case_word(self, word, closer, starts):
        """Open, change or close a `case`. Return True when a command can start after the word."""
        kind, commands, after = word[0], self.stack[-1][2], self.text[word.end():word.end() + 1]
        if kind[0] == ";":
            self.stack[-1] = (IN, CODE, commands)
            return True
        if kind == "case":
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
        elif substitution or (mode == CODE and text.startswith(("<(", ">("), i)):
            size = 2
            frames = [(")", CODE, _Commands(len(self.out) + 1, SUBSTITUTION if substitution else PROCESS))]
        elif text.startswith("${", i):
            size, frames = 2, [("}", DOUBLE if mode == DOUBLE else TEXT, commands)]
        elif text[i] == '"':
            size, frames = 1, [('"', DOUBLE, commands)]
        elif text[i] == "'" and mode != DOUBLE:
            size, frames = 1, [("'", SINGLE, commands)]
        elif text[i] == "(" and mode != DOUBLE:
            size, frames = 1, [(")", mode, commands)]
        if frames:
            self.stack += frames
            self.brackets += sum(frame[0] == ")" for frame in frames)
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
            if mode == NUMBER:
                self.joined = i + 1
            elif closer == ")":
                self.command_at = i + 1
            return i + 1
        self.nested.append("".join(self.out[commands.start:]))
        self.out[commands.start - 1:] = [commands.stand_in]
        if commands.waiting:
            self.doubts.add(LEAK)
            if LEAK in self.flips:
                outer.waiting.extend(commands.waiting)
        self.joined = i + 1
        return i + 1

    def backtick(self, i, mode):
        """Read `...`. The shell removes one level of backslashes first, then reads the command."""
        body = BACKTICK_BODY_RE.match(self.text, i + 1)
        escape = DOUBLE_ESCAPE_RE if mode == DOUBLE else BACKTICK_ESCAPE_RE
        self.nested.append(escape.sub(r"\1", body[0]))
        self.out.append(SUBSTITUTION)
        self.joined = body.end() + 1
        return self.joined

    def newline(self, i, commands):
        """Take the bodies of the heredocs that wait. A heredoc that never closes stays in the text."""
        bodies = []
        for tag, dash in commands.waiting:
            end = self.lines.find(dash, tag, i + 1)
            if commands.stand_in:
                sooner = self.lines.find(dash + ")", tag, i + 1)
                if sooner and (not end or sooner < end):
                    self.doubts.add(TAG_END)
                    end = sooner if TAG_END in self.flips else end
            if end:
                bodies.append(self.text[i + 1:end[0]])
                i = end[1]
        if bodies:
            self.docs.append(("".join(self.out[commands.line:]), bodies))
        commands.waiting.clear()
        if self.text.startswith("\n", i):
            self.out.append("\n")
            i += 1
        commands.line = len(self.out)
        self.command_at = i
        return i


def _readings(text, lines):
    """Return a _Reader for the usual reading, for each doubt alone, and for all doubts together."""
    readers = [_Reader(text, lines, frozenset()).read()]
    for doubt in sorted(readers[0].doubts):
        readers.append(_Reader(text, lines, {doubt}).read())
    doubts = frozenset().union(*(reader.doubts for reader in readers))
    if len(doubts) > 1:
        readers.append(_Reader(text, lines, doubts).read())
    return readers


def shell_words(text, tokenize_shell):
    """Tokenize text that has no comments left, so a `#` is only text.

    The shell can run the lines before an unclosed quote, so then the words of each line follow.
    """
    if "#" not in text and "\n" not in text:  # both modes of the tokenizer give the same words
        return tokenize_shell(text)
    try:
        return tokenize_shell(text, strict=True)
    except ValueError:
        words = tokenize_shell(text)
        if "\n" in text:
            for row in text.split("\n"):
                words += ["\n", *shell_words(row, tokenize_shell)]
        return words


def read_command(text, extract_subshells, mask_process_subs, tokenize_shell):
    """Return (words of each reading, commands inside the command, [(line before a heredoc, [bodies])])."""
    lines = Lines(text)
    loose, docs = loose_heredocs(text, lines)
    nested, words = list(extract_subshells(loose)), {}
    for reader in _readings(text, lines):
        nested += reader.nested
        docs += reader.docs
        clean = "".join(reader.out)
        if clean not in words:
            words[clean] = shell_words(clean, tokenize_shell)
    masked, unclosed = mask_process_subs(loose)
    if unclosed:
        words[None] = ["<("]  # an unknown command
    elif masked not in words or "#" in masked:  # else shell_words() has these words
        words[None] = tokenize_shell(masked)
    return list(words.values()), nested, docs


def find_script_arg(args, shell=""):
    """Return (script path, runs an inline program, the program). `shell` is "" for Python."""
    letters, inline, i = VALUE_LETTERS.get(shell, "oO"), False, 0
    while i < len(args) and args[i][:1] in (("-", "+") if shell else ("-",)):
        a, i = args[i], i + 1
        if a in ("-", "--"):
            break
        if a.startswith("--") or (shell and a[1:] in SHELL_LONG):
            i += a.lstrip("-") in LONG_WITH_VALUE
            continue
        for at, letter in enumerate(a[1:], 2):
            rest = a[at:]
            if letter == "c" and not shell:
                return None, True, rest or (args[i] if i < len(args) else "")
            if letter == "m" and not shell:
                return None, False, None
            inline = inline or letter == "c"
            if letter in letters:
                if rest and shell in ("", "zsh"):  # the value is the rest of the word
                    break
                i += 1
    operand = args[i] if i < len(args) else None
    return (None, True, operand or "") if inline else (operand, False, None)
