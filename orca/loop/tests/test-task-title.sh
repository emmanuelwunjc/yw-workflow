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


for t in ("[Review] Review of PR 12", "[Review] Fix round of PR 12", "Review of PR 12.", "[QA] Review of PR 12",
          "Review PR 12", "Review: PR 12"):
    check(f"review in all readers: {t}", readers(t), (True,) * 4)
check("[Build] with reviewer in title and prompt is no review",
      readers("[Build] Show the reviewer verdict (#12)", "You are the reviewer"), (False,) * 4)
check("a [QA] title is no review", readers("[QA] Test the export"), (False,) * 4)

import task_title as tt  # noqa: E402

for t in (
    "Review prior findings, then repair the hook",
    "Review project docs and update them",
    "Review pre-push hook and fix it",
    "Review: private path rules need a repair",
):
    agent = {"state": "done", "taskTitle": "", "prompt": t, "agentType": "claude"}
    row = {"path": tmp + "/w", "branch": "refs/heads/feat/w", "displayName": "w", "agents": [agent]}
    check(f"builder text starting with review+pr-word is no review: {t[:24]}",
          (tt.is_review(t), failover._resolve_role("auto", tmp + "/w", row, agent)),
          (None, "worker"))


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
check("a ref that shows up after another goes, and a bare lock",
      run(tt.made, "Build", "Fix see PR (#3) 12 lock:abc in the block:list")[0], "[Build] Fix see in the block:list")
check("a restart leaves no broken bracket", run(tt.resumed, "worker", "[Build] Check the fix (#12, round 2)")[0],
      "[Build] Check the fix (#12, round 2)")
check("no second ticket number", run(tt.given, "Build", "[Build] Check the fix (#12, round 2)", "(#12)")[0],
      "[Build] Check the fix (#12, round 2)")
for label, text in (
    ("long words", "Check every single edge case in the long spec of PR 12"),
    ("long chars", "Review " + "x" * 70 + " PR 12"),
    ("long no pr", "One two three four five six seven eight nine"),
    ("char edge", "a" * 47 + " PR 12"),
):
    got = run(tt.made, "Review", text, own="12")[0]
    check(f"long reviewer title keeps PR 12 ({label})",
          ("PR 12" in got, len(got.split()) <= 7, len(got) <= 60, got.startswith("[Review] ")),
          (True, True, True, True))
got = run(tt.resumed, "reviewer", "Review of PR 12 (#7, round 2)")[0]
check("failover reviewer keeps PR 12 and round suffix",
      (got, len(got.split()) <= 7, len(got) <= 60),
      ("[Review] Review PR 12 (#7, round 2)", True, True))
got = run(tt.resumed, "reviewer", "[Review] Check every single edge PR 12 (#7, round 2)")[0]
check("failover reviewer keeps appended PR 12 and round suffix",
      ("PR 12" in got, got.endswith(" (#7, round 2)"), len(got.split()) <= 7, len(got) <= 60),
      (True, True, True, True))
check("lock inside parens keeps closing paren clean",
      run(tt.made, "Build", "a (lock:abc) b")[0], "[Build] A b")
for spec_line, want in (
    ("Merge main into the branch and repair.", "[Build] Merge main into the branch and"),
    ("Repair the two blocking findings.", "[Build] Repair the two blocking findings"),
):
    spec_path = tmp + "/worker-pr-spec.txt"
    with open(spec_path, "w", encoding="utf-8") as fh:
        fh.write(spec_line + "\n")
    check(f"worker --pr=12 spec without PR does not append PR 12: {spec_line[:24]}",
          run(tt.make, "worker", spec_path, pr="12")[0], want)
sys.exit(1 if bad else 0)
PY
then fail=1; fi

# start.sh, local and --on.
use_recording_orca
mv "$T/bin/gh" "$T/bin/gh.base"
wbin gh <<'GH'
#!/bin/bash
case " $* " in
  *" issue view "*" --json title "*) [ -f "$T/title-json" ] || exit 1; cat "$T/title-json" ;;
  *) exec "$T/bin/gh.base" "$@" ;;
esac
GH
python3 "$HERE/../../tools/yw_models.py" reset --no-automations >/dev/null
rm -f "$T/comments" "$T/start-fails"
echo '{"projects": {"alpha": {"repo": "o/alpha", "orca_repo_id": "rid-alpha", "orca_repo_ids": {"remote-a": "rid-remote"}}}}' > "$T/on.json"
printf 'Review PR 12 of the example. Read the diff.\n' > "$T/review.txt"
echo '{"title":"feat(loop): [QA] write the word on a new worker"}' > "$T/title-json"
title() { grep -A1 -x -- --task-title "$T/start-args" 2>/dev/null | tail -1; }
start() { # $1 = the loop folder, rest = start.sh arguments
  local loop=$1; shift; rm -rf "$T/locks" "$T/start-args"
  PROJECTS_JSON=$T/on.json START_LOCKS="$T/locks" bash "$loop/start.sh" "$@" > "$T/out" 2> "$T/err"
}
warned() { grep -q -- "$1" "$T/err" && echo warned || echo silent; }
for on in "" "--on remote-a"; do
  start "$HERE" $on 7 "$T/spec" 652 652
  check "ticket start ${on:-local}" "$(title)" "[Build] Write the word on a (#652)"
  # No antigravity worker starts with --on, so that reviewer is a Claude one.
  [ -z "$on" ] || python3 "$HERE/../../tools/yw_models.py" set reviewer claude sonnet - terminal --no-automations >/dev/null
  start "$HERE" $on - "$T/review.txt" pr-12
  check "reviewer start ${on:-local}" "$(title)" "[Review] Review PR 12 of the example"
  [ -z "$on" ] || python3 "$HERE/../../tools/yw_models.py" reset reviewer --no-automations >/dev/null
done
start "$HERE" --title "[QA] Test the export" 7 "$T/spec" 652 652
check "--title on a ticket start" "$(title)" "[QA] Test the export (#652)"
start "$HERE" --title="Test the export" - "$T/review.txt"
check "--title= without a word" "$(title):$(warned 'no department word')" "[Build] Test the export:warned"
for form in --title --title=; do
  if [ "$form" = --title ]; then start "$HERE" --title "" 7 "$T/spec" 652 652; else start "$HERE" --title= 7 "$T/spec" 652 652; fi
  check "an empty $form still starts, with a made title and a warning" \
    "$(title):$(warned 'empty --title')" "[Build] Write the word on a (#652):warned"
done
start "$HERE" --title "[QA] Test the export" - "$T/spec" pr-12
check "a reviewer title that does not read as review warns" "$(title):$(warned 'reviewer as a builder')" "[QA] Test the export:warned"
for pair in \
  "Review of PR 12. Check the diff.|[Review] Review of PR 12" \
  "Review PR 12 of the example. Read the diff.|[Review] Review PR 12 of the example" \
  "Review: PR 12. Check the diff.|[Review] Review PR 12" \
  "FIX ROUND of PR 12. Review ONLY the fix diff.|[Review] FIX ROUND of PR 12"; do
  line=${pair%%|*}; want=${pair#*|}
  printf '%s\n' "$line" > "$T/spec-r"
  start "$HERE" - "$T/spec-r"
  check "inferred reviewer start: ${line%%.*}" "$(title)" "$want"
done
printf 'FIX ROUND of PR 12: repair the findings\n' > "$T/spec-r"
start "$HERE" --pr 12 - "$T/spec-r"
check "--pr 12 fix round spec stays [Build]" "$(title)" "[Build] FIX ROUND of PR 12: repair"
printf 'Repair the reviewer verdict\n' > "$T/spec-r"
start "$HERE" - "$T/spec-r"
check "builder spec naming reviewer stays [Build]" "$(title)" "[Build] Repair the reviewer verdict"
start "$HERE" --title "   " 7 "$T/spec" 652 652; rc=$?
check "spaces-only --title makes title and warns" \
  "$([ -f "$T/start-args" ] && echo started):$(title):$(warned '--title')" "started:[Build] Write the word on a (#652):warned"
start "$HERE" --title $'\x07\x1b' 7 "$T/spec" 652 652; rc=$?
check "control-only --title makes title and warns" \
  "$([ -f "$T/start-args" ] && echo started):$(title):$(warned '--title')" "started:[Build] Write the word on a (#652):warned"
start "$HERE" 7 "$T/spec" 652 652 --title; rc=$?
check "trailing --title with no value makes title and warns" \
  "$([ "$rc" -ne 2 ] && echo not-2):$([ -f "$T/start-args" ] && echo started):$(title):$(warned '--title')" \
  "not-2:started:[Build] Write the word on a (#652):warned"
rm "$T/title-json"
start "$HERE" 7 "$T/spec" 652 652
check "a failed issue read still starts" "$(title):$(warned 'could not read the title')" "[Build] Fix (#652):warned"

# A copy of the plugin, to change the words file.
mkdir -p "$T/copy/orca" && cp -R "$HERE/../../tools" "$HERE/../../skills" "$HERE/../../hooks" "$T/copy/" && cp -R "$HERE" "$T/copy/orca/loop"
jq '.words += ["Design"]' "$HERE/task_titles.json" > "$T/copy/orca/loop/task_titles.json"
start "$T/copy/orca/loop" --title "[Design] Draw the new page" - "$T/review.txt"
check "a word added to the file is accepted" "$(title):$(warned 'unknown word')" "[Design] Draw the new page:silent"
echo '{' > "$T/copy/orca/loop/task_titles.json"
start "$T/copy/orca/loop" 7 "$T/spec" 652 652
check "a bad words file starts with no title and a warning" \
  "$([ -f "$T/start-args" ] && echo started):$(title):$(warned 'no task title')" "started::warned"

check "no copy of the old pattern in the readers" \
  "$(cat "$HERE"/{slots,patrol_check,patrol_quota}.py | grep -c 'adversarial review')" 0
exit $fail
