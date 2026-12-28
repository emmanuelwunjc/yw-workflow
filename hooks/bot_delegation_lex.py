#!/usr/bin/env python3
"""Read command text for bot_delegation_shell.py, as the shell reads it (stdlib, 3.9+).

read_command() gives more than one reading of a command. The guard refuses a write in any of them.
Older rules stay as readings of their own: loose_heredocs(), and each reading with OLD. So a mistake
in a newer rule can never make the guard permit a write that it refused before.
"""
from bot_delegation_forms import (
    ARITH, BASH3, BLANKS, BODY, BRANCH, BRANCH_RE, CASE_RE, CLEAR_SUM_RE, CODE, DASH, DOUBLE, IN, INNER_RE, LEAK,
    LEVELS, NESTED, NEWLINES_RE, NUMBER, OLD, OPENERS, PATTERN, PLAIN_RE, PROCESS, RUN, SINGLE, SPECIAL,
    SUBSTITUTION, SUM_RE, TAG_END, TEXT, WORD_BREAKS, WORD_RE, ZSH, Bash3Parts, CaseWords, Commands, all_readings,
    read_heredoc, unclear_tag,
)
from bot_delegation_heredoc import (
    BRACE_TAG_RE, DASH_OP_RE, DOLLAR_QUOTE_RE, DOLLAR_TAG_RE, HEREDOC_OP_RE, TAG_START_RE, Lines, bash3_differs,
    loose_heredocs,
)
from bot_delegation_quote import (
    CONTINUED, FOREIGN, NUMBER_RE, SPLIT_RE, UnreadableText, ansi_quote, backtick_commands, both_lines, hide,
    join_lines, join_word, shell_words, show, show_word,
)


class Reader(CaseWords, Bash3Parts):
    """One pass over a command, for one choice of the forms that have two readings."""

    def __init__(self, text, lines, flips, mode=CODE, level=0):
        self.text, self.lines, self.flips, self.new = text, lines, flips, OLD not in flips
        self.out, self.docs, self.nested, self.doubts = [], [], [], set()
        self.bodies = []  # heredoc bodies that the shell expands
        self.continued = self.new and CONTINUED in text
        self.splits, self.removed = 0, 0  # how many words were split over lines, and the characters removed for that
        self.middle = False  # a pattern continues on the next line
        self.stack = [("", mode, Commands())]  # (closing character, mode, commands)
        self.joined = -1  # a `#` at this index continues a word
        self.command_at = 0  # a command can start at this index
        self.plain_end = 0  # the end of the plain text that was found last
        self.brackets = 0  # how many open parts end at a `)`
        self.copied = 0  # characters of heredoc bodies that end_open() took
        self.ends = []  # (start, end) of each inner command. The end is None when it never closes.
        self.sum_end = 0  # the end of the arithmetic that was found last
        self.clear_end = 0  # the same for CLEAR_SUM_RE
        self.last_line = text.rfind("\n")  # with no line after it, a heredoc has no body
        self.level = level  # how many bash3_part() this one is in
        self.runs = RUN in flips and mode != CODE  # the text is a word or a body that bash 3.2 runs
        self.whole = (0, 0, 0, 0)  # the size of out, docs, nested and bodies after the last whole line

    def read(self):
        """Fill out, docs, nested and doubts."""
        i = 0
        while i < len(self.text):
            i = self.step(i)
        dollar_tag = self.new and "$" in self.text and DOLLAR_TAG_RE.search(join_lines(self.text))
        if DASH in self.flips and len(self.stack) > 1 and not dollar_tag:  # dash does not run a line with an open quote
            for kept, size in zip((self.out, self.docs, self.nested, self.bodies), self.whole):
                del kept[size:]
        self.end_open(self.stack[0][2], len(self.text))
        self.ends += {(commands.at, None) for *_, commands in self.stack if commands.stand_in}
        if self.new and self.ends and bash3_differs(self.text, self.ends):
            self.doubts.add(BASH3)
        if dollar_tag:
            self.doubts.add(DASH)
        if BASH3 in self.flips and "#" in self.text:
            self.doubts.add(RUN)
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
        if ch == "\n" and mode == CODE:
            return self.newline(i, commands)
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
        elif self.new and ch == "$" and DASH not in self.flips and mode in (CODE, TEXT) and DOLLAR_QUOTE_RE.match(text, i):
            bash, zsh, end = (text[i + 1] == "'" and ansi_quote(text, i)) or ("", "", i + 1)
            if bash != zsh:
                self.doubts.add(ZSH)
            if "'" in text[i + 2:end - 1]:  # dash ends the string at an escaped quote
                self.doubts.add(DASH)
            self.out.append(zsh if ZSH in self.flips else bash)
            return end
        elif RUN in self.flips and not self.runs and WORD_RE.match(text, i):
            return self.bash3_word(i)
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
        elif ch == "$" and self.new and text.startswith(("$((", "$["), i) and (number := NUMBER_RE.match(text, i)):
            self.joined = number.end()
            self.out.append(SUBSTITUTION)
            return self.joined
        elif ch in "$<>" and BASH3 in self.flips and INNER_RE[mode == CODE].match(text, i) and (
                NESTED in self.flips or not text.startswith("$((", i)):
            return self.bash3_part(i, mode)
        elif ch in OPENERS and (ch not in "<>" or text.startswith("(", i + 1)) and self.open_part(i, mode, commands):
            return i + len(self.out[-1])
        elif ch == "#" and mode in (CODE, ARITH, NUMBER) and i != self.joined and (i == 0 or text[i - 1] in WORD_BREAKS):
            if mode == CODE:
                end = text.find("\n", i)
                return len(text) if end < 0 else end
            self.doubts.add(NESTED)
        elif ch == "<" and mode == CODE and text.startswith("<<<", i):
            size = 3
        elif ch == "<" and mode in (CODE, ARITH, NUMBER):
            heredoc = (DASH_OP_RE if DASH in self.flips else HEREDOC_OP_RE).match(text, i)
            if heredoc and not self.new and DOLLAR_QUOTE_RE.search(heredoc["tag"]):
                heredoc = None  # the older rules did not know this tag
            elif self.new and mode == CODE and text.startswith("<<", i) and i < self.last_line:
                if unclear_tag(self, i, heredoc):
                    raise UnreadableText
            elif self.new and mode == ARITH and not heredoc and TAG_START_RE.match(text, i):
                self.doubts |= {DASH} if i < self.clear_end else {DASH, NESTED}  # e.g. `((x << ${y}))`
            if heredoc and mode == CODE:
                if DASH in self.flips and self.brackets > 1 and not (
                        i < self.clear_end and BRACE_TAG_RE.match(heredoc["tag"])):
                    self.doubts.add(NESTED)
                doc, shells = read_heredoc(heredoc["tag"], heredoc["dash"], self.flips)
                self.doubts.update(shells)
                commands.waiting.append(doc)
                return heredoc.end()
            if heredoc:
                self.doubts.add(NESTED)
        piece = text[i:i + size]
        self.out.append(hide(piece) if self.new and (size == 2 or mode != CODE) and piece != "'" else piece)
        return i + size

    def splice(self, i, at):
        """Join the word at i, which goes on after the continued line at `at`. Return i, to read it again."""
        self.splits += 1
        self.text, size = join_word(self.text, at, self.splits)
        if at == i + 1 and self.stack[-1][1] == CODE and self.text.startswith("((", i) and "<<" in self.text:
            raise UnreadableText  # zsh reads two subshells here, and the other shells read arithmetic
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

    def open_part(self, i, mode, commands):
        """Open the part that starts at i, if one does."""
        text, frames = self.text, None
        substitution = text.startswith("$(", i)
        two = NESTED in self.flips or DASH in self.flips  # `((` opens two subshells
        if i >= self.clear_end and (found := CLEAR_SUM_RE.match(text, i)):
            self.clear_end = found.end()
        if two and i >= self.sum_end and (found := SUM_RE.match(text, i)):
            self.sum_end = found.end()  # a `<<` in it is a shift
        if NESTED not in self.flips and (
                text.startswith("$((", i) or (mode == CODE and not two and text.startswith("((", i))):
            size = 3 if substitution else 2
            frames = [(")", NUMBER if substitution else ARITH, commands), (")", ARITH, commands)]
            if self.new and substitution:  # the other reading makes it one word
                self.doubts.add(NESTED)
        elif substitution or (mode == CODE and text.startswith(("<(", ">("), i)):
            size = 2
            frames = [(")", CODE, Commands(len(self.out) + 1, SUBSTITUTION if substitution else PROCESS, i + size))]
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
        self.end_open(commands, i)
        self.ends.append((commands.at, i))
        self.nested.append(self.command(commands.start))
        self.out[commands.start - 1:] = [commands.stand_in]
        if commands.waiting:
            self.doubts.add(LEAK)
            if LEAK in self.flips:
                outer.waiting.extend(commands.waiting)
        self.joined = i + 1
        return i + 1

    def end_open(self, commands, end):
        """Take the body of a heredoc with no closing line. The end of its command ends it, in bash 3.2 also a `)`."""
        if not commands.open:
            return
        doc, start, line = commands.open
        body = self.text[start:end]
        self.copied += len(body)
        if self.copied > LEVELS * len(self.text):  # one body can hold the next one, so a limit keeps the time linear
            raise UnreadableText
        if not doc.quoted:
            self.bodies += {body, join_lines(body)} if self.continued else {body}
        doc.take(body, self.continued)
        self.docs.append((line, [doc.text]))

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
        """Take the bodies of the heredocs that wait. A body with no closing line stays in the text, see end_open()."""
        closed = []
        for doc in commands.waiting:
            lines, start = self.lines[not doc.quoted], i + 1 + self.removed
            end = lines.find(doc.dash, doc.tag, start)
            if commands.stand_in:
                sooner = lines.find(doc.dash + ")", doc.tag, start)
                if sooner and (not end or sooner < end):
                    self.doubts.add(TAG_END)
                    end = sooner if TAG_END in self.flips else end
            if end:
                body = self.text[i + 1:end[0] - self.removed]
                if self.new and not doc.quoted:
                    self.bodies += {body, join_lines(body)} if self.continued else {body}
                doc.take(body, self.continued)
                closed.append(doc)
                i = end[1] - self.removed
            elif self.new and not commands.open:  # it takes all lines, so there is no second one
                commands.open = (doc, i + 1, self.command(commands.line))
                if BASH3 in self.flips:
                    i = len(self.text)
        if closed:
            self.docs.append((self.command(commands.line), [doc.text for doc in closed]))
        commands.waiting.clear()
        row = self.text[self.text.rfind("\n", 0, i) + 1:i].strip()
        if row:
            self.middle = self.new and row[-1] in "(|"
        end = NEWLINES_RE.match(self.text, i).end()
        if end > i:  # for the shell, a run of blank lines is the same as one newline
            self.out.append("\n")
            i = end
        commands.line = len(self.out)
        if commands is self.stack[0][2]:
            self.whole = tuple(map(len, (self.out, self.docs, self.nested, self.bodies)))
        if not (self.middle and self.stack[-1][0] == IN):
            self.command_at = i
        return i


def new_readings(text, mode=CODE, make=Reader):
    """Return the readings of text by the rules of today. make: the class of the reader."""
    text = text.translate(FOREIGN)
    return _read_all(text, both_lines(text), frozenset(), mode, make)


def _read_all(text, lines, flips, mode=CODE, make=Reader):
    """Return the readings that have flips in them."""
    def read(doubts):
        return make(text, lines, doubts, mode).read()

    return all_readings(read(flips), read)


def read_command(text, extract_subshells, mask_process_subs, tokenize_shell):
    """Return (words of each reading, commands inside the command, [(line before a heredoc, [bodies])])."""
    lines = Lines(text)
    loose, docs = loose_heredocs(text, lines)
    nested, words = list(extract_subshells(loose)), {}
    new = new_readings(text)
    lines = (lines, lines)
    for reader in _read_all(text, lines, frozenset({OLD})) + new:
        nested += reader.nested
        docs += reader.docs
        clean = "".join(reader.out)
        if clean not in words:
            words[clean] = shell_words(clean, tokenize_shell)
            if reader.new:
                words[clean] = [show_word(word) for word in words[clean]]
    bodies = {body for reader in new for body in reader.bodies}
    for _ in range(LEVELS):  # a body can have a heredoc in a `$(...)`
        inner = [reader for body in bodies for reader in new_readings(body, BODY)]
        nested += [command for reader in inner for command in reader.nested]
        docs += [doc for reader in inner for doc in reader.docs]
        bodies = {body for reader in inner for body in reader.bodies}
    masked, unclosed = mask_process_subs(loose)
    if unclosed:
        words[None] = ["<("]  # an unknown command
    elif masked not in words or "#" in masked:  # else shell_words() has these words
        words[None] = tokenize_shell(masked)
    return list(words.values()), nested, docs
