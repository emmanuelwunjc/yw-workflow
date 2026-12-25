#!/usr/bin/env python3
"""Safe --apply actions for Orca bot memory hygiene.

All MEMORY.md deletions run strictly via `orca bot memory forget --bot <name>
--fact "<exact normalized text>" --json`. memory_diff_gate checks them first
(plan_removals), MEMORY.md is snapshotted, and each forget that succeeds goes
into the hygiene ledger. Archiving and --promote-latest refuse symlinks, never
overwrite existing files, and preserve timestamps.
"""
import json
import math
import os
import stat
import subprocess
from pathlib import Path

from memory_diff_gate import append_ledger, snapshot_memory, validate_removals
from memory_hygiene_lib import (
    HygieneError,
    _read_regular_text,
    normalize_fact,
    verify_bot_paths,
)

FORGET_TIMEOUT = 30
_STATUS_BOOL_KEYS = ("ok", "success", "forgotten", "found", "changed")
_COUNT_OR_LIST_KEYS = (
    "removed",
    "matched",
    "deleted",
    "count",
    "removedCount",
    "matchedCount",
    "deletedCount",
    "forgottenCount",
    "removedLines",
    "forgottenLines",
)


_FALSE_STRINGS = frozenset({
    "", "false", "no", "none", "null", "n", "off", "fail", "failed", "nan",
})


def _value_reports_failure(val):
    if val is None:
        return True
    if isinstance(val, bool):
        return not val
    if isinstance(val, (int, float)):
        return not math.isfinite(val) or val <= 0
    if isinstance(val, (list, tuple, dict, set)):
        return len(val) == 0
    if isinstance(val, str):
        text = val.strip().lower()
        if text in _FALSE_STRINGS:
            return True
        try:
            num = float(text)
        except ValueError:
            return False
        return not math.isfinite(num) or num <= 0
    return False


def _dict_reports_failure(obj):
    if obj.get("error"):
        return True
    for key in _STATUS_BOOL_KEYS + _COUNT_OR_LIST_KEYS:
        if key in obj and _value_reports_failure(obj[key]):
            return True
    return False


def run_forget(orca_cmd, bot_name, fact):
    """Run `orca bot memory forget` and validate exit code and JSON envelope."""
    normalized = normalize_fact(fact)
    if not normalized:
        raise HygieneError("refusing empty normalized fact for bot %r" % bot_name)
    cmd = [
        orca_cmd, "bot", "memory", "forget",
        "--bot", bot_name, "--fact", normalized, "--json",
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=FORGET_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise HygieneError(
            "failed to invoke %r for bot %r: %s" % (orca_cmd, bot_name, exc)
        ) from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise HygieneError(
            "orca forget failed (exit %d) for bot %r fact %r: %s"
            % (proc.returncode, bot_name, normalized, detail)
        )
    try:
        payload = json.loads(proc.stdout)
    except ValueError as exc:
        raise HygieneError(
            "orca forget returned invalid JSON for bot %r fact %r: %s"
            % (bot_name, normalized, proc.stdout.strip())
        ) from exc
    if not isinstance(payload, dict):
        raise HygieneError(
            "orca forget returned non-object JSON for bot %r fact %r"
            % (bot_name, normalized)
        )
    ok_flag = payload.get("ok") is True or payload.get("success") is True
    result = payload.get("result")
    nested_fail = isinstance(result, dict) and _dict_reports_failure(result)
    if not ok_flag or _dict_reports_failure(payload) or nested_fail:
        raise HygieneError(
            "orca forget reported failure for bot %r fact %r: %s"
            % (bot_name, normalized, json.dumps(payload))
        )
    return {"fact": normalized, "response": payload}


def copy_preserve_no_overwrite(src, dst):
    """Copy regular non-symlink src to dst without overwriting, preserving times."""
    st = os.lstat(src)
    if not stat.S_ISREG(st.st_mode):
        raise HygieneError("source is not a regular file: %s" % src)
    rflags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    wflags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    rfd = os.open(str(src), rflags)
    created = False
    try:
        wfd = os.open(str(dst), wflags, stat.S_IMODE(st.st_mode))
        created = True
        try:
            while True:
                buf = os.read(rfd, 65536)
                if not buf:
                    break
                view = memoryview(buf)
                while view:
                    written = os.write(wfd, view)
                    view = view[written:]
        finally:
            os.close(wfd)
        os.utime(str(dst), ns=(st.st_atime_ns, st.st_mtime_ns))
    except BaseException:
        if created:
            try:
                os.unlink(str(dst))
            except OSError:
                pass
        raise
    finally:
        os.close(rfd)


def archive_file(src, archive_dir):
    """Move src into archive_dir without overwriting, preserving timestamps."""
    idx = 0
    while True:
        name = src.name if idx == 0 else "%s-%d%s" % (src.stem, idx, src.suffix)
        dst = archive_dir / name
        if os.path.lexists(dst):
            idx += 1
            continue
        try:
            os.link(str(src), str(dst))
        except FileExistsError:
            idx += 1
            continue
        except OSError:
            copy_preserve_no_overwrite(src, dst)
        os.unlink(str(src))
        return dst


def collect_removals(audit, extra_facts):
    """Return the MEMORY.md facts --apply would forget, in order, no repeats."""
    facts = []
    seen = set()
    for item in audit["dated_handover_pointers"]:
        fact = item["fact"]
        if not fact:
            raise HygieneError("dated handover pointer normalized to empty string")
        if fact not in seen:
            seen.add(fact)
            facts.append(fact)
    for raw in extra_facts:
        fact = normalize_fact(raw)
        if not fact:
            raise HygieneError("--forget-fact normalized to empty string: %r" % raw)
        if fact not in seen:
            seen.add(fact)
            facts.append(fact)
    return facts


def plan_removals(audit, extra_facts, receipts=None):
    """Check one bot's removals with the gate and write nothing.

    Returns the validate_removals() result, or None when there is nothing to
    forget. receipts holds its keyword arguments. Raises GateError on refusal.
    """
    bot_home = Path(audit["bot_home"])
    verify_bot_paths(bot_home)
    facts = collect_removals(audit, extra_facts)
    if not facts:
        return None
    memory_md = bot_home / "MEMORY.md"
    text = _read_regular_text(memory_md) if os.path.lexists(memory_md) else ""
    return validate_removals(
        text.lstrip("\ufeff").splitlines(), facts, **(receipts or {}))


def _forget_and_record(bot_home, bot_name, orca_cmd, plan):
    """Snapshot once, then forget and record one fact at a time."""
    path = snapshot_memory(bot_home)
    snapshot = str(path) if path else None
    append_ledger(bot_home, [])  # refuse a bad ledger before any forget
    forgotten = []
    for entry in plan["entries"]:
        forgotten.append(run_forget(orca_cmd, bot_name, entry["fact"]))
        # Written now, so a later failure cannot lose this record.
        append_ledger(bot_home, [dict(
            entry, action="forget", receipt_type=plan["receipt_type"],
            receipt_value=plan["receipt_value"], snapshot=snapshot,
        )])
    return forgotten


def apply_bot(audit, orca_cmd, plan, promote_latest):
    """Apply safe cleanup for one bot, using the plan_removals() result."""
    bot_home = Path(audit["bot_home"])
    verify_bot_paths(bot_home)
    forgotten = []
    if plan:
        forgotten = _forget_and_record(bot_home, audit["bot_name"], orca_cmd, plan)

    mem_dir = bot_home / "memory"
    handoff_files = [Path(item["path"]) for item in audit["unarchived_handoff_files"]]
    promoted = None
    promote_skipped = None
    if promote_latest and handoff_files:
        handoff_md = mem_dir / "HANDOFF.md"
        if handoff_md.is_symlink():
            raise HygieneError("refusing symlink at memory/HANDOFF.md: %s" % handoff_md)
        if os.path.lexists(handoff_md):
            promote_skipped = "memory/HANDOFF.md already exists"
        else:
            newest = handoff_files[-1]
            copy_preserve_no_overwrite(newest, handoff_md)
            promoted = {"source": str(newest), "dest": str(handoff_md)}

    archived = []
    if handoff_files:
        archive_dir = mem_dir / "archive"
        if archive_dir.is_symlink():
            raise HygieneError("refusing symlink at memory/archive/: %s" % archive_dir)
        archive_dir.mkdir(exist_ok=True)
        for src in handoff_files:
            dst = archive_file(src, archive_dir)
            archived.append({"source": str(src), "dest": str(dst)})

    return {
        "forgotten": forgotten,
        "promoted": promoted,
        "promote_skipped": promote_skipped,
        "archived": archived,
    }
