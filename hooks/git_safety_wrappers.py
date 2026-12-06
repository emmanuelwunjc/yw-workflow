#!/usr/bin/env python3
"""Wrapper, heredoc, and control-flow helpers for git_safety_* modules."""
from __future__ import annotations

from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from git_safety_lex import logical_prefix  # noqa: E402

SHELL_PREFIXES = frozenset({
    "{", "}", "!", "then", "do", "else", "elif", "if", "while", "until",
})
BLOCK_OPENERS = {
    "if": "fi", "while": "done", "until": "done",
    "for": "done", "select": "done", "case": "esac",
}
BLOCK_CLOSERS = frozenset({"fi", "done", "esac", "}"})
BLOCK_CONTINUATIONS = frozenset({"then", "do", "else", "elif"})
BRACE_MARKERS = frozenset({"plain_brace", "fn_brace", "coproc_brace"})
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


def parse_heredoc_delim(text: str, pos: int) -> tuple[str, bool, bool, int]:
    """Read a heredoc delimiter word; return (tag, quoted, bad_delim, next_pos)."""
    n, chars, quoted, bad = len(text), [], False, False
    while pos < n:
        if text.startswith("\\\n", pos):
            pos += 2
            continue
        ch = text[pos]
        if ch in " \t\r\n;&|()<>":
            break
        if logical_prefix(text, pos, 2) in ("$'", "$(") or ch == "`":
            bad = True
        if ch in ("'", '"'):
            q, quoted, pos = ch, True, pos + 1
            while pos < n and text[pos] != q:
                if q == '"' and text.startswith("\\\n", pos):
                    pos += 2
                elif q == '"' and text[pos] == "\\" and pos + 1 < n:
                    chars.append(text[pos + 1])
                    pos += 2
                else:
                    chars.append(text[pos])
                    pos += 1
            bad = bad or (pos >= n)
            pos = pos + 1 if pos < n else n
        elif ch == "\\" and pos + 1 < n:
            quoted, pos = True, pos + 2
            chars.append(text[pos - 1])
        else:
            chars.append(ch)
            pos += 1
    tag = "".join(chars)
    return (tag if (tag or quoted) else ""), quoted, (bad or (quoted and not tag)), pos


def join_heredoc_continuations(body: list[str]) -> str:
    """Join unescaped backslash-newline continuations in a heredoc body."""
    parts, cur = [], []
    for ln in body:
        s = ln.rstrip("\r")
        slashes = len(s) - len(s.rstrip("\\"))
        if slashes % 2 == 1:
            cur.append(s[:-1])
        else:
            cur.append(s)
            parts.append("".join(cur))
            cur = []
    if cur:
        parts.append("".join(cur))
    return "\n".join(parts)


def advance_blocks(raw: list[str], tok: str, blocks: list[str], state: dict) -> bool:
    """Update compound control-flow stack from raw segment; return True if conditional."""
    if not raw:
        if tok == ")" and state["func_paren"]:
            state["func_paren"] = False
            state["pending_func"] = True
        elif tok != "\n":
            state["pending_func"] = False
        return any(b != "plain_brace" for b in blocks)

    idx, n, seg_coproc = 0, len(raw), False
    while idx < n:
        w = raw[idx]
        if w in BLOCK_CLOSERS:
            if w == "}" and blocks and blocks[-1] in BRACE_MARKERS:
                blocks.pop()
            elif w != "}" and blocks and blocks[-1] == w:
                blocks.pop()
            state["pending_func"] = False
            idx += 1
        elif w in BLOCK_CONTINUATIONS:
            state["pending_func"] = False
            idx += 1
        elif w in ("!", "time"):
            idx += 1
            if w == "time":
                while idx < n and raw[idx] == "-p":
                    idx += 1
                if idx < n and raw[idx] == "--":
                    idx += 1
        elif w == "coproc":
            seg_coproc = True
            idx += 1
            if idx + 1 < n and raw[idx + 1] in ("{", "if", "while", "until", "for", "select", "case"):
                idx += 1
        elif w == "function":
            idx += 1
            if idx < n:
                idx += 1
            if idx < n and raw[idx] == "()":
                idx += 1
            state["pending_func"] = True
        elif w == "{":
            if state["pending_func"]:
                blocks.append("fn_brace")
                state["pending_func"] = False
            elif seg_coproc:
                blocks.append("coproc_brace")
                seg_coproc = False
            else:
                blocks.append("plain_brace")
            idx += 1
        elif w in BLOCK_OPENERS:
            blocks.append(BLOCK_OPENERS[w])
            state["pending_func"] = False
            seg_coproc = False
            break
        else:
            if idx == n - 1 and tok == "(" and not ASSIGNMENT.match(w):
                state["func_paren"] = True
            state["pending_func"] = False
            break

    if idx >= n and tok == "(" and state["pending_func"]:
        state["func_paren"] = True
        state["pending_func"] = False
    elif idx >= n and tok not in ("\n", "("):
        state["pending_func"] = False
    if tok != "(":
        state["func_paren"] = False
    return seg_coproc or any(b != "plain_brace" for b in blocks)
