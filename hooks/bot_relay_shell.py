#!/usr/bin/env python3
"""Read what stands around a command for bot shell PreToolUse guards.

unwrap() drops the words before the program, such as assignments, `env` and
`command` with their options. shell_script() returns the command string that
`bash`, `sh` or `zsh` runs for `-c`. split_segments() splits commands outside
quotes, comments, and heredoc bodies. Pure Python 3.9+ stdlib module.
Tests: hooks/tests/bot-relay-sync-guard-selftest.py, hooks/tests/needs-you-atomicity-guard-selftest.py
"""
import os
import re

PREFIX_WORDS = ("env", "command", "exec", "time", "if", "then", "do", "else", "!")
_ASSIGNMENT = re.compile(r"^[A-Za-z_]\w*=")
_OPENERS = re.compile(r"^(?:\$\(|[({])+")
_HEREDOC = re.compile(r"(?<!<)<<-?[ \t]*(['\"]?)([A-Za-z_]\w*)\1")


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


def shell_script_target(shell, args):
    """Return (inline_script, script_file, remaining_args) for <shell>."""
    rest, runs_string = iter(args), False
    for word in rest:
        if word == "--":
            word = next(rest, "")
            return (word, "", list(rest)) if runs_string else ("", word, list(rest))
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
        return (word, "", list(rest)) if runs_string else ("", word, list(rest))
    return "", "", []


def shell_script(shell, args):
    """The command string that <shell> runs for `-c`, or ""."""
    return shell_script_target(shell, args)[0]


def split_segments_heredocs(command):
    """Split on unquoted && || ; | & and newline. Return [(segment, [heredoc_bodies])]."""
    text = command.replace("\\\r\n", "").replace("\\\n", "")
    segments, seps, bodies_by_seg, current, heredocs, quote, i = [], [], {}, [], [], "", 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and quote != "'":
            current.append(text[i:i + 2])
            i += 2
            continue
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or text[i - 1] in " \t\n;|&"):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
            continue
        elif (found := _HEREDOC.match(text, i)):
            heredocs.append((len(segments), found.group(2)))
            current.append(found.group(0))
            i = found.end()
            continue
        elif ch in "\n;|" or (ch == "&" and ">" not in text[max(i - 1, 0):i + 2]):
            segments.append("".join(current))
            seps.append(ch)
            current = []
            i += 1
            if ch == "\n":
                for seg_idx, word in heredocs:
                    end = re.compile(r"^\t*%s[ \t\r]*$" % word, re.M).search(text, i)
                    body = text[i:end.start()] if end else text[i:]
                    bodies_by_seg.setdefault(seg_idx, []).append(body)
                    i = end.end() + 1 if end else len(text)
                heredocs = []
            continue
        current.append(ch)
        i += 1
    segments.append("".join(current))
    seps.append("")
    # Forward heredoc bodies from an upstream pipe producer (`cat <<EOF | cmd -`).
    result = []
    for idx, seg in enumerate(segments):
        bodies = list(bodies_by_seg.get(idx, []))
        if idx > 0 and seps[idx - 1] == "|":
            bodies.extend(bodies_by_seg.get(idx - 1, []))
        result.append((seg, bodies))
    return result


def split_segments(command):
    """Split on unquoted && || ; | & and newline. Drop comments and heredoc bodies."""
    return [seg for seg, _ in split_segments_heredocs(command)]
