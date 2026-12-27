#!/usr/bin/env python3
"""How git_push_rule.py reads words: options, messages, substitutions, and the shape of a command line.

`shell_operands` and `read_options` split the words of a command into options and
operands, e.g. `-P sub push origin x` gives `push`, `origin`, `x`. Nothing here
decides about a push, and nothing here runs a program.
"""
from __future__ import annotations

import re

from git_push_target import dynamic, name_of, text_of
from git_safety_path import _read_cmdsub

# Programs that only read their arguments: a `git` word there starts nothing.
_INERT = {"echo", "printf", "grep", "egrep", "rg", "cat", "man", "which", "type", "ls", "jq", "sed", "awk", "gh"}
# The `env` options that make a command from one text.
_SPLIT = re.compile(r"--s|-[i0v]*S")
_QUOTED_BODY = re.compile(r"""<<-?[ \t]*(['"])([\w.-]+)\1.*?\n[ \t]*\2(?![\w.-])""", re.DOTALL)
# A quoted `"$@"` or `"${list[@]}"` still makes more than one word.
_LIST = re.compile(r"\$\{?@|\[@\]")
# The long options of a shell that take the next word, and the ones that bash also reads with one dash.
_SHELL_VALUE = {"rcfile", "init-file", "emulate"}
_SHELL_LONG = _SHELL_VALUE | set("debug debugger dump-po-strings dump-strings help login noediting noprofile norc posix "
                                 "pretty-print protected restricted verbose version wordexp".split())
# Each git command that pushes by another name: its long options, the ones that take a value, and
# the short options that take one. `S` takes a value only in the same word.
PLUMBING = {
    "send-pack": ("all atomic dry-run exec force force-if-includes force-with-lease helper-status mirror progress "
                  "push-option quiet receive-pack remote signed stateless-rpc stdin thin verbose".split(),
                  {"exec", "push-option", "receive-pack", "remote"}, "o"),
    "subtree": ("annotate branch debug gpg-sign help ignore-joins message onto prefix quiet rejoin squash".split(),
                {"annotate", "branch", "message", "onto", "prefix"}, "Pbm"),
}


def splits(parts: list) -> bool:
    """True when the shell can make more than one word of this word."""
    return any(set(s) & set("$`{") if q is None else q == '"' and _LIST.search(s) for q, s in parts)


def shell_operands(name: str, args: list) -> tuple[bool, bool, list]:
    """Whether a shell gets -c, whether a variable hides which word is the script, and the words from there on.

    With -c and no such variable, the first of these words is the script.
    """
    runs, i, one_dash = False, 0, name in ("bash", "sh")  # bash reads `-norc` as a long option before short ones only
    while i < len(args):
        word = text_of(args[i])
        if dynamic(args[i]) and word[0] in "-+$`{":  # it can hold options, also -c and ones that take a word
            return runs, True, args[i:]
        if word in ("-", "--"):
            return runs, runs and any(map(splits, args[i + 1:i + 2])), args[i + 1:]
        if not word.startswith(("-", "+")):
            return runs, False, args[i:]
        i += 1
        value = i
        if word.startswith("--") or (one_dash and word[0] == "-" and word[1:] in _SHELL_LONG):
            i += word.lstrip("-") in _SHELL_VALUE
        elif name in ("zsh", "ksh"):  # the text after `o` is its value: `-oerrexit`
            letters, o, attached = word[1:].partition("o")
            runs = runs or "c" in letters
            i += bool(o and not attached)
        else:  # each `o` and `O` takes a word of its own: `-oO errexit extglob`
            one_dash = False
            runs = runs or "c" in word
            i += sum(word.count(letter) for letter in "oO")
        if any(map(splits, args[value:i])):
            return runs, True, args[value:]
    return runs, False, []


def read_options(sub: str, args: list) -> tuple[set, list, str | None]:
    """The long options, the operands, and the first unknown option of a command in PLUMBING."""
    known, valued, short = PLUMBING[sub]
    flags, operands, unknown, words = set(), [], None, iter(args)
    for parts in words:
        word = text_of(parts)
        if word == "--":
            operands.extend(words)
        elif not word.startswith("-") or word == "-":
            operands.append(parts)
        elif word.startswith("--"):
            flag, equals, _ = word[2:].partition("=")
            name = flag.removeprefix("no-")
            hits = [name] if name in known else [f for f in known if f.startswith(name)]
            if len(hits) != 1:
                unknown = unknown or word
            elif name == flag:
                flags.add(hits[0])
                if hits[0] in valued and not equals:
                    next(words, None)
        else:
            for pos, letter in enumerate(word[1:], 2):
                if letter in short and pos == len(word):
                    next(words, None)
                if letter in short + "S":
                    break
    return flags, operands, unknown


def _messages(words: list) -> list:
    """The substitutions that are the whole value of an option that takes text, of plain `git commit` or `gh`."""
    if words[:1] == ["git"]:
        i = 1
        while words[i:i + 1] in (["-C"], ["-c"]):
            i += 2
        if words[i:i + 1] != ["commit"]:
            return []
        option = r"--message|-[aqsv]*m"
    # Only the commands that write a title or a body: elsewhere -t is an output template.
    elif (words[:1] == ["gh"] and words[1:2] in (["pr"], ["issue"], ["release"])
          and words[2:3] in (["create"], ["edit"], ["comment"], ["merge"], ["review"])):
        option = r"--body|--title|-b|-t"
    else:
        return []
    found = []
    for word, following in zip(words, words[1:] + [""]):
        name, equals, value = word.partition("=")
        if word == "--":
            break
        if not (equals and name.startswith("--")):
            name, value = word, following
        if re.fullmatch(option, name) and value.startswith("$(") and _read_cmdsub(value, 0) == len(value.rstrip()):
            found.append(value.rstrip()[2:-1])
    return found


def _only_cat(tokens: list) -> bool:
    """True when the text is `cat` and one here-document: no operand, redirect, pipe or other command."""
    plain = [token for token in tokens if token != ("op", "\n")]
    return (len(plain) == 3 and plain[0] == ("word", [(None, "cat")])
            and plain[1] in (("op", "<<"), ("op", "<<-")) and plain[2][0] == "word")


def _env_splits(words: list) -> bool:
    """True when `env` gets -S in this command."""
    if not words or name_of(words[0]) in _INERT:
        return False
    args = iter(next((words[i + 1:] for i, w in enumerate(words) if name_of(w) == "env"), []))
    for w in args:
        if _SPLIT.match(w):
            return True
        if w in ("-u", "-C", "--unset", "--chdir"):
            next(args, None)
        elif not (w.startswith("-") or "=" in w):
            break
    return False


def _substitutions(piece: str):
    """The text inside each `$(...)` and pair of backticks."""
    i = piece.find("$(")
    while i != -1:
        end = _read_cmdsub(piece, i)
        inner = piece[i + 2:end - 1]
        if not inner.startswith("("):  # `$((1 + 2))` is arithmetic
            yield inner
        i = piece.find("$(", end)
    # A here-document with a quoted end word is text: its backticks run nothing.
    yield from _QUOTED_BODY.sub("", piece).split("`")[1::2]


def _one_push(tokens: list) -> bool:
    """True when the command line is one `git push`, with at most `-C` and `-c`, and `2>&1`."""
    kept = []
    for token in tokens:
        if token == ("word", [(None, "1")]) and kept[-1:] == [("op", ">&")]:
            kept.pop()
        else:
            kept.append(token)
    while kept[-1:] == [("op", "\n")]:
        kept.pop()
    if not kept or any(kind != "word" for kind, _ in kept):
        return False
    words = [w for _, w in kept]
    if name_of(text_of(words[0])) != "git" or any(dynamic(w) for w in words):
        return False
    i = 1
    while i + 1 < len(words) and text_of(words[i]) in ("-C", "-c"):
        i += 2
    return i < len(words) and text_of(words[i]) == "push"
