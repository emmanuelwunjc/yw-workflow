#!/bin/bash
# The department word in task titles (#926): task_title.py, the four review readers, and start.sh with a
# fake gh and orca. No network. Usage: bash test-task-title.sh
set -u
TESTS=$(cd "$(dirname "$0")" && pwd); HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=start_test_lib.sh
. "$TESTS/start_test_lib.sh"

# The readers, and the titles that task_title.py makes.
echo "{\"projects\": {\"alpha\": {\"repo\": \"o/alpha\", \"ws_root\": \"$T\"}}}" > "$T/readers.json"
if ! PROJECTS_JSON="$T/readers.json" python3 -I - "$HERE" "$T" <<'PY'
import contextlib, io, sys
here, tmp = sys.argv[1:3]
sys.path[:0] = [here, here + "/../../tools"]
bad = []


def check(name, got, want):
    print(f"ok   {name}" if got == want else f"FAIL {name}: want {want!r}, got {got!r}")
    bad.extend([] if got == want else [name])


import failover, patrol_check, patrol_quota, slots  # noqa: E402

slots.WS = tmp + "/"
BANNER = "You've hit your usage limit. Your limit will reset at 5pm."


def readers(title, prompt="x"):
    """What each of the four readers says: True is a reviewer."""
    agent = {"state": "working", "taskTitle": title, "prompt": prompt, "agentType": "claude"}
    row = {"path": tmp + "/w", "branch": "refs/heads/feat/w", "displayName": "w", "agents": [agent]}
    stopped = {**row, "agents": [{**agent, "state": "done", "address": "term_q", "lastAssistantMessage": BANNER}]}
    return (not slots.live([row], {}), not patrol_check.index_worktrees([row])["live_non_review"],
            patrol_quota.scan([stopped])[0]["review"],
            failover._resolve_role("auto", tmp + "/w", row, agent) == "reviewer")


for t in ("[Review] Review of PR 12", "[Review] Fix round of PR 12", "Review of PR 12.", "[QA] Review of PR 12"):
    check(f"review in all readers: {t}", readers(t), (True,) * 4)
check("[Build] with reviewer in title and prompt is no review",
      readers("[Build] Show the reviewer verdict (#12)", "You are the reviewer"), (False,) * 4)
check("a [QA] title is no review", readers("[QA] Test the export"), (False,) * 4)

import task_title as tt  # noqa: E402


def run(fn, *a, **k):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        return fn(*a, **k), err.getvalue()


check("typo title", run(tt.made, "Build", "fix(guards): typo", issue=True, suffix="(#12)")[0], "[Build] Typo (#12)")
check("a short title warns", "4 to 7 words" in run(tt.made, "Build", "typo", suffix="(#12)")[1], True)
noisy = "Fix #3 PR 4 PR#5 PR-6 PR7 PR_8 [lock:ab] the\x07 thing\x00\n now"
check("other numbers, lock text and control characters go", run(tt.made, "Build", noisy, suffix="(#12)")[0],
      "[Build] Fix the thing now (#12)")
check("a review keeps its own PR", run(tt.made, "Review", "Review of PR 12 after PR 9", own="12")[0],
      "[Review] Review of PR 12 after")
for text in ("one two three four five six seven eight nine", "x" * 90, "Add " + "y" * 90):
    got = run(tt.made, "Build", text, suffix="(#12)")[0]
    check(f"limits and whole suffix for {text[:12]}", (len(got.split()) <= 7, len(got) <= 60, got.endswith(" (#12)")),
          (True, True, True))
got, err = run(tt.given, "Build", "[QA] Test the export", "(#12)")
check("a given title stays", (got, err), ("[QA] Test the export (#12)", ""))
got, err = run(tt.given, "Build", "Test\x07 the\n export")
check("a given title without a word is cleaned and tagged", (got, "no department word" in err),
      ("[Build] Test the export", True))
check("an unknown word warns", "unknown word" in run(tt.given, "Build", "[Nope] Test the export")[1], True)
check("failover keeps the old word", run(tt.resumed, "worker", "[QA] Test the export (#12)")[0],
      "[QA] Test the export (#12)")
check("failover cuts a long old title", run(tt.resumed, "worker", "[Build] a b c d e f g h PR 9 (#12)")[0],
      "[Build] A b c d e (#12)")
check("failover keeps the reviewed PR", run(tt.resumed, "reviewer", "Review of PR 12.")[0], "[Review] Review of PR 12")
check("failover, empty title", [run(tt.resumed, r, "")[0] for r in ("worker", "reviewer")],
      ["[Build] Resume the stopped work", "[Review] Resume the stopped work"])
sys.exit(1 if bad else 0)
PY
then fail=1; fi

exit $fail
