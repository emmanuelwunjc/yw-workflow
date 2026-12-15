#!/usr/bin/env python3
"""Read-only health checks for one bot's MEMORY.md.

run_checks() takes the text that the audit already read once and returns:

  bytes, byte_status   UTF-8 size: ok <= 16000 < warn < 24000 <= hard
  near_duplicates      bullet pairs whose word sets overlap by 0.72 or more
  expired_temp         [TEMP:YYYY-MM-DD] bullets dated before today
  staged_candidates    [STAGED->...] bullets waiting for a promotion check
  provenance_flags     bullets that do not say when or where they came from
  broken_links         memory/<file>.md references that are missing or unsafe

findings() turns one audit into the list that --precheck prints. An empty list
means the bot is healthy. Nothing here writes a file.

Provenance table. The first matching row decides:

  bullet                                                  flagged
  `Current Home Chat handover: memory/HANDOFF.md`         no
  holds `Rule:`, `Rule (` or `HARD`                       no
  holds `[STAGED->...]`                                   no
  holds `YYYY-MM-DD` (this covers an unexpired [TEMP])    no
  holds `· from:`                                         no
  any other bullet                                        yes

A tag inside `backticks` is a mention of the tag, so it is ignored.
"""
import datetime
import os
import re
import stat

from memory_hygiene_lib import normalize_fact

WARN_BYTES = 16000
HARD_BYTES = 24000
DUPLICATE_THRESHOLD = 0.72
CANONICAL_POINTER = "Current Home Chat handover: memory/HANDOFF.md"
# Negations stay out of this list: "always X" and "never X" must differ.
STOP_WORDS = frozenset(
    "a an and are as at be by for from in is it of on or that the this to "
    "was were with".split()
)
# Audit keys that are a finding when not empty. The lib fills the first three.
FINDING_KEYS = (
    "dated_handover_pointers",
    "unarchived_handoff_files",
    "work_state_candidates",
    "near_duplicates",
    "expired_temp",
    "staged_candidates",
    "provenance_flags",
    "broken_links",
)

_BULLET_RE = re.compile(r"^[-*+]\s+")
_CODE_SPAN_RE = re.compile(r"`[^`]*`")
_RULE_RE = re.compile(r"\bRule\s*[:(]|\bHARD\b")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_FROM_RE = re.compile(r"·\s*from:")
_TEMP_RE = re.compile(r"\[TEMP:(\d{4}-\d{2}-\d{2})\]")
_STAGED_RE = re.compile(r"\[STAGED->[^\]]*\]")
_WORD_RE = re.compile(r"[^\W_]+")
_LINK_RE = re.compile(
    r"(?<![A-Za-z0-9_/.\\-])memory/[^\s`'\"()\[\]|,;\x00]*?\.md"
    r"(?![A-Za-z0-9_-]|\.[A-Za-z0-9_])"
)
_PLACEHOLDER_CHARS = frozenset("*?<>{}")


def byte_status(size):
    """Return 'ok', 'warn' or 'hard' for a MEMORY.md size in bytes."""
    if size >= HARD_BYTES:
        return "hard"
    return "warn" if size > WARN_BYTES else "ok"


def _bullets(content):
    """Yield (line number, raw line, text after the bullet mark)."""
    for number, raw in enumerate(content.splitlines(), start=1):
        stripped = raw.lstrip("﻿").strip()
        mark = _BULLET_RE.match(stripped)
        if mark:
            yield number, raw, stripped[mark.end():]


def _item(number, raw):
    return {"line": number, "raw": raw, "fact": normalize_fact(raw)}


def _words(body):
    text = _DATE_RE.sub(" ", normalize_fact("- " + body)).lower()
    return frozenset(_WORD_RE.findall(text)) - STOP_WORDS


def near_duplicates(content, threshold=DUPLICATE_THRESHOLD):
    """Return bullet pairs whose Jaccard word-set similarity meets threshold."""
    earlier, pairs = [], []
    for number, raw, body in _bullets(content):
        words = _words(body)
        if not words:
            continue
        for other_number, other_raw, other_words in earlier:
            score = len(words & other_words) / len(words | other_words)
            if score >= threshold:
                pairs.append({
                    "lines": [other_number, number],
                    "raw": [other_raw, raw],
                    "similarity": round(score, 3),
                })
        earlier.append((number, raw, words))
    return pairs


def expired_temp(content, today):
    """Return [TEMP:date] bullets whose date is before today."""
    limit = today.isoformat()
    return [
        _item(number, raw)
        for number, raw, body in _bullets(content)
        if any(day < limit for day in _TEMP_RE.findall(_CODE_SPAN_RE.sub("", body)))
    ]


def _is_staged(body):
    return bool(_STAGED_RE.search(_CODE_SPAN_RE.sub("", body)))


def staged_candidates(content):
    """Return [STAGED->...] bullets."""
    return [_item(n, raw) for n, raw, body in _bullets(content) if _is_staged(body)]


def provenance_flags(content):
    """Return bullets that no row of the provenance table exempts."""
    return [
        _item(number, raw)
        for number, raw, body in _bullets(content)
        if not (
            normalize_fact("- " + body) == CANONICAL_POINTER
            or _RULE_RE.search(body)
            or _is_staged(body)
            or _DATE_RE.search(body)
            or _FROM_RE.search(body)
        )
    ]


def link_problem(bot_home, ref):
    """Return why ref is not a safe regular file under memory/, or None."""
    parts = [part for part in re.split(r"[\\/]+", ref) if part != "."]
    if ".." in parts:
        return "traversal"
    current = bot_home
    try:
        for part in parts[:-1]:
            current = current / part
            mode = os.lstat(current).st_mode
            if stat.S_ISLNK(mode):
                return "symlink"
            if not stat.S_ISDIR(mode):
                return "missing"
        target = current / parts[-1]
        mode = os.lstat(target).st_mode
        if stat.S_ISLNK(mode):
            return "symlink"
        if not stat.S_ISREG(mode):
            return "not_a_file"
        target.resolve().relative_to((bot_home / "memory").resolve())
    except ValueError:
        return "escape"
    except OSError:
        return "missing"
    return None


def broken_links(content, bot_home):
    """Return memory/<file>.md references that do not point at a safe file."""
    broken = []
    for number, raw in enumerate(content.splitlines(), start=1):
        for ref in dict.fromkeys(_LINK_RE.findall(raw)):
            if _PLACEHOLDER_CHARS.intersection(ref):
                continue
            reason = link_problem(bot_home, ref)
            if reason:
                broken.append({"line": number, "ref": ref, "reason": reason})
    return broken


def run_checks(content, bot_home, today=None, threshold=DUPLICATE_THRESHOLD):
    """Run every check on MEMORY.md text. today is injectable for tests."""
    size = len(content.encode("utf-8"))
    return {
        "bytes": size,
        "byte_status": byte_status(size),
        "near_duplicates": near_duplicates(content, threshold),
        "expired_temp": expired_temp(content, today or datetime.date.today()),
        "staged_candidates": staged_candidates(content),
        "provenance_flags": provenance_flags(content),
        "broken_links": broken_links(content, bot_home),
    }


def _where(item):
    if "lines" in item:
        return "/".join("L%d" % number for number in item["lines"])
    return "L%d" % item["line"] if "line" in item else item["name"]


def findings(audit):
    """Return compact 'kind=where' strings; an empty list means healthy."""
    found = []
    if audit["threshold_status"] != "ok":
        found.append("lines=%d(%s)" % (audit["line_count"], audit["threshold_status"]))
    if audit["byte_status"] != "ok":
        found.append("bytes=%d(%s)" % (audit["bytes"], audit["byte_status"]))
    for key in FINDING_KEYS:
        if audit[key]:
            found.append("%s=%s" % (key, ",".join(_where(item) for item in audit[key])))
    return found
