#!/bin/bash
# Cases of start.sh: the limit on agents in work (skills/space-cleanup/live_limit.py).
set -u
TESTS=$(cd "$(dirname "$0")" && pwd); HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=start_test_lib.sh
. "$TESTS/start_test_lib.sh"

wbin orca <<'ORCA'
#!/bin/bash
echo "$1 $2" >> "$T/calls"
case "$1 $2" in
  "worktree create") echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "worktree ps") cat "$T/ps.json" ;;
  "terminal read") echo '{"result":{"terminal":{"source":"screen","tail":["\u276f"]}}}' ;;
  "orchestration worker-start") echo "dispatchId=d workspace=id::/w/y" ;;
esac
ORCA
# Record each gh call, then answer as the shared fake gh does.
mv "$T/bin/gh" "$T/bin/gh-lib"
wbin gh <<'GH'
#!/bin/bash
echo "$*" >> "$T/gh-calls"; exec "$T/bin/gh-lib" "$@"
GH
python3 -c 'import json; print(json.dumps({"result": {"truncated": False, "worktrees": [{"hostId": "local", "agents": [{"state": "working"}] * 20}]}}))' > "$T/ps.json"
python3 "$HERE/../../tools/yw_models.py" reset --no-automations >/dev/null
echo '{"projects": {"alpha": {"repo": "o/alpha", "orca_repo_id": "rid-alpha", "orca_repo_ids": {"remote-a": "rid-remote"}}}}' > "$T/on.json"
STATE=$HOME/.orca/space-cleanup; mkdir -p "$STATE"
run() { # start.sh arguments. Prints the exit code.
  rm -rf "${T:?}/locks" "${T:?}/calls" "${T:?}/gh-calls"
  PROJECTS_JSON=$T/on.json START_LOCKS="$T/locks" bash "$HERE/start.sh" "$@" > "$T/out" 2>&1; echo $?
}
called() { grep -c -x "$1" "$T/calls" 2>/dev/null || true; }
said() { grep -c -- "$1" "$T/out"; }

check "at the limit: exit 12" "$(run 7 "$T/spec" 652 652)" 12
check "at the limit: says so" "$(said '^AT LIMIT: 20 agents in work, limit 20. No worker started.')" 1
check "at the limit: no lock and no workspace" "$([ -e "$T/locks" ] && echo lock || echo none):$(called 'worktree create')" "none:0"
check "at the limit: no gh call, so no branch" "$(cat "$T/gh-calls" 2>/dev/null)" ""
check "DRY prints the line and does not stop" "$(DRY=1 run 7 "$T/spec"):$(said '^LOAD per core ')" "0:1"
check "--on starts as today" "$(run --on remote-a 7 "$T/spec" 652 652):$(said '^LOAD per core ')" "0:0"
echo '{"exempt_projects": ["O/Alpha"]}' > "$STATE/config.local.json"
check "an exempt project starts at the limit" "$(run 7 "$T/spec" 652 652):$(called 'worktree create'):$(said 'o/alpha is exempt')" "0:1:1"
rm -f "$STATE/config.local.json"
echo 'not json' > "$T/ps.json"
# No ticket: live_clash.py refuses a ticket start on a list it cannot read.
check "a broken count warns and starts" "$(run 7 "$T/spec"):$(called 'worktree create'):$(said 'is NOT checked')" "0:1:1"

# The wait queue (skills/space-cleanup/start_queue.py): high load and a second computer that does not answer.
echo '{"result":{"truncated":false,"worktrees":[]}}' > "$T/ps.json"
python3 -c 'import json, sys; c = json.load(open(sys.argv[1])); c.update(queue_load_per_core=-1, state_dir=sys.argv[2]); json.dump(c, open(sys.argv[3], "w"))' \
  "$HERE/../../skills/space-cleanup/config.json" "$STATE" "$T/queue.json"
export SPACE_CLEANUP_CONFIG=$T/queue.json
echo '{"name": "alpha-bot"}' > "$BOT_HOME/bot.json"
date +%s > "$STATE/last_precheck"
notes() { ls "$STATE/queue" 2>/dev/null | wc -l | tr -d ' '; }
check "queue: exit 13" "$(YW_REMOTE_FAILED=1 run 7 "$T/spec" 652 652)" 13
check "queue: no lock, no workspace, no branch" "$([ -e "$T/locks/652" ] && echo lock || echo none):$(called 'worktree create'):$(grep -c '^issue develop 652 ' "$T/gh-calls")" "none:0:0"
check "queue: one note" "$(notes)" 1
check "queue: DRY does not stop" "$(DRY=1 YW_REMOTE_FAILED=1 run 7 "$T/spec" 652 652)" 0
check "queue: a fix start writes a PR note" "$(YW_REMOTE_FAILED=1 run --pr 9 7 "$T/spec" 652 652):$(notes):$(grep -l '"pr": "9"' "$STATE"/queue/*.json | wc -l | tr -d ' ')" "13:2:1"
check "queue: a good --on start removes the note of its key" "$(run --on remote-a 7 "$T/spec" 652 652):$(notes)" "0:1"
check "queue: a good local start removes its note and makes a branch" "$(YW_WAIT_CHECKED=1 run --pr 9 7 "$T/spec" 652 652):$(notes):$(grep -c '^issue develop 652 ' "$T/gh-calls")" "0:0:1"

# Two starts of one review on a busy computer: the lock of the first one answers, so no note starts a second.
again() { PROJECTS_JSON=$T/on.json START_LOCKS="$T/locks" bash "$HERE/start.sh" - "$T/adversarial.txt" pr-9 > "$T/out" 2>&1; echo $?; }
rm -rf "${T:?}/locks" "${T:?}/calls"
check "twice: the first review starts" "$(YW_WAIT_CHECKED=1 again)" 0
check "twice: the second one is locked and keeps no note" "$(YW_REMOTE_FAILED=1 again):$(said ': locked by '):$(notes)" "1:1:0"
# What a bot does on "Room now", hours later: it starts each noted review again, and the lock is old by then.
if [ "$(notes)" != 0 ]; then touch -t 202001010000 "$T/locks/pr-9-adversarial"; YW_WAIT_CHECKED=1 again >/dev/null; fi
check "twice: one worker at the end" "$(called 'orchestration worker-start')" 1
rm -rf "${T:?}/locks"
check "twice: a wait with no first start leaves no lock" "$(YW_REMOTE_FAILED=1 again):$([ -e "$T/locks/pr-9-adversarial" ] && echo lock || echo none):$(notes)" "13:none:1"
exit $fail
