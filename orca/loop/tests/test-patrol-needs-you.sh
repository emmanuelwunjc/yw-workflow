#!/bin/bash
# Offline self-test for STALE_NEEDS_YOU (patrol_needs_you.py through patrol_check.py and patrol_gh.py).
# Fake orca and gh, zero network. Many items share one patrol run to keep this fast.
# Usage: bash test-patrol-needs-you.sh
set -u
TESTS=$(cd "$(dirname "$0")" && pwd)
HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=patrol_test_lib.sh
. "$TESTS/patrol_test_lib.sh"

patrol() { python3 "$HERE/patrol_check.py" "$@"; }
# flagged <output>: the flagged item numbers, in order, on one line
flagged() { sed -n 's/^STALE_NEEDS_YOU item #\([0-9]*\):.*/\1/p' <<<"$1" | tr '\n' ' '; }
reason() { sed -n "s/^STALE_NEEDS_YOU item #$2: //p" <<<"$1"; }
# items: one "number|title|links|extra fields" row per line on stdin, all in needs_you
items() {
  local n title links extra sep=""
  printf '{"result": {"items": ['
  while IFS='|' read -r n title links extra; do
    printf '%s{"number": %s, "status": "needs_you", "title": "%s", "links": [%s]%s}' \
      "$sep" "$n" "$title" "$links" "${extra:+, $extra}"
    sep=","
  done
  printf ']}}\n'
}
# pr <repo> <number> [cached state]; url <repo> <issues|pull> <number> [cached issue state]
pr() {
  local state=""; [ -n "${3:-}" ] && state=", \"state\": \"$3\""
  printf '{"kind": "pr", "ref": "pr:%s#%s", "pr": {"number": %s%s}}' "$1" "$2" "$2" "$state"
}
url() {
  local issue=""; [ -n "${4:-}" ] && issue=", \"issue\": {\"state\": \"$4\"}"
  printf '{"kind": "url", "url": "https://github.com/%s/%s/%s"%s}' "$1" "$2" "$3" "$issue"
}
dispatch() { printf '{"kind": "dispatch", "state": "working", "ref": "%s", "title": "%s"}' "$1" "$2"; }

reset_healthy
cat > "$T/ps.json" <<JSON
{"result": {"truncated": false, "worktrees": [
  {"path": "$T/ws/live", "displayName": "Live", "linkedItems": [{"provider": "github", "type": "issue", "number": 200}],
   "agents": [{"state": "working", "taskTitle": "live task"}]},
  {"path": "$T/ws/quota", "displayName": "Quota", "branch": "refs/heads/feat/quota",
   "preview": "You've hit your 5-hour limit, resets 3pm",
   "agents": [{"state": "idle", "agentType": "claude", "dispatchId": "d_quota"}]}
]}}
JSON
cat > "$T/prs.json" <<'JSON'
[{"number": 3, "headRefName": "feat/p3", "headRefOid": "h3", "mergeable": "MERGEABLE", "updatedAt": "2026-12-01T11:50:00Z",
  "statusCheckRollup": [], "reviews": [], "isDraft": true}]
JSON
cat > "$T/gql.json" <<'JSON'
[{"data": {"repository": {"issues": {"nodes": [
  {"number": 300, "labels": {"nodes": [{"name": "on-hold"}]}, "subIssues": {"totalCount": 0}, "blockedBy": {"nodes": []}, "linkedBranches": {"nodes": []}, "closedByPullRequestsReferences": {"totalCount": 0}}
]}}}}]
JSON
items > "$T/items.json" <<ROWS
1|live worker|$(url o/alpha issues 200)
2|dead worker|$(dispatch d_dead "gone task")
3|all done|$(pr o/alpha 7),$(url o/alpha issues 88)
4|open pr beats cache|$(pr o/alpha 3 merged)
5|open issue|$(url o/alpha issues 300)
6|cross repo unknown|$(pr o/beta 5)
7|cross repo cached|$(pr o/beta 6 merged),$(url o/beta issues 9 closed)
8|owner label|$(pr o/alpha 7)|"labels": [{"name": "Needs-Owner"}]
9|quota stopped worker|$(dispatch d_quota "quota task")
10|snoozed|$(pr o/alpha 7)|"snoozedUntil": "2026-12-01T14:00:00Z"
11|alpha #55|
12|merge PR #7 or not|
13|no links|
14|parked pr only|$(pr o/alpha 90)
15|one still open|$(pr o/alpha 7),$(pr o/alpha 3)
16|cross repo open|$(pr o/beta 6 open)
ROWS
out=$(patrol --project alpha); rc=$?
check "Dev Loop exits 0 on stale items" "$rc" "0"
check "Dev Loop flags only live, finished and cached-finished items" "$(flagged "$out")" "1 3 7 "
check "live worker reason" "$(reason "$out" 1)" "a worker is live on this item"
check "same-repo finished reason" "$(reason "$out" 3)" "all linked work is finished (PR #7 closed, issue #88 closed)"
check "cross-repo cached reason" "$(reason "$out" 7)" "all linked work is finished (PR #6 merged, issue #9 closed)"
check "quota stop still reported" "$(grep -c '^QUOTA_LIMIT item #9 ' <<<"$out")" "1"
check "no per-target GitHub lookup" "$(grep -cE '^(pr view|issue view|api repos/.*/issues/)' "$T/gh.log")" "0"

# A full page of open PRs (200) may be cut off, so an absent PR proves nothing.
jq -n '[range(1000; 1200) | {number: ., headRefName: "feat/p\(.)", headRefOid: "h", mergeable: "MERGEABLE",
  updatedAt: "2026-12-01T11:50:00Z", statusCheckRollup: [], reviews: [], isDraft: true}]' > "$T/prs.json"
items > "$T/items.json" <<ROWS
20|absent pr|$(pr o/alpha 7)
21|absent pr cached|$(pr o/alpha 7 merged)
22|absent issue|$(url o/alpha issues 88)
ROWS
out=$(patrol --project alpha)
check "truncated PR list keeps an uncached absent PR unknown" "$(flagged "$out")" "21 22 "

export NO_GH_ALLOWED=1
: > "$T/gh.log"
items > "$T/items.json" <<ROWS
30|uncached url|$(url o/alpha pull 7)
31|cached done|$(pr o/alpha 7 merged),$(url o/alpha issues 88 closed)
32|live worker|$(url o/alpha issues 200)
33|excluded pr|$(pr o/alpha 8 merged)
34|cached open|$(pr o/alpha 9 open)
35|uncached issue|$(url o/alpha issues 88)
ROWS
out=$(patrol --no-github --exclude-pr 8); rc=$?
check "--no-github exits 0 on stale items" "$rc" "0"
check "--no-github trusts only cached states and live workers" "$(flagged "$out")" "31 32 "
check "--no-github makes zero gh calls" "$(wc -l < "$T/gh.log" | tr -d ' ')" "0"

items > "$T/items.json" <<ROWS
40|cached open|$(pr o/alpha 9 open)
ROWS
echo '{"result": {"truncated": false, "worktrees": []}}' > "$T/ps.json"
out=$(patrol --no-github); rc=$?
check "nothing stale is HEALTHY" "$rc:$out" "1:HEALTHY"

[ $fail = 0 ] && echo "test-patrol-needs-you ok"
exit $fail
