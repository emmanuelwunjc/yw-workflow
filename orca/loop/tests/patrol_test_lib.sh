#!/bin/bash
# Shared fake-CLI test harness for test-patrol.sh and test-patrol-core.sh.
# Sourced with HERE set to the orca/loop directory.
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/home" "$T/ws" "$T/term"
echo '{"name": "Test Bot"}' > "$T/home/bot.json"
export BOT_HOME="$T/home"
export PATROL_NOW="2026-12-01T12:00:00Z"

cat > "$T/projects.json" <<J
{"projects": {
  "alpha": {
    "repo": "o/alpha",
    "ws_root": "$T/ws",
    "base": "main",
    "worker_cap": 4,
    "pr_cap": 4,
    "parked_prs": [90],
    "labels": {
      "work": "slice:",
      "owner_wait": "needs-owner",
      "skip": ["needs-owner", "deferred", "tracker"]
    }
  }
}}
J
export PROJECTS_JSON="$T/projects.json"

cat > "$T/bin/orca" <<'FAKE'
#!/bin/bash
echo "$*" >> "$T/orca.log"
case "$1 $2" in
  "worktree ps")
    [ -n "${ORCA_SLEEP:-}" ] && sleep "$ORCA_SLEEP"
    [ -n "${ORCA_FAIL:-}" ] && { echo "orca down" >&2; exit 1; }
    cat "$T/ps.json" ;;
  "bot item")
    [ "$3" = "list" ] || { echo "MUTATION: orca $*" >&2; exit 99; }
    if [[ " $* " == *" --cursor c2 "* ]]; then cat "$T/items2.json"; else cat "$T/items.json"; fi ;;
  "terminal read")  # read-only: one canned reply per handle in $T/term/<handle>.json (a missing file fails)
    h=""; for a in "$@"; do [ "$p" = "--terminal" ] && h=$a; p=$a; done
    [[ " $* " == *" --limit 40 "* ]] && f="$T/term/$h.limit.json" || f="$T/term/$h.json"
    [ -n "${TERM_SLEEP:-}" ] && sleep "$TERM_SLEEP"
    [ -f "$f" ] && cat "$f" || { echo "no terminal $h" >&2; exit 1; } ;;
  "agent launch")
    [ "${ALLOW_FAILOVER_MUTATIONS:-0}" = 1 ] || { echo "MUTATION: orca $*" >&2; exit 99; }
    [ -n "${LAUNCH_FAIL:-}" ] && { echo "launch failed" >&2; exit 1; }
    [ -f "$T/launch.json" ] && cat "$T/launch.json" || echo '{"result":{"launch":{"outcome":{"kind":"terminal","handle":"term_new"}}}}' ;;
  "terminal close"|"terminal send")
    [ "${ALLOW_FAILOVER_MUTATIONS:-0}" = 1 ] || { echo "MUTATION: orca $*" >&2; exit 99; }
    echo '{"ok":true,"result":{}}' ;;
  "orchestration worker-stop")
    [ "${ALLOW_FAILOVER_MUTATIONS:-0}" = 1 ] || { echo "MUTATION: orca $*" >&2; exit 99; }
    echo '{"ok":true,"result":{"processAction":"closed_agent_terminal"}}' ;;
  "orchestration worker-show")
    [ "${ALLOW_FAILOVER_MUTATIONS:-0}" = 1 ] || { echo "MUTATION: orca $*" >&2; exit 99; }
    [ -f "$T/worker-show.json" ] && cat "$T/worker-show.json" || echo '{"ok":true,"result":{}}' ;;
  "orchestration worker-start")
    [ "${ALLOW_FAILOVER_MUTATIONS:-0}" = 1 ] || { echo "MUTATION: orca $*" >&2; exit 99; }
    [ -n "${START_FAIL:-}" ] && { echo "worker-start error" >&2; exit 1; }
    echo "dispatchId=${NEXT_DISPATCH:-d_new} workspace=id::$T/ws/w1" ;;
  *) echo "MUTATION/UNKNOWN: orca $*" >&2; exit 99 ;;
esac
FAKE

cat > "$T/bin/gh" <<'FAKE'
#!/bin/bash
echo "$*" >> "$T/gh.log"
[ -n "${NO_GH_ALLOWED:-}" ] && { echo "gh must not be called in --no-github mode" >&2; exit 99; }
[ -n "${GH_SLEEP:-}" ] && sleep "$GH_SLEEP"
[ -n "${GH_FAIL:-}" ] && { echo "gh error" >&2; exit 1; }
c() { echo '{"sha":"'$1'","parents":['$2']}'; }
case "$1 $2" in
  "pr list") cat "$T/prs.json" ;;
  "pr view") cat "$T/pr-view.json" ;;
  "issue view") cat "$T/issue-view.json" ;;
  "api graphql") cat "$T/gql.json" ;;
  "api repos/"*/git/matching-refs/*) cat "$T/old-refs.json" 2>/dev/null || echo '[]' ;;
  "api repos/"*)
    if [[ " $* " == *".files"* ]]; then echo "[]"; exit 0; fi
    case "$2" in
      *compare/h0...h1*) echo "[$(c h1 '"h0"')]" ;;
      *compare/hM...h1m*) echo "[$(c m1 '"m0"'),$(c h1m '"hM","m1"')]" ;;
      *compare/m*...main*) echo ahead ;;
      *compare/*...main*) echo diverged ;;
      *compare/*) r=${2##*/}; echo "[$(c "${r#*...}" "\"${r%%...*}\"")]" ;;
      *issues/*) echo "CLOSED" ;;
      *) exit 1 ;;
    esac ;;
  *) echo "MUTATION/UNKNOWN: gh $*" >&2; exit 99 ;;
esac
FAKE
chmod +x "$T/bin/"*
export T PATH="$T/bin:$PATH"

fail=0
check() {
  if [ "$2" = "$3" ]; then
    echo "ok   $1"
  else
    echo "FAIL $1: want [$3], got [$2]"
    fail=1
  fi
}

reset_healthy() {
  : > "$T/orca.log"; : > "$T/gh.log"
  unset ORCA_FAIL GH_FAIL ORCA_SLEEP GH_SLEEP NO_GH_ALLOWED TERM_SLEEP; rm -f "$T"/term/*
  cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "agents": [{"state": "idle", "children": [{"state": "working", "taskTitle": "active item", "prompt": "work #10"}]}]},
  {"path": "$T/ws/rev2", "branch": "", "displayName": "Review pr 2",
   "agents": [{"state": "working", "prompt": "Review of PR 2."}]},
  {"path": "$T/ws/fix4", "branch": "refs/heads/feat/b4", "displayName": "Fix 4",
   "agents": [{"state": "working", "prompt": "fix block"}]}
]}}
JSON
  cat > "$T/items.json" <<'JSON'
{"result": {"items": [
  {"number": 1, "status": "in_progress", "title": "active item",
   "links": [{"kind": "dispatch", "state": "working", "title": "active item"}]},
  {"number": 2, "status": "needs_you", "title": "owner choice", "links": []},
  {"number": 3, "status": "in_progress", "title": "snoozed work", "snoozedUntil": "2026-12-01T14:00:00Z", "links": []},
  {"number": 4, "status": "waiting", "title": "wait open pr", "wait": {"text": "CI running", "at": 1796126000000},
   "links": [{"kind": "pr", "ref": "pr:o/alpha#3", "pr": {"number": 3, "state": "open"}}]}
]}}
JSON
  echo '{"result": {"items": []}}' > "$T/items2.json"
  cat > "$T/prs.json" <<'JSON'
[
  {"number": 2, "headRefName": "feat/p2", "headRefOid": "h2", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z",
   "statusCheckRollup": [{"conclusion": "SUCCESS"}], "reviews": [], "isDraft": false},
  {"number": 3, "headRefName": "feat/p3", "headRefOid": "h3", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z",
   "statusCheckRollup": [{"status": "IN_PROGRESS", "conclusion": ""}], "reviews": [], "isDraft": false},
  {"number": 4, "headRefName": "feat/b4", "headRefOid": "h4", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z",
   "statusCheckRollup": [{"conclusion": "SUCCESS"}],
   "reviews": [{"commit": {"oid": "h4"}, "submittedAt": "2026-12-01T11:00:00Z", "body": "BLOCK 1. Fix bug."}], "isDraft": false},
  {"number": 5, "headRefName": "feat/draft", "headRefOid": "h5", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z",
   "statusCheckRollup": [{"conclusion": "SUCCESS"}], "reviews": [], "isDraft": true},
  {"number": 90, "headRefName": "feat/parked", "headRefOid": "h90", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z",
   "statusCheckRollup": [{"conclusion": "SUCCESS"}], "reviews": [], "isDraft": false}
]
JSON
  cat > "$T/gql.json" <<'JSON'
[{"data": {"repository": {"issues": {"nodes": [
  {"number": 10, "labels": {"nodes": [{"name": "slice:a"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": [{"ref": {"name": "feat/w1"}}]}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 11, "labels": {"nodes": [{"name": "slice:a"}, {"name": "on-hold"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 12, "labels": {"nodes": [{"name": "slice:a"}, {"name": "needs-owner"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 13, "labels": {"nodes": [{"name": "slice:a"}, {"name": "deferred"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 14, "labels": {"nodes": [{"name": "slice:a"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": [{"state": "OPEN"}]}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}}
]}}}}]
JSON
  echo '{"state": "CLOSED"}' > "$T/issue-view.json"
  echo '{"state": "MERGED"}' > "$T/pr-view.json"
}

run_precheck() {
  bash "$HERE/patrol_precheck.sh" "$@"
}
