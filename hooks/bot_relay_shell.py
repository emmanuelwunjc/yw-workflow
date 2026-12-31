#!/usr/bin/env python3
"""Read what stands around a command for the relay sync guard and the other shell readers.

unwrap() drops the words before the program, such as assignments, `env` and
`command` with their options. shell_script() returns the command string that
`bash`, `sh` or `zsh` runs for `-c`. eval_text() returns what `eval` runs.
Pure Python 3.9+ stdlib module.
Tests: hooks/tests/bot-relay-sync-guard-selftest.py
"""
import os
import re

PREFIX_WORDS = ("env", "command", "exec", "time", "if", "then", "do", "else", "!")
_ASSIGNMENT = re.compile(r"^[A-Za-z_]\w*=")
_OPENERS = re.compile(r"^(?:\$\(|[({])+")


def eval_text(args):
    """Return the text that `eval` runs. A first `--` ends its options. zsh does the same with a first `-`."""
    return " ".join(args[1:] if args[:1] and args[0] in ("--", "-") else args)


def env_option(word, rest):
    """Take the value of one `env` option off rest. Return the folder of -C, or ""."""
    if word.startswith("--"):
        name, equals, value = word.partition("=")
        if name not in ("--unset", "--chdir"):
            return ""
        if not equals:
            value = rest.pop(0) if rest else ""
        return value if name == "--chdir" else ""
    for at, letter in enumerate(word[1:], 1):
        if letter in "uCP":  # the letters that take a value
            value = word[at + 1:] or (rest.pop(0) if rest else "")
            return value if letter == "C" else ""
    return ""


def unwrap(words, folder):
    """Drop what stands before the program. Return (words, the folder it runs in)."""
    words, wrapper = list(words), ""
    while words:
        word = _OPENERS.sub("", words.pop(0))
        name = os.path.basename(word)
        if not word or _ASSIGNMENT.match(word):
            continue
        if name in PREFIX_WORDS:
            wrapper = name
        elif wrapper == "command" and word.startswith("-"):
            if "v" in word.lower():  # -v and -V print a path and run nothing
                return [], folder
        elif wrapper == "env" and word.startswith("-"):
            folder = os.path.join(folder, os.path.expanduser(env_option(word, words)))
        else:
            return [word] + words, folder
    return [], folder


def option_letters(shell, word):
    """Return (the option letters of one short option word, how many words they take)."""
    letters = word[1:]
    if shell == "zsh":  # the text after `o` is the option name, when there is some
        before, found, name = letters.partition("o")
        return before + found, 1 if found and not name else 0
    return letters, letters.count("o") + letters.count("O")


def shell_script(shell, args):
    """The command string that <shell> runs for `-c`, or ""."""
    rest, runs_string = iter(args), False
    for word in rest:
        if word == "--":
            word = next(rest, "")
        elif word.startswith("--"):
            if word in ("--rcfile", "--init-file"):  # the file is the next word
                next(rest, "")
            continue
        elif word.startswith(("-", "+")):
            letters, values = option_letters(shell, word)
            runs_string = runs_string or (word[0] == "-" and "c" in letters)
            for _ in range(values):
                next(rest, "")
            continue
        return word if runs_string else ""
    return ""
