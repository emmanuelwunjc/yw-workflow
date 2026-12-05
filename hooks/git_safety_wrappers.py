#!/usr/bin/env python3
"""Wrapper option parsing helpers for hooks/git_safety_shell.py."""
from __future__ import annotations

import re

SHELL_PREFIXES = frozenset({
    "{", "}", "!", "then", "do", "else", "elif", "if", "while", "until",
})
ASSIGNMENT = re.compile(r"^[A-Za-z_]\w*\+?=")
WRAPPER_SPECS = {
    "timeout": (frozenset({"-s", "-k", "--signal", "--kill-after"}), 1),
    "sudo": (frozenset({"-u", "-g", "-C", "-h", "-p", "-r", "-t", "-U"}), 0),
    "xargs": (frozenset({"-I", "-J", "-L", "-n", "-P", "-s", "-E", "-d", "-a"}), 0),
}
ENV_LONG_OPTS = {"--split-string": "S", "--unset": "u", "--chdir": "C"}


def env_opt(words: list[str], i: int):
    """Return (opt_char, value, tokens_consumed) for an env flag taking a value, or None."""
    a, n = words[i], len(words)
    if a.startswith("--"):
        head, sep, rest = a.partition("=")
        opt = ENV_LONG_OPTS.get(head)
        if not opt:
            return None
        if sep:
            return opt, rest, 1
        return (opt, words[i + 1], 2) if i + 1 < n else (opt, None, 1)
    if a.startswith("-") and len(a) > 1:
        for k in range(1, len(a)):
            if a[k] in "SuCP":
                if k + 1 < len(a):
                    return a[k], a[k + 1 :], 1
                return (a[k], words[i + 1], 2) if i + 1 < n else (a[k], None, 1)
    return None


def _skip_exec(words: list[str], i: int) -> tuple[int, bool]:
    """Skip exec options (-c, -l, -a <arg0>, --); return (next_i, abort)."""
    n = len(words)
    while i < n:
        a = words[i]
        if a == "--":
            return i + 1, False
        if not a.startswith("-") or a == "-":
            return i, False
        if a.startswith("--"):
            return n, True
        k, took_next = 1, False
        while k < len(a):
            ch = a[k]
            if ch in "cl":
                k += 1
            elif ch == "a":
                if k + 1 < len(a):
                    i += 1
                elif i + 1 < n:
                    i += 2
                else:
                    return n, True
                took_next = True
                break
            else:
                return n, True
        if not took_next:
            i += 1
    return i, False


def _skip_command(words: list[str], i: int) -> tuple[int, bool]:
    """Skip command options (-p, --); return abort=True on -v/-V lookup flags."""
    n = len(words)
    while i < n:
        a = words[i]
        if a == "--":
            return i + 1, False
        if not a.startswith("-") or a == "-":
            return i, False
        if a.startswith("--") or any(ch != "p" for ch in a[1:]):
            return n, True
        i += 1
    return i, False


def skip_builtin_prefix(base: str, words: list[str], i: int) -> tuple[int, bool]:
    """Skip options for exec, command, time, builtin, and nohup; return (next_i, abort)."""
    n = len(words)
    if base == "exec":
        return _skip_exec(words, i)
    if base == "command":
        return _skip_command(words, i)
    if base == "time":
        while i < n and words[i] == "-p":
            i += 1
        if i < n and words[i] == "--":
            i += 1
        return i, False
    if i < n and words[i] == "--":
        return i + 1, False
    if base == "builtin" and i < n and words[i].startswith("-") and len(words[i]) > 1:
        return n, True
    return i, False
