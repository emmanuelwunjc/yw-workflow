#!/bin/bash
# Offline Core Bot Kit (--no-github), fail-open, and /usr/bin/python3 tests for patrol_precheck.sh.
# Usage: bash test-patrol-core.sh
set -u
TESTS=$(cd "$(dirname "$0")" && pwd)
HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=patrol_test_lib.sh
. "$TESTS/patrol_test_lib.sh"

# 1. --no-github Core Bot Kit mode (pagination, zero gh calls, no projects.json)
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

# Planned item with "blocked" label is skipped via DEFAULT_HOLD_LABELS
jq '.result.items = [{"number": 108, "status": "planned", "title": "blocked item", "labels": ["blocked"], "links": []}]' "$T/items2.json" > "$T/tmp" && mv "$T/tmp" "$T/items2.json"
out_blk=$(run_precheck --no-github); rc_blk=$?
check "--no-github blocked label suppresses IDLE_QUEUE" "$rc_blk:$out_blk" "1:HEALTHY"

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

# 2. Fail-open PRECHECK ERROR cases (must all exit 0)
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

# 3. Stock macOS /usr/bin/python3 compatibility check (when present)
if [ -x /usr/bin/python3 ]; then
  reset_healthy
  out=$(/usr/bin/python3 -I "$HERE/patrol_check.py" --no-github); rc=$?
  check "/usr/bin/python3 healthy exits 1" "$rc:$out" "1:HEALTHY"
  jq '.result.items += [{"number": 107, "status": "planned", "title": "queued", "links": []}]' "$T/items.json" > "$T/tmp" && mv "$T/tmp" "$T/items.json"
  out=$(/usr/bin/python3 -I "$HERE/patrol_check.py" --no-github); rc=$?
  check "/usr/bin/python3 anomaly exits 0" "$rc:$(grep -c '^IDLE_QUEUE' <<<"$out")" "0:1"
fi

[ $fail = 0 ] && echo "test-patrol-core ok"
exit $fail
