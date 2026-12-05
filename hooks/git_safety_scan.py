#!/usr/bin/env python3
"""Heredoc stripping and complex-syntax fail-closed scanner for git_safety_parser."""
from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from git_safety_lex import (  # noqa: E402
    ComplexShellSyntaxError, advance_logical, logical_prefix,
    read_ansic, scan_backtick, scan_paren,
)

COMPLEX_SUB_WORDS = frozenset({"case", "for", "select", "coproc", "function"})


def _parse_heredoc_delim(text: str, pos: int) -> tuple[str, bool, bool, int]:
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


def _scan_param(text: str, j: int, inside_sub: bool) -> tuple[int, str | None]:
    """Scan ${...} starting after ${; return (end_pos, complex_reason_or_none)."""
    n, depth, reason = len(text), 1, None
    while j < n:
        if text.startswith("\\\n", j):
            j += 2
            continue
        ch = text[j]
        if ch == "}":
            depth -= 1
            j += 1
            if depth == 0:
                return j, reason
        elif ch in "\\'\"`{" or logical_prefix(text, j, 2) in ("$(", "${", "$'"):
            reason = reason or "complex parameter expansion"
            if ch == "\\":
                j += 2 if j + 1 < n else 1
            elif ch == "'":
                end = text.find("'", j + 1)
                if end == -1:
                    return n, "unterminated single quote"
                j = end + 1
            elif ch == '"':
                j += 1
                while j < n and text[j] != '"':
                    j += 2 if (text.startswith("\\\n", j) or (text[j] == "\\" and j + 1 < n)) else 1
                if j >= n:
                    return n, "unterminated double quote"
                j += 1
            elif ch == "`":
                _, j, closed, _ = scan_backtick(text, j + 1, False)
                if not closed:
                    return n, "unterminated backtick"
            elif logical_prefix(text, j, 2) == "$(":
                try:
                    _, j = scan_paren(text, advance_logical(text, j, 2))
                except ComplexShellSyntaxError:
                    return n, reason
            elif logical_prefix(text, j, 2) == "$'":
                _, j, _ = read_ansic(text, advance_logical(text, j, 2))
            else:
                depth += 1
                j = advance_logical(text, j, 2) if logical_prefix(text, j, 2) == "${" else j + 1
        else:
            if inside_sub and ch in "()":
                reason = reason or "parenthesis in parameter expansion inside substitution"
            j += 1
    return n, (reason or "unterminated parameter expansion")


def scan_and_strip(
    text: str, initial_frame: str = "top", in_backtick: bool = False,
) -> tuple[str, str | None, str, bool]:
    """Strip safe heredocs/comments and flag complex or malformed shell syntax."""
    out, unsafe_parts, frames, pending = [], [], [[initial_frame, 0]], []
    wbuf, wquoted = [], False
    complex_reason, has_ansic, has_complex_sub = None, False, False
    i, n = 0, len(text)

    def note(reason: str, sub_complex: bool = True) -> None:
        nonlocal complex_reason, has_complex_sub
        complex_reason = complex_reason or reason
        if sub_complex:
            has_complex_sub = True

    def in_sub() -> bool:
        return any(f[0] == "sub" for f in frames)

    def flush_word() -> None:
        nonlocal wquoted
        if frames[-1][0] == "sub" and wbuf and not wquoted and "".join(wbuf) in COMPLEX_SUB_WORDS:
            note(f"'{''.join(wbuf)}' inside substitution")
        wbuf.clear()
        wquoted = False

    def scan_expansion(pos: int, p3: str, in_dq: bool) -> int | None:
        nonlocal wquoted
        if p3 == "$((":
            note("arithmetic expansion '$((...))'")
            out.append("$((")
            return advance_logical(text, pos, 3)
        if p3.startswith("$["):
            note("arithmetic expansion '$[...]'")
            out.append("$[")
            return advance_logical(text, pos, 2)
        if p3.startswith("$("):
            if not in_dq:
                flush_word()
            out.append("$(")
            frames.append(["sub", 0])
            wquoted = False
            return advance_logical(text, pos, 2)
        if p3.startswith("${"):
            end, preason = _scan_param(text, advance_logical(text, pos, 2), in_sub())
            if preason:
                note(preason, sub_complex=in_sub() or "sub" in preason)
            out.append(text[pos:end])
            wquoted = wquoted or (not in_dq)
            return end
        if text[pos] == "`":
            if in_sub():
                note("nested backtick inside substitution")
            bt_body, nxt, closed, had_esc = scan_backtick(text, pos + 1, in_dquote=in_dq)
            if not closed:
                note("unterminated backtick")
            elif had_esc:
                note("escaped backtick inside backtick substitution")
            elif not in_sub():
                _, bt_reason, _, bt_ansic = scan_and_strip(bt_body, "sub", in_backtick=True)
                if bt_reason:
                    note(bt_reason)
                if bt_ansic:
                    note("ANSI-C string inside backtick substitution")
            out.append(text[pos:nxt])
            wquoted = wquoted or (not in_dq)
            return nxt
        return None

    while i < n:
        ctx, ch = frames[-1][0], text[i]
        if text.startswith("\\\n", i):
            i += 2
            continue
        if ch == "\\" and i + 1 < n:
            out.append(text[i : i + 2])
            wquoted = wquoted or (ctx != "dquote")
            i += 2
            continue
        p3 = logical_prefix(text, i, 3)
        nxt = scan_expansion(i, p3, ctx == "dquote")
        if nxt is not None:
            i = nxt
        elif ctx == "dquote":
            out.append(ch)
            if ch == '"':
                frames.pop()
                wquoted = True
            i += 1
        elif p3.startswith("$'"):
            if ctx == "sub":
                note("ANSI-C string inside substitution")
            has_ansic = True
            _, end, closed = read_ansic(text, advance_logical(text, i, 2))
            if not closed:
                note("unterminated ANSI-C string", sub_complex=(ctx == "sub"))
            out.append(text[i:end])
            wquoted, i = True, end
        elif ch == "'":
            end = text.find("'", i + 1)
            if end == -1:
                note("unterminated single quote", sub_complex=(ctx == "sub"))
                out.append(text[i:])
                i = n
            else:
                out.append(text[i : end + 1])
                wquoted, i = True, end + 1
        elif ch == '"':
            out.append('"')
            wquoted = True
            frames.append(["dquote", 0])
            i += 1
        elif p3.startswith(("<(", ">(")):
            flush_word()
            out.append(p3[:2])
            frames.append(["sub", 0])
            wquoted = False
            i = advance_logical(text, i, 2)
        elif p3.startswith("(("):
            flush_word()
            note("arithmetic construct '(('")
            out.append("((")
            i = advance_logical(text, i, 2)
        elif ch == "(":
            flush_word()
            out.append("(")
            if ctx == "sub":
                frames[-1][1] += 1
            i += 1
        elif ch == ")":
            flush_word()
            if ctx == "sub" and pending:
                note("heredoc before ')' inside substitution")
            out.append(")")
            if ctx == "sub":
                if frames[-1][1] > 0:
                    frames[-1][1] -= 1
                elif len(frames) > 1:
                    frames.pop()
                    wquoted = frames[-1][0] == "sub"
                else:
                    note("unbalanced ')' inside substitution")
            i += 1
        elif ch == "#" and not wbuf and not wquoted:
            while i < n and text[i] != "\n":
                i += 1
        elif p3.startswith("<<") and not p3.startswith("<<<"):
            flush_word()
            if in_backtick:
                note("heredoc inside backtick substitution")
            j = advance_logical(text, i, 2)
            strip_tabs = logical_prefix(text, j, 1) == "-"
            j = advance_logical(text, j, 1) if strip_tabs else j
            while j < n and (text[j] in " \t" or text.startswith("\\\n", j)):
                j += 2 if text.startswith("\\\n", j) else 1
            tag, quoted_delim, bad_delim, j = _parse_heredoc_delim(text, j)
            if bad_delim:
                note("complex heredoc delimiter", sub_complex=(ctx == "sub"))
            pending.append((tag, strip_tabs, quoted_delim)) if tag else (note("malformed heredoc inside substitution") if ctx == "sub" else None)
            out.append("< /dev/null" if tag else "<<")
            i = j
        elif ch == "\n":
            flush_word()
            out.append("\n")
            i += 1
            while pending and i < n:
                tag, strip_tabs, quoted_delim = pending.pop(0)
                body, found = [], False
                while i < n:
                    nl = text.find("\n", i)
                    line = text[i:] if nl == -1 else text[i:nl]
                    i = n if nl == -1 else nl + 1
                    if (line.rstrip("\r").lstrip("\t") if strip_tabs else line.rstrip("\r")) == tag:
                        found = True
                        break
                    body.append(line)
                if not found:
                    note("unterminated heredoc")
                    unsafe_parts.extend(body)
                elif not quoted_delim and any("$(" in ln or "`" in ln for ln in body):
                    note("command substitution inside unquoted heredoc")
                    unsafe_parts.extend(body)
        elif ch in " \t\r;|&<>":
            flush_word()
            out.append(ch)
            i += 1
        else:
            out.append(ch)
            wbuf.append(ch)
            i += 1

    flush_word()
    if pending:
        note("unterminated heredoc")
    if len(frames) > 1 or frames[0][1] > 0:
        note("unterminated substitution" if frames[-1][0] == "sub" else "unterminated double quote",
             sub_complex=in_sub())
    cleaned = "".join(out)
    git_check = cleaned + ("\n" + "\n".join(unsafe_parts) if unsafe_parts else "")
    return cleaned, complex_reason, git_check, (has_ansic and has_complex_sub)
