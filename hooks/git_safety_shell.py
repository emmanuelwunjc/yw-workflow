#!/usr/bin/env python3
"""Heredoc stripping, path resolution, and wrapper unwrapping for git_safety_parser."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from git_safety_lex import read_ansic, tokenize_shell  # noqa: E402

SHELL_PREFIXES = frozenset({
    "{", "}", "!", "then", "do", "else", "elif", "if", "while", "until",
    "time", "command", "builtin", "exec", "nohup",
})
ASSIGNMENT = re.compile(r"^[A-Za-z_]\w*\+?=")
WRAPPER_SPECS = {
    "timeout": (frozenset({"-s", "-k", "--signal", "--kill-after"}), 1),
    "sudo": (frozenset({"-u", "-g", "-C", "-h", "-p", "-r", "-t", "-U"}), 0),
    "xargs": (frozenset({"-I", "-J", "-L", "-n", "-P", "-s", "-E", "-d", "-a"}), 0),
}


def _parse_heredoc_delim(text: str, pos: int):
    """Read a heredoc delimiter word starting at pos; return (tag, next_pos)."""
    n, chars, quoted = len(text), [], False
    while pos < n and text[pos] not in " \t\r\n;&|()<>":
        ch = text[pos]
        if ch in ("'", '"'):
            q, quoted, pos = ch, True, pos + 1
            while pos < n and text[pos] != q:
                if q == '"' and text[pos] == "\\" and pos + 1 < n:
                    chars.append(text[pos + 1])
                    pos += 2
                else:
                    chars.append(text[pos])
                    pos += 1
            if pos < n:
                pos += 1
        elif ch == "\\" and pos + 1 < n:
            quoted = True
            chars.append(text[pos + 1])
            pos += 2
        else:
            chars.append(ch)
            pos += 1
    tag = "".join(chars)
    return (tag if (tag or quoted) else ""), pos


def strip_heredocs_and_comments(text: str) -> str:
    """Remove heredoc bodies and shell # comments while keeping newlines."""
    out, stack, pending = [], ["cmd"], []
    i, n = 0, len(text)
    while i < n:
        ctx, ch = stack[-1], text[i]
        if ctx == "squote":
            out.append(ch)
            if ch == "'":
                stack.pop()
            i += 1
        elif ctx == "dquote":
            if ch == "\\" and i + 1 < n:
                out.append(text[i : i + 2])
                i += 2
            elif ch == '"':
                out.append(ch)
                stack.pop()
                i += 1
            elif text.startswith("$(", i):
                out.append("$(")
                stack.append("cmd")
                i += 2
            else:
                out.append(ch)
                i += 1
        elif ch == "\\" and i + 1 < n:
            out.append(text[i : i + 2])
            i += 2
        elif text.startswith("$'", i):
            _, j = read_ansic(text, i + 2)
            out.append(text[i:j])
            i = j
        elif ch == "'":
            out.append(ch)
            stack.append("squote")
            i += 1
        elif ch == '"':
            out.append(ch)
            stack.append("dquote")
            i += 1
        elif text.startswith("$(", i):
            out.append("$(")
            stack.append("cmd")
            i += 2
        elif ch == "(":
            out.append(ch)
            stack.append("cmd")
            i += 1
        elif ch == ")" and len(stack) > 1:
            out.append(ch)
            stack.pop()
            i += 1
        elif ch == "#" and (i == 0 or text[i - 1] in " \t\r\n;&|()"):
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("<<", i) and not text.startswith("<<<", i):
            out.append("<<")
            j = i + 2
            strip_tabs = j < n and text[j] == "-"
            if strip_tabs:
                out.append("-")
                j += 1
            while j < n and text[j] in " \t":
                out.append(text[j])
                j += 1
            start_tag = j
            tag, j = _parse_heredoc_delim(text, j)
            out.append(text[start_tag:j])
            if tag:
                pending.append((tag, strip_tabs))
            i = j
        elif ch == "\n":
            out.append(ch)
            i += 1
            while pending and i < n:
                tag, strip_tabs = pending.pop(0)
                while i < n:
                    nl = text.find("\n", i)
                    line = text[i:] if nl == -1 else text[i:nl]
                    i = n if nl == -1 else nl + 1
                    cand = line.rstrip("\r").lstrip("\t") if strip_tabs else line.rstrip("\r")
                    if cand == tag:
                        break
        else:
            out.append(ch)
            i += 1
    return "".join(out)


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


def _env_split_payload(words: list[str], i: int):
    """Return (payload, tokens_consumed) for env -S/--split-string, or None."""
    a, n = words[i], len(words)
    if (a in ("-S", "--split-string") or (a.startswith("-") and not a.startswith("--") and a.endswith("S"))) and i + 1 < n:
        return words[i + 1], 2
    if a.startswith("-S") and len(a) > 2:
        return a[2:], 1
    if a.startswith("--split-string="):
        return a[len("--split-string="):], 1
    return None


def unwrap_command(words: list[str], cwd: str | None, cwd_why: str):
    """Strip shell prefixes, assignments, and wrapper commands (env, timeout, sudo, xargs)."""
    i, n, splices = 0, len(words), 0
    while i < n:
        w = words[i]
        base = os.path.basename(w)
        if w in SHELL_PREFIXES or base in SHELL_PREFIXES or ASSIGNMENT.match(w):
            i += 1
        elif base == "env":
            i += 1
            while i < n:
                a = words[i]
                if a == "--":
                    i += 1
                    break
                split_info = _env_split_payload(words, i) if splices < 8 else None
                if split_info:
                    payload, consume = split_info
                    extra = [t[0] for t in tokenize_shell(payload) if t[0] != "\n"]
                    words = words[:i] + extra + words[i + consume :]
                    n, splices = len(words), splices + 1
                elif ASSIGNMENT.match(a) or a in ("-i", "-0", "--null"):
                    i += 1
                elif a in ("-u", "--unset"):
                    i += 2
                elif a in ("-C", "--chdir") and i + 1 < n:
                    cwd, cwd_why = resolve_dir(words[i + 1], cwd)
                    i += 2
                elif a.startswith("-C") and len(a) > 2:
                    cwd, cwd_why = resolve_dir(a[2:], cwd)
                    i += 1
                elif a.startswith("--chdir="):
                    cwd, cwd_why = resolve_dir(a[len("--chdir="):], cwd)
                    i += 1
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
