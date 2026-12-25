#!/usr/bin/env python3
"""The words of one command part, for hooks/pii-env-guard.py.

Splits the part and drops what can stand in front of the command. Also reads
the user name of an address that follows a string escape.
"""
import re
import shlex

# Words and shell keywords that can stand in front of a command without
# changing what it is.
PREFIX_WORDS = {"env", "command", "time", "sudo", "nohup", "exec", "builtin", ".",
                "{", "}", "!", "if", "then", "elif", "else", "while", "until", "do"}
ASSIGNMENT = re.compile(r"^\w+=")
# A PowerShell target (`$r`, `$env:X`, `$a.b`, `[string]$r`), then `=`, `+=`
# or the end of the word.
PS_ASSIGNMENT = re.compile(r"^(?:\[\w+\])?\$[\w:.]+(\+?=|$)")


def _unescaped_user(match, text):
    """The user name of an EMAIL_RE match, without the letter of an escape.

    After `\\n`, `\\t` or `\\r` the match starts at the letter of the escape.
    Only the general ssh user at GitHub is read without it, and only after an
    odd count of backslashes: an even count is a literal backslash. So JSON
    inside JSON stays refused.
    """
    user, domain = match.group(1), match.group(2)
    after = text[match.end():match.end() + 1]
    if user in ("ngit", "tgit", "rgit") and domain.lower() == "github.com" and after != "-":
        head = text[:match.start()]
        if (len(head) - len(head.rstrip("\\"))) % 2:
            return "git"
    return user


def _words_of(segment):
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def _skip_options(words, i, with_value, collect=None):
    while i < len(words) and words[i].startswith("-"):
        if words[i] in with_value:
            if collect is not None and words[i] == "-C" and i + 1 < len(words):
                collect.append(words[i + 1])
            i += 2
        else:
            i += 1
    return i


def _strip_prefixes(words):
    while words:
        target = PS_ASSIGNMENT.match(words[0])
        if ASSIGNMENT.match(words[0]) or words[0] in PREFIX_WORDS:
            words = words[1:]
        elif target and target.group(1):  # `$r=git`: the command follows the `=`
            rest = words[0][target.end():]
            words = ([rest] if rest else []) + words[1:]
        elif target and words[1:2] in (["="], ["+="]):
            words = words[2:]
        else:
            break
    return words
