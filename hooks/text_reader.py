#!/usr/bin/env python3
"""Shared Markdown text reader for guard checks."""
import re

_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_HEADING_RE = re.compile(r" {0,3}#{1,6}(\s|$)")
_START_RE = re.compile(r"[ \t]*(?:(?:>|[-*+]|\d+[.)])[ \t]+(?:\[[ xX]\][ \t]+)?)*<!--")
_BLOCK_PREFIX_RE = re.compile(r" {0,3}(?:>[ \t]{0,4}|(?:[-*+]|\d{1,9}[.)])[ \t]{1,4})*")


def _fence_open(line: str):
    """Return (mark, length) when a row starts a fence, else None."""
    m = _FENCE_RE.match(line)
    if not m:
        return None
    marks = m.group(1)
    if marks[0] == "`" and "`" in line[m.end():]:
        return None
    return marks[0], len(marks)


def _fence_close(line: str, fch: str, flen: int) -> bool:
    """Return True when a row closes the active fence."""
    m = _FENCE_RE.match(line)
    if not m:
        return False
    marks = m.group(1)
    return marks[0] == fch and len(marks) >= flen and line[m.end():].strip(" \t") == ""


def _code_span_end(line: str, i: int) -> int:
    """Return end index of an inline span starting at i, or end of the mark run."""
    n = len(line)
    j = i
    while j < n and line[j] == "`":
        j += 1
    ticks = j - i
    needle = "`" * ticks
    k = j
    while k < n:
        pos = line.find(needle, k)
        if pos == -1:
            return j
        end = pos + ticks
        while end < n and line[end] == "`":
            end += 1
        if end - pos == ticks:
            return end
        k = end
    return j


def _scan_later_stops(rows: list[str]) -> tuple[list[int], list[int], list[int]]:
    """Precompute next closing, blank, and heading row indices for each row."""
    count = len(rows)
    next_close = [count] * count
    next_blank = [count] * count
    next_heading = [count] * count
    close_i = blank_i = heading_i = count
    for idx in range(count - 1, -1, -1):
        next_close[idx] = close_i
        next_blank[idx] = blank_i
        next_heading[idx] = heading_i
        row = rows[idx]
        if "-->" in row:
            close_i = idx
        if not row.strip():
            blank_i = idx
        if _HEADING_RE.match(row):
            heading_i = idx
    return next_close, next_blank, next_heading


def _closes_later(rows: list[str], idx: int, stops: tuple[list[int], list[int], list[int]]) -> bool:
    """Return True when a later row closes a block before a stopping row."""
    next_close, next_blank, next_heading = stops
    nc = next_close[idx]
    if nc >= len(rows) or nc >= next_heading[idx]:
        return False
    return bool(_START_RE.match(rows[idx])) or nc < next_blank[idx]


def strip_html_comments_on_row(line: str, in_comment: bool, later: bool = False):
    """Strip HTML comments on one row; return (kept_text, in_comment, had_change)."""
    out, i, n, had = [], 0, len(line), in_comment
    last_close = line.rfind("-->")
    block_end = _BLOCK_PREFIX_RE.match(line).end()
    while i < n:
        if in_comment:
            end = line.find("-->", i) if i <= last_close else -1
            if end == -1:
                return "".join(out), True, True
            in_comment, i = False, end + 3
            continue
        ch = line[i]
        if ch == "\\" and i + 1 < n and line[i + 1] in "\\`<":
            out.append(line[i : i + 2])
            i += 2
            continue
        if ch == "`":
            stop = _code_span_end(line, i)
            out.append(line[i:stop])
            i = stop
            continue
        if line.startswith("<!--", i):
            end = line.find("-->", i + 2) if i + 2 <= last_close else -1
            if end != -1:
                had, i = True, end + 3
            elif later or i == block_end:
                return "".join(out), True, True
            else:
                out.append("<!--")
                i += 4
            continue
        out.append(ch)
        i += 1
    return "".join(out), in_comment, had


def strip_html_comments_and_fences(text: str) -> str:
    """Strip comments and fenced code blocks per the Markdown spec.

    Shared text-reader rules (size exemptions, doc limits, issue atomicity):
    - A row ends at LF, CRLF, or a lone CR, and at no other character.
      Returned rows are joined by LF, so callers split on "\\n".
    - A fence starts with three or more backticks or tildes after 0 to 3
      spaces. A row of backticks with one more backtick after them starts no
      fence.
    - A fence ends at a row with the same mark, of the same or greater length,
      after 0 to 3 spaces, with only spaces or tabs after it.
    - A comment mark in a fence is text. A fence mark in a comment is text.
    - The reader checks for a fence again after removing HTML comments on a row.
    - Reading the returned text again follows the same rules.
    """
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    rows = raw.split("\n")
    stops = _scan_later_stops(rows)
    out = []
    in_fence, fch, flen = False, "", 0
    in_comment, prefix = False, ""
    for idx, line in enumerate(rows):
        if in_fence:
            if _fence_close(line, fch, flen):
                in_fence = False
            continue
        if not in_comment:
            opened = _fence_open(line)
            if opened is not None:
                in_fence, (fch, flen) = True, opened
                continue
        later = _closes_later(rows, idx, stops)
        part, in_comment, had = strip_html_comments_on_row(line, in_comment, later)
        if in_comment:
            prefix += part
            continue
        row, prefix = prefix + part, ""
        if had:
            while not in_comment:
                row, in_comment, changed = strip_html_comments_on_row(row, False, later)
                if not changed:
                    break
            if in_comment:
                prefix = row
                continue
            if not row:
                continue
            opened = _fence_open(row)
            if opened is not None:
                in_fence, (fch, flen) = True, opened
                continue
        out.append(row)
    if in_comment and prefix:
        while True:
            prefix, _, changed = strip_html_comments_on_row(prefix, False)
            if not changed:
                break
        if prefix and _fence_open(prefix) is None:
            out.append(prefix)
    return "\n".join(out)
