#!/usr/bin/env python3
"""Heredoc stripping, path resolution, and wrapper unwrapping for git_safety_parser."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from git_safety_case import ASSIGN_PREFIX, CaseStack  # noqa: E402
from git_safety_lex import MULTI_OPS, _scan_backtick, read_ansic, tokenize_shell  # noqa: E402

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
    out, st, pending = [], CaseStack("cmd"), []
    wbuf, wquoted, last_raw = [], False, ""
    i, n = 0, len(text)

    def flush() -> None:
        nonlocal wquoted
        if wbuf or wquoted:
            st.on_word("".join(wbuf), wquoted)
            wbuf.clear()
            wquoted = False

    while i < n:
        ctx, ch = st.top_kind(), text[i]
        if ctx == "squote":
            out.append(ch)
            if ch == "'":
                st.frames.pop()
            i += 1
        elif ctx == "dquote":
            if ch == "\\" and i + 1 < n:
                out.append(text[i : i + 2])
                i += 2
            elif ch == '"':
                out.append(ch)
                st.frames.pop()
                i += 1
            elif text.startswith("$(", i):
                out.append("$(")
                st.push_cmd()
                i += 2
            elif ch == "`":
                _, j = _scan_backtick(text, i + 1, in_dquote=True)
                out.append(text[i:j])
                i = j
            else:
                out.append(ch)
                i += 1
        elif text.startswith("\\\n", i):
            out.append("\\\n")
            i += 2
        elif ch == "\\" and i + 1 < n:
            out.append(text[i : i + 2])
            wquoted, last_raw = True, ""
            i += 2
        elif text.startswith("$'", i):
            _, j = read_ansic(text, i + 2)
            out.append(text[i:j])
            wquoted, last_raw = True, ""
            i = j
        elif ch == "'":
            out.append(ch)
            wquoted, last_raw = True, ""
            st.frames.append(["squote", False])
            i += 1
        elif ch == '"':
            out.append(ch)
            wquoted, last_raw = True, ""
            st.frames.append(["dquote", False])
            i += 1
        elif ch == "`":
            _, j = _scan_backtick(text, i + 1, in_dquote=False)
            out.append(text[i:j])
            wquoted, last_raw = True, ""
            i = j
        elif text.startswith(("$(", "<(", ">("), i):
            assign_pfx = not wquoted and bool(ASSIGN_PREFIX.match("".join(wbuf)))
            flush()
            out.append(text[i : i + 2])
            st.push_cmd(assign_pfx)
            last_raw = ""
            i += 2
        elif ch == "(":
            extglob = last_raw in "@?*+!"
            flush()
            out.append(ch)
            st.on_open_paren(extglob)
            last_raw = ""
            i += 1
        elif ch == ")":
            flush()
            out.append(ch)
            st.on_close_paren(min_frames=1)
            last_raw = ""
            i += 1
        elif ch == "#" and not wbuf and not wquoted:
            while i < n and text[i] != "\n":
                i += 1
            last_raw = ""
        elif text.startswith("<<", i) and not text.startswith("<<<", i):
            flush()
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
            last_raw = ""
            i = j
        elif ch == "\n":
            flush()
            st.on_op("\n")
            out.append(ch)
            last_raw = ""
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
        elif ch in " \t\r":
            flush()
            out.append(ch)
            last_raw = ""
            i += 1
        elif ch in ";|&":
            flush()
            op = next((o for o in MULTI_OPS if text.startswith(o, i)), ch)
            st.on_op(op)
            out.append(op)
            last_raw = ""
            i += len(op)
        elif ch in "<>":
            flush()
            out.append(ch)
            last_raw = ""
            i += 1
        else:
            out.append(ch)
            wbuf.append(ch)
            last_raw = ch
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


ENV_LONG_OPTS = {"--split-string": "S", "--unset": "u", "--chdir": "C"}


def _env_opt(words: list[str], i: int):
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
                if ASSIGNMENT.match(a):
                    i += 1
                    continue
                opt = _env_opt(words, i)
                if opt:
                    kind, val, consume = opt
                    if kind == "S" and val is not None and splices < 8:
                        extra = [t[0] for t in tokenize_shell(val) if t[0] != "\n"]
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
