#!/usr/bin/env python3
"""Offline removal gate for an Orca bot's MEMORY.md.

A protected line (a rule) may leave MEMORY.md only with one receipt:
  --graduated-to <path-or-pr>   the rule now lives in code, CI or config
  --superseded-by <live-line>   a line that stays in MEMORY.md replaces it
  --owner-approved <item-id>    the owner said yes on that item

The gate never edits MEMORY.md and never calls the network. It checks that a
receipt is well formed. It does not check that a PR merged or that an item was
approved: the person or bot running it owns that.

  memory_diff_gate.py --bot-home <dir> --check  --fact "<text>" [receipt]
  memory_diff_gate.py --bot-home <dir> --record --fact "<text>" [receipt]
  memory_diff_gate.py --bot-home <dir> --snapshot

--check only validates. --record validates, snapshots MEMORY.md and appends to
memory/archive/hygiene-ledger.jsonl. Run it BEFORE `orca bot memory forget`,
while the lines are still there to match. Exit 0 ok, 1 refused, 2 bad usage.
Runbook: sleep_time_learning.md.
"""
import argparse
import datetime
import json
import os
import re
import stat
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from memory_hygiene_lib import (  # noqa: E402
    HygieneError,
    is_dated_handover_pointer,
    normalize_fact,
    resolve_bot_name,
    verify_bot_paths,
)

LEDGER_NAME = "hygiene-ledger.jsonl"
CANONICAL_POINTER = "Current Home Chat handover: memory/HANDOFF.md"

_BULLET_RE = re.compile(r"^[-*+]\s+")
_RULE_RE = re.compile(r"\bRule\s*[:(]|\bHARD\b")
_DATED_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:\s|$)")
_TAG_RE = re.compile(
    r"\[(?:FACT\]|TEMP:[0-9]{4}-[0-9]{2}-[0-9]{2}\]|STAGED->[^\]]*\])"
)
_PR_REF_RES = (
    re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[1-9][0-9]*"),
    re.compile(
        r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[1-9][0-9]*"
    ),
)
_ITEM_RE = re.compile(r"(?:item:)?[1-9][0-9]*")

_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_BINARY = getattr(os, "O_BINARY", 0)  # Windows: keep bytes as they are


class GateError(HygieneError):
    """Raised when a removal or a write is refused."""


def is_protected_rule(line):
    """True when removing this MEMORY.md line needs a receipt.

    The first matching row decides:

      line                                              protected
      blank, heading, or not a bullet                   no
      holds `Rule:`, `Rule (` or `HARD`                 yes
      dated (`- YYYY-MM-DD ...`)                        no
      starts `[FACT]`, `[TEMP:date]` or `[STAGED->..]`  no
      stale memory/handoff*.md pointer                  no
      the current handover pointer                      no
      any other bullet (an undated owner rule)          yes
    """
    stripped = (line or "").strip()
    bullet = _BULLET_RE.match(stripped)
    if not bullet:
        return False
    if _RULE_RE.search(stripped):
        return True
    body = stripped[bullet.end():]
    if _DATED_RE.match(body) or _TAG_RE.match(body):
        return False
    if is_dated_handover_pointer(stripped):
        return False
    return normalize_fact(stripped) != CANONICAL_POINTER


def _receipt_problem(kind, value, surviving, repo_root):
    """Return why this receipt is invalid, or None when it is valid."""
    if kind == "graduated_to":
        if any(pattern.fullmatch(value) for pattern in _PR_REF_RES):
            return None
        if value.strip():
            path = Path(value).expanduser()
            if repo_root is not None and not path.is_absolute():
                path = Path(repo_root) / path
            if not path.is_symlink() and path.is_file():
                return None
        return "--graduated-to is neither a PR reference nor a regular file: %r" % value
    if kind == "superseded_by":
        fact = normalize_fact(value)
        if value.strip() and any(
            line == value or (fact and normalize_fact(line) == fact)
            for line in surviving
        ):
            return None
        return "--superseded-by matches no line that survives this batch: %r" % value
    if _ITEM_RE.fullmatch(value):
        return None
    return "--owner-approved is not an item id: %r" % value


def validate_removals(memory_lines, facts_to_forget, *, graduated_to=None,
                      superseded_by=None, owner_approved=None, repo_root=None):
    """Check one batch of removals. Raise GateError when it must not happen.

    One receipt covers the whole batch. Facts that need different receipts go
    in separate calls. A fact matches every line with the same normalize_fact()
    text, as `orca bot memory forget` does.

    Returns {"entries": [{"fact", "matched", "protected"}],
             "receipt_type": str|None, "receipt_value": str|None}.
    """
    lines = list(memory_lines)
    receipts = [
        (kind, value)
        for kind, value in (("graduated_to", graduated_to),
                            ("superseded_by", superseded_by),
                            ("owner_approved", owner_approved))
        if value is not None
    ]
    if len(receipts) > 1:
        raise GateError("refusing: give one receipt per batch, got %d" % len(receipts))

    entries = {}
    for raw in facts_to_forget:
        fact = normalize_fact(raw)
        if not fact:
            raise GateError("refusing: fact is empty after normalizing: %r" % raw)
        matched = [line for line in lines if normalize_fact(line) == fact]
        if matched:
            protected = any(is_protected_rule(line) for line in matched)
        else:
            # Fail closed: a bare fact counts as an undated bullet.
            text = raw.strip()
            protected = is_protected_rule(
                text if _BULLET_RE.match(text) else "- " + text)
        entry = entries.setdefault(
            fact, {"fact": fact, "matched": len(matched), "protected": False})
        entry["protected"] = entry["protected"] or protected

    kind, value = receipts[0] if receipts else (None, None)
    if receipts:
        surviving = [line for line in lines if normalize_fact(line) not in entries]
        problem = _receipt_problem(kind, value, surviving, repo_root)
        if problem:
            raise GateError("refusing: " + problem)
    else:
        blocked = [e["fact"] for e in entries.values() if e["protected"]]
        if blocked:
            raise GateError(
                "refusing: protected line(s) need --graduated-to, --superseded-by"
                " or --owner-approved: %s" % "; ".join(blocked))
    return {"entries": list(entries.values()),
            "receipt_type": kind, "receipt_value": value}


def _read_bytes(path):
    fd = os.open(str(path), os.O_RDONLY | _NOFOLLOW | _BINARY)
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise GateError("expected a regular file: %s" % path)
        return handle.read()


def _ensure_archive(bot_home):
    """Create memory/archive/ and re-check that nothing escapes the bot home."""
    archive = bot_home / "memory" / "archive"
    archive.mkdir(parents=True, exist_ok=True)
    verify_bot_paths(bot_home)
    return archive


def snapshot_memory(bot_home, now=None):
    """Copy MEMORY.md into memory/archive/ without overwriting anything.

    Returns the new Path, or None when the bot has no MEMORY.md.
    """
    bot_home = Path(bot_home)
    verify_bot_paths(bot_home)
    memory_md = bot_home / "MEMORY.md"
    if not os.path.lexists(memory_md):
        return None
    data = _read_bytes(memory_md)
    archive = _ensure_archive(bot_home)
    stamp = (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y%m%d-%H%M%S")
    index = 0
    while True:
        suffix = "-%d" % index if index else ""
        target = archive / ("MEMORY-%s%s.md" % (stamp, suffix))
        try:
            fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | _NOFOLLOW | _BINARY, 0o600)
        except FileExistsError:
            index += 1
            continue
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
        except BaseException:
            os.unlink(str(target))
            raise
        return target


def append_ledger(bot_home, entries):
    """Append one JSON line per entry to the bot's hygiene ledger.

    Adds "timestamp" and "bot" to each entry. Returns the ledger Path.
    """
    bot_home = Path(bot_home)
    verify_bot_paths(bot_home)
    ledger = _ensure_archive(bot_home) / LEDGER_NAME
    if ledger.is_symlink() or (os.path.lexists(ledger) and not ledger.is_file()):
        raise GateError("ledger is not a regular file: %s" % ledger)
    stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    bot = resolve_bot_name(bot_home)
    data = "".join(
        json.dumps(dict({"timestamp": stamp, "bot": bot}, **entry)) + "\n"
        for entry in entries
    ).encode("utf-8")
    fd = os.open(str(ledger), os.O_WRONLY | os.O_APPEND | os.O_CREAT
                 | _NOFOLLOW | _BINARY, 0o600)
    with os.fdopen(fd, "ab") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise GateError("ledger is not a regular file: %s" % ledger)
        handle.write(data)
    return ledger


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Gate and record removals from a bot's MEMORY.md.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true",
                      help="validate the removals, write nothing")
    mode.add_argument("--snapshot", action="store_true",
                      help="copy MEMORY.md into memory/archive/")
    mode.add_argument("--record", action="store_true",
                      help="validate, snapshot and append to the ledger")
    parser.add_argument("--bot-home", required=True, help="the bot's home folder")
    parser.add_argument("--fact", action="append", default=[],
                        help="fact text to remove (repeatable)")
    receipt = parser.add_mutually_exclusive_group()
    receipt.add_argument("--graduated-to", help="PR reference or file that holds the rule")
    receipt.add_argument("--superseded-by", help="line that stays in MEMORY.md")
    receipt.add_argument("--owner-approved", help="item id of the owner's approval")
    parser.add_argument("--repo-root", help="base for a relative --graduated-to path")
    return parser.parse_args(argv)


def _run(args):
    bot_home = Path(args.bot_home).expanduser()
    verify_bot_paths(bot_home)
    if args.snapshot:
        path = snapshot_memory(bot_home)
        return {"ok": True, "snapshot": str(path) if path else None}
    if not args.fact:
        raise GateError("--check and --record need at least one --fact")
    memory_md = bot_home / "MEMORY.md"
    text = _read_bytes(memory_md).decode("utf-8-sig", errors="replace") \
        if os.path.lexists(memory_md) else ""
    result = validate_removals(
        text.splitlines(), args.fact, graduated_to=args.graduated_to,
        superseded_by=args.superseded_by, owner_approved=args.owner_approved,
        repo_root=args.repo_root)
    report = dict({"ok": True}, **result)
    if args.record:
        path = snapshot_memory(bot_home)
        snapshot = str(path) if path else None
        report["snapshot"] = snapshot
        report["ledger"] = str(append_ledger(bot_home, [
            {"action": "forget", "fact": entry["fact"], "matched": entry["matched"],
             "protected": entry["protected"],
             "receipt_type": result["receipt_type"],
             "receipt_value": result["receipt_value"], "snapshot": snapshot}
            for entry in result["entries"]
        ]))
    return report


def main(argv=None):
    """Run the CLI and return the exit code."""
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    try:
        report = _run(args)
    except (HygieneError, OSError) as exc:
        print("memory-diff-gate: %s" % exc, file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
