#!/bin/bash
# Offline tests for Quota watchdog precheck and failover helper. Zero network.
# Usage: bash test-quota-watchdog.sh
set -u
TESTS=$(cd "$(dirname "$0")" && pwd)
HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=patrol_test_lib.sh
. "$TESTS/patrol_test_lib.sh"

export HOME="$T/user-home"
export SUBMIT_WAIT_SECS=0 CLOSE_POLL_SECS=60
mkdir -p "$HOME" "$T/home/locks" "$T/home/logs"
NOW_MS=$(python3 -c 'import time; print(int(time.time() * 1000))')
RECENT_MS=$((NOW_MS - 60000))
NEWER_MS=$((NOW_MS - 10000))
OLD_MS=$((NOW_MS - 7200000))
AGO_90_MS=$((NOW_MS - 5400000))

setup_watchdog_env() {
  reset_healthy
  export ALLOW_FAILOVER_MUTATIONS=1
  rm -rf "$T/home/failover" "$T/home/closing" "$T/home/logs" "$T/launch.json" "$T/worker-show.json" "$T/chats"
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
    [ -n "${ORCA_SLEEP:-}" ] && sleep "$ORCA_SLEEP"
    [ -n "${ORCA_FAIL:-}" ] && { echo "orca down" >&2; exit 1; }
    cat "$T/ps.json" ;;
  "terminal read")
    h=""; for a in "$@"; do [ "$p" = "--terminal" ] && h=$a; p=$a; done
    if [ "$h" = "term_new" ]; then
      echo '{"result":{"terminal":{"handle":"term_new","source":"screen","status":"running","tail":["> "]}}}'
      exit 0
    fi
    [[ " $* " == *" --limit 40 "* ]] && f="$T/term/$h.limit.json" || f="$T/term/$h.json"
    [ -f "$f" ] && cat "$f" || { echo "no terminal $h" >&2; exit 1; } ;;
  "bot list")
    [ -n "${BOT_LIST_FAIL:-}" ] && { echo "bot list failed" >&2; exit 1; }
    cat "$T/bots.json" ;;
  "bot chats")
    [ -n "${BOT_CHATS_FAIL:-}" ] && { echo "bot chats failed" >&2; exit 1; }
    b=""; p=""
    for a in "$@"; do [ "$p" = "--bot" ] && b=$a; p=$a; done
    f="$T/chats/$b.json"
    if [ -f "$f" ]; then
      cat "$f"
    else
      cat <<ERR
{
  "id": "local",
  "ok": false,
  "error": {
    "code": "invalid_argument",
    "message": "No bot named $b"
  },
  "_meta": {
    "runtimeId": null
  }
}
ERR
      exit 1
    fi ;;
  "automations list") cat "$T/autos.json" ;;
  "automations edit")
    [ -n "${AUTOS_EDIT_FAIL:-}" ] && { echo "automations edit failed" >&2; exit 1; }
    echo '{"ok":true,"result":{}}' ;;
  "bot item")
    case "$3" in
      add)
        [ -n "${BOT_ITEM_ADD_FAIL:-}" ] && { echo "bot item add failed" >&2; exit 1; }
        cat "$T/item-add.json" ;;
      set)
        [ -n "${BOT_ITEM_SET_FAIL:-}" ] && { echo "bot item set failed" >&2; exit 1; }
        echo '{"ok":true,"result":{}}' ;;
      show)
        [ -f "$T/item-show.json" ] && cat "$T/item-show.json" || { echo "not found" >&2; exit 1; } ;;
      list) cat "$T/items.json" ;;
      *) echo "UNKNOWN bot item $*" >&2; exit 99 ;;
    esac ;;
  "agent launch")
    [ -f "$T/launch.json" ] && cat "$T/launch.json" || echo '{"result":{"launch":{"outcome":{"kind":"terminal","handle":"term_new"}}}}' ;;
  "terminal close")
    if [ "${CLOSE_REMOVES_AGENT:-0}" = 1 ]; then
      h=""; p=""
      for a in "$@"; do [ "$p" = "--terminal" ] && h=$a; p=$a; done
      jq --arg h "$h" '.result.worktrees |= map(.preview = "" | .agents = [(.agents // [])[] | select(.address != $h)])' "$T/ps.json" > "$T/ps.tmp" && mv "$T/ps.tmp" "$T/ps.json"
    fi
    echo '{"ok":true,"result":{}}' ;;
  "terminal send") echo '{"ok":true,"result":{}}' ;;
  "orchestration worker-stop") echo '{"ok":true,"result":{"processAction":"closed_agent_terminal"}}' ;;
  "orchestration worker-show") echo '{"ok":true,"result":{"dispatch":{"spec":"Resume task"}}}' ;;
  "orchestration worker-start")
    [ -n "${START_FAIL:-}" ] && { echo "worker-start error" >&2; exit 1; }
    echo "dispatchId=d_new workspace=id::$T/ws/w1" ;;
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

# 3. Antigravity third-party quota banner in terminal -> exits 0
setup_watchdog_env
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$W1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "preview": "Third-party quota reached. Quota resets at 4pm.",
   "agents": [{"agentType": "antigravity", "model": "claude-sonnet-5-5-high", "state": "idle", "address": "term_tp", "dispatchId": "d_tp"}]}
]}}
JSON
cat > "$T/term/term_tp.json" <<'JSON'
{"result": {"terminal": {"handle": "term_tp", "source": "screen", "status": "running",
  "tail": ["Third-party quota reached. Quota resets at 4pm."]}}}
JSON
out=$(run_wd_precheck); rc=$?
check "antigravity third-party terminal banner exits 0" "$rc:$(grep -c '^QUOTA_TERMINAL .*agent=antigravity quota=third-party' <<<"$out")" "0:1"

# 4. Exhausted Claude bot chat (Anthropic and Antigravity third-party banners) -> exits 0
setup_watchdog_env
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastAsked": "status?", "lastSaid": "You've hit your limit · resets 11pm (America/New_York)"}
]}}
JSON
out=$(run_wd_precheck); rc=$?
check "exhausted claude bot chat exits 0" "$rc:$(grep -c '^QUOTA_BOT_CHAT bot=Claude Bot chat=c_home .*quota=anthropic' <<<"$out")" "0:1"

# agy-claude third-party bot chat detection
echo '{"preset": "agy-claude"}' > "$HOME/.yw-models.json"
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $RECENT_MS, "lastSaid": "All clear."}
]}}
JSON
cat > "$T/chats/Gemini Bot.json" <<JSON
{"ok": true, "result": {"bot": "Gemini Bot", "chats": [
  {"id": "g_run", "title": "Patrol", "home": false, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastSaid": "Third-party quota reached for claude-opus-5-5-high. Resets at 5pm."}
]}}
JSON
out=$(run_wd_precheck); rc=$?
check "agy-claude bot third-party chat banner exits 0" "$rc:$(grep -c '^QUOTA_BOT_CHAT bot=Gemini Bot chat=g_run .*quota=third-party' <<<"$out")" "0:1"

# 5. False positives in bot chats stay HEALTHY (exit 1)
setup_watchdog_env
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_closed", "title": "Old Home", "home": false, "closed": true, "lastActivityAt": $OLD_MS,
   "lastSaid": "You've hit your limit · resets 11pm"},
  {"id": "c_asked", "title": "Question", "home": false, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastAsked": "You've hit your limit · resets 11pm", "lastSaid": "Working on it."},
  {"id": "c_quote", "title": "Review", "home": true, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastSaid": "Checked log:\n> You've hit your limit · resets 11pm\nNothing broken."}
]}}
JSON
out=$(run_wd_precheck); rc=$?
check "closed/lastAsked/quoted bot chats stay HEALTHY" "$rc:$out" "1:HEALTHY"

# 6. Fail-open PRECHECK ERROR cases (exit 0)
setup_watchdog_env
out=$(ORCA_FAIL=1 run_wd_precheck); rc=$?
check "fail-open on worktree ps failure" "$rc:$(grep -c '^PRECHECK ERROR:' <<<"$out")" "0:1"

setup_watchdog_env
echo '{"result":{"truncated":true,"totalCount":10,"worktrees":[]}}' > "$T/ps.json"
out=$(run_wd_precheck); rc=$?
check "fail-open on truncated worktree ps" "$rc:$(grep -c '^PRECHECK ERROR:' <<<"$out")" "0:1"

setup_watchdog_env
out=$(BOT_LIST_FAIL=1 run_wd_precheck); rc=$?
check "fail-open on bot list failure" "$rc:$(grep -c '^PRECHECK ERROR:' <<<"$out")" "0:1"

setup_watchdog_env
out=$(BOT_CHATS_FAIL=1 run_wd_precheck); rc=$?
check "fail-open on bot chats failure" "$rc:$(grep -c '^PRECHECK ERROR:' <<<"$out")" "0:1"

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

# Dedup second run while alert 501 is still open
: > "$T/orca.log"
out_dup=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_dup=$?
check "second run deduplicates Needs you alert" \
  "$rc_dup:$(grep -c '^ALERT_DEDUPED item #501' <<<"$out_dup"):$(grep -c '^bot item add ' "$T/orca.log"):$(grep -c '^bot item set ' "$T/orca.log")" \
  "0:1:0:0"

# Re-alert after alert 501 is closed (done)
echo '{"ok": true, "result": {"item": {"number": 501, "status": "done"}}}' > "$T/item-show.json"
echo '{"ok": true, "result": {"item": {"number": 502, "status": "in_progress"}}}' > "$T/item-add.json"
: > "$T/orca.log"
out_realert=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_realert=$?
check "closed alert allows new Needs you alert on next hit" \
  "$rc_realert:$(grep -c '^ALERT_SENT item #502' <<<"$out_realert"):$(grep -c '^bot item add ' "$T/orca.log"):$(grep -c '^bot item set 502 .*--status needs-you' "$T/orca.log")" \
  "0:1:1:1"

# Zero Claude bots pending -> ALERT_NONE (no Needs you item created)
setup_watchdog_env
cat > "$T/bots.json" <<'JSON'
{"ok": true, "result": {"bots": [
  {"id": "b_agy", "name": "Gemini Bot", "agent": "antigravity"}
]}}
JSON
cat > "$T/autos.json" <<'JSON'
{"ok": true, "result": {"automations": []}}
JSON
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$W1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "preview": "You've hit your limit · resets 11pm (America/New_York)",
   "agents": [{"agentType": "claude", "state": "idle", "address": "term_w1", "dispatchId": "d_w1", "taskTitle": "Work #1"}]}
]}}
JSON
cat > "$T/term/term_w1.json" <<'JSON'
{"result": {"terminal": {"handle": "term_w1", "source": "screen", "status": "running",
  "tail": ["You've hit your limit · resets 11pm (America/New_York)"]}}}
JSON
out_no_alert=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_no_alert=$?
check "no Claude bots emits ALERT_NONE without creating item" \
  "$rc_no_alert:$(grep -c '^ALERT_NONE' <<<"$out_no_alert"):$(grep -c '^bot item add ' "$T/orca.log")" \
  "0:1:0"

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

# 10. B2: Failed bot item add/set keeps chat unhandled and retries without --force
setup_watchdog_env
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastSaid": "You've hit your limit · resets 11pm (America/New_York)"}
]}}
JSON
out_add_fail=$(BOT_ITEM_ADD_FAIL=1 python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_add_fail=$?
check "B2: failed item add exits 1, omits ALERT_SENT, and leaves chat unhandled" \
  "$rc_add_fail:$(grep -c '^ALERT_SENT' <<<"$out_add_fail"):$(jq -r '[(.alert_item // "null"), ((.handled_chats // {}) | length)] | join(":")' "$T/home/logs/quota-watchdog-state.json")" \
  "1:0:null:0"
out_add_pre=$(run_wd_precheck); rc_add_pre=$?
check "B2: precheck still trips after failed item add" \
  "$rc_add_pre:$(grep -c '^QUOTA_BOT_CHAT .*chat=c_home' <<<"$out_add_pre")" "0:1"
out_add_retry=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_add_retry=$?
check "B2: retry without --force after failed item add emits ALERT_SENT and records handled_chats" \
  "$rc_add_retry:$(grep -c '^ALERT_SENT item #501' <<<"$out_add_retry"):$(jq -r '(.handled_chats // {}) | has("c_home")' "$T/home/logs/quota-watchdog-state.json")" \
  "0:1:true"

setup_watchdog_env
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastSaid": "You've hit your limit · resets 11pm (America/New_York)"}
]}}
JSON
out_set_fail=$(BOT_ITEM_SET_FAIL=1 python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_set_fail=$?
check "B2: failed item set exits 1 and omits ALERT_SENT" \
  "$rc_set_fail:$(grep -c '^ALERT_SENT' <<<"$out_set_fail")" "1:0"
check "B2: state preserves alert_item 501, leaves alerted_bots empty, and leaves chat unhandled on failure" \
  "$(jq -r '[.alert_item, (.alerted_bots | length), ((.handled_chats // {}) | length)] | join(":")' "$T/home/logs/quota-watchdog-state.json")" "501:0:0"
out_set_pre=$(run_wd_precheck); rc_set_pre=$?
check "B2: precheck still trips after failed item set" \
  "$rc_set_pre:$(grep -c '^QUOTA_BOT_CHAT .*chat=c_home' <<<"$out_set_pre")" "0:1"
: > "$T/orca.log"
out_set_retry=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_set_retry=$?
check "B2: retry without --force reuses item 501 without adding a second item and marks alerted_bots + handled_chats" \
  "$rc_set_retry:$(grep -c '^ALERT_SENT item #501' <<<"$out_set_retry"):$(grep -c '^bot item add ' "$T/orca.log"):$(grep -c '^bot item set 501 ' "$T/orca.log"):$(jq -r '.alerted_bots | join(",")' "$T/home/logs/quota-watchdog-state.json"):$(jq -r '(.handled_chats // {}) | has("c_home")' "$T/home/logs/quota-watchdog-state.json")" \
  "0:1:0:1:Claude Bot:true"

# 11. B3: Handled idle chat banner does not re-trip precheck or helper after owner switches back to claude
setup_watchdog_env
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_side", "title": "Side run", "home": false, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastSaid": "You've hit your limit · resets 11pm (America/New_York)"}
]}}
JSON
python3 -I "$HERE/quota_watchdog_failover.py" >/dev/null 2>&1
python3 -I "$HERE/../../tools/yw_models.py" reset --no-automations >/dev/null 2>&1
out_b3_pre=$(run_wd_precheck); rc_b3_pre=$?
check "B3: precheck skips handled idle chat banner (HEALTHY exit 1)" "$rc_b3_pre:$out_b3_pre" "1:HEALTHY"
out_b3_help=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_b3_help=$?
check "B3: helper skips handled idle chat banner and leaves claude preset untouched" \
  "$rc_b3_help:$(grep -c '^HEALTHY:' <<<"$out_b3_help"):$(jq -r '.preset + ":" + ((.overrides // {}) | length | tostring)' "$HOME/.yw-models.json")" \
  "0:1:claude:0"
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_side", "title": "Side run", "home": false, "closed": false, "lastActivityAt": $NEWER_MS,
   "lastSaid": "You've hit your limit · resets 1am (America/New_York)"}
]}}
JSON
out_b3_new=$(run_wd_precheck); rc_b3_new=$?
check "B3: newer activity on same chat re-trips precheck" \
  "$rc_b3_new:$(grep -c '^QUOTA_BOT_CHAT .*chat=c_side' <<<"$out_b3_new")" "0:1"

# 12. B5: Failed yw-models failover all or failover.py exits nonzero and reports failure in alert text
setup_watchdog_env
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastSaid": "You've hit your limit · resets 11pm (America/New_York)"}
]}}
JSON
out_b5_all=$(AUTOS_EDIT_FAIL=1 python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_b5_all=$?
check "B5: failed yw-models failover all exits 1, records failure in alert, and leaves chat unhandled" \
  "$rc_b5_all:$(grep -c 'failover all.*failed' "$T/orca.log" | awk '{print ($1>0)?1:0}'):$(jq -r '(.handled_chats // {}) | length' "$T/home/logs/quota-watchdog-state.json")" \
  "1:1:0"

setup_watchdog_env
mkdir -p "$T/home/locks/failover-w1"
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$W1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "preview": "You've hit your limit · resets 11pm (America/New_York)",
   "agents": [{"agentType": "claude", "state": "idle", "address": "term_w1", "dispatchId": "d_w1", "taskTitle": "Work #1"}]}
]}}
JSON
cat > "$T/term/term_w1.json" <<'JSON'
{"result": {"terminal": {"handle": "term_w1", "source": "screen", "status": "running",
  "tail": ["You've hit your limit · resets 11pm (America/New_York)"]}}}
JSON
out_b5_term=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_b5_term=$?
check "B5: failed terminal failover.py exits 1 and states failure in alert text" \
  "$rc_b5_term:$(grep -c 'terminal failover failed' "$T/orca.log" | awk '{print ($1>0)?1:0}')" \
  "1:1"
rmdir "$T/home/locks/failover-w1"

# 13. R2-B2: Failed terminal switch with zero pending Claude bots still emits a Needs you alert
setup_watchdog_env
cat > "$T/bots.json" <<'JSON'
{"ok": true, "result": {"bots": [
  {"id": "b_agy", "name": "Gemini Bot", "agent": "antigravity"}
]}}
JSON
cat > "$T/autos.json" <<'JSON'
{"ok": true, "result": {"automations": []}}
JSON
mkdir -p "$T/home/locks/failover-w1"
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$W1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "preview": "You've hit your limit · resets 11pm (America/New_York)",
   "agents": [{"agentType": "claude", "state": "idle", "address": "term_w1", "dispatchId": "d_w1", "taskTitle": "Work #1"}]}
]}}
JSON
cat > "$T/term/term_w1.json" <<'JSON'
{"result": {"terminal": {"handle": "term_w1", "source": "screen", "status": "running",
  "tail": ["You've hit your limit · resets 11pm (America/New_York)"]}}}
JSON
out_r2_b2=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_r2_b2=$?
check "R2-B2: failed terminal failover with no pending bots exits 1 and emits failure alert" \
  "$rc_r2_b2:$(grep -c '^ALERT_SENT item #501' <<<"$out_r2_b2"):$(grep -c '^ALERT_NONE' <<<"$out_r2_b2"):$(grep -c '^bot item add ' "$T/orca.log"):$(grep -c '^bot item set 501 ' "$T/orca.log"):$(grep -c 'terminal failover failed' "$T/orca.log" | awk '{print ($1>0)?1:0}')" \
  "1:1:0:1:1:1"
check "R2-B2: alert uses failure title without empty bot switch heading" \
  "$(grep -c 'Quota watchdog: automated failover failed' "$T/orca.log" | awk '{print ($1>0)?1:0}'):$(grep -c 'Switch these bots in Orca' "$T/orca.log")" \
  "1:0"
rmdir "$T/home/locks/failover-w1"

# 14. R3-B1: Failed write of terminal failure alert with old terminal removed is retried via owed_alert
setup_owed_terminal_case() {
  setup_watchdog_env
  cat > "$T/bots.json" <<'JSON'
{"ok": true, "result": {"bots": [
  {"id": "b_agy", "name": "Gemini Bot", "agent": "antigravity"}
]}}
JSON
  cat > "$T/autos.json" <<'JSON'
{"ok": true, "result": {"automations": []}}
JSON
  cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$W1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "preview": "You've hit your limit · resets 11pm (America/New_York)",
   "agents": [{"agentType": "claude", "state": "idle", "address": "term_w1", "dispatchId": "d_w1", "taskTitle": "Work #1"}]}
]}}
JSON
  cat > "$T/term/term_w1.json" <<'JSON'
{"result": {"terminal": {"handle": "term_w1", "source": "screen", "status": "running",
  "tail": ["You've hit your limit · resets 11pm (America/New_York)"]}}}
JSON
}

# 14a: item add fails after old terminal is closed and worker-start fails
setup_owed_terminal_case
out_r3_add=$(CLOSE_REMOVES_AGENT=1 START_FAIL=1 BOT_ITEM_ADD_FAIL=1 python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_r3_add=$?
check "R3-B1a: failed item add exits 1 after terminal close removes old agent" \
  "$rc_r3_add:$(jq -r '.result.worktrees[0].agents | length' "$T/ps.json"):$(grep -c '^ALERT_SENT' <<<"$out_r3_add")" "1:0:0"
check "R3-B1a: state saves owed_alerts with failure text" \
  "$(jq -r '(.owed_alerts[0].comment // "") | contains("terminal failover failed")' "$T/home/logs/quota-watchdog-state.json")" "true"
out_r3_add_pre=$(run_wd_precheck); rc_r3_add_pre=$?
check "R3-B1a: next precheck trips on owed_alerts even with old terminal gone" \
  "$rc_r3_add_pre:$(grep -c '^QUOTA_OWED_ALERT ' <<<"$out_r3_add_pre")" "0:1"
: > "$T/orca.log"
out_r3_add_retry=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_r3_add_retry=$?
check "R3-B1a: next helper run without --force writes owed alert and clears owed_alerts" \
  "$rc_r3_add_retry:$(grep -c '^ALERT_SENT item #501' <<<"$out_r3_add_retry"):$(grep -c '^bot item add ' "$T/orca.log"):$(grep -c '^bot item set 501 ' "$T/orca.log"):$(grep -c 'terminal failover failed' "$T/orca.log" | awk '{print ($1>0)?1:0}'):$(jq -r 'has("owed_alerts")' "$T/home/logs/quota-watchdog-state.json")" \
  "0:1:1:1:1:false"
out_r3_add_done=$(run_wd_precheck); rc_r3_add_done=$?
check "R3-B1a: precheck returns HEALTHY after owed_alerts is delivered" "$rc_r3_add_done:$out_r3_add_done" "1:HEALTHY"

# 14b: item set fails after old terminal is closed and worker-start fails
setup_owed_terminal_case
out_r3_set=$(CLOSE_REMOVES_AGENT=1 START_FAIL=1 BOT_ITEM_SET_FAIL=1 python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_r3_set=$?
check "R3-B1b: failed item set exits 1, keeps alert_item 501, and saves owed_alerts" \
  "$rc_r3_set:$(jq -r '.result.worktrees[0].agents | length' "$T/ps.json"):$(jq -r '[.alert_item, ((.owed_alerts[0].comment // "") | contains("terminal failover failed"))] | join(":")' "$T/home/logs/quota-watchdog-state.json")" \
  "1:0:501:true"
out_r3_set_pre=$(run_wd_precheck); rc_r3_set_pre=$?
check "R3-B1b: next precheck trips on owed_alerts even with old terminal gone" \
  "$rc_r3_set_pre:$(grep -c '^QUOTA_OWED_ALERT ' <<<"$out_r3_set_pre")" "0:1"
: > "$T/orca.log"
out_r3_set_retry=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_r3_set_retry=$?
check "R3-B1b: next helper run without --force reuses item 501, writes owed alert, and clears owed_alerts" \
  "$rc_r3_set_retry:$(grep -c '^ALERT_SENT item #501' <<<"$out_r3_set_retry"):$(grep -c '^bot item add ' "$T/orca.log"):$(grep -c '^bot item set 501 ' "$T/orca.log"):$(grep -c 'terminal failover failed' "$T/orca.log" | awk '{print ($1>0)?1:0}'):$(jq -r 'has("owed_alerts")' "$T/home/logs/quota-watchdog-state.json")" \
  "0:1:0:1:1:false"
out_r3_set_done=$(run_wd_precheck); rc_r3_set_done=$?
check "R3-B1b: precheck returns HEALTHY after owed_alerts is delivered" "$rc_r3_set_done:$out_r3_set_done" "1:HEALTHY"

# 15. R4-B1: Retrying a failed bot switch alert with a new hit runs failover first, then delivers queued alerts in order
setup_watchdog_env
echo '{"preset": "agy-claude"}' > "$HOME/.yw-models.json"
cat > "$T/bots.json" <<'JSON'
{"ok": true, "result": {"bots": [
  {"id": "b_agy", "name": "Gemini Bot", "agent": "antigravity"}
]}}
JSON
cat > "$T/autos.json" <<'JSON'
{"ok": true, "result": {"automations": []}}
JSON
cat > "$T/chats/Gemini Bot.json" <<JSON
{"ok": true, "result": {"bot": "Gemini Bot", "chats": [
  {"id": "g_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastSaid": "Third-party quota reached. Quota resets at 4pm."}
]}}
JSON
out_r4_fail=$(BOT_ITEM_ADD_FAIL=1 python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_r4_fail=$?
check "R4-B1: initial failed item add exits 1 and saves owed_alerts for Gemini Bot" \
  "$rc_r4_fail:$(jq -r '[(.owed_alerts | length), (.owed_alerts[0].pending_bots | join(",")), ((.owed_alerts[0].comment // "") | contains("- Gemini Bot:"))] | join(":")' "$T/home/logs/quota-watchdog-state.json")" \
  "1:1:Gemini Bot:true"
cat > "$T/bots.json" <<'JSON'
{"ok": true, "result": {"bots": [
  {"id": "b_agy", "name": "Gemini Bot", "agent": "antigravity"},
  {"id": "b_claude", "name": "Claude Bot", "agent": "claude"}
]}}
JSON
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $NEWER_MS,
   "lastSaid": "You've hit your limit · resets 11pm (America/New_York)"}
]}}
JSON
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$W1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "preview": "You've hit your limit · resets 11pm (America/New_York)",
   "agents": [{"agentType": "claude", "state": "idle", "address": "term_w1", "dispatchId": "d_w1", "taskTitle": "Work #1"}]}
]}}
JSON
cat > "$T/term/term_w1.json" <<'JSON'
{"result": {"terminal": {"handle": "term_w1", "source": "screen", "status": "running",
  "tail": ["You've hit your limit · resets 11pm (America/New_York)"]}}}
JSON
: > "$T/orca.log"
out_r4_retry=$(CLOSE_REMOVES_AGENT=1 python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_r4_retry=$?
check "R4-B1: retry with new hit switches W1 first and writes owed Gemini Bot then Claude Bot" \
  "$rc_r4_retry:$(grep '^ALERT_SENT ' <<<"$out_r4_retry" | tr '\n' '|'):$(jq -r '[has("owed_alerts"), (.alerted_bots | join(",")), ((.handled_chats // {}) | has("g_home")), ((.handled_chats // {}) | has("c_home"))] | join(":")' "$T/home/logs/quota-watchdog-state.json"):$(jq -r '.result.worktrees[0].agents | length' "$T/ps.json")" \
  "0:ALERT_SENT item #501 bots=Gemini Bot|ALERT_SENT item #501 bots=Claude Bot|:false:Claude Bot,Gemini Bot:true:true:0"
out_r4_done=$(run_wd_precheck); rc_r4_done=$?
check "R4-B1: precheck returns HEALTHY after queue is delivered" "$rc_r4_done:$out_r4_done" "1:HEALTHY"

# 16. Owed alert keeps failing -> stopped worker still switches; two unwritten alerts flush in order with bot names
setup_watchdog_env
echo '{"preset": "agy-claude"}' > "$HOME/.yw-models.json"
cat > "$T/bots.json" <<'JSON'
{"ok": true, "result": {"bots": [
  {"id": "b_agy", "name": "Gemini Bot", "agent": "antigravity"}
]}}
JSON
cat > "$T/autos.json" <<'JSON'
{"ok": true, "result": {"automations": []}}
JSON
cat > "$T/chats/Gemini Bot.json" <<JSON
{"ok": true, "result": {"bot": "Gemini Bot", "chats": [
  {"id": "g_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastSaid": "Third-party quota reached. Quota resets at 4pm."}
]}}
JSON
out_q1=$(BOT_ITEM_ADD_FAIL=1 python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_q1=$?
check "16a: first failed alert write exits 1 and queues Gemini Bot" \
  "$rc_q1:$(jq -r '[(.owed_alerts | length), (.owed_alerts[0].pending_bots | join(","))] | join(":")' "$T/home/logs/quota-watchdog-state.json")" \
  "1:1:Gemini Bot"
cat > "$T/bots.json" <<'JSON'
{"ok": true, "result": {"bots": [
  {"id": "b_agy", "name": "Gemini Bot", "agent": "antigravity"},
  {"id": "b_claude", "name": "Claude Bot", "agent": "claude"}
]}}
JSON
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $NEWER_MS,
   "lastSaid": "You've hit your limit · resets 11pm (America/New_York)"}
]}}
JSON
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$W1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "preview": "You've hit your limit · resets 11pm (America/New_York)",
   "agents": [{"agentType": "claude", "state": "idle", "address": "term_w1", "dispatchId": "d_w1", "taskTitle": "Work #1"}]}
]}}
JSON
cat > "$T/term/term_w1.json" <<'JSON'
{"result": {"terminal": {"handle": "term_w1", "source": "screen", "status": "running",
  "tail": ["You've hit your limit · resets 11pm (America/New_York)"]}}}
JSON
: > "$T/orca.log"
out_q2=$(CLOSE_REMOVES_AGENT=1 BOT_ITEM_ADD_FAIL=1 python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_q2=$?
check "16a: second run with failing alert write still switches W1 and appends Claude Bot to queue" \
  "$rc_q2:$(jq -r '.result.worktrees[0].agents | length' "$T/ps.json"):$(grep -c "^agent launch --worktree path:$W1 " "$T/orca.log"):$(jq -r '[(.owed_alerts | length), (.owed_alerts[0].pending_bots | join(",")), (.owed_alerts[1].pending_bots | join(",")), ((.owed_alerts[0].comment // "") | contains("- Gemini Bot:")), ((.owed_alerts[1].comment // "") | contains("- Claude Bot:"))] | join(":")' "$T/home/logs/quota-watchdog-state.json")" \
  "1:0:1:2:Gemini Bot:Claude Bot:true:true"
: > "$T/orca.log"
out_q3=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_q3=$?
set1_line=$(grep -n '^bot item set 501 ' "$T/orca.log" | sed -n '1p' | cut -d: -f1)
set2_line=$(grep -n '^bot item set 501 ' "$T/orca.log" | sed -n '2p' | cut -d: -f1)
set_1=$(sed -n "${set1_line},$((set2_line - 1))p" "$T/orca.log")
set_2=$(sed -n "${set2_line},\$p" "$T/orca.log")
check "16b: when writing works again, both queued alerts write in order with their bot names" \
  "$rc_q3:$(grep '^ALERT_SENT ' <<<"$out_q3" | tr '\n' '|'):$(grep -c -- '- Gemini Bot:' <<<"$set_1"):$(grep -c -- '- Claude Bot:' <<<"$set_1"):$(grep -c -- '- Claude Bot:' <<<"$set_2"):$(grep -c -- '- Gemini Bot:' <<<"$set_2"):$(jq -r '[has("owed_alerts"), (.alerted_bots | join(",")), ((.handled_chats // {}) | has("g_home")), ((.handled_chats // {}) | has("c_home"))] | join(":")' "$T/home/logs/quota-watchdog-state.json")" \
  "0:ALERT_SENT item #501 bots=Gemini Bot|ALERT_SENT item #501 bots=Claude Bot|:1:0:1:0:false:Claude Bot,Gemini Bot:true:true"
out_q4=$(run_wd_precheck); rc_q4=$?
check "16b: precheck returns HEALTHY after queued alerts flush" "$rc_q4:$out_q4" "1:HEALTHY"

# 17. Recency window: old chats (>60m) and chats without lastActivityAt are ignored; configurable window works
setup_watchdog_env
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_old_tp", "title": "Old run 1", "home": false, "closed": false, "lastActivityAt": $OLD_MS,
   "lastSaid": "Third-party quota reached. Quota resets at 4pm."},
  {"id": "c_old_anth", "title": "Old home", "home": true, "closed": false, "lastActivityAt": $OLD_MS,
   "lastSaid": "You've hit your limit · resets 11pm (America/New_York)"},
  {"id": "c_notime", "title": "No timestamp", "home": false, "closed": false,
   "lastSaid": "Third-party quota reached. Quota resets at 4pm."}
]}}
JSON
out_17_pre=$(run_wd_precheck); rc_17_pre=$?
check "17a: old (>60m) and timestamp-less bot chats are ignored (HEALTHY exit 1)" "$rc_17_pre:$out_17_pre" "1:HEALTHY"
out_17_help=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_17_help=$?
check "17a: failover helper ignores old chats and leaves claude preset untouched" \
  "$rc_17_help:$(grep -c '^HEALTHY:' <<<"$out_17_help"):$(jq -r '.preset + ":" + ((.overrides // {}) | length | tostring)' "$HOME/.yw-models.json")" \
  "0:1:claude:0"

cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_90m", "title": "Run 90m", "home": false, "closed": false, "lastActivityAt": $AGO_90_MS,
   "lastSaid": "Third-party quota reached. Quota resets at 4pm."}
]}}
JSON
out_17_90_def=$(run_wd_precheck); rc_17_90_def=$?
check "17b: 90m-old chat is ignored under default 60m window" "$rc_17_90_def:$out_17_90_def" "1:HEALTHY"
out_17_90_wide=$(WATCHDOG_RECENCY_MINS=120 run_wd_precheck); rc_17_90_wide=$?
check "17b: 90m-old chat is detected when WATCHDOG_RECENCY_MINS=120" \
  "$rc_17_90_wide:$(grep -c '^QUOTA_BOT_CHAT .*chat=c_90m ' <<<"$out_17_90_wide")" "0:1"

# 18. Signal per route: recent third-party hit never moves real claude/anthropic roles to Gemini
setup_watchdog_env
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_tp", "title": "Automation run", "home": false, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastSaid": "Third-party quota reached. Quota resets at 4pm."}
]}}
JSON
out_18_pre=$(run_wd_precheck); rc_18_pre=$?
check "18a: recent third-party bot chat is detected by precheck" \
  "$rc_18_pre:$(grep -c '^QUOTA_BOT_CHAT .*chat=c_tp .*quota=third-party' <<<"$out_18_pre")" "0:1"
: > "$T/orca.log"
out_18_act=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_18_act=$?
check "18a: third-party-only hit leaves claude preset untouched and emits ALERT_NONE" \
  "$rc_18_act:$(grep -c '^ALERT_NONE$' <<<"$out_18_act"):$(jq -r '.preset + ":" + ((.overrides // {}) | length | tostring)' "$HOME/.yw-models.json"):$(grep -c '^automations edit ' "$T/orca.log"):$(grep -c '^bot item add ' "$T/orca.log"):$(jq -r '(.handled_chats // {}) | has("c_tp")' "$T/home/logs/quota-watchdog-state.json")" \
  "0:1:claude:0:0:0:true"
out_18_after=$(run_wd_precheck); rc_18_after=$?
check "18a: precheck returns HEALTHY after handled third-party chat" "$rc_18_after:$out_18_after" "1:HEALTHY"

# 18b. Mixed roles: recent third-party hit moves ONLY agy-Claude overridden role and leaves real claude roles untouched
setup_watchdog_env
cat > "$HOME/.yw-models.json" <<'JSON'
{"preset": "claude", "overrides": {"reviewer": {"agent": "antigravity", "model": "claude-sonnet-5-5-high", "effort": "", "surface": "terminal"}}}
JSON
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_tp2", "title": "Automation run", "home": false, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastSaid": "Third-party quota reached. Quota resets at 4pm."}
]}}
JSON
: > "$T/orca.log"
out_18b=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_18b=$?
check "18b: third-party hit flips only agy-Claude reviewer override and leaves worker/bot/cli on claude" \
  "$rc_18b:$(jq -r '[.preset, .overrides.reviewer.agent, .overrides.reviewer.model, (.overrides | has("worker")), (.overrides | has("bot")), (.overrides | has("cli")), (.overrides | has("automation"))] | join(":")' "$HOME/.yw-models.json"):$(grep -c '^bot item add ' "$T/orca.log")" \
  "0:claude:antigravity:gemini-4-hydrogen:false:false:false:false:0"

# 18c. Recent third-party terminal hit on hybrid preset keeps real claude roles on claude
setup_watchdog_env
echo '{"preset": "hybrid"}' > "$HOME/.yw-models.json"
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$W1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "preview": "Third-party quota reached. Quota resets at 4pm.",
   "agents": [{"agentType": "antigravity", "model": "claude-sonnet-5-5-high", "state": "idle", "address": "term_tp", "dispatchId": "d_tp"}]}
]}}
JSON
cat > "$T/term/term_tp.json" <<'JSON'
{"result": {"terminal": {"handle": "term_tp", "source": "screen", "status": "running",
  "tail": ["Third-party quota reached. Quota resets at 4pm."]}}}
JSON
: > "$T/orca.log"
out_18c=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_18c=$?
check "18c: third-party terminal hit under hybrid leaves hybrid preset and real claude roles untouched" \
  "$rc_18c:$(jq -r '.preset + ":" + ((.overrides // {}) | length | tostring)' "$HOME/.yw-models.json"):$(grep -c "^agent launch --worktree path:$W1 " "$T/orca.log"):$(grep -c '^bot item add ' "$T/orca.log")" \
  "0:hybrid:0:1:0"

# 19. Recent Anthropic hit still fails over all claude roles to Gemini
setup_watchdog_env
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_anth_recent", "title": "Home", "home": true, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastSaid": "You've hit your limit · resets 11pm (America/New_York)"}
]}}
JSON
: > "$T/orca.log"
out_19=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_19=$?
check "19: recent Anthropic hit still flips claude roles to antigravity and alerts for Claude Bot" \
  "$rc_19:$(jq -r '[.overrides.cli.agent, .overrides.subagent.agent, .overrides.automation.agent] | join(",")' "$HOME/.yw-models.json"):$(grep -c '^ALERT_SENT item #501 bots=Claude Bot$' <<<"$out_19")" \
  "0:antigravity,antigravity,antigravity:1"

# 20. Paired-server bots (server entry) are skipped in precheck and failover alerts
setup_watchdog_env
cat > "$T/bots.json" <<'JSON'
{"ok": true, "result": {"bots": [
  {"id": "b_paired", "name": "EG377", "agent": "claude", "server": {"name": "EG377", "on": "EG377"}},
  {"id": "b_agy", "name": "Gemini Bot", "agent": "antigravity"}
]}}
JSON
cat > "$T/autos.json" <<'JSON'
{"ok": true, "result": {"automations": [
  {"id": "a_paired", "name": "Paired Chat", "agentId": "claude", "enabled": true, "bot": {"botId": "b_paired", "runsIn": "chat"}}
]}}
JSON
out_20_pre=$(run_wd_precheck); rc_20_pre=$?
check "20a: precheck skips paired-server bot EG377 and returns HEALTHY (exit 1)" \
  "$rc_20_pre:$out_20_pre:$(grep -c 'EG377' "$T/orca.log")" "1:HEALTHY:0"

cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$W1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "preview": "You've hit your limit · resets 11pm (America/New_York)",
   "agents": [{"agentType": "claude", "state": "idle", "address": "term_w1", "dispatchId": "d_w1", "taskTitle": "Work #1"}]}
]}}
JSON
cat > "$T/term/term_w1.json" <<'JSON'
{"result": {"terminal": {"handle": "term_w1", "source": "screen", "status": "running",
  "tail": ["You've hit your limit · resets 11pm (America/New_York)"]}}}
JSON
: > "$T/orca.log"
out_20_none=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_20_none=$?
check "20b: failover skips paired bot EG377 and emits ALERT_NONE when no local Claude bot exists" \
  "$rc_20_none:$(grep -c '^ALERT_NONE$' <<<"$out_20_none"):$(grep -c 'EG377' "$T/orca.log"):$(grep -c '^bot item add ' "$T/orca.log")" \
  "0:1:0:0"

setup_watchdog_env
cat > "$T/bots.json" <<'JSON'
{"ok": true, "result": {"bots": [
  {"id": "b_paired", "name": "EG377", "agent": "claude", "server": {"name": "EG377", "on": "EG377"}},
  {"id": "b_claude", "name": "Claude Bot", "agent": "claude"}
]}}
JSON
cat > "$T/autos.json" <<'JSON'
{"ok": true, "result": {"automations": [
  {"id": "a_paired", "name": "Paired Chat", "agentId": "claude", "enabled": true, "bot": {"botId": "b_paired", "runsIn": "chat"}}
]}}
JSON
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastSaid": "You've hit your limit · resets 11pm (America/New_York)"}
]}}
JSON
: > "$T/orca.log"
out_20_mix=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>&1); rc_20_mix=$?
check "20c: failover alerts only local Claude Bot and excludes paired EG377" \
  "$rc_20_mix:$(grep -c '^ALERT_SENT item #501 bots=Claude Bot$' <<<"$out_20_mix"):$(grep -c 'EG377' "$T/orca.log"):$(jq -r '.alerted_bots | join(",")' "$T/home/logs/quota-watchdog-state.json")" \
  "0:1:0:Claude Bot"

# 21. One failing local bot does not hide hits or healthy result from other local bots
setup_watchdog_env
cat > "$T/bots.json" <<'JSON'
{"ok": true, "result": {"bots": [
  {"id": "b_broken", "name": "Broken Bot", "agent": "claude"},
  {"id": "b_claude", "name": "Claude Bot", "agent": "claude"}
]}}
JSON
cat > "$T/chats/Claude Bot.json" <<JSON
{"ok": true, "result": {"bot": "Claude Bot", "chats": [
  {"id": "c_home", "title": "Home", "home": true, "closed": false, "lastActivityAt": $RECENT_MS,
   "lastSaid": "You've hit your limit · resets 11pm (America/New_York)"}
]}}
JSON
out_21_hit=$(run_wd_precheck 2>"$T/21_hit.err"); rc_21_hit=$?
check "21a: failing Broken Bot does not hide Claude Bot quota hit in precheck" \
  "$rc_21_hit:$(grep -c '^QUOTA_BOT_CHAT bot=Claude Bot ' <<<"$out_21_hit"):$(grep -c 'Broken Bot' "$T/21_hit.err" | awk '{print ($1>0)?1:0}')" \
  "0:1:1"
out_21_fo=$(python3 -I "$HERE/quota_watchdog_failover.py" 2>"$T/21_fo.err"); rc_21_fo=$?
check "21b: failing Broken Bot does not stop failover helper from detecting Claude Bot hit" \
  "$rc_21_fo:$(grep -c '^ALERT_SENT item #501 ' <<<"$out_21_fo"):$(grep -c 'Broken Bot' "$T/21_fo.err" | awk '{print ($1>0)?1:0}')" \
  "0:1:1"

setup_watchdog_env
cat > "$T/bots.json" <<'JSON'
{"ok": true, "result": {"bots": [
  {"id": "b_broken", "name": "Broken Bot", "agent": "claude"},
  {"id": "b_claude", "name": "Claude Bot", "agent": "claude"}
]}}
JSON
out_21_ok=$(run_wd_precheck 2>"$T/21_ok.err"); rc_21_ok=$?
check "21c: failing Broken Bot with healthy Claude Bot still returns HEALTHY (exit 1) and logs warning" \
  "$rc_21_ok:$out_21_ok:$(grep -c 'Broken Bot' "$T/21_ok.err" | awk '{print ($1>0)?1:0}')" \
  "1:HEALTHY:1"

# 22. run_json parses multi-line JSON error.message on non-zero exit (with raw tail fallback)
setup_watchdog_env
cat > "$T/bots.json" <<'JSON'
{"ok": true, "result": {"bots": [
  {"id": "b_broken", "name": "Broken Bot", "agent": "claude"}
]}}
JSON
out_22_json=$(run_wd_precheck 2>/dev/null); rc_22_json=$?
check "22a: all-bot failure surfaces multi-line JSON error.message instead of '}'" \
  "$rc_22_json:$(grep -c '^PRECHECK ERROR: orca bot chats failed: No bot named Broken Bot$' <<<"$out_22_json")" \
  "0:1"
out_22_raw=$(BOT_CHATS_FAIL=1 run_wd_precheck 2>/dev/null); rc_22_raw=$?
check "22b: non-JSON error falls back to raw stderr tail" \
  "$rc_22_raw:$(grep -c '^PRECHECK ERROR: orca bot chats failed: bot chats failed$' <<<"$out_22_raw")" \
  "0:1"

[ $fail = 0 ] && echo "test-quota-watchdog ok"
exit $fail
