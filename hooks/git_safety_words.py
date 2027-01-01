#!/usr/bin/env python3
"""The words that the shell builds from a command text, for hooks/git_safety_path.py and the push rule."""
from __future__ import annotations

import re

_REDIR = ("&>>", "&>", "<<-", "<<<", "<<", ">>", "<>", ">&", "<&", ">", "<")
_PROC_SUB = ("<(", ">(")
_OPS = _PROC_SUB + _REDIR + ("&&", "||", "|&", ";", "&", "|", "(", ")", "\n")
_PLAIN_QUOTE = re.compile(r"\$'[^'\\]*'")
_unquote = lambda parts: "".join(s for _, s in parts)
_has_cmdsub = lambda parts: any(q in (None, '"') and ("$(" in s or "`" in s) for q, s in parts)


def _consume_heredocs(text: str, i: int, pending: list, bodies: list) -> tuple[int, bool, bool]:
    n, chd = len(text), False
    for delim, stabs, quoted in pending:
        pos, bstart, closed = i, i, False
        while pos <= n:
            nl = text.find("\n", pos)
            if (text[pos:nl] if nl != -1 else text[pos:]).lstrip("\t" if stabs else "") == delim:
                i, closed = (n if nl == -1 else nl + 1), True; break
            if nl == -1: break
            pos = nl + 1
        if not closed: return i, chd, True
        runs = not quoted and ("$(" in text[bstart:pos] or "`" in text[bstart:pos])
        if runs:
            bodies.append(text[bstart:pos])
        chd = chd or (runs and "git" in text[bstart:pos])
    pending.clear()
    return i, chd, False

def _read_cmdsub(text: str, i: int) -> int:
    n, depth, j = len(text), 1, i + 2
    while j < n and depth > 0:
        c = text[j]
        if c == "'" and (e := text.find("'", j + 1)) != -1: j = e + 1
        elif c == '"':
            j += 1
            while j < n and text[j] != '"': j += 2 if text[j] == "\\" and j + 1 < n else 1
            j += 1
        else:
            depth += 0 if c == "\\" else (1 if c == "(" else -1 if c == ")" else 0); j += 2 if c == "\\" and j + 1 < n else 1
    return j

def _read_word(text: str, i: int, marks: list | None = None) -> tuple[list, bool, int]:
    n, parts, buf, qd = len(text), [], [], False
    flush = lambda: (parts.append((None, "".join(buf))), buf.clear()) if buf else None
    while i < n and text[i] not in " \t\r\n;|&()<>":
        if text.startswith("\\\n", i): i += 2
        elif text.startswith("$(", i): j = _read_cmdsub(text, i); buf.append(text[i:j]); i = j
        elif text[i] == "'":
            flush(); end = text.find("'", i + 1)
            if end == -1: raise ValueError("unterminated single quote")
            parts.append(("'", text[i + 1:end])); qd, i = True, end + 1
        elif text[i] == '"':
            flush(); i += 1; dq = []
            while i < n and text[i] != '"':
                if text.startswith("\\\n", i): i += 2
                else:
                    esc = text[i] == "\\" and i + 1 < n and text[i + 1] in '$`"\\'
                    dq.append(text[i + 1] if esc else text[i]); i += 2 if esc else 1
            if i >= n: raise ValueError("unterminated double quote")
            parts.append(('"', "".join(dq))); qd, i = True, i + 1
        elif text[i] == "\\" and i + 1 < n: buf.append(text[i + 1]); qd, i = True, i + 2
        else:
            if marks is not None and _PLAIN_QUOTE.match(text, i): marks.append(i)
            buf.append(text[i]); i += 1
    flush()
    return parts, qd, i

def _tokenize(text: str, bodies: list | None = None, marks: list | None = None) -> tuple[list, bool, bool]:
    """Tokenize shell text into words and operators, dropping fd-redir digits.

    `bodies` gets the text of each here-document that runs a substitution.
    `marks` gets the place of the `$` of each `$'...'` quote that holds no backslash.
    """
    bodies = [] if bodies is None else bodies
    toks, pending, exp_d, stabs, chd, i, n = [], [], False, False, False, 0, len(text)
    while i < n:
        if text[i] in " \t\r" or text.startswith("\\\n", i):
            i += 2 if text[i] == "\\" else 1
        elif text[i] == "#":
            i = n if (nl := text.find("\n", i)) == -1 else nl
        elif (op := next((o for o in _OPS if text.startswith(o, i)), None)) is not None:
            toks.append(("op", op)); i += len(op)
            if exp_d:
                chd, exp_d = True, False
            if op in ("<<", "<<-"):
                exp_d, stabs = True, (op == "<<-")
            elif op == "\n" and pending:
                i, c2, unterm = _consume_heredocs(text, i, pending, bodies); chd = chd or c2
                if unterm:
                    return toks, chd, True
        else:
            parts, qd, i = _read_word(text, i, marks)
            if not exp_d and not qd and len(parts) == 1 and parts[0][1].isdigit() and i < n and text[i] in "<>" and not text.startswith(_PROC_SUB, i):
                continue
            toks.append(("word", parts))
            if exp_d:
                exp_d, delim = False, _unquote(parts)
                chd = chd or not delim or _has_cmdsub(parts)
                if delim and not _has_cmdsub(parts):
                    pending.append((delim, stabs, qd))
    return toks, chd, bool(pending)


def plain_quotes(text: str) -> str:
    """`text` with the `$` removed from each `$'...'` quote that holds no backslash. The shell reads the same words."""
    marks = []
    try:
        _tokenize(text, marks=marks)
    except ValueError:
        return text
    return "".join(text[a + 1:b] for a, b in zip([-1, *marks], [*marks, len(text)]))
