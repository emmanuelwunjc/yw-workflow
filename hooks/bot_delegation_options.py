#!/usr/bin/env python3
"""Find the script or the inline program in the options of a shell or Python, for bot_delegation_shell.py (stdlib, 3.9+)."""

# bash also accepts its long options with one dash.
SHELL_LONG = frozenset(
    "debugger dump-po-strings dump-strings help init-file login noediting noprofile norc "
    "posix pretty-print protected rcfile restricted verbose version wordexp".split()
)
LONG_WITH_VALUE = frozenset({"rcfile", "init-file", "emulate", "check-hash-based-pycs"})
VALUE_LETTERS = {"": "WX", "zsh": "o"}  # "" is Python


def find_script_arg(args, shell=""):
    """Return (script path, runs an inline program, the program). `shell` is "" for Python."""
    letters, inline, i = VALUE_LETTERS.get(shell, "oO"), False, 0
    while i < len(args) and args[i][:1] in (("-", "+") if shell else ("-",)):
        a, i = args[i], i + 1
        if a in ("-", "--"):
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
            if letter in letters:
                if rest and shell in ("", "zsh"):  # the value is the rest of the word
                    break
                i += 1
    operand = args[i] if i < len(args) else None
    return (None, True, operand or "") if inline else (operand, False, None)
