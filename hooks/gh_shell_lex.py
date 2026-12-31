#!/usr/bin/env python3
"""Read the words of shell text: quotes, expansions, arithmetic and here-documents.

`Lexer` holds the text, the place `i` in it, and the `items` found so far. A word
can hold commands, e.g. `"${x:-$(date)}"`, so `gh_shell_split.py` adds `commands`.
There is one reader: text inside a word is read by the same methods as all other text.

A method that can meet nested text is a generator. It yields the reader of the nested
text and gets its result back. `drive` keeps the open readers on a list, so nesting has
no depth limit and no Python recursion.

The shell families read some places differently. `Lexer` reads the text as one family
does. `differs` holds the name of each column, `pairs` or `modern`, that the text met:

| Family   | `pairs`: `'` in `"${x:-...}"` | `modern`: `${ list; }` | `modern`: `$(cat <<B)` with its body after it |
|----------|-------------------------------|------------------------|-----------------------------------------------|
| bash 5.3 | opens a quote                 | commands               | the body starts at the next newline           |
| bash 3.2 | opens a quote                 | raw text               | no body: the lines are commands               |
| zsh      | is a letter                   | raw text               | no body: the lines are commands               |
"""
from __future__ import annotations
import re

_PLAIN = re.compile(r"""(?:[^ \t\r\n'"\\$;&|()<>]|\$\{[^{}'"`$\s\\|]+\})+""")
_DQ_PLAIN = re.compile(r'[^"\\$]+')
_RAW = re.compile(r"""(?:[^'"$\\()}]|\\.)+""", re.S)
_QUOTE = re.compile(r"""'[^']*'|\$'(?:\\.|[^'\\])*'""", re.S)
_SPECIAL = re.compile(r"""[}"$`\\]""")  # in single quotes, these are plain only when `'` opens a quote
_COMMAND_BRACE = re.compile(r"\$\{(?:\\\n)*[ \t\n|]")  # bash 5.3 runs `${ list; }` and `${|list; }`
_DEEP, _LONG = 400, 1000  # a long text inside this many open readers is not copied
_TEXT_END = float("inf")  # the end of nested commands that are not closed
_CATCHERS = ("arithmetic", "nested")  # the readers that handle `Unclosed`
_ANSI = re.compile(r"\$'((?:\\.|[^'\\])*)'", re.S)
_ANSI_ESC = re.compile(r"\\(x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|[0-7]{1,3}|.)", re.S)
_ANSI_NAMED = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n",
               "r": "\r", "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}


class Unclosed(ValueError):
    """The text ends inside a quote, an expansion or a group."""


def _ansi_char(m):
    code = m.group(1)
    try:
        if code[0] in "xuU" and len(code) > 1:
            return chr(int(code[1:], 16))
        if code[0] in "01234567":
            return chr(int(code, 8))
    except (ValueError, OverflowError):
        pass
    return _ANSI_NAMED.get(code, "\\" + code)


class Lexer:
    def __init__(self, text, pairs=True, modern=True):
        self.text, self.i = text.replace("\r\n", "\n"), 0
        self.pairs, self.modern, self.differs = pairs, modern, set()
        self.items, self.heredocs, self.pending = [], {}, []  # an item can be a list of nested items
        self.sentinels = 0
        self.open = []  # the readers that wait for the one at the end
        self.loose = {}  # a `(` in arithmetic text with no `))`: the place after its `)`
        self.read = {}  # nested commands are read once: their end, items and word
        self.far = 0  # the end of the text that a failed `arithmetic` has read

    def drive(self, reader):
        """Run `reader`, and each reader that it yields, to the end. Return its result."""
        self.open, value, error = [reader], None, None
        while self.open:
            try:
                step = self.open[-1].throw(error) if error else self.open[-1].send(value)
            except StopIteration as done:
                self.open.pop()
                value, error = done.value, None
            except Unclosed as exc:
                self.open.pop()
                while self.open and self.open[-1].__name__ not in _CATCHERS:
                    self.open.pop()  # it would only pass the error on, and there can be many
                value, error = None, exc
            else:
                self.open.append(step)
                value, error = None, None
        if error:
            raise error
        return value

    def source(self, start):
        """The text from `start` to here. Deep and long text reads as `$`, a form the callers know."""
        return "$" if len(self.open) > _DEEP and self.i - start > _LONG else self.text[start:self.i]

    def commands(self, closer=None):
        """Read commands through `closer` into `items`."""
        raise NotImplementedError

    def heredoc(self, strip_tabs):
        """Read the delimiter after `<<`. Return the word that stands for the body."""
        self.skip()
        sentinel, self.sentinels = f"__HEREDOC_{self.sentinels}__", self.sentinels + 1
        delim, _ = yield self.word()
        self.pending.append((sentinel, strip_tabs, delim))
        return sentinel

    def bodies(self, at):
        """Read the pending here-document bodies, which start at `at`. Return the place after them."""
        for sentinel, strip_tabs, delim in self.pending:
            buf = []
            while at < len(self.text):
                end = self.text.find("\n", at)
                end = len(self.text) if end < 0 else end
                line, at = self.text[at:end], end + 1
                if strip_tabs:
                    line = line.lstrip("\t")
                if line == delim:
                    break
                buf.append(line)
            self.heredocs[sentinel] = "\n".join(buf)
        self.pending = []
        return at

    def skip(self, newlines=False):
        """Pass blanks, line continuations and comments. With `newlines`, pass those too."""
        while self.i < len(self.text):
            if self.text[self.i] in " \t\r":
                self.i += 1
            elif self.text.startswith("\\\n", self.i):
                self.i += 2
            elif self.text[self.i] == "#":
                end = self.text.find("\n", self.i)
                self.i = len(self.text) if end < 0 else end
            elif newlines and self.text[self.i] == "\n":
                self.i = self.bodies(self.i + 1)
            else:
                return

    def matched(self, close, quoted=False):
        """Read raw text through `close`, as bash does for `((`, `$((` and `${`. `#` starts no comment."""
        opens = []
        while self.i < len(self.text):
            ch = self.text[self.i]
            if (m := _RAW.match(self.text, self.i) or (None if quoted else _QUOTE.match(self.text, self.i))):
                self.i = m.end()
            elif ch == '"':
                yield self.double_quoted()
            elif ch == "$":
                yield self.dollar(quoted)
            elif ch == "'" and quoted and self.pairs and (end := self.text.find("'", self.i + 1)) > 0:
                if _SPECIAL.search(self.text, self.i, end):
                    self.differs.add("pairs")
                self.i = end + 1
            elif ch == close and not opens:
                self.i += 1
                return
            elif ch == "'" and not quoted:
                break
            else:
                if close == ")" and ch == "(":
                    opens.append(self.i)
                    self.loose[self.i] = _TEXT_END
                elif close == ")" and ch == ")":
                    at = opens.pop()
                    if self.text.startswith(")", self.i + 1):
                        del self.loose[at]
                    else:
                        self.loose[at] = self.i + 1
                self.i += 1
        raise Unclosed(close)

    def arithmetic(self):
        """Read the `((...))` that opens here. Return False, and read nothing, for two subshells."""
        start, first = self.i, len(self.items)
        if start + 1 in self.loose:
            return False
        self.i, end = self.i + 2, _TEXT_END
        try:
            yield self.matched(")")
            if self.text.startswith(")", self.i):
                self.i += 1
                return True
            end = self.i
        except Unclosed:
            pass
        self.loose[start + 1] = end
        self.far, self.i = max(self.far, self.i), start
        del self.items[first:]
        return False

    def late_bodies(self):
        """Read the here-documents that are still open when their substitution closes.

        bash 5.3 takes each body from the next newline, also in quotes. It moves the body to before
        the closer, and `((` can read that text again. The other families give an empty body."""
        delims = "".join(f"\n{delim}" for *_, delim in self.pending) + "\n"
        close, line, size = self.i - 1, self.text.find("\n", self.i) + 1, len(self.text)
        if not self.modern or not line:
            self.bodies(size)
            return
        end = min(self.bodies(line), size)
        late = "\n" + self.text[line:end] + (delims if end == size else "")
        self.text = self.text[:close] + late + self.text[close:line] + self.text[end:]
        self.i += len(late)
        if self.far <= close:
            return
        # A failed `arithmetic` has read past here: correct the places, and drop a result that holds the newline.

        def shift(at):
            return 0 if at <= close else len(late) if at < line else len(self.text) - size if at >= end else None

        self.far += len(late)
        self.loose = {at + by: stop + by for at, stop in self.loose.items()
                      if (by := shift(at)) is not None and (stop == _TEXT_END or shift(stop) == by)}
        self.read = {at + by: (old[0] + by, *old[1:]) for at, old in self.read.items()
                     if (by := shift(at)) is not None and (old[0] == _TEXT_END or shift(old[0]) == by)}

    def nested(self, opener, closer):
        """Read the commands after `opener`, through `closer`. Return the word that stands for them."""
        start = self.i
        if start in self.read:
            end, items, word = self.read[start]
            self.i = min(end, len(self.text))
            self.items.append(items)
            return word
        outer, self.pending = (self.items, self.pending), []  # its here-documents are its own
        items = [("$(", None, None)] if closer == ")" else []  # `${ list; }` runs in the same shell
        outer[0].append(items)  # now, so an error keeps the commands before it
        self.items = items
        self.i += len(opener)
        try:
            closed = yield self.commands(closer)
        except Unclosed as exc:  # no second reading of the text around it can help
            raise ValueError(f"unclosed {exc}") from exc
        if closer == ")":
            items.append((")", None, None))
        if self.pending:
            self.differs.add("modern")
            self.late_bodies()
        self.items, self.pending = outer
        word = self.source(start)
        words = items[1][0] if len(items) == 3 and isinstance(items[1], tuple) else []
        # `$(cat <<EOF ...)` is the here-document text itself.
        if opener == "$(" and len(words) == 3 and words[0] == "cat" and words[1] in ("<<", "<<-"):
            word = words[2]
        self.read[start] = self.i if closed else _TEXT_END, items, word
        return word

    def dollar(self, quoted=False):
        """Read what `$` starts. Return its text, or the word that stands for it."""
        start = self.i
        if self.text.startswith("$((", start):
            self.i += 1
            if (yield self.arithmetic()):
                return self.source(start)
            self.i = start
        if self.text.startswith("$(", start):
            return (yield self.nested("$(", ")"))
        if (m := _COMMAND_BRACE.match(self.text, start)):
            self.differs.add("modern")
            if self.modern:
                return (yield self.nested(m[0], "}"))
        if self.text.startswith("${", start):
            self.i += 2
            yield self.matched("}", quoted)
        else:
            self.i += 1
        return self.source(start)

    def double_quoted(self):
        parts = []
        self.i += 1
        while self.i < len(self.text):
            if (m := _DQ_PLAIN.match(self.text, self.i)):
                parts.append(m[0])
                self.i = m.end()
            elif self.text[self.i] == '"':
                self.i += 1
                return "".join(parts)
            elif self.text[self.i] == "$":
                parts.append((yield self.dollar(quoted=True)))
            else:
                pair = self.text[self.i:self.i + 2]
                self.i += 2
                if pair != "\\\n":
                    parts.append(pair[1] if pair[1:] and pair[1] in '$`"\\' else pair)
        raise Unclosed("double quote")

    def word(self):
        """Return `(value, bare)`. `bare` means no quote and no escape: only then is it a keyword."""
        parts, bare = [], True
        while self.i < len(self.text):
            ch = self.text[self.i]
            if (m := _PLAIN.match(self.text, self.i)):
                parts.append(m[0])
                self.i = m.end()
            elif self.text.startswith("\\\n", self.i):
                self.i += 2
            elif ch == "\\":
                parts.append(self.text[self.i + 1:self.i + 2] or "\\")
                self.i, bare = self.i + 2, False
            elif ch == "'":
                end = self.text.find("'", self.i + 1)
                if end < 0:
                    raise Unclosed("single quote")
                parts.append(self.text[self.i + 1:end])
                self.i, bare = end + 1, False
            elif ch == '"':
                parts.append((yield self.double_quoted()))
                bare = False
            elif self.text.startswith("$'", self.i):
                if not (m := _ANSI.match(self.text, self.i)):
                    raise Unclosed("ANSI-C quote")
                parts.append(_ANSI_ESC.sub(_ansi_char, m[1]))
                self.i, bare = m.end(), False
            elif self.text.startswith('$"', self.i):
                self.i += 1
            elif ch == "$":  # unquoted `$(...)` reads as `$`: the callers know that form
                value = yield self.dollar()
                parts.append("$" if value.startswith("$(") else value)
            elif self.text.startswith(("<(", ">("), self.i) and not parts:
                parts.append((yield self.nested(self.text[self.i:self.i + 2], ")")))
            elif ch == "(" and parts and parts[-1].endswith("="):  # an array: `a=(1 2)`
                start = self.i
                self.i += 1
                while True:
                    self.skip(newlines=True)
                    if self.text.startswith(")", self.i):
                        break
                    before = self.i
                    yield self.word()
                    if self.i == before:
                        raise Unclosed("array")
                self.i += 1
                parts.append(self.source(start))
            else:
                break
        return "".join(parts), bare
