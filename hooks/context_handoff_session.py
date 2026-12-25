#!/usr/bin/env python3
"""Transcript token counting and per-session state persistence for context-handoff.py.

Reads the last main-thread assistant or PLANNER_RESPONSE usage entry from the
session transcript tail, and reads/writes per-session wind-down state under
~/.claude/state/context-handoff/ (or YW_HARNESS_STATE_DIR).
"""
import json
import os
from pathlib import Path

USAGE_FIELDS = ("input_tokens", "cache_read_input_tokens",
                "cache_creation_input_tokens")
STATE_TTL_SECONDS = 7 * 24 * 3600
# ponytail: only the transcript's tail is read, because a long session's file
# is tens of MB and this runs after every tool call. A last assistant line
# further back than this is missed, and the hook stays silent.
TAIL_BYTES = 2 * 1024 * 1024


def _nonneg_int(val):
    return isinstance(val, int) and not isinstance(val, bool) and val >= 0


def _entry_usage(entry):
    """Return (tokens, model) for one Claude Code or agy transcript line, or None."""
    if not isinstance(entry, dict) or entry.get("isSidechain"):
        return None
    etype = entry.get("type")
    if etype == "assistant":
        msg = entry.get("message")
        if not isinstance(msg, dict):
            return None
        usage = msg.get("usage")
        if not isinstance(usage, dict):
            return None
        values = [usage.get(k, 0) for k in USAGE_FIELDS]
        if not all(_nonneg_int(v) for v in values):
            return None
        # Claude Code writes synthetic assistant lines (API errors, usage-limit
        # notices, "No response requested.") with every field 0. Read as a size,
        # one looks like a /compact and the same step warns twice.
        total = sum(values)
        return (total, msg.get("model")) if total else None
    if etype == "PLANNER_RESPONSE":
        usage = entry.get("usage") if isinstance(entry.get("usage"), dict) else entry
        raw_in = usage.get("input_tokens")
        raw_read = usage["cache_read_tokens"] if "cache_read_tokens" in usage else usage.get("cache_read_input_tokens")
        raw_create = usage["cache_creation_tokens"] if "cache_creation_tokens" in usage else usage.get("cache_creation_input_tokens")
        values = []
        for val in (raw_in, raw_read, raw_create):
            if val is None:
                values.append(0)
            elif _nonneg_int(val):
                values.append(val)
            else:
                return None
        total = sum(values)
        model = entry.get("model") or usage.get("model")
        return (total, model) if total else None
    return None


def context_tokens(path):
    """(size, model id) at the last main-thread assistant message, or None."""
    with open(path, "rb") as fh:
        fh.seek(0, 2)
        fh.seek(max(0, fh.tell() - TAIL_BYTES))
        lines = fh.read().splitlines()
    for raw in reversed(lines):
        try:
            entry = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        found = _entry_usage(entry)
        if found is not None:
            return found
    return None


def state_dir():
    """Directory holding per-session context-handoff state JSON files."""
    override = os.environ.get("YW_HARNESS_STATE_DIR")
    if override:
        return Path(override) / "context-handoff"
    return Path.home() / ".claude" / "state" / "context-handoff"


def read_state(path):
    """steps: {window_str: last_step} notified. noticed: when.
    deadline_sent / stop_blocked: each said once per notice."""
    state = {"steps": {}, "noticed": None, "deadline_sent": False,
             "stop_blocked": False}
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        raw_steps = saved.get("steps")
        if isinstance(raw_steps, dict):
            state["steps"] = {
                k: v for k, v in raw_steps.items()
                if isinstance(k, str) and k.isdigit() and int(k) > 0
                and _nonneg_int(v)
            }
        noticed = saved.get("noticed")
        if isinstance(noticed, (int, float)) and not isinstance(noticed, bool):
            state["noticed"] = noticed
        if state["noticed"] is None:
            state["steps"] = {}
        state["deadline_sent"] = saved.get("deadline_sent") is True
        state["stop_blocked"] = saved.get("stop_blocked") is True
    except (OSError, ValueError, AttributeError):
        pass
    return state


def write_state(path, state, now):
    """Persist state JSON and prune session state files older than STATE_TTL_SECONDS."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state))
        cutoff = now - STATE_TTL_SECONDS
        for old in path.parent.glob("*"):
            if old.stat().st_mtime < cutoff:
                old.unlink()
    except OSError:
        pass
