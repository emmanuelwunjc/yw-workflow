#!/usr/bin/env python3
"""Read-only audit and symlink-safety primitives for Orca bot memory homes."""
import json
import os
import re
import stat
from pathlib import Path

WARN_LINES = 60
URGENT_LINES = 150
CLIFF_LINES = 200

_BULLET_RE = re.compile(r"^-\s+")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:\s+|$)")
_FROM_RE = re.compile(r"\s*·\s*from:.*$")
_POINTER_RE = re.compile(
    r"(?<![A-Za-z0-9_/-])memory/handoff[A-Za-z0-9_.-]*\.md(?![A-Za-z0-9_.-])",
    re.IGNORECASE,
)
_PR_RE = re.compile(
    r"(?i)\bPR\s*#?\d+\b|/pull/\d+\b|(?<![A-Za-z0-9_])#\d+\b"
)
_SHA_RE = re.compile(
    r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b"
    r"|\b(?:sha|commit)[:=\s]+[0-9a-f]{7,40}\b",
    re.IGNORECASE,
)
_WORKER_ID_RE = re.compile(
    r"\b(?:term|task|ctx)_[0-9a-fA-F-]{4,}\b"
    r"|\borca_session_id:[0-9a-fA-F-]+\b"
    r"|\b(?:worker|dispatch)[_\s-]+id[:=\s_-]+[A-Za-z0-9_-]+\b"
    r"|\b(?:worker|dispatch)[_-][A-Za-z0-9_-]*\d[A-Za-z0-9_-]*\b"
    r"|\bdispatch[_-][0-9a-fA-F-]{4,}\b",
    re.IGNORECASE,
)


class HygieneError(Exception):
    """Raised when a safety check, symlink guard, or Orca CLI call fails."""


def normalize_fact(text):
    """Normalize a MEMORY.md line the same way Orca does."""
    s = (text or "").strip()
    s = _BULLET_RE.sub("", s)
    s = _DATE_RE.sub("", s)
    s = _FROM_RE.sub("", s)
    return " ".join(s.split())


def _reject_symlink_or_escape(path, home_resolved, label):
    if path.is_symlink():
        raise HygieneError("refusing symlink at %s: %s" % (label, path))
    if os.path.lexists(path):
        try:
            path.resolve().relative_to(home_resolved)
        except ValueError as exc:
            raise HygieneError(
                "%s escapes bot home: %s" % (label, path)
            ) from exc


def verify_bot_paths(bot_home):
    """Ensure bot_home and its memory artifacts exist safely without symlinks."""
    if bot_home.is_symlink():
        raise HygieneError("refusing symlink bot home: %s" % bot_home)
    if not os.path.lexists(bot_home) or not bot_home.is_dir():
        raise HygieneError("bot home is not a directory: %s" % bot_home)
    home_resolved = bot_home.resolve()

    for name in ("bot.json", "MEMORY.md"):
        p = bot_home / name
        _reject_symlink_or_escape(p, home_resolved, name)
        if os.path.lexists(p) and not p.is_file():
            raise HygieneError("%s is not a regular file: %s" % (name, p))

    mem = bot_home / "memory"
    _reject_symlink_or_escape(mem, home_resolved, "memory/")
    if not os.path.lexists(mem):
        return
    if not mem.is_dir():
        raise HygieneError("memory/ is not a directory: %s" % mem)

    handoff_md = mem / "HANDOFF.md"
    _reject_symlink_or_escape(handoff_md, home_resolved, "memory/HANDOFF.md")
    if os.path.lexists(handoff_md) and not handoff_md.is_file():
        raise HygieneError("memory/HANDOFF.md is not a regular file: %s" % handoff_md)

    archive_dir = mem / "archive"
    _reject_symlink_or_escape(archive_dir, home_resolved, "memory/archive/")
    if os.path.lexists(archive_dir) and not archive_dir.is_dir():
        raise HygieneError("memory/archive/ is not a directory: %s" % archive_dir)

    for entry in sorted(mem.iterdir(), key=lambda p: p.name):
        if entry.name.startswith("handoff-") and entry.name.endswith(".md"):
            _reject_symlink_or_escape(entry, home_resolved, "memory/" + entry.name)
            if not entry.is_file():
                raise HygieneError("unarchived handoff entry is not a regular file: %s" % entry)


def resolve_bot_name(bot_home):
    """Read Orca bot display name from bot.json, falling back to folder name."""
    bot_json = bot_home / "bot.json"
    if bot_json.is_symlink():
        raise HygieneError("refusing symlink at bot.json: %s" % bot_json)
    if bot_json.is_file():
        try:
            data = json.loads(bot_json.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise HygieneError(
                "malformed bot.json at %s: %s" % (bot_json, exc)
            ) from exc
        except OSError as exc:
            raise HygieneError(
                "failed to read bot.json at %s: %s" % (bot_json, exc)
            ) from exc
        if isinstance(data, dict):
            name = data.get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
    return bot_home.name


def _is_canonical_handoff(match):
    folder, _, filename = match.partition("/")
    stem, _, ext = filename.partition(".")
    return folder.lower() == "memory" and stem == "HANDOFF" and ext.lower() == "md"


def is_dated_handover_pointer(line):
    """True when line points to memory/handoff*.md other than memory/HANDOFF.md."""
    matches = _POINTER_RE.findall(line)
    return any(not _is_canonical_handoff(match) for match in matches)


def work_state_reasons(line):
    """Return matched work-state indicator kinds for a MEMORY.md line."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return []
    fact = normalize_fact(stripped)
    reasons = []
    if _PR_RE.search(fact):
        reasons.append("pr_number")
    if _SHA_RE.search(fact):
        reasons.append("git_sha")
    if _WORKER_ID_RE.search(fact):
        reasons.append("worker_or_dispatch_id")
    return reasons


def _read_regular_text(path):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_BINARY", 0)  # Windows: count the bytes on disk
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise HygieneError("expected regular file: %s" % path)
        chunks = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks).decode("utf-8", errors="replace")
    finally:
        os.close(fd)


def threshold_status(line_count):
    """Return ('ok'|'warn'|'urgent', at_or_over_cliff)."""
    if line_count > URGENT_LINES:
        return "urgent", line_count >= CLIFF_LINES
    if line_count > WARN_LINES:
        return "warn", False
    return "ok", False


def audit_bot(bot_home, today=None):
    """Audit a single bot home without making any filesystem changes."""
    from memory_hygiene_checks import run_checks  # it imports this module

    verify_bot_paths(bot_home)
    bot_name = resolve_bot_name(bot_home)
    memory_md = bot_home / "MEMORY.md"
    content = _read_regular_text(memory_md) if os.path.lexists(memory_md) else ""
    lines = content.splitlines()
    line_count = len(lines)
    status, over_cliff = threshold_status(line_count)

    dated_pointers = []
    work_state = []
    for idx, line in enumerate(lines, start=1):
        if is_dated_handover_pointer(line):
            dated_pointers.append({
                "line": idx,
                "raw": line,
                "fact": normalize_fact(line),
            })
            continue
        reasons = work_state_reasons(line)
        if reasons:
            work_state.append({
                "line": idx,
                "raw": line,
                "fact": normalize_fact(line),
                "reasons": reasons,
            })

    mem_dir = bot_home / "memory"
    unarchived = []
    if mem_dir.is_dir():
        for entry in mem_dir.iterdir():
            if entry.name.startswith("handoff-") and entry.name.endswith(".md"):
                st = os.lstat(entry)
                unarchived.append({
                    "name": entry.name,
                    "path": str(entry),
                    "mtime_ns": st.st_mtime_ns,
                    "size": st.st_size,
                })
        unarchived.sort(key=lambda item: (item["mtime_ns"], item["name"]))

    report = {
        "bot_name": bot_name,
        "dir_name": bot_home.name,
        "bot_home": str(bot_home),
        "memory_md_exists": os.path.lexists(memory_md),
        "line_count": line_count,
        "threshold_status": status,
        "at_or_over_cliff": over_cliff,
        "handoff_md_exists": os.path.lexists(mem_dir / "HANDOFF.md"),
        "dated_handover_pointers": dated_pointers,
        "unarchived_handoff_files": unarchived,
        "work_state_candidates": work_state,
    }
    report.update(run_checks(content, bot_home, today=today))
    return report
