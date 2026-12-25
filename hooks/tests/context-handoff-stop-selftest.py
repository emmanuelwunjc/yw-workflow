#!/usr/bin/env python3
"""Self-test for context-handoff.py: the Stop block, and a missing or broken
helper module.

Fixtures and check() live in context_handoff_testkit.py.

Run: ./hooks/context-handoff-stop-selftest.py
"""
import json
import pathlib
import shutil
import time

from context_handoff_testkit import (
    HOOK, MIN, T0, Env, bash_line, blocked, check, context, deadline, finish,
    planner_line, silent, tool_error_line, usage_line, user_line, warned)

# --- a missing or broken helper module -------------------------------------------
# An install can lose handoff_touch.py or carry a broken one. The hook must still
# exit 0 silently, give the wind-down notice (it needs no detector), and never
# block a Stop or claim no handoff was written, since it cannot tell.
for label, helper in (("missing", None), ("raises", "raise RuntimeError('broken')\n")):
    e = Env()
    copy = e.tmp / "plugin"
    copy.mkdir()
    shutil.copy(HOOK, copy / "context-handoff.py")
    for helper_name in ("handrail_config.py", "context_handoff_windows.py",
                        "context_handoff_session.py", "handoff_merge.py", "hook_io.py"):
        shutil.copy(pathlib.Path(HOOK).with_name(helper_name), copy)
    if helper:
        (copy / "handoff_touch.py").write_text(helper)
    hook = str(copy / "context-handoff.py")
    check("helper %s: the wind-down notice still arrives" % label,
          warned(e.at(310_000, now=T0, hook=hook)), True)
    check("helper %s: no deadline notice" % label,
          silent(e.at(311_000, now=T0 + 15 * MIN, hook=hook)), True)
    check("helper %s: Stop is allowed, silently" % label,
          silent(e.stop(T0 + 16 * MIN, hook=hook)), True)
    check("helper %s: the script itself exits 0 silently on Stop" % label,
          silent(e.run(event="Stop", hook=hook)), True)

# --- the Stop check ------------------------------------------------------------
e = Env()
check("Stop with no state at all: allowed", silent(e.stop(T0)), True)
e.write(usage_line(100_000))
check("Stop below the threshold: allowed", silent(e.stop(T0)), True)
e.write(usage_line(310_000))
check("Stop past the threshold but before any notice: allowed",
      silent(e.stop(T0)), True)
check("and Stop itself gives no notice and records nothing",
      (e.home / ".claude" / "state" / "context-handoff" / "s1").exists(), False)

e = Env()
e.repo()  # the repo wording names the branch and the PR body
e.at(310_000, now=T0)
r = e.stop(T0 + 1, stop_hook_active=False)
reason = blocked(r)
check("Stop after the notice, no handoff: blocked", bool(reason), True)
check("the Stop block is exactly the documented shape",
      json.loads(r[1] or "{}"), {"decision": "block", "reason": reason})
check("the Stop block exits 0 and keeps stderr empty", (r[0], r[2]), (0, ""))
check("the reason repeats the instruction",
      "spawn no new subagents" in reason and "docs/HANDOFF.md" in reason
      and "## Handoff notes" in reason and "fresh session" in reason, True)
check("the Stop block requires a handoff pass when a PR was merged",
      "If this session merged any PR, run the handoff pass on a "
      "docs/handoff-* branch, whatever branch it is on." in reason
      and "If this session merged nothing" in reason, True)
check("the Stop block names the skill with its plugin prefix",
      "load the yw-workflow:handoff skill" in reason, True)
check("the reason lets a thread waiting on subagents stop again",
      "stop again and wait for them" in reason, True)
check("Stop blocks once: the next Stop is allowed", silent(e.stop(T0 + 2)), True)
check("Stop blocks once: also after the deadline",
      silent(e.stop(T0 + 99 * MIN)), True)

e = Env()
e.at(310_000, now=T0)
check("stop_hook_active true: never blocked",
      silent(e.stop(T0 + 1, stop_hook_active=True)), True)
check("and that Stop did not use up the block",
      bool(blocked(e.stop(T0 + 2, stop_hook_active=False))), True)

e = Env()
e.at(310_000, now=T0)
running = [{"id": "t1", "type": "subagent", "status": "running"}]
check("inside the grace with background work in flight: Stop is allowed",
      silent(e.stop(T0 + 1, background_tasks=running)), True)
check("the same once the grace is over: blocked",
      bool(blocked(e.stop(T0 + 15 * MIN, background_tasks=running))), True)

# The timer the notice asks for is itself a background task (#183). A shell
# task alone is not a subagent to wait for, so it does not let the Stop through.
sleep = [{"id": "b1", "type": "shell", "status": "running",
          "description": "sleep 900", "command": "sleep 900"}]
e = Env()
e.at(310_000, now=T0)
reason = blocked(e.stop(T0 + 1, background_tasks=sleep))
check("inside the grace, only the sleep timer running: blocked", bool(reason), True)
check("and the block is the STOP text, not the deadline text",
      "stop again and wait for them" in reason
      and "grace for running subagents is over" not in reason, True)
check("and it blocks once", silent(e.stop(T0 + 2, background_tasks=sleep)), True)

for kind in ("subagent", "workflow"):
    e = Env()
    e.at(310_000, now=T0)
    tasks = sleep + [{"id": "a1", "type": kind, "status": "running",
                      "description": "x"}]
    check("inside the grace, the timer and a %s running: allowed" % kind,
          silent(e.stop(T0 + 1, background_tasks=tasks)), True)

e = Env()
e.at(310_000, now=T0)
check("malformed background_tasks entries count as no subagent: blocked",
      bool(blocked(e.stop(T0 + 1, background_tasks=["x", None, {"type": 3}]))),
      True)
e = Env()
e.at(310_000, now=T0)
check("background_tasks that is no list counts as no subagent: blocked",
      bool(blocked(e.stop(T0 + 1, background_tasks=5))), True)

e = Env()
e.at(310_000, now=T0)
reason = blocked(e.stop(T0 + 15 * MIN))
check("Stop after the deadline blocks with the deadline instruction",
      "grace for running subagents is over" in reason and "TaskStop" in reason, True)
check("the Stop block after the deadline names the skill with its plugin prefix",
      "load the yw-workflow:handoff skill" in reason, True)
check("and the deadline notice is not said a second time",
      silent(e.at(311_000, now=T0 + 16 * MIN)), True)

e = Env()
e.repo()
e.at(310_000, now=T0)
reason = blocked(e.stop(T0 + 15 * MIN))
check("Stop after the deadline in a git repo requires a handoff pass on merge",
      "If this session merged any PR, run the handoff pass on a "
      "docs/handoff-* branch, whatever branch it is on." in reason
      and "If this session merged nothing" in reason, True)

e = Env()
e.at(310_000, now=T0)
e.write(usage_line(310_000))
check("Stop inside a subagent (agent_id): allowed",
      silent(e.stop(T0 + 1, agent_id="a1")), True)

e = Env()
e.at(310_000, now=T0)
e.write(usage_line(40_000))
check("Stop after a /compact back under the threshold: allowed",
      silent(e.stop(T0 + 1)), True)

e = Env()
e.at(310_000, now=T0)
e.stop(T0 + 1)
e.at(410_000, now=T0 + 2)
check("a new step's wind-down can block one Stop of its own",
      bool(blocked(e.stop(T0 + 3))), True)

# the script itself, on the real clock: what Claude Code runs
e = Env()
e.at(310_000)
check("the notice time defaults to the real clock",
      abs((e.state().get("noticed") or 0) - time.time()) < 60, True)
r = e.run(event="Stop")
check("the script prints the Stop block", bool(blocked(r)), True)

# --- PR-body exit omitted after a PR merge (#67) -----------------------------
def merged_env(*lines):
    env = Env()
    env.repo()
    env.write(*lines, usage_line(310_000))
    warned(env.run(now=T0))
    return env


e = merged_env(user_line(), bash_line("gh pr merge 65 --squash"))
reason = blocked(e.stop(T0 + 1))
check("merged PR Stop block omits the PR-body exit",
      bool(reason) and "already in the PR body" not in reason
      and "say so and stop again" not in reason
      and "This check sees only docs/HANDOFF.md." in reason, True)

e = merged_env(user_line(), bash_line("gh pr merge 65 --squash"))
d = e.run(now=T0 + 15 * MIN)
text = context(d[1])
check("merged PR deadline notice omits the PR-body exit",
      deadline(d) and "already in the PR body" not in text
      and "say so and stop again" not in text
      and "This check sees only docs/HANDOFF.md." in text, True)
reason = blocked(e.stop(T0 + 16 * MIN))
check("merged PR Stop after deadline omits the PR-body exit",
      bool(reason) and "already in the PR body" not in reason, True)

e = merged_env(user_line(), bash_line("gh pr merge 65 --squash"),
               bash_line("git checkout -b docs/handoff-1205", call_id="t2"))
reason = blocked(e.stop(T0 + 1))
check("merged PR with handoff branch but untouched handoff still omits PR-body exit",
      bool(reason) and "already in the PR body" not in reason, True)
e.write(user_line(), bash_line("gh pr merge 65 --squash"), usage_line(410_000))
e.run(now=T0 + 2)
e.commit_handoff(when=T0 + 3)
check("merged PR with committed handoff allows Stop", silent(e.stop(T0 + 4)), True)

e = merged_env(user_line(), json.dumps({
    "type": "PLANNER_RESPONSE", "input_tokens": 1000, "cache_read_tokens": 309_000,
    "tool_calls": [{"name": "run_command", "args": {"CommandLine": "gh pr merge 65"}}],
}))
reason = blocked(e.stop(T0 + 1))
check("agy PLANNER_RESPONSE run_command merge omits the PR-body exit",
      bool(reason) and "already in the PR body" not in reason, True)

e = merged_env(
    user_line(),
    json.dumps({
        "type": "PLANNER_RESPONSE", "input_tokens": 1000, "cache_read_tokens": 309_000,
        "tool_calls": [{"name": "run_command", "args": {"CommandLine": json.dumps("gh pr merge 65")}}],
    }),
    json.dumps({"type": "GENERIC", "status": "DONE", "content": "Created At: t1\nCompleted At: t2\nCommand exited with code 0.\n"}),
)
reason = blocked(e.stop(T0 + 1))
check("agy JSON-quoted CommandLine merge omits the PR-body exit",
      bool(reason) and "already in the PR body" not in reason, True)

for label, gen in (
    ("GENERIC ERROR", {"type": "GENERIC", "status": "ERROR", "error": "blocked"}),
    ("GENERIC exit 1", {"type": "GENERIC", "status": "DONE", "content": "Created At: t1\nCompleted At: t2\nCommand exited with code 1.\n"}),
):
    e = merged_env(
        user_line(),
        json.dumps({
            "type": "PLANNER_RESPONSE", "input_tokens": 1000, "cache_read_tokens": 309_000,
            "tool_calls": [{"name": "run_command", "args": {"CommandLine": json.dumps("gh pr merge 65")}}],
        }),
        json.dumps(gen),
    )
    reason = blocked(e.stop(T0 + 1))
    check("agy failed merge (%s) keeps the PR-body exit" % label,
          bool(reason) and "already in the PR body" in reason, True)

for label, lines in (
    ("quoted echo", (user_line(), bash_line('echo "gh pr merge 65"'))),
    ("non-merge gh pr view", (user_line(), bash_line("gh pr view 65"))),
    ("gh pr merge --help", (user_line(), bash_line("gh pr merge --help"))),
    ("failed gh pr merge", (user_line(), bash_line("gh pr merge 65"), tool_error_line())),
    ("prose text mention", (json.dumps({"type": "assistant", "message": {
        "role": "assistant", "content": [{"type": "text", "text": "gh pr merge 65"}]}}),)),
):
    e = merged_env(*lines)
    reason = blocked(e.stop(T0 + 1))
    check("non-merge (%s) keeps the PR-body exit" % label,
          bool(reason) and "already in the PR body" in reason, True)

finish("stop")
