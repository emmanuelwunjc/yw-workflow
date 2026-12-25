#!/bin/bash
# Offline tests for in-place failover helper (orca/loop/failover.py). Zero network.
# Usage: bash test-failover.sh
set -u
TESTS=$(cd "$(dirname "$0")" && pwd)
HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=patrol_test_lib.sh
. "$TESTS/patrol_test_lib.sh"

export ALLOW_FAILOVER_MUTATIONS=1
export HOME="$T/user-home" USERPROFILE="$T/user-home"
export SUBMIT_WAIT_SECS=0 CLOSE_POLL_SECS=60
mkdir -p "$HOME" "$T/home/locks"

# Real git worktree for git status/branch/log checks
W="$T/ws/w1"
mkdir -p "$W"
git -C "$W" init -q -b feat/w1
git -C "$W" -c user.name=t -c user.email=t@t -c commit.gpgsign=false commit --allow-empty -qm "initial commit"
echo "uncommitted work" > "$W/wip.txt"

setup_failover_env() {
  : > "$T/orca.log"
  rm -rf "$T/home/locks" "$T/home/failover" "$T/home/closing" "$T/home/logs" "$T"/term/* "$T/launch.json" "$T/worker-show.json"
  mkdir -p "$T/home/locks"
  echo '{"preset": "claude"}' > "$HOME/.yw-models.json"
  cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$W", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "agents": [{"agentType": "claude", "state": "done", "address": "term_old", "dispatchId": "d_old",
               "taskTitle": "Finish #10", "prompt": "Work #10", "lastAssistantMessage": "Stopped at limit"}]}
]}}
JSON
  cat > "$T/worker-show.json" <<'JSON'
{"ok": true, "result": {"dispatch": {"spec": "Original spec for ticket #10"}}}
JSON
  cat > "$T/term/term_new.json" <<'JSON'
{"result": {"terminal": {"handle": "term_new", "source": "screen", "status": "running", "tail": ["> "]}}}
JSON
}

# 1. End-to-end failover: flip config first, capture git state, settle old, relaunch, retry Enter, log UTC+ET
setup_failover_env
# Simulate brief initially unsent, then sent after Enter retry
cat > "$T/bin/orca" <<'FAKE'
#!/bin/bash
echo "$*" >> "$T/orca.log"
case "$1 $2" in
  "worktree ps") cat "$T/ps.json" ;;
  "orchestration worker-show")
    if [[ " $* " == *" d_old "* ]]; then cat "$T/worker-show.json"; else echo '{"ok":true,"result":{}}'; fi ;;
  "orchestration worker-stop") echo '{"ok":true,"result":{"processAction":"closed_agent_terminal"}}' ;;
  "terminal close") echo '{"ok":true,"result":{}}' ;;
  "agent launch")
    # Record active worker config at launch time to verify failover flipped ~/.yw-models.json first
    cat "$HOME/.yw-models.json" > "$T/models-at-launch.json"
    [ -f "$T/launch.json" ] && cat "$T/launch.json" || echo '{"result":{"launch":{"outcome":{"kind":"terminal","handle":"term_new"}}}}' ;;
  "orchestration worker-start") echo "dispatchId=d_new workspace=id::$T/ws/w1" ;;
  "terminal read")
    c=$(grep -c '^terminal read ' "$T/orca.log")
    if [ "${FORCE_UNSENT:-0}" = 1 ] || [ "$c" -eq 1 ]; then
      echo '{"result":{"terminal":{"handle":"term_new","source":"screen","status":"running","tail":["> RESUME: continue"]}}}'
    else
      echo '{"result":{"terminal":{"handle":"term_new","source":"screen","status":"running","tail":["> "]}}}'
    fi ;;
  "terminal send") echo '{"ok":true,"result":{}}' ;;
  *) echo "UNKNOWN: orca $*" >&2; exit 99 ;;
esac
FAKE
chmod +x "$T/bin/orca"

out=$(python3 -I "$HERE/failover.py" --worktree "$W" --item 10 2>&1); rc=$?
check "failover exits 0" "$rc" "0"
check "failover prints dispatchId and terminal" "$(grep -c '^dispatchId=d_new$' <<<"$out"):$(grep -c '^terminal=term_new$' <<<"$out")" "1:1"
check "failover retries Enter when brief initially unsent" "$(grep -c '^brief: unsent in term_new, sent Enter again (1)$' <<<"$out"):$(grep -c '^brief: sent$' <<<"$out")" "1:1"
check "config flipped claude roles to antigravity BEFORE agent launch" \
  "$(jq -r '[.overrides.cli.agent, .overrides.subagent.agent, .overrides.automation.agent] | join(",")' "$T/models-at-launch.json")" "antigravity,antigravity,antigravity"
check "agent launch uses flags from yw_models.py (no hardcoded claude)" \
  "$(grep -c '^agent launch --worktree path:'"$W"' --agent antigravity ' "$T/orca.log")" "1"
check "the restart keeps a task title with a department word" \
  "$(grep -c -- '--task-title \[Build\] Finish' "$T/orca.log")" "1"
check "old terminal closed individually (never --all)" \
  "$(grep -c '^terminal close --terminal term_old --json$' "$T/orca.log"):$(grep -c -- '--all' "$T/orca.log")" "1:0"
check "worker-stop settled old dispatch" "$(grep -c '^orchestration worker-stop --dispatch d_old --json$' "$T/orca.log")" "1"
check "worker-start used --spec-file and --item 10" \
  "$(grep -c '^orchestration worker-start --terminal term_new --spec-file .*w1\.txt --item 10 --task-title .*$' "$T/orca.log")" "1"
spec_txt=$(cat "$T/home/failover/w1.txt")
check "resume spec captures branch, dirty file, prior spec, and BOT_HOME rules" \
  "$(grep -c 'Branch: feat/w1' <<<"$spec_txt"):$(grep -c 'wip.txt' <<<"$spec_txt"):$(grep -c 'Original spec for ticket #10' <<<"$spec_txt"):$(grep -c 'Stopped at limit' <<<"$spec_txt")" "1:1:1:1"
check "close_done watcher registered" "$([ -f "$T/home/closing/d_new" ] && echo 1 || echo 0)" "1"
check "failover.log records UTC and ET timestamps" \
  "$(grep -cE 'Z [0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2} (EST|EDT) path=.* item=10 old=term_old new=term_new dispatch=d_new brief=sent' "$T/home/logs/failover.log")" "1"
check "lock released after completion" "$([ -d "$T/home/locks/failover-w1" ] && echo held || echo free)" "free"

# 2. Idempotency: non-Claude agent already working -> ALREADY_RELAUNCHED, zero mutations
rm -f "$T/home/closing/"*
: > "$T/orca.log"
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$W", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "agents": [{"agentType": "antigravity", "state": "working", "address": "term_new", "dispatchId": "d_new"}]}
]}}
JSON
out_idem=$(python3 -I "$HERE/failover.py" --worktree "$W" 2>&1); rc_idem=$?
check "ALREADY_RELAUNCHED exits 0 with zero mutations" \
  "$rc_idem:$out_idem:$(grep -cE '^(agent launch|terminal close|orchestration worker-(stop|start))' "$T/orca.log")" "0:ALREADY_RELAUNCHED:0"

# 3. Per-worktree lock busy -> exits 1
setup_failover_env
mkdir -p "$T/home/locks/failover-w1"
out_busy=$(python3 -I "$HERE/failover.py" --worktree "$W" 2>&1); rc_busy=$?
check "fresh lock blocks concurrent failover" "$rc_busy:$(grep -c 'BUSY:' <<<"$out_busy")" "1:1"
rmdir "$T/home/locks/failover-w1"

# 4. Brief remains unsent -> exit 3
setup_failover_env
out_unsent=$(FORCE_UNSENT=1 SUBMIT_TRIES=1 python3 -I "$HERE/failover.py" --worktree "$W" 2>&1); rc_unsent=$?
check "unsent brief exits 3" "$rc_unsent:$(grep -c '^brief: unsent$' <<<"$out_unsent")" "3:1"

# 5. Launch returns non-terminal -> exit 1 and keeps resume spec intact; rerun reuses spec
setup_failover_env
echo '{"result":{"launch":{"outcome":{"kind":"chat","handle":"chat_1"}}}}' > "$T/launch.json"
out_chat=$(python3 -I "$HERE/failover.py" --worktree "$W" 2>&1); rc_chat=$?
check "non-terminal launch fails cleanly and preserves spec" \
  "$rc_chat:$([ -s "$T/home/failover/w1.txt" ] && echo 1 || echo 0)" "1:1"

# 6. Rerun after step 5/6 failure (old terminal gone, existing resume spec preserved)
rm -f "$T/launch.json"
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$W", "branch": "refs/heads/feat/w1", "displayName": "W1", "agents": []}
]}}
JSON
out_rerun=$(python3 -I "$HERE/failover.py" --worktree "$W" --item 10 2>&1); rc_rerun=$?
check "rerun after failed launch succeeds and preserves original task" \
  "$rc_rerun:$(grep -c 'Original spec for ticket #10' "$T/home/failover/w1.txt")" "0:1"

# 7. --scope role --quota anthropic flips worker and writes non-exhausted reviewer override
setup_failover_env
out_scope=$(python3 -I "$HERE/failover.py" --worktree "$W" --item 10 --scope role --quota anthropic 2>&1); rc_scope=$?
check "--scope role --quota anthropic flips worker and sets antigravity reviewer override" \
  "$rc_scope:$(jq -r '.overrides | [.worker.agent, .reviewer.agent] | join(",")' "$T/models-at-launch.json")" "0:antigravity,antigravity"

check "FAILOVER_REPORT names the written reviewer override" \
  "$(grep -c '^FAILOVER_REPORT: .* reviewer_override=antigravity/gemini-4-hydrogen ' <<<"$out_scope")" "1"

# 7b. No reviewer override written: FAILOVER_REPORT has no such field
setup_failover_env
echo '{"preset": "claude", "role_pools": {"reviewer": [{"agent": "antigravity", "model": "gemini-4-hydrogen", "effort": "medium", "surface": "terminal", "weight": 1}]}}' > "$HOME/.yw-models.json"
out_none=$(python3 -I "$HERE/failover.py" --worktree "$W" --scope role --quota anthropic 2>&1); rc_none=$?
check "no reviewer override written, no reviewer_override field" \
  "$rc_none:$(grep -c '^FAILOVER_REPORT: ' <<<"$out_none"):$(grep -c 'reviewer_override=' <<<"$out_none")" "0:1:0"

# 8. Reviewer workspace (--role auto) uses reviewer flags, omits worker-rules.txt, prepends reviewer header
setup_failover_env
WR="$T/ws/review-10"
mkdir -p "$WR"
git -C "$WR" init -q -b feat/w1
git -C "$WR" -c user.name=t -c user.email=t@t -c commit.gpgsign=false commit --allow-empty -qm "initial commit"
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$WR", "branch": "refs/heads/feat/w1", "displayName": "Review pr 10",
   "agents": [{"agentType": "claude", "state": "done", "address": "term_old", "dispatchId": "d_old",
               "taskTitle": "Review of PR 10.", "prompt": "Review of PR 10.", "lastAssistantMessage": "Stopped at limit"}]}
]}}
JSON
cat > "$T/worker-show.json" <<'JSON'
{"ok": true, "result": {"dispatch": {"spec": "Review of PR 10.\nInspect the diff."}}}
JSON
out_rev=$(python3 -I "$HERE/failover.py" --worktree "$WR" 2>&1); rc_rev=$?
rev_spec=$(cat "$T/home/failover/review-10.txt")
check "reviewer failover exits 0, uses reviewer header, omits worker-rules.txt" \
  "$rc_rev:$(grep -c 'RESUME REVIEWER' <<<"$rev_spec"):$(grep -c 'GitHub PR reviews' <<<"$rev_spec"):$(grep -c 'Standing rules for every loop worker' <<<"$rev_spec")" "0:1:1:0"

# 9. Antigravity reviewer under hybrid fails over to Claude on agy quota, logs role/from/to/reason, and prints FAILOVER_REPORT
setup_failover_env
echo '{"preset": "hybrid"}' > "$HOME/.yw-models.json"
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$WR", "branch": "refs/heads/feat/w1", "displayName": "Review pr 10",
   "agents": [{"agentType": "antigravity", "model": "gemini-4-hydrogen", "state": "done",
               "address": "term_agy_old", "dispatchId": "d_old", "taskTitle": "Review of PR 10.", "prompt": "Review of PR 10."}]}
]}}
JSON
out_agy=$(python3 -I "$HERE/failover.py" --worktree "$WR" 2>&1); rc_agy=$?
check "antigravity reviewer fails over to claude sonnet on agy quota, logs and reports" \
  "$rc_agy:$(grep -c '^terminal close --terminal term_agy_old --json$' "$T/orca.log"):$(grep -c '^agent launch .* --agent claude --model sonnet ' "$T/orca.log"):$(grep -c 'role=reviewer from=antigravity/gemini-4-hydrogen to=claude/sonnet reason=agy-quota-exhausted' "$T/home/logs/failover.log"):$(grep -c '^FAILOVER_REPORT: .*role=reviewer from=antigravity/gemini-4-hydrogen to=claude/sonnet reason=agy-quota-exhausted' <<<"$out_agy")" "0:1:1:1:1"

# 10. Stock macOS /usr/bin/python3 -I compatibility
if [ -x /usr/bin/python3 ]; then
  setup_failover_env
  out_sys=$(/usr/bin/python3 -I "$HERE/failover.py" --worktree "$W" --item 10 2>&1); rc_sys=$?
  check "/usr/bin/python3 -I failover.py exits 0" "$rc_sys:$(grep -c '^brief: sent$' <<<"$out_sys")" "0:1"
fi

[ $fail = 0 ] && echo "test-failover ok"
exit $fail
