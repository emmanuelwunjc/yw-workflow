#!/bin/bash
# Offline self-test for patrol_precheck.sh and patrol_check.py. Zero network.
# Usage: bash test-patrol.sh
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/home" "$T/ws"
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
  "api repos/"*)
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
  unset ORCA_FAIL GH_FAIL ORCA_SLEEP GH_SLEEP NO_GH_ALLOWED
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

# 1. Healthy Dev Loop run (also covers parked_prs=90, snoozed, needs_you, skip/hold labels)
reset_healthy
out=$(run_precheck --project alpha); rc=$?
check "healthy Dev Loop exits 1" "$rc" "1"
check "healthy Dev Loop prints HEALTHY" "$out" "HEALTHY"

# 2. DEAD_WORKER (In progress item + linked ticket branch)
reset_healthy
jq '.result.worktrees = []' "$T/ps.json" > "$T/tmp" && mv "$T/tmp" "$T/ps.json"
out=$(run_precheck --project alpha); rc=$?
check "DEAD_WORKER exits 0" "$rc" "0"
check "DEAD_WORKER item #1 detected" "$(grep -c '^DEAD_WORKER item #1:' <<<"$out")" "1"
check "DEAD_WORKER ticket #10 branch detected" "$(grep -c '^DEAD_WORKER ticket #10 branch feat/w1:' <<<"$out")" "1"

# 3. PR_READY_TO_MERGE
reset_healthy
jq '. += [{"number": 20, "headRefName": "feat/p20", "headRefOid": "h20", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z", "statusCheckRollup": [{"conclusion": "SUCCESS"}], "reviews": [{"commit": {"oid": "h20"}, "submittedAt": "2026-12-01T11:55:00Z", "body": "PASS. Looks clean."}], "isDraft": false}]' "$T/prs.json" > "$T/tmp" && mv "$T/tmp" "$T/prs.json"
out=$(run_precheck --project alpha); rc=$?
check "PR_READY_TO_MERGE exits 0" "$rc" "0"
check "PR_READY_TO_MERGE line" "$(grep -c '^PR_READY_TO_MERGE PR #20:' <<<"$out")" "1"

# 4. PR_NEEDS_REVIEW and PR_FIX_REVIEW (plus merge-of-main-only after PASS -> ready, not fix-review)
reset_healthy
jq '. += [
  {"number": 21, "headRefName": "feat/p21", "headRefOid": "h21", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z", "statusCheckRollup": [{"conclusion": "SUCCESS"}], "reviews": [], "isDraft": false},
  {"number": 22, "headRefName": "feat/p22", "headRefOid": "h1", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z", "statusCheckRollup": [{"conclusion": "SUCCESS"}], "reviews": [{"commit": {"oid": "h0"}, "submittedAt": "2026-12-01T11:00:00Z", "body": "PASS"}], "isDraft": false},
  {"number": 23, "headRefName": "feat/p23", "headRefOid": "h1m", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z", "statusCheckRollup": [{"conclusion": "SUCCESS"}], "reviews": [{"commit": {"oid": "hM"}, "submittedAt": "2026-12-01T11:00:00Z", "body": "PASS"}], "isDraft": false}
]' "$T/prs.json" > "$T/tmp" && mv "$T/tmp" "$T/prs.json"
out=$(run_precheck --project alpha); rc=$?
check "PR_NEEDS_REVIEW detected" "$(grep -c '^PR_NEEDS_REVIEW PR #21:' <<<"$out")" "1"
check "PR_FIX_REVIEW detected" "$(grep -c '^PR_FIX_REVIEW PR #22:' <<<"$out")" "1"
check "merge-only after PASS is ready, not fix-review" "$(grep -c '^PR_FIX_REVIEW PR #23:' <<<"$out"):$(grep -c '^PR_READY_TO_MERGE PR #23:' <<<"$out")" "0:1"
# --exclude-pr suppresses PR #21 and #22
out_ex=$(run_precheck --project alpha --exclude-pr 21 --exclude-pr 22 --exclude-pr 23); rc_ex=$?
check "--exclude-pr repeatable makes run HEALTHY" "$rc_ex:$out_ex" "1:HEALTHY"

# 5. PR_STALLED_BLOCK, PR_CI_FAILED, PR_CONFLICT
reset_healthy
jq '. += [
  {"number": 24, "headRefName": "feat/p24", "headRefOid": "h24", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z", "statusCheckRollup": [{"conclusion": "SUCCESS"}], "reviews": [{"commit": {"oid": "h24"}, "submittedAt": "2026-12-01T11:00:00Z", "body": "BLOCK 2."}], "isDraft": false},
  {"number": 25, "headRefName": "feat/p25", "headRefOid": "h25", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z", "statusCheckRollup": [{"conclusion": "FAILURE"}], "reviews": [], "isDraft": false},
  {"number": 26, "headRefName": "feat/p26", "headRefOid": "h26", "mergeable": "CONFLICTING", "updatedAt": "2026-12-01T11:50:00Z", "statusCheckRollup": [{"conclusion": "SUCCESS"}], "reviews": [], "isDraft": false}
]' "$T/prs.json" > "$T/tmp" && mv "$T/tmp" "$T/prs.json"
out=$(run_precheck --project alpha); rc=$?
check "PR_STALLED_BLOCK detected" "$(grep -c '^PR_STALLED_BLOCK PR #24:' <<<"$out")" "1"
check "PR_CI_FAILED detected" "$(grep -c '^PR_CI_FAILED PR #25:' <<<"$out")" "1"
check "PR_CONFLICT detected" "$(grep -c '^PR_CONFLICT PR #26:' <<<"$out")" "1"

# 6. REVIEWER_STALLED (threshold default 30m + custom --review-stall-mins)
reset_healthy
# 45 minutes before 2026-12-01T12:00:00Z = 2026-12-01T11:15:00Z
jq '.result.worktrees += [{"path": "$T/ws/rev3", "branch": "", "displayName": "Review pr 3", "agents": [{"state": "idle", "stateStartedAt": "2026-12-01T11:15:00Z", "prompt": "Review of PR 3."}]}]' "$T/ps.json" > "$T/tmp" && mv "$T/tmp" "$T/ps.json"
jq '.result.items += [{"number": 30, "status": "waiting", "title": "wait rev", "wait": {"text": "waiting on reviewer", "at": "2026-12-01T11:15:00Z"}, "links": [{"kind": "pr", "ref": "pr:o/alpha#3", "pr": {"number": 3, "state": "open"}}]}]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
out=$(run_precheck --project alpha); rc=$?
check "REVIEWER_STALLED detected at 45m (default 30m)" "$rc:$(grep -c '^REVIEWER_STALLED item #30 PR #3:' <<<"$out")" "0:1"
out_60=$(run_precheck --project alpha --review-stall-mins 60); rc_60=$?
check "REVIEWER_STALLED skipped under --review-stall-mins 60" "$rc_60:$out_60" "1:HEALTHY"

# 7. STALE_WAIT + IDLE_QUEUE (and cap suppression + planned items + expired snooze)
reset_healthy
jq '.result.items += [
  {"number": 40, "status": "waiting", "title": "wait closed pr", "links": [{"kind": "pr", "ref": "pr:o/alpha#99"}]},
  {"number": 41, "status": "waiting", "title": "wait closed issue", "links": [{"kind": "url", "url": "https://github.com/o/alpha/issues/88"}]},
  {"number": 42, "status": "planned", "title": "blocked plan", "links": [{"kind": "url", "url": "https://github.com/o/alpha/issues/14"}]},
  {"number": 43, "status": "planned", "title": "ad-hoc plan", "links": []}
]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
jq '.[0].data.repository.issues.nodes += [{"number": 50, "labels": {"nodes": [{"name": "slice:b"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}}]' "$T/gql.json" > "$T/tmp" && mv "$T/tmp" "$T/gql.json"
out=$(run_precheck --project alpha); rc=$?
check "STALE_WAIT closed PR detected" "$(grep -c '^STALE_WAIT item #40: PR #99 closed' <<<"$out")" "1"
check "STALE_WAIT closed issue detected" "$(grep -c '^STALE_WAIT item #41: issue #88 closed' <<<"$out")" "1"
check "IDLE_QUEUE free ticket and unblocked planned detected" "$(grep -c '^IDLE_QUEUE free tickets #50; planned items #43' <<<"$out")" "1"
# When open non-draft PRs > pr_cap (5 > 4), IDLE_QUEUE must NOT fire
reset_healthy
jq '.[0].data.repository.issues.nodes += [{"number": 50, "labels": {"nodes": [{"name": "slice:b"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}}]' "$T/gql.json" > "$T/tmp" && mv "$T/tmp" "$T/gql.json"
out_cap=$(run_precheck --project alpha); rc_cap=$?
check "IDLE_QUEUE fires inside pr_cap (4/4 non-draft)" "$rc_cap:$(grep -c '^IDLE_QUEUE' <<<"$out_cap")" "0:1"
jq '. += [{"number": 91, "headRefName": "feat/p91", "headRefOid": "h91", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z", "statusCheckRollup": [{"status": "IN_PROGRESS"}], "reviews": [], "isDraft": false}]' "$T/prs.json" > "$T/tmp" && mv "$T/tmp" "$T/prs.json"
out_over=$(run_precheck --project alpha); rc_over=$?
check "IDLE_QUEUE suppressed above pr_cap (5/4)" "$rc_over:$out_over" "1:HEALTHY"
# Expired snoozedUntil in the past is NOT skipped
reset_healthy
jq '.result.items += [{"number": 44, "status": "in_progress", "title": "expired snooze", "snoozedUntil": "2026-12-01T10:00:00Z", "links": []}]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
out_exp=$(run_precheck --project alpha); rc_exp=$?
check "expired snooze triggers DEAD_WORKER" "$rc_exp:$(grep -c '^DEAD_WORKER item #44:' <<<"$out_exp")" "0:1"
# Unhydrated PR link without pr: prefix (o/alpha#99, pr: null) -> STALE_WAIT
reset_healthy
jq '.result.items += [{"number": 45, "status": "waiting", "title": "wait unhydrated", "links": [{"kind": "pr", "ref": "o/alpha#99", "pr": null}]}]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
out_uh=$(run_precheck --project alpha); rc_uh=$?
check "unhydrated PR ref o/alpha#99 triggers STALE_WAIT" "$rc_uh:$(grep -c '^STALE_WAIT item #45: PR #99 closed' <<<"$out_uh")" "0:1"
# Cross-repo merged PR o/beta#2 with open o/alpha#2 -> gh pr view -R o/beta + STALE_WAIT
reset_healthy
jq '.result.items += [{"number": 46, "status": "waiting", "title": "wait cross-repo", "links": [{"kind": "pr", "ref": "o/beta#2", "pr": {"number": 2, "state": "open", "url": "https://github.com/o/beta/pull/2"}}]}, {"number": 47, "status": "waiting", "title": "wait url repo", "links": [{"kind": "pr", "ref": "#2", "pr": {"number": 2, "state": "open", "url": "https://github.com/o/beta/pull/2"}}]}]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
out_xr=$(run_precheck --project alpha); rc_xr=$?
check "cross-repo o/beta#2 and pr.url fallback trigger STALE_WAIT" "$rc_xr:$(grep -c '^STALE_WAIT item #4[67]: PR #2 closed' <<<"$out_xr"):$(grep -c '^pr view 2 -R o/beta ' "$T/gh.log")" "0:2:2"
# Worker slot counting does not double-count active ticket worker without open PR
reset_healthy
jq '.projects.alpha.worker_cap = 2 | .projects.alpha.pr_cap = 4' "$T/projects.json" > "$T/projects-cap2.json"
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/t10", "branch": "refs/heads/ticket-10", "displayName": "Ticket 10",
   "agents": [{"state": "working", "prompt": "work #10"}]}
]}}
JSON
echo '{"result": {"items": []}}' > "$T/items.json"
echo '[]' > "$T/prs.json"
cat > "$T/gql.json" <<'JSON'
[{"data": {"repository": {"issues": {"nodes": [
  {"number": 10, "labels": {"nodes": [{"name": "slice:a"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": [{"ref": {"name": "ticket-10"}}]}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 50, "labels": {"nodes": [{"name": "slice:b"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}}
]}}}}]
JSON
out_slot=$(run_precheck --project alpha --projects-json "$T/projects-cap2.json"); rc_slot=$?
check "no double-count of linked ticket worker fires IDLE_QUEUE" "$rc_slot:$(grep -c '^IDLE_QUEUE free tickets #50 (slots=1, open_prs=0/4)$' <<<"$out_slot")" "0:1"

# 8. --no-github Core Bot Kit mode (pagination, zero gh calls, no projects.json)
reset_healthy
export NO_GH_ALLOWED=1
unset PROJECTS_JSON
mv "$T/projects.json" "$T/projects.json.off"
cat > "$T/ps.json" <<JSON
{"result": {"worktrees": [
  {"path": "$T/ws/core1", "displayName": "Core 1", "linkedItems": [],
   "agents": [{"state": "working", "taskTitle": "active core item", "prompt": "working on item 100"}]}
]}}
JSON
cat > "$T/items.json" <<'JSON'
{"result": {"items": [
  {"number": 100, "status": "in_progress", "title": "active core item",
   "links": [{"kind": "dispatch", "state": "working", "title": "active core item"}]},
  {"number": 101, "status": "needs_you", "title": "owner ask", "links": []},
  {"number": 102, "status": "planned", "title": "snoozed plan", "snoozedUntil": "2026-12-01T15:00:00Z", "links": []},
  {"number": 103, "status": "waiting", "title": "active wait", "links": [{"kind": "automation", "active": true}]}
], "nextCursor": "c2"}}
JSON
echo '{"result": {"items": []}}' > "$T/items2.json"
out=$(run_precheck --no-github); rc=$?
check "--no-github healthy exits 1 with zero gh calls" "$rc:$out" "1:HEALTHY"

cat > "$T/items2.json" <<'JSON'
{"result": {"items": [
  {"number": 104, "status": "in_progress", "title": "lost worker", "links": []},
  {"number": 105, "status": "waiting", "title": "merged pr wait", "links": [{"kind": "pr", "ref": "pr:o/alpha#7", "pr": {"number": 7, "state": "merged"}}]},
  {"number": 106, "status": "waiting", "title": "dead auto wait", "links": [{"kind": "automation", "active": false}]},
  {"number": 107, "status": "planned", "title": "ready planned task", "links": []}
]}}
JSON
out=$(run_precheck --no-github); rc=$?
check "--no-github anomalies exit 0" "$rc" "0"
check "--no-github DEAD_WORKER" "$(grep -c '^DEAD_WORKER item #104:' <<<"$out")" "1"
check "--no-github STALE_WAIT cached PR" "$(grep -c '^STALE_WAIT item #105: PR #7 merged' <<<"$out")" "1"
check "--no-github STALE_WAIT inactive automation" "$(grep -c '^STALE_WAIT item #106: linked automation inactive' <<<"$out")" "1"
check "--no-github IDLE_QUEUE planned item" "$(grep -c '^IDLE_QUEUE planned items #107' <<<"$out")" "1"
# Worker cap = 1 (1 working agent on #100) suppresses #107 when #104-#106 are absent
jq '.result.items = [{"number": 107, "status": "planned", "title": "queued", "links": []}]' "$T/items2.json" > "$T/tmp" && mv "$T/tmp" "$T/items2.json"
out_wcap=$(run_precheck --no-github --worker-cap 1); rc_wcap=$?
check "--no-github --worker-cap 1 suppresses IDLE_QUEUE" "$rc_wcap:$out_wcap" "1:HEALTHY"
# Dispatch state == "working" matches working agent taskTitle -> HEALTHY
cat > "$T/ps.json" <<JSON
{"result": {"worktrees": [
  {"path": "$T/ws/w10", "displayName": "W10", "linkedItems": [],
   "agents": [{"state": "working", "taskTitle": "Build widget"}]}
]}}
JSON
cat > "$T/items.json" <<'JSON'
{"result": {"items": [
  {"number": 10, "status": "in_progress", "title": "widget item",
   "links": [{"kind": "dispatch", "state": "working", "title": "Build widget"}]}
]}}
JSON
echo '{"result": {"items": []}}' > "$T/items2.json"
out_dw=$(run_precheck --no-github); rc_dw=$?
check "--no-github dispatch state=working is HEALTHY" "$rc_dw:$out_dw" "1:HEALTHY"
# External GitHub linkedItems number=10 does NOT suppress DEAD_WORKER on bot item #10
cat > "$T/ps.json" <<JSON
{"result": {"worktrees": [
  {"path": "$T/ws/other", "displayName": "Other",
   "linkedItems": [{"provider": "github", "type": "pr", "number": 10}],
   "agents": [{"state": "working", "taskTitle": "Unrelated PR"}]}
]}}
JSON
cat > "$T/items.json" <<'JSON'
{"result": {"items": [{"number": 10, "status": "in_progress", "title": "stalled item", "links": []}]}}
JSON
out_li=$(run_precheck --no-github); rc_li=$?
check "--no-github external linkedItems does not hide DEAD_WORKER" "$rc_li:$(grep -c '^DEAD_WORKER item #10:' <<<"$out_li")" "0:1"
mv "$T/projects.json.off" "$T/projects.json"
export PROJECTS_JSON="$T/projects.json"

# 9. Fail-open PRECHECK ERROR cases (must all exit 0)
reset_healthy
out=$(ORCA_FAIL=1 run_precheck --project alpha); rc=$?
check "fail-open on orca failure" "$rc:$(grep -c '^PRECHECK ERROR:' <<<"$out")" "0:1"

out=$(GH_FAIL=1 run_precheck --project alpha); rc=$?
check "fail-open on gh failure" "$rc:$(grep -c '^PRECHECK ERROR:' <<<"$out")" "0:1"

echo 'not json' > "$T/ps.json"
out=$(run_precheck --project alpha); rc=$?
check "fail-open on invalid JSON" "$rc:$(grep -c '^PRECHECK ERROR:' <<<"$out")" "0:1"

echo '{"result": {"truncated": true, "worktrees": []}}' > "$T/ps.json"
out=$(run_precheck --project alpha); rc=$?
check "fail-open on truncated worktree ps" "$rc:$(grep -c '^PRECHECK ERROR:' <<<"$out")" "0:1"

reset_healthy
out=$(PATROL_CALL_SECS=1 GH_SLEEP=3 run_precheck --project alpha); rc=$?
check "fail-open on subprocess timeout" "$rc:$(grep -c '^PRECHECK ERROR: timeout' <<<"$out")" "0:1"

out=$(run_precheck --project unknown-proj); rc=$?
check "fail-open on unknown project" "$rc:$(grep -c '^PRECHECK ERROR:' <<<"$out")" "0:1"

out=$(run_precheck --no-such-flag); rc=$?
check "fail-open on invalid CLI arg" "$rc:$(grep -c '^PRECHECK ERROR:' <<<"$out")" "0:1"

# Missing binary check with isolated PATH containing no gh binary
reset_healthy
mkdir -p "$T/nogh"
ln -sf "$T/bin/orca" "$T/nogh/orca"
for cmd in bash dirname cat tail python3; do
  p=$(command -v "$cmd" 2>/dev/null || true)
  [ -n "$p" ] && ln -sf "$p" "$T/nogh/$cmd"
done
out=$(PATH="$T/nogh" /bin/bash "$HERE/patrol_precheck.sh" --project alpha); rc=$?
check "fail-open on missing gh binary" "$rc:$(grep -c '^PRECHECK ERROR: missing binary gh:' <<<"$out"):$([ -s "$T/gh.log" ] && echo 1 || echo 0)" "0:1:0"

# 10. Stock macOS /usr/bin/python3 compatibility check (when present)
if [ -x /usr/bin/python3 ]; then
  reset_healthy
  out=$(/usr/bin/python3 -I "$HERE/patrol_check.py" --no-github); rc=$?
  check "/usr/bin/python3 healthy exits 1" "$rc:$out" "1:HEALTHY"
  jq '.result.items += [{"number": 107, "status": "planned", "title": "queued", "links": []}]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
  out=$(/usr/bin/python3 -I "$HERE/patrol_check.py" --no-github); rc=$?
  check "/usr/bin/python3 anomaly exits 0" "$rc:$(grep -c '^IDLE_QUEUE' <<<"$out")" "0:1"
fi

[ $fail = 0 ] && echo "test-patrol ok"
exit $fail
