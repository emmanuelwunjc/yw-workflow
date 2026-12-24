#!/bin/bash
# Offline tests for Claude usage-limit detection (patrol_quota.py, patrol_check.py, patrol_gh.py, slots.py).
# Zero network. Usage: bash test-patrol-quota.sh
set -u
TESTS=$(cd "$(dirname "$0")" && pwd)
HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=patrol_test_lib.sh
. "$TESTS/patrol_test_lib.sh"

export SUBMIT_WAIT_SECS=0 CLOSE_POLL_SECS=1
export HOME="$T/user-home" USERPROFILE="$T/user-home"
mkdir -p "$HOME" "$T/home/locks"

# 1. Fast-path: no quota phrase -> zero `orca terminal read` calls, HEALTHY
reset_healthy
out=$(run_precheck --project alpha); rc=$?
check "fast-path healthy exits 1" "$rc:$out" "1:HEALTHY"
check "fast-path makes zero terminal read calls" "$(grep -c '^terminal read ' "$T/orca.log")" "0"

# 2. Idle Claude terminal with standard limit banner -> QUOTA_LIMIT, suppresses DEAD_WORKER
reset_healthy
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "preview": "You've hit your limit · resets 11pm (America/New_York)",
   "agents": [{"agentType": "claude", "state": "idle", "address": "term_q1", "dispatchId": "d1",
               "taskTitle": "active item", "prompt": "work #10"}]}
]}}
JSON
cat > "$T/items.json" <<'JSON'
{"result": {"items": [
  {"number": 1, "status": "in_progress", "title": "active item",
   "links": [{"kind": "dispatch", "ref": "d1", "state": "idle", "title": "active item"}]}
]}}
JSON
cat > "$T/term/term_q1.json" <<'JSON'
{"result": {"terminal": {"handle": "term_q1", "source": "screen", "status": "running",
  "tail": ["Done editing files.", "You've hit your limit · resets 11pm (America/New_York)", "❯ "]}}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "idle quota banner exits 0" "$rc" "0"
check "idle quota emits QUOTA_LIMIT with item, ticket, branch, term, agent, quota" \
  "$(grep -c '^QUOTA_LIMIT item #1 ticket #10 branch feat/w1 .* term term_q1 agent claude quota anthropic' <<<"$out")" "1"
check "patrol_check.py passes --agent-wait to orca worktree ps" \
  "$(grep -c '^worktree ps .*--agent-wait' "$T/orca.log")" "1"
check "idle quota suppresses DEAD_WORKER" "$(grep -c '^DEAD_WORKER' <<<"$out")" "0"

# 3. Menu/prompt Claude terminal (out of extra usage + numbered prompt)
reset_healthy
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "preview": "You're out of extra usage",
   "agents": [{"agentType": "claude", "state": "done", "address": "term_q2", "dispatchId": "d1",
               "agentWait": "You're out of extra usage", "taskTitle": "active item"}]}
]}}
JSON
cat > "$T/term/term_q2.json" <<'JSON'
{"result": {"terminal": {"handle": "term_q2", "source": "screen", "status": "running",
  "tail": ["You're out of extra usage", "❯ 1. Stop and wait for limit to reset", "  2. Switch to extra usage"]}}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "menu/prompt quota exits 0" "$rc:$(grep -c '^QUOTA_LIMIT .*term term_q2' <<<"$out")" "0:1"

# 4. Exited terminal (screen-unavailable -> falls back to --limit 40)
reset_healthy
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "preview": "Claude usage limit reached",
   "agents": [{"agentType": "claude", "state": "done", "address": "term_q3", "dispatchId": "d1",
               "taskTitle": "active item"}]}
]}}
JSON
cat > "$T/term/term_q3.json" <<'JSON'
{"result": {"terminal": {"handle": "term_q3", "source": "screen-unavailable", "status": "exited", "tail": []}}}
JSON
cat > "$T/term/term_q3.limit.json" <<'JSON'
{"result": {"terminal": {"handle": "term_q3", "source": "stream", "status": "exited",
  "tail": ["Claude usage limit reached. Your limit will reset at 3am (America/New_York)."]}}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "exited terminal falls back to --limit 40" \
  "$rc:$(grep -c '^QUOTA_LIMIT .*term term_q3' <<<"$out"):$(grep -c 'terminal read .*--limit 40' "$T/orca.log")" "0:1:1"

# 5. Open non-draft PR (targets_open_pr): PR fixer stopped on quota wakes patrol instead of HEALTHY
reset_healthy
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "agents": [{"state": "working", "taskTitle": "active item", "prompt": "work #10"}]},
  {"path": "$T/ws/rev2", "branch": "", "displayName": "Review pr 2",
   "agents": [{"state": "working", "prompt": "Review of PR 2."}]},
  {"path": "$T/ws/fix4", "branch": "refs/heads/feat/b4", "displayName": "Fix 4",
   "linkedPR": {"number": 4},
   "preview": "5-hour limit reached · resets 2pm",
   "agents": [{"agentType": "claude", "state": "done", "address": "term_fix4", "dispatchId": "d4",
               "taskTitle": "fix PR #4"}]}
]}}
JSON
cat > "$T/items.json" <<'JSON'
{"result": {"items": [
  {"number": 1, "status": "in_progress", "title": "active item",
   "links": [{"kind": "dispatch", "state": "working", "title": "active item"}]},
  {"number": 4, "status": "in_progress", "title": "fix PR #4",
   "links": [{"kind": "pr", "ref": "pr:o/alpha#4", "pr": {"number": 4, "state": "open"}}]}
]}}
JSON
cat > "$T/term/term_fix4.json" <<'JSON'
{"result": {"terminal": {"handle": "term_fix4", "source": "screen", "status": "running",
  "tail": ["5-hour limit reached · resets 2pm (America/New_York)"]}}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "targets_open_pr worker on quota wakes patrol" \
  "$rc:$(grep -c '^QUOTA_LIMIT item #4 .*branch feat/b4 .*term term_fix4' <<<"$out")" "0:1"

# 6. Core Bot Kit (--no-github): emits QUOTA_LIMIT and suppresses DEAD_WORKER
reset_healthy
export NO_GH_ALLOWED=1
cat > "$T/ps.json" <<JSON
{"result": {"worktrees": [
  {"path": "$T/ws/core1", "displayName": "Core 1",
   "preview": "You've hit your limit · resets 11pm",
   "agents": [{"agentType": "claude", "state": "idle", "address": "term_core1", "dispatchId": "d_core",
               "taskTitle": "core task"}]}
]}}
JSON
cat > "$T/items.json" <<'JSON'
{"result": {"items": [
  {"number": 100, "status": "in_progress", "title": "core task",
   "links": [{"kind": "dispatch", "ref": "d_core", "state": "idle", "title": "core task"}]}
]}}
JSON
cat > "$T/term/term_core1.json" <<'JSON'
{"result": {"terminal": {"handle": "term_core1", "source": "screen", "status": "running",
  "tail": ["You've hit your limit · resets 11pm (America/New_York)"]}}}
JSON
out=$(run_precheck --no-github); rc=$?
check "--no-github quota emits QUOTA_LIMIT and suppresses DEAD_WORKER" \
  "$rc:$(grep -c '^QUOTA_LIMIT item #100 .*term term_core1' <<<"$out"):$(grep -c '^DEAD_WORKER' <<<"$out")" "0:1:0"
unset NO_GH_ALLOWED

# 7. False positives: git diffs, code snippets, test output -> HEALTHY
reset_healthy
jq --arg p "$T/ws/w1" '.result.worktrees[0] = {"path": $p, "branch": "refs/heads/feat/w1", "displayName": "W1", "linkedItems": [{"provider": "github", "type": "issue", "number": 10}], "preview": "You'\''ve hit your limit · resets 11pm", "agents": [{"agentType": "claude", "state": "done", "address": "term_fp", "dispatchId": "d1", "taskTitle": "active item", "prompt": "work #10"}]}' "$T/ps.json" > "$T/tmp" && mv "$T/tmp" "$T/ps.json"
cat > "$T/term/term_fp.json" <<'JSON'
{"result": {"terminal": {"handle": "term_fp", "source": "screen", "status": "running",
  "tail": [
    "diff --git a/orca/loop/patrol_quota.py b/orca/loop/patrol_quota.py",
    "+You've hit your limit · resets 11pm",
    "  42 | assert \"usage limit reached\" in line",
    "ok   detects hit your limit · resets 11pm in test_patrol_quota.sh",
    "PASS quota test in patrol_quota.py"
  ]}}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "diff/code/test lines produce zero false positives" "$(grep -c '^QUOTA_LIMIT' <<<"$out")" "0"

# 8. Active non-Claude replacement working in same workspace -> no QUOTA_LIMIT, HEALTHY
reset_healthy
jq --arg p "$T/ws/w1" '.result.worktrees[0] = {"path": $p, "branch": "refs/heads/feat/w1", "displayName": "W1", "linkedItems": [{"provider": "github", "type": "issue", "number": 10}], "preview": "You'\''ve hit your limit · resets 11pm", "agents": [{"agentType": "claude", "state": "done", "address": "term_old", "dispatchId": "d_old", "prompt": "work #10"}, {"agentType": "antigravity", "state": "working", "address": "term_new", "dispatchId": "d1", "taskTitle": "active item", "prompt": "work #10"}]}' "$T/ps.json" > "$T/tmp" && mv "$T/tmp" "$T/ps.json"
out=$(run_precheck --project alpha); rc=$?
check "working replacement in workspace suppresses old QUOTA_LIMIT" "$rc:$out" "1:HEALTHY"

# 8b. Idle/done antigravity terminal with a Claude Code (non-third-party) banner stays idle (no QUOTA_LIMIT)
reset_healthy
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "preview": "You've hit your limit · resets 11pm (America/New_York)",
   "agents": [{"agentType": "antigravity", "model": "claude-sonnet-5-5-high", "state": "idle", "address": "term_agy_c1", "dispatchId": "d1",
               "taskTitle": "active item", "prompt": "work #10"}]}
]}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "antigravity agent without third-party banner emits zero QUOTA_LIMIT" "$(grep -c '^QUOTA_LIMIT' <<<"$out")" "0"

# 8c. Antigravity third-party quota banner (4-line wrap) -> QUOTA_LIMIT agent antigravity quota third-party
reset_healthy
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "preview": "Third-party quota reached. Quota resets at 4pm.",
   "agents": [{"agentType": "antigravity", "model": "claude-sonnet-5-5-high", "state": "idle", "address": "term_agy_tp", "dispatchId": "d1",
               "taskTitle": "active item", "prompt": "work #10"}]}
]}}
JSON
cat > "$T/term/term_agy_tp.json" <<'JSON'
{"result": {"terminal": {"handle": "term_agy_tp", "source": "screen", "status": "running",
  "tail": [
    "Third-party quota reached",
    "for claude-sonnet-5-5-high.",
    "Please wait.",
    "It will reset at 4pm (America/New_York)."
  ]}}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "antigravity third-party 4-line banner emits QUOTA_LIMIT and suppresses DEAD_WORKER" \
  "$rc:$(grep -c '^QUOTA_LIMIT item #1 ticket #10 branch feat/w1 .* term term_agy_tp agent antigravity quota third-party' <<<"$out"):$(grep -c '^DEAD_WORKER' <<<"$out")" "0:1:0"

# 8d. Dict-shaped agentWait and lastAssistantMessage fallback without term_ handle
reset_healthy
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "agents": [{"agentType": "antigravity", "model": "claude-sonnet-5-5-high", "state": "idle", "paneKey": "pane_agy_wait", "dispatchId": "d1",
               "agentWait": {"kind": "quota", "detail": {"message": "Third-party quota reached", "retry": "Try again at 5pm."}},
               "taskTitle": "active item"}]}
]}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "dict-shaped agentWait detects third-party quota without NOISE_RE drop" \
  "$rc:$(grep -c '^QUOTA_LIMIT .* term pane_agy_wait agent antigravity quota third-party' <<<"$out")" "0:1"

reset_healthy
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "agents": [{"agentType": "antigravity", "model": "claude-sonnet-5-5-high", "state": "idle", "paneKey": "pane_agy_msg", "dispatchId": "d1",
               "lastAssistantMessage": "Third-party quota reached. Quota resets at 6pm.",
               "taskTitle": "active item"}]}
]}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "lastAssistantMessage fallback detects third-party quota" \
  "$rc:$(grep -c '^QUOTA_LIMIT .* term pane_agy_msg agent antigravity quota third-party' <<<"$out")" "0:1"

# 8e. Negative checks: diffs, code, > +diff in antigravity terminal produce zero false positives
reset_healthy
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "preview": "Third-party quota reached. Quota resets at 4pm.",
   "agents": [{"agentType": "antigravity", "model": "claude-sonnet-5-5-high", "state": "done", "address": "term_agy_fp", "dispatchId": "d1",
               "taskTitle": "active item", "prompt": "work #10"}]}
]}}
JSON
cat > "$T/term/term_agy_fp.json" <<'JSON'
{"result": {"terminal": {"handle": "term_agy_fp", "source": "screen", "status": "running",
  "tail": [
    "diff --git a/orca/loop/patrol_quota.py b/orca/loop/patrol_quota.py",
    "> +Third-party quota reached. Quota resets at 4pm.",
    "  42 | assert \"third-party quota reached\" in line",
    "PASS third-party quota reached test in test-patrol-quota.sh"
  ]}}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "antigravity diff/code/test lines produce zero false positives" "$(grep -c '^QUOTA_LIMIT' <<<"$out")" "0"

# 8f. Quoted '>' line in an idle Antigravity terminal must NOT trigger QUOTA_LIMIT
reset_healthy
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "preview": "Third-party quota reached. Resets in 129h.",
   "agents": [{"agentType": "antigravity", "model": "claude-sonnet-5-5-high", "state": "done", "address": "term_agy_gt", "dispatchId": "d1",
               "taskTitle": "active item", "prompt": "work #10"}]}
]}}
JSON
cat > "$T/term/term_agy_gt.json" <<'JSON'
{"result": {"terminal": {"handle": "term_agy_gt", "source": "screen", "status": "running",
  "tail": [
    "Done. The log line the user asked about was:",
    "> Third-party quota reached. Resets in 129h.",
    "Nothing else to do."
  ]}}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "antigravity quoted '>' line produces zero false positives" "$(grep -c '^QUOTA_LIMIT' <<<"$out")" "0"

# 9. Bounded timeout fallback when terminal read times out
reset_healthy
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "preview": "You've hit your limit · resets 11pm (America/New_York)",
   "agents": [{"agentType": "claude", "state": "idle", "address": "term_slow", "dispatchId": "d1",
               "taskTitle": "active item", "prompt": "work #10"}]}
]}}
JSON
cat > "$T/term/term_slow.json" <<'JSON'
{"result": {"terminal": {"handle": "term_slow", "source": "screen", "status": "running", "tail": []}}}
JSON
out=$(PATROL_READ_SECS=0.2 TERM_SLEEP=2 run_precheck --project alpha); rc=$?
check "timeout falls back cleanly to preview banner" "$rc:$(grep -c '^QUOTA_LIMIT .*term term_slow' <<<"$out")" "0:1"

# 10. Pane/agentWait fallback when terminal handle is absent
reset_healthy
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "agents": [{"agentType": "claude", "state": "idle", "paneKey": "pane_fallback_1", "dispatchId": "d1",
               "agentWait": "You've hit your weekly limit · resets Dec 10, 8pm", "taskTitle": "active item"}]}
]}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "pane/agentWait fallback detects quota without term_ handle" \
  "$rc:$(grep -c '^QUOTA_LIMIT item #1 ticket #10 branch feat/w1 .* term pane_fallback_1' <<<"$out")" "0:1"

# 11. Issue URL prefix non-collision: /issues/10 matches item #2 and leaves #1 unmatched
reset_healthy
echo '[]' > "$T/prs.json"
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "preview": "You've hit your limit · resets 11pm (America/New_York)",
   "agents": [{"agentType": "claude", "state": "idle", "address": "term_q1", "dispatchId": "d_other",
               "taskTitle": "other title", "prompt": "work #10"}]}
]}}
JSON
cat > "$T/items.json" <<'JSON'
{"result": {"items": [
  {"number": 1, "status": "in_progress", "title": "item hundred",
   "links": [{"kind": "url", "url": "https://github.com/o/r/issues/100"}]},
  {"number": 2, "status": "in_progress", "title": "item ten",
   "links": [{"kind": "url", "url": "https://github.com/o/r/issues/10"}]}
]}}
JSON
cat > "$T/term/term_q1.json" <<'JSON'
{"result": {"terminal": {"handle": "term_q1", "source": "screen", "status": "running",
  "tail": ["You've hit your limit · resets 11pm (America/New_York)"]}}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "issue URL /issues/10 matches #2 and leaves #1 DEAD_WORKER" \
  "$rc:$(grep -c '^QUOTA_LIMIT item #2 ticket #10 ' <<<"$out"):$(grep -c '^QUOTA_LIMIT item #1 ' <<<"$out"):$(grep -c '^DEAD_WORKER item #1:' <<<"$out"):$(grep -c '^DEAD_WORKER item #2:' <<<"$out")" \
  "0:1:0:1:0"

# 12. slots.py: live terminalVerdict with quota banner emits QUOTA_LIMIT: (not DEAD:) and holds slot
reset_healthy
cat > "$T/prs.json" <<'JSON'
[]
JSON
cat > "$T/gql.json" <<'JSON'
[{"data": {"repository": {"issues": {"nodes": [
  {"number": 20, "labels": {"nodes": [{"name": "slice:a"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": [{"ref": {"name": "ticket-20"}}]}, "closedByPullRequestsReferences": {"totalCount": 0}}
]}}}}]
JSON
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/t20", "branch": "refs/heads/ticket-20", "displayName": "Ticket 20",
   "terminalVerdict": "live",
   "preview": "You've hit your limit · resets 11pm (America/New_York)",
   "agents": [{"agentType": "claude", "state": "done", "address": "term_s20", "prompt": "work #20"}]}
]}}
JSON
cat > "$T/term/term_s20.json" <<'JSON'
{"result": {"terminal": {"handle": "term_s20", "source": "screen", "status": "running",
  "tail": ["You've hit your limit · resets 11pm (America/New_York)"]}}}
JSON
out=$(python3 -I "$HERE/slots.py" --project alpha); rc=$?
check "slots.py emits QUOTA_LIMIT without hardcoded Claude (not DEAD) and holds slot" \
  "$rc:$(grep -c '^QUOTA_LIMIT: #20 ticket-20 ' <<<"$out"):$(grep -c 'Claude' <<<"$out"):$(grep -c '^DEAD:' <<<"$out"):$(grep -c '^SLOTS: 3$' <<<"$out")" "0:1:0:0:1"
check "slots.py passes --agent-wait to orca worktree ps" \
  "$(grep -c '^worktree ps .*--agent-wait' "$T/orca.log")" "1"

# 13. Stock macOS /usr/bin/python3 -I compatibility
if [ -x /usr/bin/python3 ]; then
  out_py=$(/usr/bin/python3 -I "$HERE/slots.py" --project alpha); rc_py=$?
  check "/usr/bin/python3 -I slots.py QUOTA_LIMIT" "$rc_py:$(grep -c '^QUOTA_LIMIT: #20 ticket-20 ' <<<"$out_py")" "0:1"
  out_pc=$(/usr/bin/python3 -I "$HERE/patrol_check.py" --project alpha); rc_pc=$?
  check "/usr/bin/python3 -I patrol_check.py QUOTA_LIMIT" "$rc_pc:$(grep -c '^QUOTA_LIMIT ' <<<"$out_pc")" "0:1"
fi

# 14. Stopped reviewer claims reviewing_prs so patrol does not launch a duplicate reviewer
reset_healthy
jq '. += [{"number": 21, "headRefName": "feat/p21", "headRefOid": "h21", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z", "statusCheckRollup": [{"conclusion": "SUCCESS"}], "reviews": [], "isDraft": false}]' "$T/prs.json" > "$T/tmp" && mv "$T/tmp" "$T/prs.json"
jq --arg p "$T/ws/review-21" '.result.worktrees += [{"path": $p, "branch": "", "displayName": "Review pr 21", "linkedPR": {"number": 21}, "preview": "You'\''ve hit your limit · resets 11pm", "agents": [{"agentType": "claude", "state": "done", "address": "term_rev21", "dispatchId": "d_rev21", "prompt": "Review of PR 21."}]}]' "$T/ps.json" > "$T/tmp" && mv "$T/tmp" "$T/ps.json"
cat > "$T/term/term_rev21.json" <<'JSON'
{"result": {"terminal": {"handle": "term_rev21", "source": "screen", "status": "running",
  "tail": ["You've hit your limit · resets 11pm (America/New_York)"]}}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "stopped reviewer claims reviewing_prs and suppresses PR_NEEDS_REVIEW" \
  "$rc:$(grep -c '^QUOTA_LIMIT reviewer .* term term_rev21' <<<"$out"):$(grep -c '^PR_NEEDS_REVIEW PR #21:' <<<"$out")" "0:1:0"

# 15. Antigravity native agy quota banner -> QUOTA_LIMIT agent antigravity quota agy
reset_healthy
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/w1", "branch": "refs/heads/feat/w1", "displayName": "W1",
   "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
   "preview": "Model quota reached. Resets in 2 hours.",
   "agents": [{"agentType": "antigravity", "model": "gemini-4-hydrogen", "state": "idle", "address": "term_agy_q", "dispatchId": "d1",
               "taskTitle": "active item", "prompt": "work #10"}]}
]}}
JSON
cat > "$T/term/term_agy_q.json" <<'JSON'
{"result": {"terminal": {"handle": "term_agy_q", "source": "screen", "status": "running",
  "tail": ["Model quota reached for gemini-4-hydrogen.", "Resets at 6pm (America/New_York)."]}}}
JSON
out=$(run_precheck --project alpha); rc=$?
check "antigravity native agy quota banner emits QUOTA_LIMIT with quota agy" \
  "$rc:$(grep -c '^QUOTA_LIMIT item #1 ticket #10 branch feat/w1 .* term term_agy_q agent antigravity quota agy' <<<"$out")" "0:1"

[ $fail = 0 ] && echo "test-patrol-quota ok"
exit $fail
