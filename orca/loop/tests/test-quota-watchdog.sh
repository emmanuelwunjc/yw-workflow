#!/bin/bash
# Offline tests for Quota watchdog precheck and failover helper. Zero network.
# This file runs the real scripts as child processes: the precheck wrapper, the failover helper with
# real yw_models.py, failover.py and ask.sh, stock /usr/bin/python3, and the SKILL.md check. The rest
# of the state-machine matrix runs in one process (quota_watchdog_cases.py).
# Usage: bash test-quota-watchdog.sh
set -u
TESTS=$(cd "$(dirname "$0")" && pwd)
HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=patrol_test_lib.sh
. "$TESTS/patrol_test_lib.sh"

export HOME="$T/user-home" USERPROFILE="$T/user-home"
export SUBMIT_WAIT_SECS=0 CLOSE_POLL_SECS=60
mkdir -p "$HOME" "$T/home/locks" "$T/home/logs"
NOW_MS=$(python3 -c 'import time; print(int(time.time() * 1000))')
RECENT_MS=$((NOW_MS - 60000))

setup_watchdog_env() {
  reset_healthy
  export ALLOW_FAILOVER_MUTATIONS=1
  rm -rf "$T/home/failover" "$T/home/closing" "$T/home/logs" "$T/chats"
  mkdir -p "$T/home/locks" "$T/home/logs" "$T/chats"
  echo '{"preset": "claude"}' > "$HOME/.yw-models.json"
  cat > "$T/bots.json" <<'JSON'
{"ok": true, "result": {"bots": [
  {"id": "b_claude", "name": "Claude Bot", "agent": "claude"},
  {"id": "b_agy", "name": "Gemini Bot", "agent": "antigravity"}
]}}
JSON
  cat > "$T/autos.json" <<'JSON'
{"ok": true, "result": {"automations": [
  {"id": "a_new", "name": "Patrol", "agentId": "claude", "enabled": true, "bot": {"botId": "b_claude", "runsIn": "new"}},
  {"id": "a_chat", "name": "Daily Chat", "agentId": "claude", "enabled": true, "bot": {"botId": "b_claude", "runsIn": "chat"}},
  {"id": "a_qw", "name": "Quota watchdog", "agentId": "antigravity", "enabled": true,
   "bot": {"botId": "b_claude", "runsIn": "new", "agentSetup": {"agent": "antigravity", "launch": {"model": "gemini-pro-orchestrator-neon"}}}}
]}}
JSON
  cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $RECENT_MS, "lastAsked": "status?", "lastSaid": "All clear."}
]}}
JSON
  cat > "$T/chats/Gemini Bot.json" <<JSON
{"ok": true, "result": {"bot": "Gemini Bot", "chats": [
  {"id": "g_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $RECENT_MS, "lastAsked": "status?", "lastSaid": "All clear."}
]}}
JSON
  echo '{"ok": true, "result": {"item": {"number": 501, "status": "in_progress"}}}' > "$T/item-add.json"
  echo '{"ok": true, "result": {"item": {"number": 501, "status": "needs_you"}}}' > "$T/item-show.json"

  cat > "$T/bin/orca" <<'FAKE'
#!/bin/bash
echo "$*" >> "$T/orca.log"
case "$1 $2" in
  "worktree ps")
    [ -n "${ORCA_FAIL:-}" ] && { echo "orca down" >&2; exit 1; }
    cat "$T/ps.json" ;;
  "terminal read")
    h=""; for a in "$@"; do [ "$p" = "--terminal" ] && h=$a; p=$a; done
    if [ "$h" = "term_new" ]; then
      echo '{"result":{"terminal":{"handle":"term_new","source":"screen","status":"running","tail":["> "]}}}'
      exit 0
    fi
    [ -f "$T/term/$h.json" ] && cat "$T/term/$h.json" || { echo "no terminal $h" >&2; exit 1; } ;;
  "bot list") cat "$T/bots.json" ;;
  "bot chats")
    b=""; p=""
    for a in "$@"; do [ "$p" = "--bot" ] && b=$a; p=$a; done
    cat "$T/chats/$b.json" ;;
  "automations list") cat "$T/autos.json" ;;
  "bot item")
    case "$3" in
      add) cat "$T/item-add.json" ;;
      show) cat "$T/item-show.json" ;;
      list) cat "$T/items.json" ;;
      set) echo '{"ok":true,"result":{}}' ;;
      *) echo "UNKNOWN bot item $*" >&2; exit 99 ;;
    esac ;;
  "agent launch") echo '{"result":{"launch":{"outcome":{"kind":"terminal","handle":"term_new"}}}}' ;;
  "automations edit"|"terminal close"|"terminal send") echo '{"ok":true,"result":{}}' ;;
  "orchestration worker-stop") echo '{"ok":true,"result":{"processAction":"closed_agent_terminal"}}' ;;
  "orchestration worker-show") echo '{"ok":true,"result":{"dispatch":{"spec":"Resume task"}}}' ;;
  "orchestration worker-start") echo "dispatchId=d_new workspace=id::$T/ws/w1" ;;
  *) echo "UNKNOWN: orca $*" >&2; exit 99 ;;
esac
FAKE
  chmod +x "$T/bin/orca"
}

run_wd_precheck() {
  bash "$HERE/quota_watchdog_precheck.sh" "$@"
}

# 1. Healthy fast-path exits 1 and skips bot chats for non-Claude bots
setup_watchdog_env
out=$(run_wd_precheck); rc=$?
check "healthy exits 1 with HEALTHY" "$rc:$out" "1:HEALTHY"
check "passes --agent-wait to worktree ps" "$(grep -c '^worktree ps .*--agent-wait' "$T/orca.log")" "1"
check "skips orca bot chats for Gemini Bot" "$(grep -c 'Gemini Bot' "$T/orca.log")" "0"

# 2. Terminal worker + reviewer stopped at Anthropic quota -> exits 0 with QUOTA_TERMINAL lines
setup_watchdog_env
W1="$T/ws/w1"; WR="$T/ws/review-10"
mkdir -p "$W1" "$WR"
git -C "$W1" init -q -b feat/w1 && git -C "$W1" -c user.name=t -c user.email=t@t -c commit.gpgsign=false commit --allow-empty -qm "init"
git -C "$WR" init -q -b feat/r10 && git -C "$WR" -c user.name=t -c user.email=t@t -c commit.gpgsign=false commit --allow-empty -qm "init"
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$W1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "preview": "You've hit your limit · resets 11pm (America/New_York)",
   "agents": [{"agentType": "claude", "state": "idle", "address": "term_w1", "dispatchId": "d_w1", "taskTitle": "Work #1"}]},
  {"path": "$WR", "branch": "refs/heads/feat/r10", "displayName": "Review pr 10",
   "preview": "Claude usage limit reached. Your limit will reset at 3am.",
   "agents": [{"agentType": "claude", "state": "done", "address": "term_r10", "dispatchId": "d_r10", "taskTitle": "Review of PR 10."}]}
]}}
JSON
cat > "$T/term/term_w1.json" <<'JSON'
{"result": {"terminal": {"handle": "term_w1", "source": "screen", "status": "running",
  "tail": ["You've hit your limit · resets 11pm (America/New_York)"]}}}
JSON
cat > "$T/term/term_r10.json" <<'JSON'
{"result": {"terminal": {"handle": "term_r10", "source": "screen", "status": "running",
  "tail": ["Claude usage limit reached. Your limit will reset at 3am (America/New_York)."]}}}
JSON
out=$(run_wd_precheck); rc=$?
check "stopped worker+reviewer terminals exit 0" "$rc" "0"
check "emits QUOTA_TERMINAL for worker" "$(grep -c '^QUOTA_TERMINAL .*role=worker ' <<<"$out")" "1"
check "emits QUOTA_TERMINAL for reviewer" "$(grep -c '^QUOTA_TERMINAL .*role=reviewer ' <<<"$out")" "1"

# 6. Fail-open PRECHECK ERROR through the wrapper (exit 0)
setup_watchdog_env
out=$(ORCA_FAIL=1 run_wd_precheck); rc=$?
check "fail-open on worktree ps failure" "$rc:$(grep -c '^PRECHECK ERROR:' <<<"$out")" "0:1"

# 7. Watchdog failover helper: failover all, recover worker+reviewer, emit ONE deduped Needs you alert
setup_watchdog_env
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$W1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "preview": "You've hit your limit · resets 11pm (America/New_York)",
   "agents": [{"agentType": "claude", "state": "idle", "address": "term_w1", "dispatchId": "d_w1", "taskTitle": "Work #1"}]},
  {"path": "$WR", "branch": "refs/heads/feat/r10", "displayName": "Review pr 10",
   "preview": "Claude usage limit reached. Your limit will reset at 3am.",
   "agents": [{"agentType": "claude", "state": "done", "address": "term_r10", "dispatchId": "d_r10", "taskTitle": "Review of PR 10."}]}
]}}
JSON
cat > "$T/term/term_w1.json" <<'JSON'
{"result": {"terminal": {"handle": "term_w1", "source": "screen", "status": "running",
  "tail": ["You've hit your limit · resets 11pm (America/New_York)"]}}}
JSON
cat > "$T/term/term_r10.json" <<'JSON'
{"result": {"terminal": {"handle": "term_r10", "source": "screen", "status": "running",
  "tail": ["Claude usage limit reached. Your limit will reset at 3am (America/New_York)."]}}}
JSON
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastSaid": "You've hit your limit · resets 11pm (America/New_York)"}
]}}
JSON
out_act=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_act=$?
check "failover helper exits 0" "$rc_act" "0"
check "failover helper flipped claude yw-models overrides to antigravity" \
  "$(jq -r '[.overrides.cli.agent, .overrides.subagent.agent, .overrides.automation.agent] | join(",")' "$HOME/.yw-models.json")" \
  "antigravity,antigravity,antigravity"
check "failover helper updated runsIn=new automation and skipped Quota watchdog" \
  "$(grep -c '^automations edit a_new --agent antigravity --model gemini-pro-orchestrator-neon$' "$T/orca.log"):$(grep -c '^automations edit a_qw ' "$T/orca.log")" \
  "1:0"
check "failover helper relaunched both stopped worker and reviewer" \
  "$(grep -c "^agent launch --worktree path:$W1 " "$T/orca.log"):$(grep -c "^agent launch --worktree path:$WR " "$T/orca.log")" \
  "1:1"
check "failover helper emitted one Needs you alert listing Claude Bot" \
  "$(grep -c '^bot item add ' "$T/orca.log"):$(grep -c '^bot item set 501 .*--status needs-you' "$T/orca.log"):$(grep -c '^- Claude Bot:' "$T/orca.log")" \
  "1:1:2"
state_file="$T/home/logs/quota-watchdog-state.json"
check "quota-watchdog-state.json records alert_item 501 and Claude Bot" \
  "$(jq -r '[.alert_item, (.alerted_bots | join(","))] | join(":")' "$state_file")" "501:Claude Bot"

# 8. Stock macOS /usr/bin/python3 -I compatibility (Python 3.9.6 stdlib)
if [ -x /usr/bin/python3 ]; then
  setup_watchdog_env
  out_py=$(/usr/bin/python3 -I "$HERE/quota_watchdog.py" 2>&1); rc_py=$?
  check "/usr/bin/python3 -I quota_watchdog.py healthy exits 1" "$rc_py:$out_py" "1:HEALTHY"
  cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $RECENT_MS, "lastSaid": "You've hit your limit · resets 11pm"}
]}}
JSON
  out_py_hit=$(/usr/bin/python3 -I "$HERE/quota_watchdog.py" 2>&1); rc_py_hit=$?
  check "/usr/bin/python3 -I quota_watchdog.py hit exits 0" "$rc_py_hit:$(grep -c '^QUOTA_BOT_CHAT ' <<<"$out_py_hit")" "0:1"
  out_py_act=$(/usr/bin/python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_py_act=$?
  check "/usr/bin/python3 -I quota_watchdog_failover.py exits 0" "$rc_py_act:$(grep -c '^ALERT_SENT ' <<<"$out_py_act")" "0:1"
fi

# 9. B1: SKILL.md documents --runs-in new (never --runs-in chat with --agent antigravity)
qw_create=$(sed -n '/^orca automations create --name "Quota watchdog"/,/^```$/p' "$HERE/SKILL.md" | tr '\n' ' ')
check "SKILL.md Quota watchdog create uses --runs-in new" \
  "$(grep -c -- '--runs-in new' <<<"$qw_create"):$(grep -c -- '--runs-in chat' <<<"$qw_create")" \
  "1:0"

# Every other scenario, in one process.
python3 "$TESTS/quota_watchdog_cases.py" || fail=1

[ $fail = 0 ] && echo "test-quota-watchdog ok"
exit $fail
