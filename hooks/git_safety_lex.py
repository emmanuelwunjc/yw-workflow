#!/usr/bin/env python3
"""Shell lexer helpers for hooks/git_safety_shell.py."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from git_safety_case import ASSIGN_PREFIX, CaseStack  # noqa: E402

MULTI_OPS = (
    "<<<", "<<-", "&>>", ";;&",
    "&&", "||", "|&", ">>", "<<", "<&", ">&", "<>", ">|", "&>", ";;", ";&",
)
ANSIC_ESCAPES = {
    "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f",
    "n": "\n", "r": "\r", "t": "\t", "v": "\v", "\\": "\\",
    "'": "'", '"': '"', "?": "?",
}
HEXDIGITS = frozenset("0123456789abcdefABCDEF")
OCTDIGITS = frozenset("01234567")


def _safe_chr(cp: int) -> str:
    """Return chr(cp) when valid Unicode scalar, else U+FFFD."""
    return chr(cp) if (0 <= cp <= 0x10FFFF and not (0xD800 <= cp <= 0xDFFF)) else "\ufffd"


def read_ansic(text: str, pos: int) -> tuple[str, int]:
    """Read $'...' starting after $' and return (decoded_text, next_pos)."""
    out, j, n, nul_seen = [], pos, len(text), False
    while j < n and text[j] != "'":
        if text[j] == "\\" and j + 1 < n:
            esc = text[j + 1]
            if esc in ANSIC_ESCAPES:
                piece, j = ANSIC_ESCAPES[esc], j + 2
            elif esc in OCTDIGITS:
                k = j + 1
                while k < min(n, j + 4) and text[k] in OCTDIGITS:
                    k += 1
                piece, j = chr(int(text[j + 1 : k], 8) & 0xFF), k
            elif esc in ("x", "u", "U"):
                limit = 2 if esc == "x" else (4 if esc == "u" else 8)
                k = j + 2
                while k < min(n, j + 2 + limit) and text[k] in HEXDIGITS:
                    k += 1
                if k > j + 2:
                    piece, j = _safe_chr(int(text[j + 2 : k], 16)), k
                else:
                    piece, j = text[j : j + 2], j + 2
            elif esc == "c" and j + 2 < n and text[j + 2] != "'":
                if text[j + 2 : j + 4] == "\\\\":
                    piece, j = "\x1c", j + 4
                elif text[j + 2 : j + 4] == "\\'":
                    piece, j = "\x1c'", j + 4
                else:
                    ch = text[j + 2]
                    if ch == "?":
                        piece = "\x7f"
                    elif ord(ch) < 128:
                        piece = chr(ord(ch) & 0x1F)
                    else:
                        piece = ch
                    j += 3
            else:
                piece, j = text[j : j + 2], j + 2
        else:
            piece, j = text[j], j + 1
        if not nul_seen:
            if "\x00" in piece:
                out.append(piece.split("\x00", 1)[0])
                nul_seen = True
            else:
                out.append(piece)
    return "".join(out), (j + 1 if j < n else n)


def _scan_backtick(text: str, pos: int, in_dquote: bool = False) -> tuple[str, int]:
    """Scan from inside `...` at pos to closing `; return (unescaped_body, next_pos)."""
    out, j, n = [], pos, len(text)
    unesc = '$`\\"' if in_dquote else "$`\\"
    while j < n and text[j] != "`":
        if text[j] == "\\" and j + 1 < n:
            nxt = text[j + 1]
            if nxt in unesc:
                out.append(nxt)
            elif nxt != "\n":
                out.append(text[j : j + 2])
            j += 2
        else:
            out.append(text[j])
            j += 1
    return "".join(out), (j + 1 if j < n else n)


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
            body, nxt = _scan_backtick(text, j + 1, in_dquote=True)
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
    j, n, st = pos, len(text), CaseStack("cmd")
    wbuf, wquoted, last_raw = [], False, ""

    def flush() -> None:
        nonlocal wquoted
        if wbuf or wquoted:
            st.on_word("".join(wbuf), wquoted)
            wbuf.clear()
            wquoted = False

    while j < n:
        c = text[j]
        if text.startswith("\\\n", j):
            j += 2
        elif c == "\\" and j + 1 < n:
            wquoted, last_raw = True, ""
            j += 2
        elif text.startswith("$'", j):
            _, j = read_ansic(text, j + 2)
            wquoted, last_raw = True, ""
        elif c == "'":
            end = text.find("'", j + 1)
            j = n if end == -1 else end + 1
            wquoted, last_raw = True, ""
        elif c == '"':
            _, j = _read_dquote(text, j + 1)
            wquoted, last_raw = True, ""
        elif c == "`":
            _, j = _scan_backtick(text, j + 1)
            wquoted, last_raw = True, ""
        elif c == "#" and not wbuf and not wquoted:
            while j < n and text[j] != "\n":
                j += 1
            last_raw = ""
        elif text.startswith(("$(", "<(", ">("), j):
            assign_pfx = not wquoted and bool(ASSIGN_PREFIX.match("".join(wbuf)))
            flush()
            st.push_cmd(assign_pfx)
            last_raw = ""
            j += 2
        elif c == "(":
            extglob = len(last_raw) == 1 and last_raw in "@?*+!"
            flush()
            st.on_open_paren(extglob)
            last_raw = ""
            j += 1
        elif c == ")":
            flush()
            last_raw = ""
            if st.on_close_paren(0):
                return text[pos:j], j + 1
            j += 1
        elif c in " \t\r":
            flush()
            last_raw = ""
            j += 1
        elif c in ";|&\n":
            flush()
            op = next((o for o in MULTI_OPS if text.startswith(o, j)), c)
            st.on_op(op)
            last_raw = ""
            j += len(op)
        elif c in "<>":
            flush()
            last_raw = ""
            j += 1
        else:
            wbuf.append(c)
            last_raw = c
            j += 1
    return text[pos:n], n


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
