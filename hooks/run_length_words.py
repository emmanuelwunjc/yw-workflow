#!/usr/bin/env python3
"""Values in shell words, for hooks/run-length-guard.py (#1123).

How long a time is, how many values a list or a pipe gives, and which value a flag
has. It reads text only and runs nothing. The words come from hooks/no_write_lex.py.
"""
import re

from no_write_lex import Word
from no_write_scan import program_name

BRACES = re.compile(r"\{(-?\d+)\.\.(-?\d+)(?:\.\.-?\d+)?\}")
NUMBER = re.compile(r"-?\d+")
UNIT_SECONDS = {"ns": 1e-9, "us": 1e-6, "\u00b5s": 1e-6, "ms": 1e-3, "": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
DURATION = re.compile(r"(\d+(?:\.\d+)?|\.\d+)(ns|us|\u00b5s|ms|s|m|h|d|)")
ECHO_FLAG = re.compile(r"-[neE]+")
# What stands between two values in the text of `echo` and `printf`: an escape, a format such as `%s` or `%03d`,
# or a mark that `xargs -d` and `IFS` can split at.
BETWEEN = re.compile(r"\\[A-Za-z0]|%[-+ #0-9.]*[A-Za-z]|[,;:]")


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


def part(word, text):
    """`text`, a part of `word`, as a word of its own."""
    new = Word(text)
    new.dyn = word.dyn
    return new


def count(words):
    """(how many values a list has or None, True when all are numbers)."""
    total, numbers = 0, True
    for word in words:
        braces, inner = BRACES.fullmatch(word), [t[1] for subs in word.subs for t in subs if t[0] == "word"]
        if braces:
            more, plain = abs(int(braces[2]) - int(braces[1])) + 1, True
        elif inner:
            more, plain = piped(inner)
        else:
            more, plain = (None, False) if word.dyn else (1, bool(NUMBER.fullmatch(word)))
        numbers = numbers and plain
        total = None if total is None or more is None else total + more
    return total, numbers


def piped(source):
    """`count` of what the command `source` prints."""
    program = program_name(source[0]) if source else ""
    if program == "seq":
        return sequence(source[1:]), True
    if program not in ("echo", "printf"):
        return None, False
    printed = []
    for word in source[1:]:
        if not ECHO_FLAG.fullmatch(word):
            values = BETWEEN.sub(" ", word).split()
            printed += [word] if values == [word] else [part(word, value) for value in values]
    return count(printed)


def flag_values(args, flags):
    """(name, value) of each such flag. One dash or two is the same flag, as in Go."""
    names, found = {f.lstrip("-") for f in flags}, []
    for at, arg in enumerate(args):
        name, equals, value = arg.partition("=")
        if arg[:2] in flags and not equals and len(arg) > 2:  # `-V30`
            found.append((arg[:2], part(arg, arg[2:])))
        elif arg.startswith("-") and name.lstrip("-") in names:
            follows = args[at + 1:at + 2]
            if equals:
                found.append((name, part(arg, value)))
            elif follows and re.match(r"[^-]|-\d", follows[0]):
                found.append((name, follows[0]))
    return found


def inline(args, body, value_flags):
    """The program text that an interpreter gets with `-c` or on its input `body`, or None."""
    at = 0
    while at < len(args):
        if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", args[at]):
            return args[at + 1] if at + 1 < len(args) else None
        if not args[at].startswith(("-", "+")):
            return None  # a script file
        at += 2 if args[at] in value_flags else 1
    return body
