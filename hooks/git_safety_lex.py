#!/usr/bin/env python3
"""Shell lexer helpers for hooks/git_safety_shell.py."""
from __future__ import annotations

import os

MULTI_OPS = (
    "<<<", "<<-", "&>>", ";;&",
    "&&", "||", "|&", ">>", "<<", "<&", ">&", "<>", ">|", "&>", ";;", ";&",
)
ANSIC_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", "'": "'", '"': '"'}


def read_ansic(text: str, pos: int) -> tuple[str, int]:
    """Read $'...' starting after $' and return (decoded_text, next_pos)."""
    out, j, n = [], pos, len(text)
    while j < n and text[j] != "'":
        if text[j] == "\\" and j + 1 < n:
            out.append(ANSIC_ESCAPES.get(text[j + 1], text[j + 1]))
            j += 2
        else:
            out.append(text[j])
            j += 1
    return "".join(out), (j + 1 if j < n else n)


def _scan_backtick(text: str, pos: int) -> tuple[str, int]:
    """Scan from inside `...` at pos to closing `; return (body, next_pos)."""
    j, n = pos, len(text)
    while j < n and text[j] != "`":
        j += 2 if text[j] == "\\" and j + 1 < n else 1
    return text[pos:j], (j + 1 if j < n else n)


def _read_dquote(text: str, pos: int, subs: list[str] | None = None) -> tuple[str, int]:
    """Read double-quoted text after opening \"; collect subshells if subs is given."""
    out, j, n = [], pos, len(text)
    while j < n and text[j] != '"':
        if text.startswith("\\\n", j):
            j += 2
        elif text[j] == "\\" and j + 1 < n:
            c = text[j + 1]
            out.append(c if c in '"\\$`\n' else text[j : j + 2])
            j += 2
        elif text.startswith("$(", j):
            body, nxt = _scan_paren(text, j + 2)
            if subs is not None:
                subs.append(body)
            out.append(text[j:nxt])
            j = nxt
        elif text[j] == "`":
            body, nxt = _scan_backtick(text, j + 1)
            if subs is not None:
                subs.append(body)
            out.append(text[j:nxt])
            j = nxt
        else:
            out.append(text[j])
            j += 1
    return "".join(out), (j + 1 if j < n else n)


def _scan_paren(text: str, pos: int) -> tuple[str, int]:
    """Scan from inside $( / <( / >( at pos to its matching ); return (body, next_pos)."""
    j, n, depth = pos, len(text), 1
    while j < n and depth > 0:
        c = text[j]
        if c == "\\" and j + 1 < n:
            j += 2
        elif text.startswith("$'", j):
            _, j = read_ansic(text, j + 2)
        elif c == "'":
            end = text.find("'", j + 1)
            j = n if end == -1 else end + 1
        elif c == '"':
            _, j = _read_dquote(text, j + 1)
        elif c == "`":
            _, j = _scan_backtick(text, j + 1)
        elif text.startswith("$(", j):
            depth += 1
            j += 2
        elif c in ("(", ")"):
            depth += 1 if c == "(" else -1
            j += 1
        else:
            j += 1
    return text[pos : (j - 1 if depth == 0 else n)], j


def tokenize_shell(text: str) -> list[tuple[str, bool, list[str]]]:
    """Lex shell text into (token, is_operator, subshells) tuples."""
    tokens, buf, subs = [], [], []
    in_word, unquoted_digits, i, n = False, True, 0, len(text)

    def flush() -> None:
        nonlocal in_word, unquoted_digits
        if in_word:
            tokens.append(("".join(buf), False, list(subs)))
            buf.clear()
            subs.clear()
            in_word, unquoted_digits = False, True

    while i < n:
        ch = text[i]
        if text.startswith("\\\n", i):
            i += 2
        elif ch in " \t\r":
            flush()
            i += 1
        elif ch == "\n":
            flush()
            tokens.append(("\n", True, []))
            i += 1
        elif text.startswith(("<(", ">("), i):
            body, nxt = _scan_paren(text, i + 2)
            subs.append(body)
            buf.append(text[i:nxt])
            in_word, unquoted_digits, i = True, False, nxt
        elif ch in ";|&()<>":
            if in_word and ch in "<>" and unquoted_digits:
                buf.clear()
                in_word = False
            else:
                flush()
            op = next((o for o in MULTI_OPS if text.startswith(o, i)), ch)
            tokens.append((op, True, []))
            i += len(op)
        elif not in_word and ch == "~":
            j = i + 1
            while j < n and text[j] not in " \t\r\n;|&()<>\"'\\$/":
                j += 1
            exp = os.path.expanduser(text[i:j]) if (j == n or text[j] in " \t\r\n;|&()<>/") else text[i:j]
            buf.append(exp if not exp.startswith("~") else text[i:j])
            in_word, unquoted_digits, i = True, False, j
        elif text.startswith("$'", i):
            s, i = read_ansic(text, i + 2)
            buf.append(s)
            in_word, unquoted_digits = True, False
        elif ch == "'":
            end = text.find("'", i + 1)
            buf.append(text[i + 1 :] if end == -1 else text[i + 1 : end])
            in_word, unquoted_digits = True, False
            i = n if end == -1 else end + 1
        elif ch == '"':
            s, i = _read_dquote(text, i + 1, subs)
            buf.append(s)
            in_word, unquoted_digits = True, False
        elif text.startswith("$(", i):
            body, i = _scan_paren(text, i + 2)
            subs.append(body)
            buf.append(f"$({body})")
            in_word, unquoted_digits = True, False
        elif ch == "`":
            body, i = _scan_backtick(text, i + 1)
            subs.append(body)
            buf.append(f"`{body}`")
            in_word, unquoted_digits = True, False
        elif ch == "\\" and i + 1 < n:
            buf.append(text[i + 1])
            in_word, unquoted_digits, i = True, False, i + 2
        else:
            if not ch.isdigit():
                unquoted_digits = False
            buf.append(ch)
            in_word, i = True, i + 1
    flush()
    return tokens
