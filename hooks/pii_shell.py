#!/usr/bin/env python3
"""Shell text readers for hooks/pii-env-guard.py and hooks/pii_home.py.

Drop heredoc bodies, read one shell word, and split a command into its parts.
They read quotes, so a separator inside quoted text splits nothing.
"""
import re

SHELL_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _has_balanced_arith_close(line, start, allow_bitwise=False):
    """True when line[start:] closes an arithmetic expression with balanced ))."""
    depth = 0
    in_single = False
    in_double = False
    k = start
    n = len(line)
    while k < n:
        ch = line[k]
        if in_single:
            if ch == "'":
                in_single = False
            k += 1
            continue
        if in_double:
            if ch == "\\" and k + 1 < n:
                k += 2
                continue
            if ch == '"':
                in_double = False
            k += 1
            continue
        if ch == "\\" and k + 1 < n:
            k += 2
            continue
        if ch == "'":
            in_single = True
            k += 1
            continue
        if ch == '"':
            in_double = True
            k += 1
            continue
        if ch == "#" and (k == 0 or line[k - 1] in " \t;|&("):
            return False
        if ch == "(":
            depth += 1
            k += 1
            continue
        if ch == ")":
            if depth > 0:
                depth -= 1
                k += 1
                continue
            return line[k:k + 2] == "))"
        if depth == 0 and (ch == ";" or (not allow_bitwise and ch in ("&", "|"))):
            return False
        k += 1
    return False


def _find_unquoted_heredocs(line):
    """Return list of (delimiter, strip_tabs) for heredoc operators outside quotes."""
    found = []
    in_single = False
    in_double = False
    arith_frames = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if in_single:
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "#" and (i == 0 or line[i - 1] in " \t;|&("):
            break
        if arith_frames:
            if line[i:i + 3] == "$((" and _has_balanced_arith_close(line, i + 3, allow_bitwise=True):
                arith_frames.append(0)
                i += 3
                continue
            if ch == "(":
                arith_frames[-1] += 1
                i += 1
                continue
            if ch == ")":
                if arith_frames[-1] > 0:
                    arith_frames[-1] -= 1
                    i += 1
                    continue
                if line[i:i + 2] == "))":
                    arith_frames.pop()
                    i += 2
                    continue
            i += 1
            continue
        if line[i:i + 3] == "$((" and _has_balanced_arith_close(line, i + 3, allow_bitwise=True):
            arith_frames.append(0)
            i += 3
            continue
        if line[i:i + 2] == "((" and _has_balanced_arith_close(line, i + 2, allow_bitwise=False):
            arith_frames.append(0)
            i += 2
            continue
        if ch == "<" and i + 1 < n and line[i + 1] == "<":
            if i + 2 < n and line[i + 2] == "<":
                i += 3
                continue
            j = i + 2
            strip_tabs = False
            if j < n and line[j] == "-":
                strip_tabs = True
                j += 1
            while j < n and line[j] in " \t":
                j += 1
            if j < n and line[j] != "#":
                delim, next_i = _read_shell_word(line, j)
                if delim or next_i > j:
                    found.append((delim, strip_tabs))
                    i = next_i
                    continue
            i = j
            continue
        i += 1
    return found


def _shell_lines_without_heredocs(command):
    """Return (shell_text, has_heredoc) with heredoc bodies omitted."""
    out = []
    pending_delims = []
    has_heredoc = False
    buf = ""
    for line in command.splitlines():
        if pending_delims:
            delim, strip_tabs = pending_delims[0]
            candidate = line.lstrip("\t") if strip_tabs else line
            if candidate == delim:
                pending_delims.pop(0)
            continue
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        logical = buf + line
        buf = ""
        out.append(logical)
        heredocs = _find_unquoted_heredocs(logical)
        if heredocs:
            has_heredoc = True
            pending_delims.extend(heredocs)
    if buf:
        out.append(buf)
        if _find_unquoted_heredocs(buf):
            has_heredoc = True
    return "\n".join(out), has_heredoc


def _read_shell_word_info(text, i):
    """Read one shell word starting at i; return (word, next_i, has_quote, assign_unquoted)."""
    n = len(text)
    while i < n and text[i] in " \t":
        i += 1
    chars = []
    has_quote = False
    seen_eq = False
    quote_before_eq = False
    while i < n:
        ch = text[i]
        if ch in " \t\r\n;|&<>()":
            break
        if ch == "'":
            has_quote = True
            if not seen_eq:
                quote_before_eq = True
            i += 1
            while i < n and text[i] != "'":
                chars.append(text[i])
                i += 1
            if i < n:
                i += 1
        elif ch == '"':
            has_quote = True
            if not seen_eq:
                quote_before_eq = True
            i += 1
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n and text[i + 1] in '$`"\\':
                    i += 1
                chars.append(text[i])
                i += 1
            if i < n:
                i += 1
        elif ch == "\\" and i + 1 < n:
            has_quote = True
            if not seen_eq:
                quote_before_eq = True
            chars.append(text[i + 1])
            i += 2
        else:
            if ch == "=":
                seen_eq = True
            chars.append(ch)
            i += 1
    word = "".join(chars)
    assign_unquoted = seen_eq and not quote_before_eq and bool(SHELL_ASSIGNMENT_RE.match(word))
    return word, i, has_quote, assign_unquoted


def _read_shell_word(text, i):
    """Read one shell word (unquoted or quoted) starting at i; return (word, next_i)."""
    word, next_i, _, _ = _read_shell_word_info(text, i)
    return word, next_i


def _split_pipelines(shell_text, split_commands=False):
    """Split shell_text on unquoted ;, &&, ||, &, and newlines (plus pipes/subshells if split_commands)."""
    pipes = []
    buf = []
    in_single = False
    in_double = False
    i = 0
    n = len(shell_text)
    while i < n:
        ch = shell_text[i]
        if in_single:
            buf.append(ch)
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\" and i + 1 < n:
                buf.append(shell_text[i:i + 2])
                i += 2
                continue
            buf.append(ch)
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            buf.append(shell_text[i:i + 2])
            i += 2
            continue
        if ch == "'":
            in_single = True
            buf.append(ch)
            i += 1
            continue
        if ch == '"':
            in_double = True
            buf.append(ch)
            i += 1
            continue
        if ch == "#" and (i == 0 or shell_text[i - 1] in " \t\n;|&("):
            nl = shell_text.find("\n", i)
            if nl == -1:
                break
            i = nl
            continue
        if shell_text[i:i + 2] in ("&&", "||"):
            pipes.append("".join(buf))
            buf = []
            i += 2
            continue
        if split_commands and shell_text[i:i + 2] == "|&":
            pipes.append("".join(buf))
            buf = []
            i += 2
            continue
        if split_commands and ch == "|" and not (i > 0 and shell_text[i - 1] == ">"):
            pipes.append("".join(buf))
            buf = []
            i += 1
            continue
        if split_commands and ch == "(" and not (i > 0 and shell_text[i - 1] == "="):
            pipes.append("".join(buf))
            buf = []
            i += 1
            continue
        if (
            ch == "&"
            and not (i + 1 < n and shell_text[i + 1] == ">")
            and not (i > 0 and shell_text[i - 1] in (">", "<", "|"))
        ):
            pipes.append("".join(buf))
            buf = []
            i += 1
            continue
        if ch in (";", "\n"):
            pipes.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        pipes.append("".join(buf))
    return pipes
