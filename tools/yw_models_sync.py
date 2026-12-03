#!/usr/bin/env python3
"""Interactive CLI settings sync for yw-models.

Syncs the active `cli` role to the agent's interactive CLI settings file defined
as data in tools/models.json. Validates JSON before writing, preserves all
unrelated keys (including billing flags), creates at most one dated backup per
day, skips unchanged files, and supports dry-run. No model id lives in code.
"""
import datetime
import json
import os
import tempfile
from pathlib import Path


def resolve_cli_model(target_cfg, model, effort=""):
    """Map (model, effort) to the CLI config display string from models.json data."""
    display_models = target_cfg.get("display_models") or {}
    entry = display_models.get(model)
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        if effort in entry:
            return entry[effort]
        if not effort and "" in entry:
            return entry[""]
        if effort and "" in entry:
            labels = target_cfg.get("display_effort_labels") or {}
            label = labels.get(effort)
            if label:
                return "%s (%s)" % (entry[""], label)
    return model


def target_path(target_cfg, home=None):
    raw = target_cfg["path"]
    base = Path(home) if home is not None else Path.home()
    if raw == "~":
        return base
    if raw.startswith("~/"):
        return base / raw[2:]
    return Path(raw)


def backup_path(path, today=None):
    stamp = (today or datetime.date.today()).isoformat()
    return path.with_name("%s.bak-%s" % (path.name, stamp))


def _atomic_write_bytes(target, raw, mode=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".%s." % target.name, dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, target)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def sync_cli_settings(effective, home=None, today=None, dry_run=False):
    """Sync the active `cli` role into its configured interactive CLI JSON file."""
    cli = effective["roles"]["cli"]
    targets = effective.get("cli_targets") or {}
    target_cfg = targets.get(cli["agent"])
    if not isinstance(target_cfg, dict) or not target_cfg.get("path"):
        return {
            "status": "skipped",
            "reason": "no CLI settings target configured for agent %s" % cli["agent"],
        }

    path = target_path(target_cfg, home=home)
    existed = path.exists()
    raw_before = None
    mode_before = None
    if existed:
        try:
            raw_before = path.read_bytes()
            mode_before = path.stat().st_mode & 0o777
            data = json.loads(raw_before.decode("utf-8"))
        except Exception as exc:
            return {
                "status": "error",
                "path": str(path),
                "reason": "malformed JSON in %s (%s); left untouched" % (path, type(exc).__name__),
            }
        if not isinstance(data, dict):
            return {
                "status": "error",
                "path": str(path),
                "reason": "malformed JSON in %s (must be a JSON object); left untouched" % path,
            }
    else:
        data = {}

    model_key = target_cfg.get("model_key") or "model"
    effort_key = target_cfg.get("effort_key") or ""
    want_model = resolve_cli_model(target_cfg, cli["model"], cli["effort"])

    updated = dict(data)
    updated[model_key] = want_model
    if effort_key:
        if cli["effort"]:
            updated[effort_key] = cli["effort"]
        else:
            updated.pop(effort_key, None)

    if existed and updated == data:
        return {
            "status": "unchanged",
            "path": str(path),
            "model": want_model,
            "effort": cli["effort"],
        }

    bak = backup_path(path, today=today)
    will_backup = existed and not bak.exists()
    if dry_run:
        return {
            "status": "dry-run",
            "action": "update" if existed else "create",
            "path": str(path),
            "backup": str(bak) if will_backup else None,
            "model": want_model,
            "effort": cli["effort"],
        }

    created_backup = None
    if will_backup:
        _atomic_write_bytes(bak, raw_before, mode=mode_before)
        created_backup = str(bak)

    rendered = (json.dumps(updated, indent=2) + "\n").encode("utf-8")
    _atomic_write_bytes(path, rendered, mode=mode_before)
    return {
        "status": "updated" if existed else "created",
        "path": str(path),
        "backup": created_backup,
        "model": want_model,
        "effort": cli["effort"],
    }


def format_sync_result(res):
    """Return (message, is_error) for a sync_cli_settings result dict."""
    status = res["status"]
    if status == "error":
        return res["reason"], True
    if status == "skipped":
        return "CLI settings skipped: %s" % res["reason"], False
    effort_note = ", effort %s" % res["effort"] if res.get("effort") else ""
    if status == "unchanged":
        return "CLI settings unchanged: %s (%s%s)" % (res["path"], res["model"], effort_note), False
    if status == "dry-run":
        bak_note = " (backup %s)" % res["backup"] if res.get("backup") else ""
        return "[dry-run] Would %s %s -> %s%s%s" % (
            res["action"], res["path"], res["model"], effort_note, bak_note), False
    bak_note = " (backup %s)" % res["backup"] if res.get("backup") else ""
    return "CLI settings %s: %s -> %s%s%s" % (
        status, res["path"], res["model"], effort_note, bak_note), False
