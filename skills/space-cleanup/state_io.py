"""Safe state-file and atomic failed_removes.json I/O for space-cleanup."""
import json
import math
import os
import sys
import tempfile
import time
from pathlib import Path

FILENAME = "failed_removes.json"


def state_dir(cfg):
    path = Path(os.path.expanduser(cfg["state_dir"]))
    path.mkdir(parents=True, exist_ok=True)
    return path


def last_apply(cfg):
    try:
        return float((state_dir(cfg) / "last_apply").read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return 0


def nudged(cfg):
    try:
        return set((state_dir(cfg) / "nudged.txt").read_text(encoding="utf-8", errors="replace").splitlines())
    except FileNotFoundError:
        return set()


def log(cfg, action, target, result, detail=""):
    path = state_dir(cfg) / "ledger.tsv"
    if path.exists() and path.stat().st_size >= cfg["ledger_max_bytes"]:
        path.replace(path.with_suffix(".1.tsv"))  # one old file is kept
    with path.open("a", encoding="utf-8") as f:
        f.write("\t".join([time.strftime("%Y-%m-%dT%H:%M:%S%z"), action, target, result,
                           " ".join(detail.split())]) + "\n")


def safe_log(cfg, action, target, result, detail=""):
    try:
        log(cfg, action, target, result, detail)
    except OSError as err:
        print(f"ledger not written: {err}", file=sys.stderr)


def _valid_timestamp(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def prune_failed_removes(rows, retry_hours, now=None, path_exists=os.path.exists):
    """Drop non-dict data, invalid entries, expired records, and missing workspace paths."""
    if not isinstance(rows, dict):
        return {}
    current = time.time() if now is None else now
    cutoff = retry_hours * 3600
    cleaned = {}
    for path, at in rows.items():
        if not isinstance(path, str) or not path or not _valid_timestamp(at):
            continue
        if current - at < cutoff and path_exists(path):
            cleaned[path] = float(at)
    return cleaned


def _read_raw(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_failed_removes(state_path, retry_hours, now=None, path_exists=os.path.exists):
    """Load failed_removes.json cleanly; corrupt JSON or invalid values read as empty."""
    raw = _read_raw(Path(state_path) / FILENAME)
    return {} if raw is None else prune_failed_removes(raw, retry_hours, now=now, path_exists=path_exists)


def failed_removes(cfg):
    """path -> time of each failed removal that still waits for its next try."""
    return load_failed_removes(state_dir(cfg), cfg["failed_retry_hours"])


def save_failed_removes(state_path, rows):
    """Atomically write failed_removes.json via temp file + os.replace(). Returns (ok, error)."""
    target_dir = Path(state_path)
    target = target_dir / FILENAME
    tmp_path = None
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".failed_removes.", suffix=".tmp", dir=str(target_dir))
        try:
            handle = os.fdopen(fd, "w", encoding="utf-8")
        except BaseException:
            os.close(fd)
            raise
        with handle:
            json.dump(rows, handle)
            handle.flush()
        os.replace(tmp_path, target)
        tmp_path = None
        return True, ""
    except OSError as why:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        return False, str(why)


def record_failed_remove(state_path, worktree_path, retry_hours, now=None, path_exists=os.path.exists):
    """Record one failed removal atomically after pruning stale and dead entries."""
    current = time.time() if now is None else now
    rows = load_failed_removes(state_path, retry_hours, now=current, path_exists=path_exists)
    if isinstance(worktree_path, str) and worktree_path:
        rows[worktree_path] = float(current)
    return save_failed_removes(state_path, rows)


def prune_failed_removes_file(state_path, retry_hours, now=None, path_exists=os.path.exists):
    """Rewrite failed_removes.json when dead, expired, or corrupt entries were dropped."""
    target = Path(state_path) / FILENAME
    if not target.exists():
        return True, ""
    raw = _read_raw(target)
    cleaned = prune_failed_removes(raw, retry_hours, now=now, path_exists=path_exists)
    if isinstance(raw, dict) and raw == cleaned:
        return True, ""
    return save_failed_removes(state_path, cleaned)


def not_failed(snap, cfg, prune=False, on_error=None):
    """Return snapshot filtered to worktrees not waiting on a recent failed removal."""
    sdir = state_dir(cfg)
    if prune:
        ok, err = prune_failed_removes_file(sdir, cfg["failed_retry_hours"])
        if not ok and on_error:
            on_error(err)
    skip = load_failed_removes(sdir, cfg["failed_retry_hours"])
    return {**snap, "worktrees": [w for w in snap["worktrees"] if w.get("path") not in skip]}
