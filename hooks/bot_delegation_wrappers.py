#!/usr/bin/env python3
"""Find the command behind wrappers such as `env` or `timeout`, for bot_delegation_shell.py and gh_shell_lib.py (stdlib, 3.9+)."""
import os
import re
import shlex

from bot_delegation_quote import UnreadableText

KEYWORDS = frozenset(
    "! { } if then elif else fi while until do done case esac "
    "time nohup command exec builtin env sudo nice caffeinate timeout xargs".split()
)
ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=(.*)$")
# The options of each wrapper that take a value: letters, then long names.
WITH_VALUE = {
    "builtin": (),
    "caffeinate": ("t", "w"),
    "command": (),
    "env": ("C", "P", "S", "a", "u", "argv0", "chdir", "split-string", "unset"),
    "exec": ("a",),
    "nice": ("n", "adjustment"),
    "nohup": (),
    "sudo": (
        "C", "D", "R", "T", "U", "a", "c", "g", "h", "p", "r", "t", "u", "auth-type", "chdir", "chroot", "close-from",
        "command-timeout", "group", "host", "login-class", "other-user", "prompt", "role", "type", "user",
    ),
    "time": ("f", "o", "format", "output"),
    "timeout": ("k", "s", "kill-after", "signal"),
    "xargs": (
        "E", "I", "J", "L", "P", "R", "S", "a", "d", "n", "s", "arg-file", "delimiter", "max-args", "max-chars",
        "max-procs", "process-slot-var",
    ),
}
IN_SHELL = frozenset({"builtin", "command", "exec", "time"})  # the others start a program, which cannot move the shell
CHANGES_FOLDER = frozenset({("env", "C"), ("env", "chdir"), ("sudo", "D"), ("sudo", "chdir")})
SPLITS = frozenset({("env", "S"), ("env", "split-string")})  # the value is itself a list of words
NO_VALUE = frozenset({("sudo", "login")})  # a whole name that is also the start of a name with a value
ONLY_PRINTS_RE = re.compile(r"(?:-p+ )*-p*[vV]")  # `command -v rm` runs nothing
MOST_MOVES = 20  # folders in one command, e.g. `env -C a env -C b`. A long path is slow to look up.
DURATION_RE = re.compile(r"\s*(?:\+?\.?\d|\$|__SUBST__|\+?(?:inf|nan))", re.I)
ENV_PIECE_RE = re.compile(r"\\.|.", re.S)
ENV_ESCAPES = {"f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}


def split_as_shell(text):
    """Split the text of `env -S` by the rules of the shell."""
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def split_as_env(text):
    r"""Split the text of `env -S` as its manual says: `\_` is a blank, and `\c` or a `#` ends the text."""
    words, word, quote = [], None, ""  # word is None between two words
    for piece in ENV_PIECE_RE.findall(text):
        escape = piece[1:]
        if escape and quote == "'":
            piece = escape if escape in "\\'" else piece
        elif escape == "_":
            piece = " "
        elif escape:
            if escape == "c" and not quote:
                break
            piece = ENV_ESCAPES.get(escape, escape)
        elif piece in ("'", '"') and quote in ("", piece):
            quote = "" if quote else piece
            word = word or []
            continue
        elif piece == "#" and word is None and not quote:
            break
        if not quote and (escape == "_" or (not escape and piece.isspace())):
            if word is not None:
                words.append("".join(word))
            word = None
        else:
            word = word or []
            word.append(piece)
    return words if word is None else [*words, "".join(word)]


def splitters(words):
    """Return the ways to read these words, for skip_wrappers(). Each one is a pass, and the strictest answer counts."""
    if any(os.path.basename(word) in WITH_VALUE for word in words):
        return None, split_as_shell, split_as_env
    return (split_as_env,)


def _option(name, word):
    """Return (the option in the word that takes a value or "", the value that is joined to it or None)."""
    if word.startswith("--"):
        typed, equals, value = word[2:].partition("=")
        # A long name can be typed in a short form, e.g. `--ch` for `--chdir`.
        names = [option for option in WITH_VALUE[name] if len(option) > 1 and option.startswith(typed)]
        full = names[0] if names and typed and (name, typed) not in NO_VALUE else ""
        return full, value if equals else None
    for at, letter in enumerate(word[1:], 2):
        if letter in WITH_VALUE[name]:
            return letter, word[at:] or None
    return "", None


def skip_options(name, words, i, folder, resolve_path, split):
    """Return (index after the options of the wrapper, the folder that its command runs in)."""
    target = ""  # the last one counts
    while i < len(words) and words[i].startswith("-"):
        word, i = words[i], i + 1
        if word == "--":
            break
        option, value = _option(name, word)
        if option and value is None:
            value, i = "".join(words[i:i + 1]), i + 1
        if (name, option) in CHANGES_FOLDER:
            target = value
        elif (name, option) in SPLITS:
            words[i:i] = split(value)
    if name == "timeout" and i < len(words) and DURATION_RE.match(words[i]):
        i += 1
    return i, str(resolve_path(target, folder) or folder) if target else folder


def skip_wrappers(words, folder, resolve_path, split=split_as_env):
    """Return (words of the command, folders of its git variables, the folder it runs in, can it move the shell).

    split: reads the text of `env -S`. With None, the options of a wrapper stay in the words. That is the older rule.
    """
    words, git_values, i, in_shell, moves = list(words), [], 0, True, 0
    while i < len(words):
        w = words[i]
        name = os.path.basename(w)
        m = ASSIGN_RE.match(w)
        if m:
            if w.split("=", 1)[0] in ("GIT_DIR", "GIT_WORK_TREE"):
                git_values.append(m.group(1))
            i += 1
        elif w not in KEYWORDS and name not in KEYWORDS:
            break
        elif split and name in WITH_VALUE:
            i += 1
            if name == "command" and ONLY_PRINTS_RE.match(" ".join(words[i:i + 3])):
                break
            in_shell = in_shell and name in IN_SHELL
            i, new_folder = skip_options(name, words, i, folder, resolve_path, split)
            moves += new_folder != folder
            folder = new_folder
            if moves > MOST_MOVES:
                raise UnreadableText
        else:
            i += 2 if (name == "timeout" and i + 1 < len(words) and words[i + 1].lstrip("-").isdigit()) else 1
    git_dirs = [resolve_path(value, folder) for value in git_values]
    return words[i:], [d for d in git_dirs if d is not None], folder, in_shell
