#!/bin/bash
# Cases of start.sh: stepped escalation, round lookup failures and --over.
set -u
TESTS=$(cd "$(dirname "$0")" && pwd); HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=start_test_lib.sh
. "$TESTS/start_test_lib.sh"

use_recording_orca
export PROJECTS_JSON=$T/projects.json
# Stepped escalation (#596, #701): 2 rounds raise effort, 4 change model, follow-up inherits, trial skipped, failover wins
echo '[{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"BLOCK 2","submitted_at":"2026-12-07T01:00:00Z"},{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"BLOCK 1","submitted_at":"2026-12-07T02:00:00Z"},{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"REVIEW 0","submitted_at":"2026-12-07T03:00:00Z"}]' > "$T/reviews-43.json"
echo '[{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"BLOCK 3","submitted_at":"2026-12-07T01:00:00Z"},{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"BLOCK 2","submitted_at":"2026-12-07T02:00:00Z"},{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"REVIEW 0","submitted_at":"2026-12-07T03:00:00Z"},{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"BLOCK 1","submitted_at":"2026-12-07T04:00:00Z"}]' > "$T/reviews-44.json"
cat > "$T/esc-projects.json" <<J
{"projects": {
  "demo-app": {"repo": "o/demo-app", "orca_repo_id": "rid-demo-app"},
  "alpha":  {"repo": "o/alpha",  "orca_repo_id": "rid-alpha"}}}
J
export PROJECTS_JSON=$T/esc-projects.json
python3 "$HERE/../../tools/yw_models.py" use claude --no-automations >/dev/null
rm -rf "$T/create-args" "$T/locks" "$BOT_HOME/logs"
bash "$HERE/start.sh" --project alpha --pr 43 - "$T/spec" >/dev/null 2>>"$T/err"
check "round-3 PR raises the pinned worker to claude sonnet high" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model sonnet --effort high --surface terminal'):$([ -f "$BOT_HOME/logs/escalation.log" ] && echo 1 || echo 0)" "1:1"
echo '[{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"BLOCK 2","submitted_at":"2026-12-07T01:00:00Z"}]' > "$T/reviews-41.json"
rm -rf "$T/create-args" "$T/locks" "$BOT_HOME/logs/escalation.log"
bash "$HERE/start.sh" --project alpha --pr 41 - "$T/spec" >/dev/null 2>>"$T/err"
check "1-round PR stays on pinned claude sonnet medium and writes no escalation.log" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model sonnet --effort medium --surface terminal'):$([ -f "$BOT_HOME/logs/escalation.log" ] && echo 1 || echo 0)" "1:0"
rm -f "$T/create-args"
bash "$HERE/start.sh" --project alpha --pr 44 - "$T/spec" >/dev/null 2>>"$T/err"
check "round-4 PR escalates the pinned worker to claude opus high" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model opus --effort high --surface terminal'):$([ -f "$BOT_HOME/logs/escalation.log" ] && echo 1 || echo 0)" "1:1"
# Reviewer on round-4 PR stays on pinned antigravity hydrogen medium and writes no escalation.log entry
rm -f "$T/create-args" "$T/locks" "$BOT_HOME/logs/escalation.log"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha - "$T/adversarial.txt" pr-44 >/dev/null 2>>"$T/err"
check "reviewer on round-4 PR stays on pinned antigravity hydrogen medium and writes no escalation line" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent antigravity --model gemini-4-hydrogen --effort medium --surface terminal'):$([ -f "$BOT_HOME/logs/escalation.log" ] && echo 1 || echo 0)" "1:0"
# Follow-up ticket naming Parent PR: #44 inherits the escalation
echo '{"body":"## ELI5\nFollow-up work.\n\nParent PR: #44\n"}' > "$T/issue-body"
echo '{"labels":[{"name":"type:bug"}],"title":"Follow up open findings"}' > "$T/issue-json"
rm -rf "$T/create-args" "$T/locks" "$BOT_HOME/logs/escalation.log"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" 600 600 >/dev/null 2>>"$T/err"
check "follow-up ticket with Parent PR #44 escalates to claude opus high" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model opus --effort high --surface terminal'):$([ -f "$BOT_HOME/logs/escalation.log" ] && echo 1 || echo 0)" "1:1"
rm -f "$T/issue-body"
# Antigravity routes: agy-week and agy-claude both escalate the pinned worker
python3 "$HERE/../../tools/yw_models.py" use agy-week --no-automations >/dev/null
rm -f "$T/create-args" "$BOT_HOME/logs/escalation.log"
bash "$HERE/start.sh" --project alpha --pr 44 - "$T/spec" >/dev/null 2>>"$T/err"
check "round-4 PR under agy-week escalates to claude opus high" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model opus --effort high --surface terminal'):$([ -f "$BOT_HOME/logs/escalation.log" ] && echo 1 || echo 0)" "1:1"
python3 "$HERE/../../tools/yw_models.py" use agy-claude --no-automations >/dev/null
rm -f "$T/create-args"
bash "$HERE/start.sh" --project alpha --pr 44 - "$T/spec" >/dev/null 2>>"$T/err"
check "round-4 PR under agy-claude escalates to claude opus high" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model opus --effort high --surface terminal'):$([ -f "$BOT_HOME/logs/escalation.log" ] && echo 1 || echo 0)" "1:1"
# --quota anthropic failover on round-4 PR uses no-gh antigravity hydrogen and logs failover won
python3 "$HERE/../../tools/yw_models.py" use hybrid --no-automations >/dev/null
python3 "$HERE/../../tools/yw_models.py" failover worker --quota anthropic --no-automations >/dev/null
git init -q --bare -b main "$T/esc-origin.git"
git clone -q "$T/esc-origin.git" "$T/esc-wt" 2>/dev/null
git -C "$T/esc-wt" -c user.name=T -c user.email=t@example.com commit --allow-empty -qm base
git -C "$T/esc-wt" push -q -u origin main
git -C "$T/esc-wt" checkout -q -b fix/44-review-fixes
git -C "$T/esc-wt" push -q -u origin fix/44-review-fixes
git -C "$T/esc-wt" checkout -q -b chore/no-gh-scratch-init origin/main
git -C "$T/esc-wt" branch -D fix/44-review-fixes >/dev/null
printf '{"result":{"worktree":{"path":"%s","branch":"refs/heads/chore/no-gh-scratch-init"}}}\n' "$T/esc-wt" > "$T/create-out"
rm -f "$T/create-args" "$T/term-create-args" "$BOT_HOME/logs/escalation.log"
bash "$HERE/start.sh" --project demo-app --pr 44 202 "$T/spec" >/dev/null 2>>"$T/err"
check "failover --quota anthropic on round-4 PR uses no-gh antigravity hydrogen and logs failover won" \
  "$(grep -cx -- --agent "$T/create-args"):$(grep -c -- 'agy --dangerously-skip-permissions --model gemini-4-hydrogen --effort medium' "$T/term-create-args"):$(grep -c 'project=demo-app ticket=202 pr=44 rounds=4 agent=antigravity model=gemini-4-hydrogen effort=medium failover (won over escalation)$' "$BOT_HOME/logs/escalation.log")" "0:1:1"
echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_cli"}}}}' > "$T/create-out"
python3 "$HERE/../../tools/yw_models.py" reset --no-automations >/dev/null

# A round lookup that fails starts no worker: gh cannot read the reviews or the ticket body, or the Parent PR line is unreadable.
no_start() { # $1 = case name, rest = start.sh arguments
  local name=$1 rc=0; shift
  rm -rf "$T/create-args" "$T/locks"
  START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha "$@" >/dev/null 2>&1 || rc=$?
  check "$name: start fails, no worktree, no ticket lock" \
    "$((rc != 0)):$([ -f "$T/create-args" ] && echo 1 || echo 0):$([ -d "$T/locks/600" ] && echo 1 || echo 0)" "1:0:0"
}
echo 'not json' > "$T/reviews-45.json"
no_start "gh fails on the review read" --pr 45 - "$T/spec"
echo 'not json' > "$T/issue-body"
no_start "gh fails on the ticket body read" 7 "$T/spec" 600 600
echo '{"body":"Parent PR: #abc\n"}' > "$T/issue-body"
no_start "unreadable Parent PR line" 7 "$T/spec" 600 600
rm -f "$T/issue-body"

# --over <pr>: the ticket starts over a PR that holds its files and passed review. The verdict is read again.
rev() { echo "{\"id\":$1,\"user\":{\"login\":\"${3:-yiming-reviewer[bot]}\"},\"state\":\"COMMENTED\",\"body\":\"$2\",\"submitted_at\":\"2026-12-07T0$1:00:00Z\"}"; }
say() { echo "You start from main. PR #$1 holds files you change and has passed review. After it merges, rebase onto main before you open your own PR."; }
echo "[$(rev 1 PASS)]" > "$T/reviews-60.json"; echo "[$(rev 1 'BLOCK 1'),$(rev 2 PASS)]" > "$T/reviews-61.json"
rm -rf "$T/start-args" "$T/locks"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha --over 60 --over 61 7 "$T/spec" 600 600 > "$T/out" 2>>"$T/err"
check "a PASS-holder clash starts: the brief names each PR" \
  "$(grep -cxF "$(say 60)" "$T/start-args"):$(grep -cxF "$(say 61)" "$T/start-args")" "1:1"
check "a PASS-holder start prints its line" "$(grep '^PASS_HOLDER' "$T/out" | tr '\n' '|')" \
  "PASS_HOLDER: #600 over PR #60|PASS_HOLDER: #600 over PR #61|"
rm -rf "$T/start-args" "$T/locks"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" 600 600 >/dev/null 2>>"$T/err"
check "a start with no --over has no PASS-holder sentence" "$(grep -c 'has passed review' "$T/start-args")" 0
echo "[$(rev 1 PASS),$(rev 2 'BLOCK 1')]" > "$T/reviews-62.json"
no_start "--over: a later BLOCK after a PASS" --over 62 7 "$T/spec" 600 600
echo "[$(rev 1 PASS someone)]" > "$T/reviews-63.json"
no_start "--over: an untrusted-login PASS" --over 63 7 "$T/spec" 600 600
no_start "--over: a PR in review" --over 64 7 "$T/spec" 600 600
echo 'not json' > "$T/reviews-65.json"
no_start "--over: a gh failure" --over 65 7 "$T/spec" 600 600
no_start "--over: one of two PRs has no PASS" --over 60 --over 64 7 "$T/spec" 600 600
no_start "--over: no ticket" --over 60 - "$T/spec"
no_start "--over: not a number" --over abc 7 "$T/spec" 600 600

[ $fail = 0 ] || [ ! -f "$T/err" ] || cat "$T/err"; exit $fail
