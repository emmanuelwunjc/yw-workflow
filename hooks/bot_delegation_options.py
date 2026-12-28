#!/usr/bin/env python3
"""Find the program that a shell or Python runs, for bot_delegation_shell.py (stdlib, 3.9+).

It is a script or an inline program in the options, or the body of a heredoc.
"""
import functools
import os
import re

from bot_delegation_allowlist import classify_read_cmd, is_allowlisted_script
from bot_delegation_quote import UnreadableText

# bash also accepts its long options with one dash.
SHELL_LONG = frozenset(
    "debugger dump-po-strings dump-strings help init-file login noediting noprofile norc "
    "posix pretty-print protected rcfile restricted verbose version wordexp".split()
)
LONG_WITH_VALUE = frozenset({"rcfile", "init-file", "emulate", "check-hash-based-pycs"})
VALUE_LETTERS = {"": "WX", "zsh": "o"}  # "" is Python
STDIN = "-"  # the script path of a program that comes from standard input
STDIN_PATHS = frozenset({"/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"})
MOST_REPEATED = 50_000  # characters
# A script path with one of these can be /dev/stdin, e.g. `python3 /dev/$(echo stdin) <<E` or `/dev/std*`.
# So can a name such as `stdin` or `3` after `cd /dev/fd`.
# The lexer puts the first two names in place of an inner command.
UNSURE_RE = re.compile(r"__SUBST__|__PROCSUB__|[$*?\[{]|(?:^|/)(?:stdin|\d+)$")


def find_script_arg(args, shell=""):
    """Return (script path or STDIN, runs an inline program, the program). `shell` is "" for Python."""
    letters, inline, stdin, i = VALUE_LETTERS.get(shell, "oO"), False, False, 0
    while i < len(args) and args[i][:1] in (("-", "+") if shell else ("-",)):
        a, i = args[i], i + 1
        if a in ("-", "--"):
            stdin = stdin or (a == "-" and not shell)  # for a shell, `-` only ends the options
            break
        if a.startswith("--") or (shell == "zsh" and a.startswith("+-")) or (shell and a[1:] in SHELL_LONG):
            i += a.lstrip("+-") in LONG_WITH_VALUE
            continue
        for at, letter in enumerate(a[1:], 2):
            rest = a[at:]
            if letter == "c" and not shell:
                return None, True, rest or (args[i] if i < len(args) else "")
            if letter == "m" and not shell:
                return None, False, None
            inline = inline or letter == "c"
            stdin = stdin or (letter == "s" and bool(shell))
            if letter in letters:
                if rest and shell in ("", "zsh"):  # the value is the rest of the word
                    break
                i += 1
    operand = args[i] if i < len(args) else None
    if inline:
        return None, True, operand or ""
    return (STDIN if stdin or operand is None or os.path.normpath(re.sub("/+", "/", operand)) in STDIN_PATHS else operand), False, None


def eval_text(args):
    """Return the text that `eval` runs. A first `--` ends its options. zsh does the same with a first `-`."""
    return " ".join(args[1:] if args[:1] and args[0] in ("--", "-") else args)


class Scan:
    """What all parts of one command share."""

    def __init__(self, bot_dir, helpers):
        resolve_path, is_under, croot, in_scratch, is_read_allow, *others = helpers
        remember = functools.lru_cache(maxsize=4096)  # to look up a path is slow
        self.helpers = (remember(resolve_path), remember(is_under), croot, in_scratch, remember(is_read_allow), *others)
        self.is_script = remember(lambda word, folder: is_allowlisted_script(word, folder, bot_dir, self.helpers[0]))
        self.read_cmd = remember(
            lambda args, folder, out: classify_read_cmd(list(args), folder, bot_dir, self.helpers[0], self.helpers[4], out)
        )
        self.bot_dir, self.left = bot_dir, MOST_REPEATED

    def repeat(self, size):
        """Count the size of a text that is analyzed once more, e.g. for another folder. A limit keeps the time linear."""
        self.left -= size + 50
        if self.left < 0:
            raise UnreadableText


class Stdin:
    """The heredoc bodies that a command and its inner commands can read as a program."""

    def __init__(self, bodies=(), outer=()):
        self.bodies, self.done = dict.fromkeys([*bodies, *outer]), set()
        self.fresh = not outer  # nobody read these bodies before

    def programs(self, scan, script_arg, *place):
        """Return the bodies when the script path is or can be standard input, once for each place."""
        if place in self.done or not (script_arg == STDIN or UNSURE_RE.search(script_arg or "")):
            return []
        for body in () if self.fresh else self.bodies:
            scan.repeat(len(body))
        self.fresh = False
        self.done.add(place)
        return list(self.bodies)
