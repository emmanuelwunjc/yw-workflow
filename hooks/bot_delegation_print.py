#!/usr/bin/env python3
"""What does one inner command print? Used by bot_delegation_output.py (stdlib, 3.9+).

Printed knows what `cat`, `echo`, `printf`, `print`, `true` and `:` print. When the shells do not agree, or when the
result depends on what the guard cannot know, it gives each possible text. When text of the command line goes through
another command, e.g. `echo a | rev`, the text is UNREADABLE.
"""
import itertools
import os
import re

from bot_delegation_forms import LEVELS, SUBSTITUTION
from bot_delegation_options import (
    GRAMMAR, HAD_FLAGS, NAME_RE, PLACE_RE, UNREADABLE, command_words, copies_input, distinct,
    expansion_forms, fill, has_print, is_stdin,
)
from bot_delegation_quote import BACKTICK_ESCAPE_RE, BASH_ESCAPE_RE, UnreadableText, _bash_character, show
from bot_delegation_wrappers import ASSIGN_RE

LINE_TABS_RE = re.compile(r"^\t+", re.M)  # `<<-` removes these from each line
OPERATORS_RE = re.compile(r"[;&|()<>\n]+")
KNOWN_OPERATORS = frozenset({";", "\n", "&&", "||", "|", ">", ">>", "<", "<<<"})
MOST_WAYS = 32  # different texts for one simple command
MOST_PRINTED = 20_000  # characters that a short command can print. A long one can print LEVELS times its length.
# A command that gets its text from the command line. `print` is also a usual word, so it counts only as a command.
# The last part finds it in a program too, e.g. in `perl -e '1; print 2'`.
LITERAL_RE = re.compile(
    rf"<<<|{PLACE_RE.pattern}|{UNREADABLE}|\b(?:echo|printf)\b"
    r"|(?:^|[;&|(){\n] |\b(?:builtin|command|do|else|then) )print(?= |$)"
)

ECHO_FLAG_RE = re.compile(r"-[neE]+")
PRINT_FLAG_RE = re.compile(r"-[nr]+")
FORMAT_RE = re.compile(r"%[-+ #0-9.*]*[A-Za-z%]")
PLAIN_FORMATS = frozenset({"%s", "%b", "%d", "%i", "%q", "%%"})
PLAIN_NUMBER_RE = re.compile(r"-?(?:0|[1-9]\d{0,17})")  # `%d` prints these as they are
PLAIN_WORD_RE = re.compile(r"[\w./-]+", re.A)  # so does `%q`
# In printed text `\0101` is the same as `\101`, and `\c` ends the text. Most shells keep `\101` and `\"` in `echo`.
ESCAPE = r"(?P<same>\\\\)|\\0(?P<octal>[0-7]{1,3})|\\c.*"
ESCAPE_RE, KEPT_ESCAPE_RE = re.compile(ESCAPE, re.S), re.compile(ESCAPE + r"|(?P<kept>\\)(?=[1-7'\"?])", re.S)
KEPT_QUOTE_RE = re.compile(r"(?P<same>\\\\)|(?P<kept>\\)(?=['\"?])")  # zsh keeps `\"` in the layout of `printf`


def _decode(text, first=None):
    """Return the text with its escapes decoded. first: a pattern for the escapes that need a change before that."""
    def change(found):
        kind = found.lastgroup
        return found[0] if kind == "same" else "\\\\" if kind == "kept" else "\\" + found[kind] if kind else ""

    return BASH_ESCAPE_RE.sub(_bash_character, first.sub(change, text) if first else text)


def _echo(words):
    """Return the texts that `echo` prints. zsh and sh decode the escapes in it. bash does that only after `-e`."""
    at = 0
    while at < len(words) and ECHO_FLAG_RE.fullmatch(words[at]):
        at += 1
    no_newline = "n" in "".join(words[:at])
    texts = [" ".join(words[at:]) + "\n" * (not no_newline)]
    if words[at:at + 1] == ["-"]:  # zsh drops it
        texts.append(texts[0][2:])
    if no_newline:  # sh on macOS prints the flag
        texts.append(" ".join(words) + "\n")
    return _with_escapes(texts, texts)


def _with_escapes(texts, found=()):
    """Return the found texts, and the texts with their escapes decoded in each way."""
    return distinct([*found, *(_decode(text, way) for text in texts for way in (ESCAPE_RE, KEPT_ESCAPE_RE))])


def _print(words):
    """Return the texts of `print`, or None for a flag that is not known. Only zsh has this command."""
    flags, at = "", 0
    while at < len(words) and words[at][:1] == "-":
        at += 1
        if words[at - 1] in ("-", "--"):
            break
        if not PRINT_FLAG_RE.fullmatch(words[at - 1]):
            return None
        flags += words[at - 1]
    text = " ".join(words[at:]) + "\n" * ("n" not in flags)
    return ["", text] if "r" in flags else ["", *_with_escapes([text])]


def _printf(words):
    """Return the texts that `printf` prints, or None when it changes its arguments."""
    layout, *values = words[words[:1] == ["--"]:] or [""]
    formats, pieces = FORMAT_RE.findall(layout), FORMAT_RE.split(layout)
    # The shells do not agree on `\c`. A `%` that is left can be a form such as `%(...)T`.
    if layout[:1] == "-" or not PLAIN_FORMATS.issuperset(formats) or "%" in "".join(pieces) or "\\c" in " ".join(words):
        return None
    most = max(4096, 4 * sum(map(len, words)))  # the layout is used again for more values, so the text can get long
    texts = [_filled([_decode(piece, first) for piece in pieces], formats, values, value_escapes, most)
             for first, value_escapes in ((None, ESCAPE_RE), (KEPT_QUOTE_RE, KEPT_ESCAPE_RE))]
    return None if None in texts else distinct(texts)


def _filled(pieces, formats, values, escapes, most):
    """Return the layout of `printf` with the values in it, or None when a value changes or the text gets too long."""
    values, found, size = values[::-1], [], 0
    while True:
        left = len(values)
        for piece, form in itertools.zip_longest(pieces, formats):
            value = "%" if form == "%%" else values.pop() if form and values else ""
            if form == "%b":
                value = _decode(value, escapes)
            elif form in ("%d", "%i"):
                value = value or "0"
            if (form in ("%d", "%i") and not PLAIN_NUMBER_RE.fullmatch(value)) or (
                    form == "%q" and not PLAIN_WORD_RE.fullmatch(value)):
                return None
            found += [piece, value]
            size += len(piece) + len(value)
            if size > most:
                return None
        if not values or len(values) == left:  # the layout is used again until all values are printed
            return "".join(found)


PRINTERS = {"echo": _echo, "printf": _printf, "print": _print}


def _body(heredoc):
    """Return the body of a heredoc as the command reads it."""
    return LINE_TABS_RE.sub("", heredoc.text) if heredoc.dash else heredoc.text


def certain(texts, sure):
    """Return the texts that go to a program. UNREADABLE ones count only when it surely reads its input."""
    return texts if sure else [text for text in texts if UNREADABLE not in text]


class Printed:
    """The texts that the inner commands of one reading can print."""

    def __init__(self, reader, shared, level=0):
        self.shared, self.split, self.level = shared, shared.split, level
        self.heredocs, self.inner, self.files = reader.heredocs, reader.inner, reader.files
        # An inner command can hold the next one, and it can print the input of the whole command.
        self.left = LEVELS * (len(reader.text) + sum(map(len, shared.outside))) + MOST_PRINTED
        self.commands = []  # for each inner command: its words in each reading
        self.texts, self.literal = [], []  # for each inner command: its texts, and if its text is on the command line
        self.raw = {}  # {inner command: its texts with their last newlines, as `<(...)` gives them}
        self.asks = set()  # the inner commands that print the input of the whole command
        for n, commands in enumerate(reader.inner):  # the innermost first, so the names in a command are known
            commands = [shared.words(command) for command in commands]
            self.commands.append(commands)
            self.literal.append(any(map(self.has_text, commands)))
            found = [self.of_command(words) for words in commands]
            copies = any(texts is None and copies_input(self.split(words)) for texts, words in zip(found, commands))
            if copies:
                self.asks.add(n)
            unknown = [UNREADABLE if self.literal[n] or (copies and shared.outside) else SUBSTITUTION]
            texts = distinct(text for texts in found for text in texts or unknown)
            if len(texts) > MOST_WAYS or not self.spend(sum(map(len, texts))):
                texts = unknown
            self.texts.append(distinct(text.rstrip("\n") for text in texts))  # `$(...)` drops the last newlines
            self.raw[n] = texts

    def spend(self, size):
        """Count characters that the guard makes. False when there are too many. This keeps the time linear."""
        self.left -= size
        return self.left >= 0

    def has_text(self, words):
        """True when a command has text that it can print, also when the names in a word give nothing."""
        names = NAME_RE.findall(" ".join(words))
        return any(self.literal[int(n)] for n, _ in names) or any(
            LITERAL_RE.search(" ".join(form)) or has_print(form, self.split) for form in expansion_forms(words))

    def of_command(self, words):
        """Return the texts that a command can print, or None when the guard does not know its form."""
        if self.left < 0 or any(OPERATORS_RE.fullmatch(word) and word not in KNOWN_OPERATORS for word in words):
            return None
        if "<" in words and (self.has_text(words) or not copies_input(self.split(words))):
            return None
        pipelines = []
        for segment in self.split(words):
            if segment[3] == "|" and pipelines:
                pipelines[-1].append(segment)
            else:
                pipelines.append([segment])
        found, same = [""], []  # same: the texts that follow each of the found ones
        stopped, more = {}, len(pipelines) > 1  # stopped: the texts up to a command that can be the last one
        for pipeline in pipelines:
            texts, stops = self.shared.outside, False
            for n, (args, out_r, in_r, _) in enumerate(pipeline, 1):
                texts, can_stop = self.of_simple(args, out_r, in_r, texts, n < len(pipeline))
                stops = stops or can_stop
            if texts is None and (copies_input(pipeline) or any(
                    self.has_text([*args, *out_r, *in_r]) for args, out_r, in_r, _ in pipeline)):
                return None
            printed = texts not in (None, [""])
            if stops and (more or printed):
                ends = distinct(a + "".join(same) + b for a in found for b in texts or [""])
                stopped.update(dict.fromkeys(ends))
                if len(stopped) > MOST_WAYS or not self.spend(sum(map(len, ends))):
                    return None
                more = False
            more = more or printed
            texts = texts or ([""] if len(pipelines) > 1 else [SUBSTITUTION])
            sure = pipeline[0][3] not in ("&&", "||")  # after these, a command can run or not
            if sure and len(texts) == 1:
                same += filter(None, texts)
                continue
            found = distinct(a + "".join(same) + b for a in found for b in (texts if sure else [*texts, ""]))
            same = []
            if len(found) + len(stopped) > MOST_WAYS or not self.spend(sum(map(len, [*found, *stopped]))):
                return None
        found = distinct([*(text + "".join(same) for text in found), *stopped])
        if len(found) > MOST_WAYS:
            return None
        return None if "\0" in "".join(found) else found  # the shells do not agree on a zero byte

    def of_simple(self, args, out_r, in_r, piped, before_pipe=False):
        """Return (the texts that a simple command prints or None, it can be the last command that runs).

        It can be the last one when it is `exit`, or when it can fail after `set -e`.
        piped: the texts that come from the command before it, or None.
        before_pipe: zsh then prints to the pipe too, e.g. in `echo a >/dev/null | cat`.
        """
        silent = bool(out_r) and set(out_r) == {"/dev/null"}
        args, own = self.input(args)
        if (in_r and (own != [] or not all(map(is_stdin, in_r)))) or (out_r and not silent):
            return None, True
        ways = self.ways(args) if own is not None else None
        found, stops = [""] if silent else [], False
        for way in ways or [None]:
            texts, can_stop = (None, True) if way is None else self.of_way(way, own, piped)
            if in_r:  # `cat <&0` reads the same input, or fails. The guard knows no other command with `<`
                is_cat = way is not None and command_words(way)[0][:1] == ["cat"]
                texts, can_stop = [*texts, ""] if texts and is_cat else None, True
            stops = stops or can_stop
            if silent and not before_pipe:
                continue
            if texts is None:
                return None, True
            found += texts
        return distinct(found), stops

    def of_way(self, way, own, piped):
        """Same as of_simple() for one list of words. own: the texts of its heredocs and here-strings."""
        words, before = command_words(way)
        if GRAMMAR.intersection(before) or {"exec", "xargs"}.intersection(map(os.path.basename, before)):
            return None, True
        if not words:  # zsh prints the heredoc of an empty command
            return (["", *own] if all(map(ASSIGN_RE.match, before)) else None), True
        name, rest = os.path.basename(words[0]), words[1:]
        if name in ("exit", "return"):
            return [""], True
        if name in ("true", ":"):
            return [""], False
        if name == "cat":
            texts = self.of_cat(rest, own or piped) or None
        else:
            texts = PRINTERS[name](rest) if name in PRINTERS and HAD_FLAGS not in " ".join(rest) else None
        return texts, texts is None or name == "print"  # only zsh has `print`

    def of_cat(self, rest, inputs):
        """Return the texts of `cat`, or None. It can read its input and `<(...)`."""
        parts = []
        for word in rest:
            name = NAME_RE.fullmatch(word)
            if name and name[2] == "f":
                parts.append(self.raw[int(name[1])])
            elif word == "-" or is_stdin(word):
                parts.append(inputs)
            elif word not in ("-u", "--"):
                return None
        parts = parts or [inputs]
        if any(texts is self.shared.outside for texts in parts):
            self.asks.add(len(self.texts))
        return self.joined(parts)

    def joined(self, parts):
        """Return each text that the parts can give one after the other, or None."""
        found = [""]
        for texts in parts:
            if texts is None:
                return None
            found = distinct(a + b for a in found for b in texts)
            if len(found) > MOST_WAYS or not self.spend(sum(map(len, found))):
                return None
        return found

    def input(self, args):
        """Return (args with no heredocs and no here-strings, the texts that these can give to the command or None)."""
        plain, texts, n = [], [], 0
        while n < len(args):
            place = PLACE_RE.fullmatch(args[n])
            if place:
                texts.append(self.of_heredoc(self.heredocs[int(place[1])]))
            elif args[n] == "<<<":
                n += 1
                ways = self.ways(args[n:n + 1])
                texts.append([show(" ".join(way)) + "\n" for way in ways] if ways else [UNREADABLE])
            else:
                plain.append(args[n])
            if (place or args[n - 1:n] == ["<<<"]) and plain[-1:] == ["0"]:  # `0<<E`
                plain.pop()
            n += 1
        if len(texts) < 2:
            return plain, texts[0] if texts else []
        every = self.joined(texts)  # zsh gives all of them
        return plain, every and distinct([*texts[-1], *every])

    def of_heredoc(self, heredoc):
        """Return the texts of a heredoc body. With a plain tag, its inner commands run first."""
        body = _body(heredoc)
        if heredoc.quoted or not self.bodies(heredoc):
            return [body if heredoc.quoted else BACKTICK_ESCAPE_RE.sub(r"\1", body)]
        texts = []
        for printed, text in self.bodies(heredoc):
            ways = printed.ways([BACKTICK_ESCAPE_RE.sub(r"\1", show(text))])
            texts += [" ".join(way) for way in ways or [[UNREADABLE]]]
        return distinct(texts) if len(texts) <= MOST_WAYS else [UNREADABLE]

    def bodies(self, heredoc):
        """Return [(Printed for the inner commands of the body, the body with their names in it)], one for each reading."""
        body, known = _body(heredoc), self.shared.bodies
        if heredoc.quoted or not ("$(" in body or "`" in body):
            return []
        if self.level >= LEVELS:
            raise UnreadableText
        if body not in known:
            known[body] = [(Printed(reader, self.shared, self.level + 1), "".join(reader.out))
                           for reader in self.shared.readings(body)]
        return known[body]

    def ways(self, words):
        """Return each list of words that the names in `words` can give, or None when there are too many."""
        text = " ".join(words)
        names = [int(n) for n, kind in NAME_RE.findall(text) if kind != "f"]
        if not names:
            return [words]
        size = 1
        for n in names:
            size *= len(self.texts[n])
            if size > MOST_WAYS:
                return None
        if not self.spend(size * len(text) + sum(size // len(self.texts[n]) * sum(map(len, self.texts[n])) for n in names)):
            return None
        return [fill(words, iter(choice)) for choice in itertools.product(*(self.texts[n] for n in names))]
