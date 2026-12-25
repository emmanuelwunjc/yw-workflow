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

State is one JSON file per session in ~/.claude/state/context-handoff/. Steps
are recorded per window size so alternating models do not clear another window's
notice. A real token drop below a recorded step (a /compact) lowers that
record, so growing back gives the notice again. Dropping below all recorded
lines ends the wind-down.

Never fails the turn: any error exits 0 with nothing printed. The one
deliberate block is the Stop check.
Config: [rules] context_handoff, and [context_handoff] first_percent /
step_percent / grace_minutes / windows / default_window, in .handrail.toml
(see handrail_config.py). A `windows` table in config adds to the default one.
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_io  # noqa: E402
from context_handoff_session import (
    STATE_TTL_SECONDS,
    TAIL_BYTES,
    USAGE_FIELDS,
    _entry_usage,
    context_tokens,
    read_state,
    state_dir,
    write_state,
)
from context_handoff_windows import (
    AGY_MODEL_PREFIXES,
    DEFAULTS,
    RULE,
    _agy_default_window,
    _load_agy_catalog_info,
    handrail_config,
    settings,
    window,
)
try:
    import handoff_touch
except Exception:  # a missing or broken helper leaves no detector: see respond()
    handoff_touch = None
HANDOFF = getattr(handoff_touch, "HANDOFF", "docs/HANDOFF.md")

# Background task types that are agents the grace waits for. A "shell" task,
# e.g. the notice's own sleep timer, is not one (#183).
AGENT_TASKS = ("subagent", "workflow")

WRITE = ("write the handoff now: load the yw-workflow:handoff skill. If this "
         "session merged any PR, run the handoff pass on a docs/handoff-* "
         "branch, whatever branch it is on. If this session merged nothing, "
         "write %s on a docs/handoff-* branch, or a `## Handoff notes` "
         "section in the PR body on any other branch, per the repo's rules. "
         "For a ticket you did not finish, push its branch and comment on the "
         "ticket where the work stopped. Then tell the user to start a fresh "
         "session." % HANDOFF)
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
UNSEEN_MERGED = " This check sees only %s." % HANDOFF
UNSEEN_FOLDER = (" This check sees only %s in a git repo, and this folder is "
                 "not a git repo. If you have written the handoff somewhere, "
                 "say where and stop again." % HANDOFF)


def wording(transcript_path=None):
    """(where to write, what the check cannot see) for this folder. Without
    the helper there is no way to tell, and the repo wording is used."""
    if handoff_touch is None or handoff_touch.in_repo():
        merged = (
            handoff_touch is not None
            and bool(transcript_path)
            and getattr(handoff_touch, "session_merged_pr",
                        lambda _p: False)(transcript_path)
        )
        return WRITE, (UNSEEN_MERGED if merged else UNSEEN)
    return WRITE_FOLDER, UNSEEN_FOLDER


def _step_for(tokens, size, cfg):
    """Step index (>= 0) at tokens for a given window size, or -1 below first."""
    first = size * cfg["first_percent"] // 100
    step_size = max(1, size * cfg["step_percent"] // 100)
    return (tokens - first) // step_size if tokens >= first else -1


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
        fill["write"], tail = wording(transcript_path)
        return {"decision": "block",
                "reason": (DEADLINE if over else STOP) % fill + tail}

    steps = state["steps"]
    key = str(size)
    prev = steps.get(key, -1)
    step = _step_for(tokens, size, cfg)
    dropped = False
    for w_key in list(steps):
        w_step = _step_for(tokens, int(w_key), cfg)
        if w_step < steps[w_key]:
            dropped = True
            if w_step < 0:
                del steps[w_key]
            else:
                steps[w_key] = w_step

    text = None
    if step > prev:
        steps[key] = step
        state = {"steps": steps, "noticed": now, "deadline_sent": False,
                 "stop_blocked": False}
        fill["write"] = wording(transcript_path)[0]
        text = WIND_DOWN % fill
    elif dropped:
        if not steps:
            state["noticed"] = None  # back under every line: nothing to wind down
    elif step >= 0 and over and not state["deadline_sent"]:
        state["deadline_sent"] = True
        # Without the detector the hook cannot tell, so it says nothing.
        if (handoff_touch is not None
                and not handoff_touch.touched_since("@%d" % noticed,
                                                    all_refs=True)):
            fill["write"], tail = wording(transcript_path)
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
    event = hook_io.event_or_exit(__file__, "Stop")  # its three events take the same line
    sys.stdout.write(main(json.dumps(event), time.time()))
    sys.exit(0)
