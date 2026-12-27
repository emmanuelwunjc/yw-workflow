#!/usr/bin/env python3
"""Refuse a local command that loops over seeds, or a fuzz run with no short time limit (#1123).

PreToolUse for Bash. It reads the command text, then exits 2 with the reason and one
command that is allowed. The limits and the word lists are data in
hooks/run_length_rules.json. run_length_python.py reads inline Python. The guard protects the speed of a shared computer. It is
no security check, so text that it cannot read passes.

Misses: a loop in a script file or in a shell function, an alias, inline code that is
not Python, zsh `repeat`, a fuzz program with no time flag that runs one time, and an
ordinary test that is slow.

Switch: `[rules] run_length_guard`. Escape for the owner: YW_ALLOW_LONG_RUN=1 in the
environment of the session. The guard does not read it from the command text.
Self-test: hooks/tests/run-length-guard-selftest.py
"""
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import handrail_config  # noqa: E402
import hook_io  # noqa: E402
import run_length_python  # noqa: E402
from no_write_lex import ScanError, Word, lex  # noqa: E402
from no_write_scan import DATA as SHELL, _options as wrapper_options, program_name  # noqa: E402

ESCAPE = "YW_ALLOW_LONG_RUN"
RULES_FILE = Path(__file__).resolve().parent / "run_length_rules.json"
ASSIGN = re.compile(r"([A-Za-z_]\w*)=(.*)", re.DOTALL)
PYTHON = re.compile(r"(?:python|pypy)[\d.]*")
BRACES = re.compile(r"\{(-?\d+)\.\.(-?\d+)(?:\.\.-?\d+)?\}")
NUMBER = re.compile(r"-?\d+")
UNIT_SECONDS = {"ns": 1e-9, "us": 1e-6, "\u00b5s": 1e-6, "ms": 1e-3, "": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
DURATION = re.compile(r"(\d+(?:\.\d+)?|\.\d+)(ns|us|\u00b5s|ms|s|m|h|d|)")


class Refused(Exception):
    """(the reason, a command that is allowed)."""


@dataclass
class Loop:
    names: tuple      # what changes in each round. None: each expansion counts
    rounds: object    # a number, or None when it has no end or cannot be read
    numbers: bool     # it counts, so each round can only be a repeat
    limited: bool     # a `timeout` outside it ends it

    def changes(self, word):
        """True when `word` has another value in each round."""
        if self.names is None:
            return word.dyn
        return any(re.search(rf"\$\{{?{re.escape(n)}\b", word) if n.isidentifier() else n in word
                   for n in (*self.names, "RANDOM"))


def seconds(text):
    """The seconds of `30`, `30s` or `1m30s`. None for other text."""
    parts = DURATION.findall(text)
    if not parts or "".join(n + unit for n, unit in parts) != text:
        return None
    return sum(float(n) * UNIT_SECONDS[unit] for n, unit in parts)


def sequence(args):
    """How many numbers `seq` prints, or None."""
    if not 1 <= len(args) <= 3 or not all(map(NUMBER.fullmatch, args)):
        return None
    first, step = (args[0] if len(args) > 1 else 1), (args[1] if len(args) == 3 else 1)
    return max(0, (int(args[-1]) - int(first)) // (int(step) or 1) + 1)


def count(words):
    """(how many values a list has or None, True when all are numbers)."""
    total, numbers = 0, True
    for word in words:
        braces, inner = BRACES.fullmatch(word), [t[1] for subs in word.subs for t in subs if t[0] == "word"]
        if braces:
            more = abs(int(braces[2]) - int(braces[1])) + 1
        elif inner and program_name(inner[0]) == "seq":
            more = sequence(inner[1:])
        elif word.dyn:
            more, numbers = None, False
        else:
            more, numbers = 1, numbers and bool(NUMBER.fullmatch(word))
        total = None if total is None or more is None else total + more
    return total, numbers


def piped(source):
    """`count` of what the command before a pipe prints."""
    program = program_name(source[0]) if source else ""
    if program == "seq":
        return sequence(source[1:]), True
    return count(source[1:]) if program in ("echo", "printf") else (None, False)


def part(word, text):
    """`text`, a part of `word`, as a word of its own."""
    new = Word(text)
    new.dyn = word.dyn
    return new


def flag_values(args, flags):
    """(name, value) of each such flag. One dash or two is the same flag, as in Go."""
    names, found = {f.lstrip("-") for f in flags}, []
    for at, arg in enumerate(args):
        name, equals, value = arg.partition("=")
        if arg.startswith("-") and name.lstrip("-") in names:
            follows = args[at + 1:at + 2]
            if equals:
                found.append((name, part(arg, value)))
            elif follows and re.match(r"[^-]|-\d", follows[0]):
                found.append((name, follows[0]))
    return found


class Judge:
    """One command text. A method raises Refused at the first problem."""

    def __init__(self, rules):
        self.rules, self.seen = rules, {}  # flag name -> the seeds that the command gives it
        self.max_seeds, self.max_seconds = rules["max_seeds"], rules["max_seconds"]
        if type(self.max_seeds) is not int or type(self.max_seconds) is not int:
            raise ValueError("max_seeds and max_seconds must be whole numbers")
        self.words = [rules["seed_word"], *rules["fuzz_words"], rules["any_program_limit"]["limit"]]

    def concerns(self, command):
        """A quick look, because most commands name no seed and no fuzz run."""
        return any(word in command.lower() for word in self.words)

    def refuse_seeds(self, why):
        raise Refused(why, self.rules["seed_example"])

    def refuse_fuzz(self, why, engine):
        raise Refused(why, engine["example"].format(seconds=self.max_seconds))

    def many(self, rounds):
        return rounds is None or rounds > self.max_seeds

    def fuzzes(self, text):
        return any(word in text.lower() for word in self.rules["fuzz_words"])

    def walk(self, tokens, loops=(), limited=False):
        """Read one token list. `limited`: a short `timeout` ends all of it."""
        loops, words, body, before, source = list(loops), [], None, ";", []
        for token in [*tokens, ["op", ";"]]:
            if token[0] == "word":
                words.append(token[1])
            elif token[0] == "redir":
                body = token[2] if token[1] in ("<<", "<<<") else body
                self.inside([token[2]], loops, limited)
            elif words:
                self.inside(words, loops, limited)
                self.command(words, body, source if before == "|" else [], loops, limited)
                words, body, before, source = [], None, token[1], words
            elif token[1] != "\n":
                before = token[1]

    def inside(self, words, loops, limited):
        for word in words:
            for tokens in word.subs:
                self.walk(tokens, loops, limited)

    def command(self, words, body, source, loops, limited):
        """One simple command, after its keywords. A loop keyword changes `loops`."""
        while words:
            word = words[0]
            if word in ("for", "select"):
                name, items = words[1] if len(words) > 1 else "", words[3:]
                if name.startswith("(("):
                    loops.append(Loop(None, None, True, limited))
                else:
                    loops.append(Loop((name,), *(count(items) if items else (None, False)), limited))
                return
            if word == "done":
                del loops[-1:]
                return
            if word in ("while", "until"):
                if "read" in words:
                    names = tuple(w for w in words[words.index("read") + 1:] if w.isidentifier())
                    loops.append(Loop(names, *piped(source), limited))
                else:
                    loops.append(Loop(None, None, True, limited))
            elif word not in hook_io.SHELL_PREFIXES or word in SHELL["wrappers"]:
                break
            words = words[1:]
        self.run(words, body, source, loops, limited)

    def run(self, words, body, source, loops, limited):
        """One program with its arguments, after its assignments and wrappers."""
        at, settings = 0, []
        while at < len(words):
            tool, found = program_name(words[at]), ASSIGN.fullmatch(words[at])
            if found:
                settings.append((found[1], part(words[at], found[2])))
                at += 1
            elif tool in SHELL["wrappers"]:
                _, at, _ = wrapper_options(tool, words, at + 1)
                if tool == "timeout":
                    limit = seconds(words[at]) if at < len(words) else None
                    limited = limited or bool(limit) and limit <= self.max_seconds
                    at += 1
            else:
                break
        if at >= len(words):  # assignments alone
            for loop in loops:
                loop.names = loop.names and (*loop.names, *(n for n, v in settings if "$(" in v or loop.changes(v)))
            return
        program, args = program_name(words[at]), words[at + 1:]
        if program in self.rules["readers"]:
            return
        if program in ("xargs", "parallel"):
            self.each_input(program, args, source, loops, limited)
        elif program == "eval":
            self.walk(lex(" ".join(args)), loops, limited)
        elif program in SHELL["shells"] and (text := inline(args, body)) is not None:
            self.walk(lex(text), loops, limited)
        else:
            program = "python" if PYTHON.fullmatch(program) else program
            runner = program in self.rules["runners"]
            for n, word in enumerate(words[at:] if runner else ()):  # also `uv run python -`
                if PYTHON.fullmatch(program_name(word)):
                    self.python(inline(words[at + n + 1:], body))
                    break
            self.seeds(args, settings, loops)
            self.fuzz(program, args, self.fuzzes(" ".join([program, *args]) if runner else program), loops, limited)

    def each_input(self, program, args, source, loops, limited):
        """`xargs` and `parallel` are a loop. The replaced text is its variable."""
        at, name = 0, "{}"
        while at < len(args) and args[at].startswith("-"):
            if args[at].startswith("-I"):
                name = args[at][2:] or "".join(args[at + 1:at + 2]) or name
            at += 2 if args[at] in self.rules["xargs_value_flags"] else 1
        command, rounds = args[at:], piped(source)
        if program == "parallel" and ":::" in command:
            split = command.index(":::")
            command, rounds = command[:split], count(command[split + 1:])
        if not any(name in word for word in command):
            command = [*command, Word(name)]
        loops = [*loops, Loop((name,), *rounds, limited)]
        if program == "parallel":  # it gives the text to a shell
            self.walk(lex(" ".join(command)), loops, limited)
        else:
            self.run(command, None, [], loops, limited)

    def seeds(self, args, settings, loops):
        rules, loops = self.rules, [loop for loop in loops if self.many(loop.rounds)]
        for name, value in [*flag_values(args, rules["seed_flags"]),
                            *(s for s in settings if s[0] in rules["seed_variables"])]:
            if any(loop.changes(value) for loop in loops):
                self.refuse_seeds(f"A loop gives `{name}` a new seed in each round.")
            if NUMBER.fullmatch(value):
                given = self.seen.setdefault(name.lstrip("-"), set())
                given.add(int(value))
                if len(given) > self.max_seeds:
                    self.refuse_seeds(f"One command runs with {len(given)} seeds. The limit is {self.max_seeds}.")
        for name, value in flag_values(args, rules["seed_count_flags"]):
            numbers = re.findall(r"\d+", value)
            if (int(numbers[0]) if len(numbers) == 1 else len(numbers)) > self.max_seeds:
                self.refuse_seeds(f"`{name} {value}` asks for more than {self.max_seeds} seed.")
        for loop in loops:
            named = loop.numbers and loop.names and rules["seed_word"] in " ".join(loop.names).lower()
            if named and any(loop.changes(arg) for arg in args):
                self.refuse_seeds("A loop runs one program with many seeds.")

    def fuzz(self, program, args, fuzzes, loops, limited):
        rules = self.rules
        engine = next((e for e in rules["engines"] if e["program"] == program and set(e["words"]) <= set(args)
                       and ("starts" not in e or flag_values(args, [e["starts"]]))), None)
        if fuzzes and any(loop.numbers and self.many(loop.rounds) and not loop.limited for loop in loops):
            self.refuse_fuzz("A loop starts a fuzz run again and again.", engine or rules["any_program_limit"])
        if limited:
            return
        needed, engine = bool(engine), engine or rules["any_program_limit"]
        values = flag_values(args, [engine["limit"]])
        if needed and not values:
            self.refuse_fuzz(f"This fuzz run has no `{engine['limit']}`, so it runs until someone stops it.", engine)
        for name, value in values:
            time = seconds(value)
            if re.fullmatch(r"\d+x", value):
                self.refuse_fuzz(f"`{name}` is `{value}`, a count of rounds. It sets no time.", engine)
            if not time:
                self.refuse_fuzz(f"`{name}` is `{value}`, which sets no time limit.", engine)
            if time > self.max_seconds:
                self.refuse_fuzz(f"`{name}` is `{value}`, and the limit is {self.max_seconds} seconds.", engine)

    def python(self, code):
        """Refuse inline Python that starts a process for each seed."""
        if run_length_python.repeats(code or "", self.rules, self.many):
            self.refuse_seeds("Inline Python starts a process in each round of a seed or fuzz loop.")


def inline(args, body):
    """The program text that an interpreter gets with `-c` or on its input, or None."""
    for at, arg in enumerate(args):
        if re.fullmatch(r"-[A-Za-z]*c", arg):
            return args[at + 1] if at + 1 < len(args) else None
        if not arg.startswith("-"):
            return None  # a script file
    return body


def problem(command):
    """(reason, allowed command), or None. Text that the shell reader cannot follow is no problem."""
    judge = Judge(json.loads(RULES_FILE.read_text(encoding="utf-8")))
    try:
        if judge.concerns(command):
            judge.walk(lex(command.replace("\r\n", "\n")))
    except Refused as refused:
        return refused.args
    except ScanError:
        pass
    return None


def enabled(cwd):
    try:
        return handrail_config.load(cwd=cwd).enabled("run_length_guard")
    except Exception as err:
        print(f"run-length-guard: the settings cannot be read ({handrail_config.safe_error(err)}), so the rule is on",
              file=sys.stderr)
        return True


def main():
    event = hook_io.event_or_exit(__file__)
    if event.get("tool_name") != "Bash" or os.environ.get(ESCAPE) == "1":
        return
    hook_io.from_powershell(event)  # agy on Windows marks its PowerShell text
    try:
        found = problem(event.get("tool_input", {}).get("command", ""))
    except Exception as err:  # e.g. a broken rules file
        print(f"run-length-guard: no check of this command ({type(err).__name__}: {err})", file=sys.stderr)
        return
    if found and enabled(event.get("cwd")):  # the settings cost a git call, so they come last
        reason, example = found
        print(f"BLOCKED: run-length rule. {reason} Allowed: `{example}`. "
              "Longer or multi-seed runs belong in CI: write the command in your report.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
