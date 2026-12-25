#!/bin/bash
# Offline Dev Loop self-test for patrol_precheck.sh and patrol_check.py. Zero network.
# Usage: bash test-patrol.sh
set -u
TESTS=$(cd "$(dirname "$0")" && pwd)
HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=patrol_test_lib.sh
. "$TESTS/patrol_test_lib.sh"

# 1. Healthy Dev Loop run (also covers parked_prs=90, snoozed, needs_you, skip/hold labels)
reset_healthy
out=$(run_precheck --project alpha); rc=$?
check "healthy Dev Loop exits 1" "$rc" "1"
check "healthy Dev Loop prints HEALTHY" "$out" "HEALTHY"

# 2. DEAD_WORKER (In progress item + linked ticket branch + open draft PR with zero working agents)
reset_healthy
jq '.result.worktrees = []' "$T/ps.json" > "$T/tmp" && mv "$T/tmp" "$T/ps.json"
out=$(run_precheck --project alpha); rc=$?
check "DEAD_WORKER exits 0" "$rc" "0"
check "DEAD_WORKER item #1 detected" "$(grep -c '^DEAD_WORKER item #1:' <<<"$out")" "1"
check "DEAD_WORKER ticket #10 branch detected" "$(grep -c '^DEAD_WORKER ticket #10 branch feat/w1:' <<<"$out")" "1"

reset_healthy
jq '.result.items += [{"number": 15, "status": "in_progress", "title": "draft pr item", "links": [{"kind": "pr", "ref": "pr:o/alpha#5", "pr": {"number": 5, "state": "open"}}]}]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
out_draft=$(run_precheck --project alpha); rc_draft=$?
check "DEAD_WORKER on in_progress item with open draft PR and zero agents" "$rc_draft:$(grep -c '^DEAD_WORKER item #15:' <<<"$out_draft")" "0:1"
jq --arg p "$T/ws/d5" '.result.worktrees += [{"path": $p, "branch": "refs/heads/feat/draft", "displayName": "Draft 5", "linkedPR": {"number": 5}, "agents": [{"state": "working", "prompt": "work draft"}]}]' "$T/ps.json" > "$T/tmp" && mv "$T/tmp" "$T/ps.json"
out_draft_ok=$(run_precheck --project alpha); rc_draft_ok=$?
check "in_progress draft PR item with working agent is HEALTHY" "$rc_draft_ok:$out_draft_ok" "1:HEALTHY"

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
jq --arg p "$T/ws/rev3" '.result.worktrees += [{"path": $p, "branch": "", "displayName": "Review pr 3", "agents": [{"state": "idle", "stateStartedAt": "2026-12-01T11:15:00Z", "prompt": "Review of PR 3."}]}]' "$T/ps.json" > "$T/tmp" && mv "$T/tmp" "$T/ps.json"
jq '.result.items += [{"number": 30, "status": "waiting", "title": "wait rev", "wait": {"text": "waiting on reviewer", "at": "2026-12-01T11:15:00Z"}, "links": [{"kind": "pr", "ref": "pr:o/alpha#3", "pr": {"number": 3, "state": "open"}}]}]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
out=$(run_precheck --project alpha); rc=$?
check "REVIEWER_STALLED detected at 45m (default 30m)" "$rc:$(grep -c '^REVIEWER_STALLED item #30 PR #3:' <<<"$out")" "0:1"
out_60=$(run_precheck --project alpha --review-stall-mins 60); rc_60=$?
check "REVIEWER_STALLED skipped under --review-stall-mins 60" "$rc_60:$out_60" "1:HEALTHY"
# The dispatch title alone says that the item waits on a reviewer: by the reviewer word, not by [Build].
for word in Review:1 Build:0; do
  reset_healthy
  jq --arg t "[${word%:*}] Check the fix" '.result.items += [{"number": 30, "status": "waiting", "title": "wait rev", "wait": {"text": "waiting", "at": "2026-12-01T11:15:00Z"}, "links": [{"kind": "pr", "ref": "pr:o/alpha#3", "pr": {"number": 3, "state": "open"}}, {"kind": "dispatch", "state": "idle", "title": $t}]}]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
  jq '. += [{"number": 3, "headRefName": "feat/p3", "headRefOid": "h3", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z", "statusCheckRollup": [], "reviews": [], "isDraft": false}]' "$T/prs.json" > "$T/tmp" && mv "$T/tmp" "$T/prs.json"
  check "a [${word%:*}] dispatch title and REVIEWER_STALLED" "$(run_precheck --project alpha | grep -c '^REVIEWER_STALLED item #30 PR #3:')" "${word#*:}"
done

# 7. STALE_WAIT + IDLE_QUEUE (cap suppression, planned ref filtering, parked/excluded PRs, snooze, cross-repo, slot counting)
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

# Planned items with ambig title refs (blocked/PR-backed/open-PR) or open pr links do NOT trigger IDLE_QUEUE
reset_healthy
jq '.[0].data.repository.issues.nodes += [{"number": 16, "labels": {"nodes": [{"name": "slice:a"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 1}}]' "$T/gql.json" > "$T/tmp" && mv "$T/tmp" "$T/gql.json"
jq '.result.items += [
  {"number": 51, "status": "planned", "title": "alpha #14 blocked ref", "links": []},
  {"number": 52, "status": "planned", "title": "alpha #16 pr-backed ref", "links": []},
  {"number": 53, "status": "planned", "title": "alpha #3 open pr ref", "links": []},
  {"number": 54, "status": "planned", "title": "open pr link", "links": [{"kind": "pr", "ref": "pr:o/alpha#3"}]}
]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
out_pf=$(run_precheck --project alpha); rc_pf=$?
check "planned ambig refs and open pr links skip IDLE_QUEUE" "$rc_pf:$out_pf" "1:HEALTHY"

# Planned item whose only PR link is in parked_prs (90) or --exclude-pr (95) skips IDLE_QUEUE
reset_healthy
jq '.result.items += [
  {"number": 55, "status": "planned", "title": "parked pr plan", "links": [{"kind": "pr", "ref": "pr:o/alpha#90"}]},
  {"number": 56, "status": "planned", "title": "excluded pr plan", "links": [{"kind": "pr", "ref": "pr:o/alpha#95"}]}
]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
out_pk=$(run_precheck --project alpha --exclude-pr 95); rc_pk=$?
check "planned parked_prs and --exclude-pr skip IDLE_QUEUE" "$rc_pk:$out_pk" "1:HEALTHY"

# When open non-draft PRs > pr_cap (5 > 4), IDLE_QUEUE must NOT fire
reset_healthy
jq '.[0].data.repository.issues.nodes += [{"number": 50, "labels": {"nodes": [{"name": "slice:b"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}}]' "$T/gql.json" > "$T/tmp" && mv "$T/tmp" "$T/gql.json"
out_cap=$(run_precheck --project alpha); rc_cap=$?
check "IDLE_QUEUE fires inside pr_cap (4/4 non-draft)" "$rc_cap:$(grep -c '^IDLE_QUEUE' <<<"$out_cap")" "0:1"
jq '. += [{"number": 91, "headRefName": "feat/p91", "headRefOid": "h91", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z", "statusCheckRollup": [{"status": "IN_PROGRESS"}], "reviews": [], "isDraft": false}]' "$T/prs.json" > "$T/tmp" && mv "$T/tmp" "$T/prs.json"
out_over=$(run_precheck --project alpha); rc_over=$?
check "IDLE_QUEUE suppressed above pr_cap (5/4)" "$rc_over:$out_over" "1:HEALTHY"

# Expired snoozedUntil, unhydrated PR ref, cross-repo PR ref, and no double-count of linked ticket worker
reset_healthy
jq '.result.items += [{"number": 44, "status": "in_progress", "title": "expired snooze", "snoozedUntil": "2026-12-01T10:00:00Z", "links": []}]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
out_exp=$(run_precheck --project alpha); rc_exp=$?
check "expired snooze triggers DEAD_WORKER" "$rc_exp:$(grep -c '^DEAD_WORKER item #44:' <<<"$out_exp")" "0:1"
reset_healthy
jq '.result.items += [{"number": 45, "status": "waiting", "title": "wait unhydrated", "links": [{"kind": "pr", "ref": "o/alpha#99", "pr": null}]}]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
out_uh=$(run_precheck --project alpha); rc_uh=$?
check "unhydrated PR ref o/alpha#99 triggers STALE_WAIT" "$rc_uh:$(grep -c '^STALE_WAIT item #45: PR #99 closed' <<<"$out_uh")" "0:1"
reset_healthy
jq '.result.items += [{"number": 46, "status": "waiting", "title": "wait cross-repo", "links": [{"kind": "pr", "ref": "o/beta#2", "pr": {"number": 2, "state": "open", "url": "https://github.com/o/beta/pull/2"}}]}, {"number": 47, "status": "waiting", "title": "wait url repo", "links": [{"kind": "pr", "ref": "#2", "pr": {"number": 2, "state": "open", "url": "https://github.com/o/beta/pull/2"}}]}]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
out_xr=$(run_precheck --project alpha); rc_xr=$?
check "cross-repo o/beta#2 and pr.url fallback trigger STALE_WAIT" "$rc_xr:$(grep -c '^STALE_WAIT item #4[67]: PR #2 closed' <<<"$out_xr"):$(grep -c '^pr view 2 -R o/beta ' "$T/gh.log")" "0:2:2"
reset_healthy
jq '.projects.alpha.worker_cap = 2 | .projects.alpha.pr_cap = 4' "$T/projects.json" > "$T/projects-cap2.json"
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/t10", "branch": "refs/heads/ticket-10", "displayName": "Ticket 10", "agents": [{"state": "working", "prompt": "work #10"}]}
]}}
JSON
echo '{"result": {"items": []}}' > "$T/items.json"; echo '[]' > "$T/prs.json"
cat > "$T/gql.json" <<'JSON'
[{"data": {"repository": {"issues": {"nodes": [
  {"number": 10, "labels": {"nodes": [{"name": "slice:a"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": [{"ref": {"name": "ticket-10"}}]}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 50, "labels": {"nodes": [{"name": "slice:b"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}}
]}}}}]
JSON
out_slot=$(run_precheck --project alpha --projects-json "$T/projects-cap2.json"); rc_slot=$?
check "no double-count of linked ticket worker fires IDLE_QUEUE" "$rc_slot:$(grep -c '^IDLE_QUEUE free tickets #50 (slots=1, open_prs=0/4)$' <<<"$out_slot")" "0:1"

# 8. 4-axis priority ordering (P0 > P1 > P2 > unprioritized) and automatic skips in IDLE_QUEUE
reset_healthy
cat > "$T/gql.json" <<'JSON'
[{"data": {"repository": {"issues": {"nodes": [
  {"number": 10, "labels": {"nodes": [{"name": "slice:a"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": [{"ref": {"name": "feat/w1"}}]}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 60, "labels": {"nodes": [{"name": "slice:a"}, {"name": "P2"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 61, "labels": {"nodes": [{"name": "slice:a"}, {"name": "P0"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 62, "labels": {"nodes": [{"name": "slice:a"}, {"name": "P1"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 63, "labels": {"nodes": [{"name": "slice:a"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 64, "labels": {"nodes": [{"name": "slice:a"}, {"name": "P3"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 65, "labels": {"nodes": [{"name": "slice:a"}, {"name": "P0"}, {"name": "type:planning"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 66, "labels": {"nodes": [{"name": "slice:a"}, {"name": "P0"}, {"name": "blocked"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 67, "labels": {"nodes": [{"name": "slice:a"}, {"name": "P0"}, {"name": "needs-owner"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 68, "labels": {"nodes": [{"name": "slice:a"}, {"name": "P0"}, {"name": "tracker"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 69, "labels": {"nodes": [{"name": "slice:a"}, {"name": "P0"}, {"name": "needs-plan-review"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}}
]}}}}]
JSON
out_p4=$(run_precheck --project alpha); rc_p4=$?
check "IDLE_QUEUE sorts P0 > P1 > P2 > unprioritized and skips P3/planning/blocked/needs-owner/needs-plan-review/tracker" \
  "$rc_p4:$(grep -c '^IDLE_QUEUE free tickets #61, #62, #60, #63 ' <<<"$out_p4")" "0:1"
echo '[{"ref": "refs/heads/ticket-62"}]' > "$T/old-refs.json"
out_old=$(run_precheck --project alpha); rm -f "$T/old-refs.json"
check "an old ticket-<n> branch takes #62 out of the queue and reports no dead worker" \
  "$(grep -c '^IDLE_QUEUE free tickets #61, #60, #63 ' <<<"$out_old"):$(grep -c '^DEAD_WORKER ticket #62 ' <<<"$out_old")" "1:0"

# 9. Automatic skips when configured skip list is empty
jq '.projects.alpha.labels = {"work": "type:"}' "$T/projects.json" > "$T/projects-min.json"
cat > "$T/gql.json" <<'JSON'
[{"data": {"repository": {"issues": {"nodes": [
  {"number": 10, "labels": {"nodes": [{"name": "type:feature"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": [{"ref": {"name": "feat/w1"}}]}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 70, "labels": {"nodes": [{"name": "P3"}, {"name": "type:nit"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 71, "labels": {"nodes": [{"name": "P0"}, {"name": "type:planning"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 72, "labels": {"nodes": [{"name": "P0"}, {"name": "type:bug"}, {"name": "blocked"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 73, "labels": {"nodes": [{"name": "P0"}, {"name": "type:bug"}, {"name": "needs-owner"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 74, "labels": {"nodes": [{"name": "P0"}, {"name": "type:bug"}, {"name": "tracker"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}},
  {"number": 75, "labels": {"nodes": [{"name": "P0"}, {"name": "type:bug"}, {"name": "needs-plan-review"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": [{"ref": {"name": "feat/plan-75"}}]}, "closedByPullRequestsReferences": {"totalCount": 0}}
]}}}}]
JSON
out_min=$(run_precheck --project alpha --projects-json "$T/projects-min.json"); rc_min=$?
check "automatic skips suppress IDLE_QUEUE even with empty labels.skip" "$rc_min:$out_min" "1:HEALTHY"

# 10. Missing worker_cap or pr_cap fails open with PRECHECK ERROR (no hardcoded 8/6 fallback)
jq 'del(.projects.alpha.worker_cap)' "$T/projects.json" > "$T/projects-nocap.json"
out_nocap=$(run_precheck --project alpha --projects-json "$T/projects-nocap.json"); rc_nocap=$?
check "missing worker_cap fails open with PRECHECK ERROR" "$rc_nocap:$(grep -c '^PRECHECK ERROR:' <<<"$out_nocap")" "0:1"

# 11. PR_IDLE and pr_idle_hours (default 3, custom float/int, invalid rejection, > pr_cap, no false positives)
reset_healthy
jq '. += [{"number": 27, "headRefName": "feat/p27", "headRefOid": "h27", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T10:00:00Z", "statusCheckRollup": [{"status": "IN_PROGRESS"}], "reviews": [], "isDraft": false}]' "$T/prs.json" > "$T/tmp" && mv "$T/tmp" "$T/prs.json"
out_def=$(run_precheck --project alpha); rc_def=$?
check "absent pr_idle_hours defaults to 3 (2h quiet PR #27 is HEALTHY)" "$rc_def:$out_def" "1:HEALTHY"
jq '.projects.alpha.pr_idle_hours = 1.5' "$T/projects.json" > "$T/projects-15.json"
out_15=$(run_precheck --project alpha --projects-json "$T/projects-15.json"); rc_15=$?
check "pr_idle_hours=1.5 fires PR_IDLE with untitled fallback at 2h" "$rc_15:$(grep -c '^PR_IDLE: PR #27 (untitled) idle for 2h (>= 1.5h) with no active worker$' <<<"$out_15")" "0:1"

reset_healthy
jq '. += [{"number": 28, "title": "Add drain", "headRefName": "feat/p28", "headRefOid": "h28", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T08:00:00Z", "statusCheckRollup": [{"conclusion": "SUCCESS"}], "reviews": [{"commit": {"oid": "h28"}, "submittedAt": "2026-12-01T08:00:00Z", "state": "COMMENTED", "body": "REVIEW: clarify edge case."}], "isDraft": false}]' "$T/prs.json" > "$T/tmp" && mv "$T/tmp" "$T/prs.json"
jq '.projects.alpha.pr_idle_hours = 1' "$T/projects.json" > "$T/projects-1.json"
out_rev=$(run_precheck --project alpha --projects-json "$T/projects-1.json"); rc_rev=$?
check "PR_IDLE fires over pr_cap (5/4) with PR title and COMMENTED review at head" "$rc_rev:$(grep -c '^PR_IDLE: PR #28 (Add drain) idle for 4h (>= 1h) with no active worker$' <<<"$out_rev")" "0:1"

# Zero false positives for draft, parked, excluded, active-worker, and already-classified PRs
reset_healthy
jq '.[0].updatedAt = "2026-12-01T06:00:00Z" | .[2].updatedAt = "2026-12-01T06:00:00Z" | .[3].updatedAt = "2026-12-01T06:00:00Z" | .[4].updatedAt = "2026-12-01T06:00:00Z" | . += [
  {"number": 93, "title": "Exc PR", "headRefName": "feat/p93", "headRefOid": "h93", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T06:00:00Z", "statusCheckRollup": [], "reviews": [], "isDraft": false},
  {"number": 94, "title": "Busy PR", "headRefName": "feat/p94", "headRefOid": "h94", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T06:00:00Z", "statusCheckRollup": [], "reviews": [], "isDraft": false}
]' "$T/prs.json" > "$T/tmp" && mv "$T/tmp" "$T/prs.json"
jq --arg p "$T/ws/p94" '.result.worktrees += [{"path": $p, "branch": "refs/heads/feat/p94", "displayName": "P94", "agents": [{"state": "working", "prompt": "work"}]}]' "$T/ps.json" > "$T/tmp" && mv "$T/tmp" "$T/ps.json"
out_fp=$(run_precheck --project alpha --exclude-pr 93); rc_fp=$?
check "draft, parked, excluded, and active-worker old PRs emit zero PR_IDLE" "$rc_fp:$out_fp" "1:HEALTHY"

reset_healthy
jq '. += [{"number": 95, "title": "Needs rev", "headRefName": "feat/p95", "headRefOid": "h95", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T06:00:00Z", "statusCheckRollup": [{"conclusion": "SUCCESS"}], "reviews": [], "isDraft": false}]' "$T/prs.json" > "$T/tmp" && mv "$T/tmp" "$T/prs.json"
out_nd=$(run_precheck --project alpha); rc_nd=$?
check "PR_NEEDS_REVIEW old PR does not duplicate PR_IDLE" "$rc_nd:$(grep -c '^PR_NEEDS_REVIEW PR #95:' <<<"$out_nd"):$(grep -c '^PR_IDLE: PR #95 ' <<<"$out_nd")" "0:1:0"

for bad in null true false 0 -1 '"bad"' '"3"' NaN Infinity; do
  python3 -c 'import sys; raw=open(sys.argv[1]).read(); open(sys.argv[2],"w").write(raw.replace("\"pr_cap\": 4", "\"pr_cap\": 4, \"pr_idle_hours\": " + sys.argv[3]))' "$T/projects.json" "$T/projects-bad.json" "$bad"
  out_bad=$(run_precheck --project alpha --projects-json "$T/projects-bad.json"); rc_bad=$?
  check "invalid pr_idle_hours=$bad fails open with PRECHECK ERROR" "$rc_bad:$(grep -c '^PRECHECK ERROR:' <<<"$out_bad")" "0:1"
done

[ $fail = 0 ] && echo "test-patrol ok"
exit $fail
