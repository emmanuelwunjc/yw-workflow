#!/usr/bin/env python3
"""Shell lexer helpers for hooks/git_safety_shell.py."""
from __future__ import annotations

import os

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


class ComplexShellSyntaxError(ValueError):
    """Raised when shell syntax is too complex or malformed to parse safely."""


def logical_prefix(text: str, i: int, k: int = 3) -> str:
    """Return up to k logical chars starting at i, skipping backslash-newline continuations."""
    out, n = [], len(text)
    while i < n and len(out) < k:
        if text.startswith("\\\n", i):
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def advance_logical(text: str, i: int, count: int) -> int:
    """Advance count logical chars from i, skipping backslash-newline continuations."""
    n = len(text)
    while i < n and count > 0:
        if text.startswith("\\\n", i):
            i += 2
        else:
            i += 1
            count -= 1
    return i


def _safe_chr(cp: int) -> str:
    """Return chr(cp) when valid Unicode scalar, else U+FFFD."""
    return chr(cp) if (0 <= cp <= 0x10FFFF and not (0xD800 <= cp <= 0xDFFF)) else "\ufffd"


def read_ansic(text: str, pos: int) -> tuple[str, int, bool]:
    """Read $'...' starting after $' and return (decoded_text, next_pos, closed)."""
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
    closed = j < n
    return "".join(out), (j + 1 if closed else n), closed


def scan_backtick(text: str, pos: int, in_dquote: bool = False) -> tuple[str, int, bool, bool]:
    """Scan inside `...` from pos; return (body, next_pos, closed, had_escaped_backtick)."""
    out, j, n, had_esc = [], pos, len(text), False
    unesc = '$`\\"' if in_dquote else "$`\\"
    while j < n and text[j] != "`":
        if text[j] == "\\" and j + 1 < n:
            nxt = text[j + 1]
            if nxt == "`":
                had_esc = True
                out.append("`")
            elif nxt in unesc:
                out.append(nxt)
            elif nxt != "\n":
                out.append(text[j : j + 2])
            j += 2
        else:
            out.append(text[j])
            j += 1
    closed = j < n
    return "".join(out), (j + 1 if closed else n), closed, had_esc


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
            body, nxt = scan_paren(text, j + 2)
            if subs is not None:
                subs.append(body)
            out.append(text[j:nxt])
            j = nxt
        elif text[j] == "`":
            body, nxt, closed, had_esc = scan_backtick(text, j + 1, in_dquote=True)
            if not closed:
                raise ComplexShellSyntaxError("unterminated backtick")
            if had_esc:
                raise ComplexShellSyntaxError("escaped backtick inside backtick substitution")
            if subs is not None:
                subs.append(body)
            out.append(text[j:nxt])
            j = nxt
        else:
            out.append(text[j])
            j += 1
    if j >= n:
        raise ComplexShellSyntaxError("unterminated double quote")
    return "".join(out), j + 1


def scan_paren(text: str, pos: int) -> tuple[str, int]:
    """Scan balanced substitution starting after $( / <( / >( at pos."""
    j, n, depth, word_start = pos, len(text), 1, True
    while j < n:
        c = text[j]
        if text.startswith("\\\n", j):
            j += 2
        elif c == "\\" and j + 1 < n:
            word_start = False
            j += 2
        elif text.startswith("$'", j):
            _, j, closed = read_ansic(text, j + 2)
            if not closed:
                raise ComplexShellSyntaxError("unterminated ANSI-C string")
            word_start = False
        elif c == "'":
            end = text.find("'", j + 1)
            if end == -1:
                raise ComplexShellSyntaxError("unterminated single quote")
            j, word_start = end + 1, False
        elif c == '"':
            _, j = _read_dquote(text, j + 1)
            word_start = False
        elif c == "`":
            _, j, closed, had_esc = scan_backtick(text, j + 1)
            if not closed:
                raise ComplexShellSyntaxError("unterminated backtick")
            if had_esc:
                raise ComplexShellSyntaxError("escaped backtick inside backtick substitution")
            word_start = False
        elif c == "#" and word_start:
            while j < n and text[j] != "\n":
                j += 1
            word_start = True
        elif text.startswith(("$(", "<(", ">("), j):
            depth += 1
            word_start = True
            j += 2
        elif c == "(":
            depth += 1
            word_start = True
            j += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return text[pos:j], j + 1
            word_start = False
            j += 1
        elif c in " \t\r\n;|&<>":
            word_start = True
            j += 1
        else:
            word_start = False
            j += 1
    raise ComplexShellSyntaxError("unterminated substitution")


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
            body, nxt = scan_paren(text, i + 2)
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
            s, i, closed = read_ansic(text, i + 2)
            if not closed:
                raise ComplexShellSyntaxError("unterminated ANSI-C string")
            buf.append(s)
            in_word, unquoted_digits = True, False
        elif ch == "'":
            end = text.find("'", i + 1)
            if end == -1:
                raise ComplexShellSyntaxError("unterminated single quote")
            buf.append(text[i + 1 : end])
            in_word, unquoted_digits, i = True, False, end + 1
        elif ch == '"':
            s, i = _read_dquote(text, i + 1, subs)
            buf.append(s)
            in_word, unquoted_digits = True, False
        elif text.startswith("$(", i):
            body, i = scan_paren(text, i + 2)
            subs.append(body)
            buf.append(f"$({body})")
            in_word, unquoted_digits = True, False
        elif ch == "`":
            body, i, closed, had_esc = scan_backtick(text, i + 1)
            if not closed:
                raise ComplexShellSyntaxError("unterminated backtick")
            if had_esc:
                raise ComplexShellSyntaxError("escaped backtick inside backtick substitution")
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
