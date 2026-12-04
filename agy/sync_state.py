#!/usr/bin/env python3
"""Shared state, 3-way hash classification, validation, and atomic I/O for agy/sync.py.

Never stores secret values or raw file contents in sync-state.json: only
SHA-256 hex digests, mtime/size stat records, and structural key names.
"""
import datetime
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent


class ValidationError(Exception):
    """Raised before any write when config, target JSON, or required paths fail validation."""


def validate_safe_name(name, kind="name"):
    """Reject empty, '.', '..', path-separator, or NUL-byte names with ValidationError."""
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or "/" in name
        or "\\" in name
        or "\x00" in name
    ):
        raise ValidationError(f"invalid {kind} name: {name!r}")
    return name


def expand_path(raw):
    """Expand ${REPO_ROOT} and ~ in a configured path string."""
    text = str(raw).replace("${REPO_ROOT}", str(REPO_ROOT))
    return Path(text).expanduser()


def sha256_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def sha256_text(text):
    return sha256_bytes(text.encode("utf-8"))


def sha256_json(obj):
    canonical = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256_text(canonical)


def dump_json(value):
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def load_json_strict(path, allow_empty=False):
    """Parse JSON from path; return None if absent, raise ValidationError if invalid."""
    path = Path(path)
    if not path.exists():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as err:
        raise ValidationError(f"cannot read {path}: {err}") from err
    if allow_empty and not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError as err:
        raise ValidationError(f"malformed JSON in {path}: {err}") from err
    if not isinstance(data, dict):
        raise ValidationError(f"expected JSON object in {path}")
    return data


def atomic_write(path, text):
    """Atomically write UTF-8 text to path via temp file + os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-ywsync-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def backup_once(path, backup_date=None):
    """Copy existing path to <file>.bak-YYYY-MM-DD once per day; return backup Path or None."""
    path = Path(path)
    if not path.exists():
        return None
    stamp = str(backup_date or datetime.date.today())
    backup = path.with_name(f"{path.name}.bak-{stamp}")
    if not backup.exists():
        shutil.copy2(path, backup)
        return backup
    return None


def put_file(path, text, backup_date=None):
    """Idempotently write text to path, creating a daily backup if content changes.

    Returns (changed: bool, backup_path: Path | None).
    """
    path = Path(path)
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == text:
                return False, None
        except OSError:
            pass
        backup = backup_once(path, backup_date=backup_date)
    else:
        backup = None
    atomic_write(path, text)
    return True, backup


def classify_3way(cc_hash, agy_hash, base_cc, base_agy, semantic_equal=False):
    """Classify one sync unit via 3-way hash comparison against last clean baseline.

    Returns one of: 'in_sync', 'ff_cc_to_agy', 'ff_agy_to_cc', 'conflict'.
    """
    if semantic_equal:
        return "in_sync"
    if base_cc is None and base_agy is None:
        if cc_hash is None and agy_hash is None:
            return "in_sync"
        if cc_hash is not None and agy_hash is None:
            return "ff_cc_to_agy"
        if cc_hash is None and agy_hash is not None:
            return "ff_agy_to_cc"
        if cc_hash == agy_hash:
            return "in_sync"
        return "conflict"
    cc_changed = cc_hash != base_cc
    agy_changed = agy_hash != base_agy
    if not cc_changed and not agy_changed:
        return "in_sync"
    if cc_changed and not agy_changed:
        return "ff_cc_to_agy"
    if not cc_changed and agy_changed:
        return "ff_agy_to_cc"
    return "conflict"


def load_state(state_path):
    """Load sync-state.json; return fresh empty dict if absent."""
    if not state_path.exists():
        return {"version": 1, "units": {}, "watched_files": {}}
    data = load_json_strict(state_path, allow_empty=True)
    data.setdefault("version", 1)
    data.setdefault("units", {})
    data.setdefault("watched_files", {})
    return data


def save_state(state_path, state):
    """Atomically write sync-state.json (hashes and stat metadata only)."""
    atomic_write(state_path, dump_json(state))


def stat_record(path):
    """Return {mtime_ns, size, sha256} for an existing file, or None if absent."""
    path = Path(path)
    if not path.is_file():
        return None
    st = path.stat()
    return {
        "mtime_ns": st.st_mtime_ns,
        "size": st.st_size,
        "sha256": sha256_bytes(path.read_bytes()),
    }


def make_unit(scope, name, status, detail="", actions=None, direction=None):
    """Construct a structured report entry for one sync unit."""
    entry = {
        "scope": scope,
        "unit": name,
        "status": status,  # in_sync | drift | conflict | applied | skipped | warning
        "detail": detail,
    }
    if direction:
        entry["direction"] = direction
    if actions:
        entry["actions"] = list(actions)
    return entry
