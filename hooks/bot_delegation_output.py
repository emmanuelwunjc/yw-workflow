#!/usr/bin/env python3
"""Put the output of inner commands in their place. Used by bot_delegation_shell.py (stdlib, 3.9+).

`bash -c "cd ~/x; $(cat <<E)"` runs a text that is in no single place of the command. expand() puts the text that
each `$(...)` or backtick command prints in its place, and returns the simple commands that this gives. It also returns
the texts that a pipe, a here-string or `<(...)` gives to a program. bot_delegation_print.py works out the texts.
"""
import functools
import itertools
import re

from bot_delegation_forms import BODY, CODE, DOUBLE, LEVELS, PROCESS, SOONER, SUBSTITUTION
from bot_delegation_heredoc import bash3_command
from bot_delegation_lex import Reader, new_readings
from bot_delegation_options import (
    CAN_FAIL, CLOSE_NAME, FILE, GRAMMAR, MOST_PROGRAMS, NAME_RE, OPEN_NAME, PIPES,
    PLACE_RE, UNREADABLE, command_words, distinct, fill, is_program, plain_redirections, reads_input, with_unset,
)
from bot_delegation_print import MOST_PRINTED, MOST_WAYS, Printed, certain
from bot_delegation_quote import UnreadableText, both_lines, shell_words, show_word

TYPED = {ord(ch): "?" for ch in (OPEN_NAME, CLOSE_NAME, UNREADABLE)}  # the same characters in the command as typed
GOES_ON = PIPES | {"&&", "||"}  # after these, a new line does not end the command
OPENS_GROUP = frozenset("( { if while until for case select repeat foreach".split())
CLOSES_GROUP = frozenset("} fi done esac".split())
CLOSED = "__GROUP__"  # stands between a `)` and a pipe, so that the pipe has a command before it
NEEDED_RE = re.compile(r"[$`|]|[<>]\(|<<<")  # a command with none of these has nothing to expand


def _name(number, kind):
    return f"{OPEN_NAME}{number}{kind}{CLOSE_NAME}"


class OutputReader(Reader):
    """A pass that puts a name in place of each inner command, and a place in the text for each heredoc.

    It uses the rules of the reader, so quotes, comments and closing lines have one meaning.
    """

    def __init__(self, text, lines, flips, mode=CODE, level=0):
        super().__init__(text, lines, flips, mode)
        self.level = level  # how many inner commands that are read alone this one is in
        self.inner = []  # for each inner command, the innermost first: its text in each reading
        self.heredocs = []
        self.files = []  # the inner commands of `<(...)`
        self.body_starts = {}  # {commands: where the body of a heredoc with no closing line starts in the output}
        self.adopted = 0  # characters that adopt() took

    def step(self, i):
        waiting = self.stack[-1][2].waiting
        before = len(waiting)
        end = super().step(i)
        if len(waiting) > before:
            self.out.append(f" {_name(len(self.heredocs), 'h')} ")
            self.heredocs.append(waiting[-1])
        return end

    def newline(self, i, commands):
        before = commands.open
        end = super().newline(i, commands)
        if commands.open is not before:
            self.body_starts[commands] = len(self.out)
        return end

    def shown(self, commands):
        """Return the output of some commands, with no heredoc bodies in it."""
        return "".join(self.out[commands.start:self.body_starts.get(commands)])

    def close_part(self, i):
        commands = self.stack[-1][2]
        text = self.shown(commands) if commands is not self.stack[-2][2] else None
        end = super().close_part(i)
        if text is not None:
            self.name([text], commands.stand_in == SUBSTITUTION)
        return end

    def backtick(self, i, mode):
        before = len(self.nested)
        end = super().backtick(i, mode)
        readers = [reader for text in distinct(self.nested[before:]) for reader in _backtick_readings(text, self.level + 1)]
        self.name(distinct(map(self.adopt, readers)) or [UNREADABLE], True)
        return end

    def bash3_part(self, i, mode):
        """Same as in Reader, but the inner command gets a name."""
        substitution, start = self.text[i] == "$", i + 2
        self.out.append(SUBSTITUTION if substitution else PROCESS)
        found = bash3_command(self.text, start, mode == DOUBLE, SOONER in self.flips)
        if not found:  # bash 3.2 runs nothing from here on
            return len(self.text)
        inner, end, earlier = found
        if earlier:
            self.doubts.add(SOONER)
        self.joined = end + 1
        text = UNREADABLE
        if self.level < LEVELS:
            reader = OutputReader(inner, both_lines(inner), self.flips, CODE, self.level + 1).read()
            self.doubts |= reader.doubts
            text = self.adopt(reader)
        self.name([text], substitution)
        return end + 1

    def adopt(self, reader):
        """Take the inner commands and heredocs of a part that was read alone. Return its text."""
        names, places = len(self.inner), len(self.heredocs)

        def move(text):
            """Let the numbers in the text go on from the ones here."""
            self.adopted += len(text)
            if self.adopted > LEVELS * len(self.text) + MOST_PRINTED:
                raise UnreadableText
            text = NAME_RE.sub(lambda name: _name(int(name[1]) + names, name[2]), text)
            return PLACE_RE.sub(lambda place: _name(int(place[1]) + places, "h"), text)

        self.inner += [[move(text) for text in texts] for texts in reader.inner]
        self.heredocs += reader.heredocs
        self.files += [n + names for n in reader.files]
        return move(reader.shown(reader.stack[0][2]))

    def name(self, texts, substitution):
        """Keep the readings of the inner command that ended, and put its name in the output."""
        if len(self.inner) >= MOST_PROGRAMS:
            raise UnreadableText
        kind = "f" if not substitution else "q" if self.stack[-1][1] in (DOUBLE, BODY) else "w"
        self.out[-1] = _name(len(self.inner), kind) if substitution else f" {_name(len(self.inner), kind)} "
        if not substitution:
            self.files.append(len(self.inner))
        self.inner.append(texts)


@functools.lru_cache(maxsize=256)  # each reading of the text around it comes back to the same command
def _backtick_readings(text, level):
    """Return the readings of a command in backticks that are not the same. None when it is too deep in other ones."""
    found = {}
    for reader in new_readings(text, CODE, functools.partial(OutputReader, level=level)) if level <= LEVELS else ():
        heredocs = [(heredoc.text, heredoc.quoted, heredoc.dash) for heredoc in reader.heredocs]
        found.setdefault(repr((reader.shown(reader.stack[0][2]), reader.inner, heredocs)), reader)
    return list(found.values())


class Shared:
    """What all readings of one command share."""

    def __init__(self, tokenize_shell, split_segments, outside):
        """outside: the texts that the command can read from its own input, e.g. in `{ bash -c "$(cat)"; } <<E`."""
        self.tokenize, self.split = tokenize_shell, split_segments
        self.outside = outside if len(outside) <= MOST_WAYS else [UNREADABLE]
        self.known = {}  # {text: its words}
        self.bodies = {}  # {heredoc body: its readings}

    @staticmethod
    def readings(body):
        """Return the readings of a heredoc body with a plain tag."""
        return new_readings(body, BODY, OutputReader)

    def words(self, text):
        """Return the words of a text with names in it."""
        if text not in self.known:
            kept = []
            for word in shell_words(plain_redirections(text), self.tokenize):
                if word != "\n" or not kept or kept[-1] not in GOES_ON:
                    kept.append(word)
            self.known[text] = list(map(show_word, kept))
        return self.known[text]


def _each_alone(args, printed):
    """Return lists of words that have each text of each inner command one time or more. None when they get long."""
    texts = [printed.texts[int(n)] for n, kind in NAME_RE.findall(" ".join(args)) if kind != "f"]
    most = max(map(len, texts))
    if not printed.spend(most * (sum(map(len, args)) + sum(max(map(len, some)) for some in texts))):
        return None
    return [fill(args, (some[k % len(some)] for some in texts)) for k in range(most)]


def _ways(args, printed):
    """Return each list of words that a simple command can have."""
    ways = printed.ways(args)
    if ways is None:
        plain = fill(args, itertools.repeat(UNREADABLE))
        command = command_words(plain)[0]
        fixed = command and UNREADABLE not in command[0] and not is_program(plain)
        ways = [*((_each_alone(args, printed) if fixed else None) or []), plain]
    ways = [[NAME_RE.sub(FILE, word) for word in way] for way in ways]
    return [list(way) for way in distinct(map(tuple, with_unset(ways)))]


def _with_marks(words):
    """Return the words with one more between a pipe and a parenthesis, because split_segments() drops the first."""
    marked = []
    for word in words:
        if word in PIPES and marked[-1:] == [")"]:
            marked.append(CLOSED)
        elif word == "(" and (marked[-2:-1] == ["repeat"] or PIPES.union(GRAMMAR, ("time",)).intersection(marked[-1:])):
            marked.append("{")  # e.g. `| time (bash)`
        marked.append(word)
    return marked


def _piped_texts(words, printed, some, sure):
    """Return the texts that a pipe or `>(...)` gives to a program.

    A pipe can go into a group, e.g. `| while read x; do bash; done`. Then each later program can read it.
    A group before a pipe is UNREADABLE when a command in it, or before it, has text on the command line.
    """
    segments = printed.split(_with_marks(words))
    into_group = any(separator in PIPES and not OPENS_GROUP.isdisjoint(args) for args, _, _, separator in segments)
    inputs, given, piped, has_text, seen = [], [], None, False, False
    for args, out_r, in_r, separator in segments:
        everything = [*args, *out_r, *in_r]
        if separator in PIPES:
            given = distinct([*(given if into_group else []), *(piped or [UNREADABLE] * has_text)])
            given = given if len(given) <= MOST_WAYS else [UNREADABLE]
        else:
            given, piped = given if into_group else [], None
            has_text = bool(given)  # e.g. `rev` in `echo a | { true; rev | bash; }` reads the text for the group
        names = [(int(n), kind) for n, kind in NAME_RE.findall(" ".join(everything))]
        ways = _ways(args, printed) if given else []
        if any(n in some for n, _ in names) or any(map(is_program, ways)) or any(map(reads_input, ways)):
            inputs += certain(given, any(n in sure for n, _ in names) or any(map(reads_input, ways)))
        if separator == ")" or CLOSES_GROUP.intersection(args[:1]):
            piped, has_text = None, seen
            continue
        has_text = has_text or printed.has_text(everything)
        seen = seen or has_text
        args = list(itertools.dropwhile(GRAMMAR.__contains__, args))  # e.g. `then echo a | bash`
        if any(kind == "f" and n in some for n, kind in names):  # e.g. `echo a > >(bash)` or `| tee >(bash)`
            inputs += [*given, *(printed.of_simple(args, [], [], piped)[0] or [UNREADABLE] * has_text)]
        piped = printed.of_simple(args, out_r, in_r, piped, True)[0]
    return inputs


def _simple_commands(words, printed, asks):
    """Return (the simple commands of a text, once for each folder that it can go to, texts that a program reads).

    asks: the inner commands with a program that surely reads its input, see _with_programs().
    """
    parts, inputs = [], []  # parts: for each simple command (the forms that it can have, it goes to a folder)
    of_groups, some_reads = [], False  # the texts for a group, e.g. `{ bash; } <<< a`
    for args, out_r, in_r, separator in printed.split(words):
        plain = [word for at, word in enumerate(args)
                 if not PLACE_RE.fullmatch(word) and "<<<" not in (word, *args[max(at - 1, 0):at])]
        ways = _ways(plain, printed)
        sure = any(map(reads_input, ways)) or any(int(n) in asks for n, _ in NAME_RE.findall(" ".join(plain)))
        some_reads = some_reads or sure
        group = separator == ")" or CLOSES_GROUP.intersection(args[:1])
        if group or sure or any(map(is_program, ways)):
            own = printed.input(args)[1] if len(plain) < len(args) else []
            own = [UNREADABLE] if own is None else own
            files = [int(n) for n, kind in NAME_RE.findall(" ".join([*plain, *in_r])) if kind == "f"]
            own = [*own, *(text for n in files for text in printed.raw[n])]
            of_groups += own if group else []
            inputs += certain(own, sure)
        out_r, in_r = ([target for word in targets for way in _ways([word], printed) for target in way]
                       for targets in ([target for target in out_r if target != CAN_FAIL], in_r))
        moves = len(ways) > 1 and any(command_words(way)[0][:1] in (["cd"], ["pushd"]) for way in ways)
        parts.append(([(way, out_r, in_r, separator) for way in ways], moves))
    if of_groups and not PIPES.isdisjoint(words):  # e.g. `{ rev | bash; } <<< a`
        of_groups.append(UNREADABLE)
    inputs += certain(of_groups, some_reads)
    size = 1
    for forms, moves in parts:
        size *= len(forms) if moves else 1
        if size > MOST_WAYS:
            raise UnreadableText
    if size > 1 and not printed.spend(size * sum(map(len, words))):
        raise UnreadableText
    choices = itertools.product(*(forms for forms, moves in parts if moves))
    return [_chosen(parts, iter(choice)) for choice in choices], inputs


def _with_programs(printed):
    """Return (the inner commands with a program in them, the ones where it surely comes from their input)."""
    some, sure = set(printed.asks), set(printed.asks)
    for n, commands in enumerate(printed.commands):  # the innermost first
        names = {int(name) for words in commands for name, _ in NAME_RE.findall(" ".join(words))}
        if names & some or any(map(is_program, commands)):
            some.add(n)
            if names & sure or any(
                    reads_input(way) for words in commands for args, *_ in printed.split(words) for way in with_unset([args])):
                sure.add(n)
    return some, sure


def _chosen(parts, folders):
    """Return the simple commands with one form for each `cd`."""
    return [form for forms, moves in parts for form in ([next(folders)] if moves else forms)]


def output_readers(cmd):
    """Return the readings of a command for expand(). This is fast, and it refuses too many inner commands."""
    return new_readings(cmd.translate(TYPED), CODE, OutputReader) if NEEDED_RE.search(cmd) else []


def expand(readers, tokenize_shell, split_segments, bodies, repeat):
    """Return ([each reading], texts that a program can read from standard input).

    readers: from output_readers().
    bodies: the texts that are known to be in the input of the command or of a part of it.
    repeat: counts the size of these texts when the command prints them, see Scan.repeat().

    A reading is a list of (lists of simple commands, index of the command that they are in or None), the outer
    commands first. The simple commands have the form of split_segments(). One that can have more than one text comes
    once for each. There is more than one list when the command can go to different folders.
    """
    readings, inputs, asks = _expand(readers, Shared(tokenize_shell, split_segments, list(bodies)))
    if asks:  # more than one program can print the same input
        repeat(sum(map(len, bodies)))
    if asks and inputs:  # e.g. `echo a | bash -c "$(cat)"`
        readings, more, _ = _expand(readers, Shared(tokenize_shell, split_segments, distinct([*bodies, *inputs])))
        inputs = distinct([*inputs, *more])
    return readings, inputs


def _expand(readers, shared):
    """Return (each reading, texts for a program, True when an inner command prints the input of the whole command)."""
    readings, inputs, asks = [], [], False
    for reader in readers:
        printed, reading = Printed(reader, shared), []
        inputs += _add_commands([(reader.shown(reader.stack[0][2]), None)], printed, reading)
        asks = asks or bool(printed.asks)
        if reading not in readings:
            readings.append(reading)
    return readings, [text for text in distinct(inputs) if text.strip() not in ("", SUBSTITUTION)], asks


def _add_commands(waiting, printed, reading):
    """Add commands and all commands in them to a reading. Return the texts for a program.

    waiting: a list of (text with names in it, index of the command that it is in or None).
    """
    inputs = [text for n in printed.files for text in certain(printed.raw[n], False)]
    some, sure = _with_programs(printed)
    while waiting:
        text, outer = waiting.pop()
        words = printed.shared.words(text)
        if printed.files or not PIPES.isdisjoint(words):
            inputs += _piped_texts(words, printed, some, sure)
        lists, given = _simple_commands(words, printed, sure)
        inputs += given
        at = len(reading)
        reading.append((lists, outer))
        waiting += [(inner, at) for n, _ in NAME_RE.findall(text) for inner in printed.inner[int(n)]]
        for n, _ in PLACE_RE.findall(text):
            for body, body_text in printed.bodies(printed.heredocs[int(n)]):  # its inner commands run too
                inner = [(inner, at) for k, _ in NAME_RE.findall(body_text) for inner in body.inner[int(k)]]
                inputs += _add_commands(inner, body, reading)
    return inputs
