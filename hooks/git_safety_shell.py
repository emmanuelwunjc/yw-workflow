#!/usr/bin/env python3
"""Git presence check, path resolution, and wrapper unwrapping for git_safety_parser."""
from __future__ import annotations

import os
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from git_safety_lex import ComplexShellSyntaxError, read_ansic, tokenize_shell  # noqa: E402
from git_safety_scan import scan_and_strip  # noqa: E402
from git_safety_wrappers import (  # noqa: E402
    ASSIGNMENT, SHELL_PREFIXES, WRAPPER_SPECS, env_opt, skip_builtin_prefix,
)

GIT_WORD_RE = re.compile(r"(?<![A-Za-z0-9_])git(?![A-Za-z0-9_])")


def _normalize_for_git(text: str) -> str:
    """Collapse quotes, backslashes, and ANSI-C escapes so obfuscated `git` is visible."""
    out, i, n, in_dq = [], 0, len(text), False
    while i < n:
        if text.startswith("\\\n", i):
            i += 2
        elif in_dq:
            if text[i] == "\\" and i + 1 < n:
                c = text[i + 1]
                out.append(c if c in '"\\$`' else text[i : i + 2])
                i += 2
            elif text[i] == '"':
                in_dq = False
                i += 1
            else:
                out.append(text[i])
                i += 1
        elif text.startswith("$'", i):
            s, i, _ = read_ansic(text, i + 2)
            out.append(s)
        elif text[i] == "'":
            end = text.find("'", i + 1)
            out.append(text[i + 1 :] if end == -1 else text[i + 1 : end])
            i = n if end == -1 else end + 1
        elif text[i] == '"':
            in_dq = True
            i += 1
        elif text[i] == "\\" and i + 1 < n:
            out.append(text[i + 1])
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def may_contain_git(text: str, force_true: bool = False) -> bool:
    """Return True if `git` (literal, quoted, or ANSI-C obfuscated) may be present."""
    if force_true or GIT_WORD_RE.search(text):
        return True
    return bool(GIT_WORD_RE.search(_normalize_for_git(text)))


def resolve_dir(raw_target: str, base_cwd: str | None) -> tuple[str | None, str]:
    """Resolve a literal cd/pushd/-C path, returning (path, reason_if_none)."""
    if not raw_target or raw_target == "-" or any(c in raw_target for c in ("$", "`", "*", "?")):
        return None, f"cannot resolve target `{raw_target}`"
    if raw_target.startswith("~"):
        return None, f"cannot expand home path `{raw_target}`"
    path = raw_target
    if not os.path.isabs(path):
        if base_cwd is None:
            return None, f"relative path `{raw_target}` after unknown directory"
        path = os.path.join(base_cwd, path)
    path = os.path.normpath(path)
    if not os.path.isdir(path):
        return None, f"directory does not exist: `{path}`"
    return path, ""


def unwrap_command(words: list[str], cwd: str | None, cwd_why: str):
    """Strip shell prefixes, assignments, and wrapper commands (env, timeout, sudo, xargs)."""
    i, n, splices = 0, len(words), 0
    while i < n:
        w = words[i]
        base = os.path.basename(w)
        if w in SHELL_PREFIXES or base in SHELL_PREFIXES or ASSIGNMENT.match(w):
            i += 1
        elif base == "coproc":
            i += 1
            if i + 1 < n and words[i + 1] in ("{", "(", "if", "while", "until", "for", "select", "case"):
                i += 1
        elif base in ("exec", "command", "time", "builtin", "nohup"):
            i, abort = skip_builtin_prefix(base, words, i + 1)
            if abort:
                return [], cwd, cwd_why
        elif base == "env":
            i += 1
            while i < n:
                a = words[i]
                if a == "--":
                    i += 1
                    break
                if ASSIGNMENT.match(a):
                    i += 1
                    continue
                opt = env_opt(words, i)
                if opt:
                    kind, val, consume = opt
                    if kind == "S" and val is not None and splices < 8:
                        s_clean, s_reason, s_git, s_ansic = scan_and_strip(val)
                        if s_reason:
                            if may_contain_git(s_git, s_ansic):
                                raise ComplexShellSyntaxError(s_reason)
                            return [], cwd, cwd_why
                        extra = [t[0] for t in tokenize_shell(s_clean) if t[0] != "\n"]
                        words = words[:i] + extra + words[i + consume :]
                        n, splices = len(words), splices + 1
                    elif kind == "C":
                        cwd, cwd_why = resolve_dir(val or "", cwd)
                        i += consume
                    else:
                        i += consume
                elif a.startswith("-"):
                    i += 1
                else:
                    break
        elif base in WRAPPER_SPECS:
            val_flags, skip_pos = WRAPPER_SPECS[base]
            i += 1
            while i < n and words[i].startswith("-") and words[i] != "--":
                i += 2 if words[i] in val_flags else 1
            if i < n and words[i] == "--":
                i += 1
            if skip_pos and i < n:
                i += skip_pos
        else:
            break
    return words[i:], cwd, cwd_why
