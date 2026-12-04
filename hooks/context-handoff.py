#!/usr/bin/env python3
"""Wind a session down and get its handoff written once its context is large.

The line is 30% of the session's context window, the owner's setting since
2026-11-20 (#208): 300k tokens on a 1M window, 60k on a 200k window.
docs/DECISIONS.md, 2026-11-20, records why it moved from 120k, and 2026-11-15
that mattpocock's ask-matt skill gives about 150k. A session cannot see its
own size, so it pushes on degraded. The owner decided on 2026-09-30 that a
warning is too weak: past the line the session lets its running subagents
finish, for a bounded time, and writes the handoff either way.

The window comes from the model id on the last main-thread assistant message,
looked up in the `windows` table (longest matching prefix wins). A model the
table does not name gets `default_window`, 200k: the smaller window, because
a notice that comes early costs one handoff, and one that never comes costs a
compaction with no handoff.

This hook instructs and the model acts. It kills nothing itself. Three parts:

1. Wind-down notice. The first PostToolBatch or UserPromptSubmit at or past
   `first_percent` of the window (300k on 1M), and again at each
   `step_percent` past it (400k, 500k): start no
   new work, spawn no subagents, let running ones finish for at most
   `grace_minutes`, set a background timer for the deadline, then write the
   handoff and tell the user to start a fresh session. The time is recorded.
2. Deadline notice. The first of those events at or after that time plus
   `grace_minutes`, when no handoff has been written since: save what each
   running subagent has, stop it (TaskStop), write the handoff now. Once.
3. Stop check. After a notice, with no handoff written since, one Stop is
   blocked with the same instruction. One only, per notice. `stop_hook_active`
   is honored, and inside the grace a Stop with a subagent or workflow in
   flight is let through, because a main thread waiting on subagents must go
   idle. Shell tasks do not count: the notice's own `sleep` timer is one, and
   counting it let every Stop through until the grace was over (#183).

Notices go through `hookSpecificOutput.additionalContext`. PostToolBatch runs
once per batch of tool calls, before the next model call, where PostToolUse
would run once per call and race itself on parallel calls. Inside a subagent
the input carries `agent_id`, and the hook does nothing there.

"Handoff written" is handoff_touch.touched_since, the same test
handoff-freshness.py uses: a commit to docs/HANDOFF.md since the notice, or an
uncommitted edit to it. A branch's `## Handoff notes` in a PR body is invisible
to it, and so is everything in a folder that is not a git repo. There the
deadline notice and the one Stop block always arrive. Both say which case it
is, and the model answers by stopping again. With the detector missing or
broken, the hook gives neither, since it cannot tell.

The size is the last main-thread assistant message's `usage` in the
transcript: input_tokens + cache_read_input_tokens +
cache_creation_input_tokens. Lines that sum to 0 (synthetic ones) are skipped.
The docs say the transcript may lag the conversation, which is fine at a 100k
granularity.

State is one JSON file per session in ~/.claude/state/context-handoff/. A drop
below the recorded step (a /compact) lowers the record, so growing back over
the line gives the notice again. A drop below the line ends the wind-down.

Never fails the turn: any error exits 0 with nothing printed. The one
deliberate block is the Stop check.
Config: [rules] context_handoff, and [context_handoff] first_percent /
step_percent / grace_minutes / windows / default_window, in .handrail.toml
(see handrail_config.py). A `windows` table in config adds to the default one.
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import handrail_config
except Exception:  # a broken config module still leaves the defaults below
    handrail_config = None
try:
    import handoff_touch
except Exception:  # a missing or broken helper leaves no detector: see respond()
    handoff_touch = None
HANDOFF = getattr(handoff_touch, "HANDOFF", "docs/HANDOFF.md")

RULE = "context_handoff"
# The same values as handrail_config.VALUE_DEFAULTS, for a broken config
# module. The input self-test checks the two match.
DEFAULTS = {"first_percent": 30, "step_percent": 10, "grace_minutes": 15,
            "windows": {"claude-opus": 1000000, "claude-sonnet": 1000000,
                        "claude-haiku": 200000},
            "default_window": 200000}
# Background task types that are agents the grace waits for. A "shell" task,
# e.g. the notice's own sleep timer, is not one (#183).
AGENT_TASKS = ("subagent", "workflow")
USAGE_FIELDS = ("input_tokens", "cache_read_input_tokens",
                "cache_creation_input_tokens")
STATE_TTL_SECONDS = 7 * 24 * 3600
# ponytail: only the transcript's tail is read, because a long session's file
# is tens of MB and this runs after every tool call. A last assistant line
# further back than this is missed, and the hook stays silent.
TAIL_BYTES = 2 * 1024 * 1024

WRITE = ("write the handoff now: load the yw-workflow:handoff skill, then %s "
         "on a docs/handoff-* branch, or a `## Handoff notes` section in the "
         "PR body on any other branch, per the repo's rules. For a ticket you "
         "did not finish, push its branch and comment on the ticket where the "
         "work stopped. Then tell the user to start a fresh session."
         % HANDOFF)
# A plain folder has no branch and no PR, so its text names neither.
WRITE_FOLDER = ("write the handoff now: load the yw-workflow:handoff skill, and "
                "ask the user where it should live if that is not already "
                "clear. Then tell the user to start a fresh session.")
WIND_DOWN = (
    "Context is at %(size)dk tokens, past the ~%(first)dk where reasoning "
    "stays sharp. Wind down now. Start no new work and spawn no new "
    "subagents. Subagents already running may finish, for at most %(grace)d "
    "minutes from now. If any are still running, start one background timer "
    "so you are re-invoked at the deadline: Bash `sleep %(seconds)d` with "
    "run_in_background set to true. An idle main thread triggers no hook, so "
    "the timer is what brings you back. When they have all reported, or at "
    "the deadline, whichever comes first, %(write)s")
DEADLINE = (
    "The %(grace)d-minute grace for running subagents is over and no handoff "
    "has been written. For each subagent still running: save what it has "
    "produced so far into the handoff (its last report, its branch and "
    "worktree path, any files), then stop it with the TaskStop tool. Then "
    "%(write)s")
STOP = (
    "Context is past the ~%(first)dk tokens where reasoning stays sharp, and "
    "no handoff has been written since the wind-down notice. Start no new "
    "work and spawn no new subagents. If subagents are still running inside "
    "their %(grace)d-minute grace and your timer is set, stop again and wait "
    "for them. Otherwise %(write)s")
UNSEEN = (" This check sees only %s. If the handoff notes are already in the "
          "PR body, say so and stop again." % HANDOFF)
UNSEEN_FOLDER = (" This check sees only %s in a git repo, and this folder is "
                 "not a git repo. If you have written the handoff somewhere, "
                 "say where and stop again." % HANDOFF)


def _is_pos_int(val):
    return isinstance(val, int) and not isinstance(val, bool) and val > 0


def _read_json_quiet(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _agy_default_window():
    env_win = os.environ.get("YW_AGY_DEFAULT_WINDOW")
    if env_win:
        try:
            parsed = int(env_win)
            if parsed > 0:
                return parsed
        except ValueError:
            pass
    root = Path(__file__).resolve().parent.parent
    harness_path = os.environ.get("YW_AGY_HARNESS_CONFIG") or (root / "agy" / "harness.json")
    doc = _read_json_quiet(harness_path)
    cfg = doc.get("context_handoff")
    win = cfg.get("antigravity_default_window") if isinstance(cfg, dict) else None
    return win if _is_pos_int(win) else None


# Unlisted Antigravity / Gemini execution model prefixes that inherit
# antigravity_default_window when not overridden by catalog or config windows.
AGY_MODEL_PREFIXES = ("gemini-", "gemini ", "antigravity")


def _merge_windows(target, raw):
    if isinstance(raw, dict):
        target.update(
            (k.lower(), v) for k, v in raw.items()
            if isinstance(k, str) and k and _is_pos_int(v)
        )


def _load_agy_catalog_info():
    """Return (windows_map, display_to_id) from tools/models.json and agy config."""
    root = Path(__file__).resolve().parent.parent
    catalog_path = os.environ.get("YW_MODELS_CATALOG") or (root / "tools" / "models.json")
    catalog = _read_json_quiet(catalog_path)
    windows = {}
    display_to_id = {}
    _merge_windows(windows, catalog.get("context_windows"))

    agy_models = set()
    targets = catalog.get("cli_targets")
    agy_target = targets.get("antigravity") if isinstance(targets, dict) else None
    disp_models = agy_target.get("display_models") if isinstance(agy_target, dict) else None
    if isinstance(disp_models, dict):
        for mid, labels in disp_models.items():
            if not isinstance(mid, str) or not mid:
                continue
            agy_models.add(mid)
            if isinstance(labels, dict):
                for label in labels.values():
                    if isinstance(label, str) and label:
                        display_to_id[label] = mid

    presets = catalog.get("presets")
    if isinstance(presets, dict):
        for preset in presets.values():
            if not isinstance(preset, dict):
                continue
            for group in ("roles", "bots", "subagent_types"):
                mapping = preset.get(group)
                if not isinstance(mapping, dict):
                    continue
                for role_cfg in mapping.values():
                    if isinstance(role_cfg, dict) and role_cfg.get("agent") == "antigravity":
                        mid = role_cfg.get("model")
                        if isinstance(mid, str) and mid:
                            agy_models.add(mid)
                            if _is_pos_int(role_cfg.get("context_window")):
                                windows.setdefault(mid.lower(), role_cfg["context_window"])

    agy_default = _agy_default_window()
    if agy_default is not None:
        for mid in agy_models:
            windows.setdefault(mid.lower(), agy_default)
        for prefix in AGY_MODEL_PREFIXES:
            windows.setdefault(prefix.lower(), agy_default)
    return windows, display_to_id


def settings():
    """(enabled, values). A config that cannot be read means defaults."""
    agy_windows, _ = _load_agy_catalog_info()
    windows = {k.lower(): v for k, v in DEFAULTS["windows"].items()}
    windows.update(agy_windows)
    try:
        cfg = handrail_config.load()
        enabled = cfg.enabled(RULE)
        values = {key: cfg.value(RULE, key) for key in DEFAULTS}
    except Exception:
        out = dict(DEFAULTS)
        out["windows"] = windows
        return True, out
    ok = _is_pos_int
    _merge_windows(windows, values["windows"])
    out = {key: val if ok(val) else DEFAULTS[key]
           for key, val in values.items() if key != "windows"}
    for key in ("first_percent", "step_percent"):
        if out[key] > 100:
            out[key] = DEFAULTS[key]
    out["windows"] = windows
    return enabled, out


def window(cfg, model):
    """The context window of this model: the longest matching prefix."""
    agy_windows, display_to_id = _load_agy_catalog_info()
    raw_default = cfg.get("default_window") if isinstance(cfg, dict) else None
    default = raw_default if _is_pos_int(raw_default) else DEFAULTS["default_window"]
    if isinstance(model, str):
        model = display_to_id.get(model, model)
    if not isinstance(model, str):
        return default
    windows = dict(agy_windows)
    _merge_windows(windows, cfg.get("windows") if isinstance(cfg, dict) else None)
    lower = model.lower()
    keys = [k for k in windows if lower.startswith(k)]
    if not keys:
        return default
    return windows[max(keys, key=len)]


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
        if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in values):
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
            elif isinstance(val, int) and not isinstance(val, bool) and val >= 0:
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
    override = os.environ.get("YW_HARNESS_STATE_DIR")
    if override:
        return Path(override) / "context-handoff"
    return Path.home() / ".claude" / "state" / "context-handoff"


def read_state(path):
    """step: the last step a notice was given for (-1: none). noticed: when.
    deadline_sent / stop_blocked: each said once per notice."""
    state = {"step": -1, "noticed": None, "deadline_sent": False,
             "stop_blocked": False}
    try:
        saved = json.loads(path.read_text())
        if isinstance(saved.get("step"), int):
            state["step"] = saved["step"]
        if isinstance(saved.get("noticed"), (int, float)):
            state["noticed"] = saved["noticed"]
        state["deadline_sent"] = saved.get("deadline_sent") is True
        state["stop_blocked"] = saved.get("stop_blocked") is True
    except (OSError, ValueError, AttributeError):
        pass
    return state


def write_state(path, state, now):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state))
        cutoff = now - STATE_TTL_SECONDS
        for old in path.parent.glob("*"):
            if old.stat().st_mtime < cutoff:
                old.unlink()
    except OSError:
        pass


def wording():
    """(where to write, what the check cannot see) for this folder. Without
    the helper there is no way to tell, and the repo wording is used."""
    if handoff_touch is None or handoff_touch.in_repo():
        return WRITE, UNSEEN
    return WRITE_FOLDER, UNSEEN_FOLDER


def respond(data, now):
    """The JSON object to print for this event, or None to stay silent."""
    session = data.get("session_id")
    # Inside a subagent the transcript is still the parent's, so a notice
    # there would go to the wrong model and use up the parent's step.
    if not session or data.get("agent_id"):
        return None
    enabled, cfg = settings()
    if not enabled:
        return None
    transcript_path = data.get("transcript_path")
    if not isinstance(transcript_path, str) or not transcript_path:
        return None
    found = context_tokens(transcript_path)
    if found is None:
        return None
    tokens, model = found
    if not model and isinstance(data.get("model_name"), str) and data["model_name"] != "auto":
        model = data["model_name"]
    # the session id comes from Claude Code, but it names a file, so keep it one
    name = "".join(c for c in str(session) if c.isalnum() or c in "-_")
    if not name:
        return None
    path = state_dir() / name
    state = read_state(path)
    size = window(cfg, model)
    first = size * cfg["first_percent"] // 100
    step_size = max(1, size * cfg["step_percent"] // 100)
    grace = cfg["grace_minutes"]
    fill = {"size": tokens // 1000, "first": first // 1000, "grace": grace,
            "seconds": grace * 60}
    event = data.get("hook_event_name", "PostToolBatch")
    noticed = state["noticed"]
    over = noticed is not None and now >= noticed + grace * 60

    if event == "Stop":
        if (noticed is None or tokens < first or state["stop_blocked"]
                or data.get("stop_hook_active")):
            return None
        # Waiting on subagents inside the grace is what the notice asked for.
        tasks = data.get("background_tasks")
        if not over and isinstance(tasks, list) and any(
                isinstance(t, dict) and t.get("type") in AGENT_TASKS
                for t in tasks):
            return None
        # Without the detector the hook cannot tell, so it never blocks.
        if handoff_touch is None or handoff_touch.touched_since(
                "@%d" % noticed, all_refs=True):
            return None
        state["stop_blocked"] = True
        state["deadline_sent"] = state["deadline_sent"] or over
        write_state(path, state, now)
        fill["write"], tail = wording()
        return {"decision": "block",
                "reason": (DEADLINE if over else STOP) % fill + tail}

    step = (tokens - first) // step_size if tokens >= first else -1
    text = None
    if step > state["step"]:
        state = {"step": step, "noticed": now, "deadline_sent": False,
                 "stop_blocked": False}
        fill["write"] = wording()[0]
        text = WIND_DOWN % fill
    elif step < state["step"]:
        state["step"] = step
        if step < 0:
            state["noticed"] = None  # back under the line: nothing to wind down
    elif over and not state["deadline_sent"]:
        state["deadline_sent"] = True
        # Without the detector the hook cannot tell, so it says nothing.
        if (handoff_touch is not None
                and not handoff_touch.touched_since("@%d" % noticed,
                                                    all_refs=True)):
            fill["write"], tail = wording()
            text = DEADLINE % fill + tail
    else:
        return None
    write_state(path, state, now)
    if text is None:
        return None
    return {"hookSpecificOutput": {"hookEventName": event,
                                   "additionalContext": text}}


def main(stdin_text, now):
    """What to print. Any failure prints nothing: it never fails the turn."""
    try:
        out = respond(json.loads(stdin_text), now)
        return json.dumps(out) if out else ""
    except Exception:
        return ""


if __name__ == "__main__":
    sys.stdout.write(main(sys.stdin.read(), time.time()))
    sys.exit(0)
