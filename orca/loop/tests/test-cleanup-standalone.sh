#!/usr/bin/env bash
# Standalone mode tests for cleanup.sh: plain folders, local-only git repos,
# --root scoping, automatic fallback, active-item holds, and invalid flags.
set -u
tests_dir=$(cd "$(dirname "$0")" && pwd)
dir=$(cd "$tests_dir/.." && pwd)
# shellcheck source=cleanup_test_lib.sh
. "$tests_dir/cleanup_test_lib.sh"

fail=0
sa_work="$work/standalone"
sa_home="$work/home-sa"
sa_fix="$work/fix-sa"
mkdir -p "$sa_work/root" "$sa_work/other" "$sa_home" "$sa_fix"

# Plain folders under $sa_work/root (no .git anywhere).
for n in folder-done folder-report folder-working folder-wait folder-manual folder-idle folder-main folder-bot folder-held; do
  mkdir -p "$sa_work/root/$n"
done
# Local-only git repos (no remote): clean, dirty, untracked, detached, held.
for n in gitlocal-clean gitlocal-dirty gitlocal-untracked gitlocal-detached gitlocal-held; do
  g init -q "$sa_work/root/$n"
  g -C "$sa_work/root/$n" commit -q --allow-empty -m init
done
echo "changed" > "$sa_work/root/gitlocal-dirty/a.txt"
g -C "$sa_work/root/gitlocal-dirty" add a.txt
g -C "$sa_work/root/gitlocal-dirty" commit -q -m add
echo "edited" > "$sa_work/root/gitlocal-dirty/a.txt"
echo "note" > "$sa_work/root/gitlocal-untracked/note.txt"
g -C "$sa_work/root/gitlocal-detached" checkout -q --detach HEAD
# A single plain-folder workspace in another parent directory.
mkdir -p "$sa_work/other/single-ws"

jq -n --arg r "$sa_work/root" --arg o "$sa_work/other/single-ws" '{result: {truncated: false, worktrees: [
  {path: "\($r)/folder-done", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_fd", state: "done", children: []}]},
  {path: "\($r)/folder-report", botHome: false, isMainWorktree: false, workspaceStatus: "in-progress", liveTerminalCount: 1,
   agents: [{address: "term_fr", state: "done", children: []}]},
  {path: "\($r)/folder-working", botHome: false, isMainWorktree: false, workspaceStatus: "in-progress", liveTerminalCount: 1,
   agents: [{address: "term_fw", state: "working", children: []}]},
  {path: "\($r)/folder-wait", botHome: false, isMainWorktree: false, workspaceStatus: "in-progress", liveTerminalCount: 1,
   agents: [{address: "term_fwa", state: "done", children: []}]},
  {path: "\($r)/folder-manual", botHome: false, isMainWorktree: false, workspaceStatus: "-", liveTerminalCount: 1,
   agents: []},
  {path: "\($r)/folder-idle", botHome: false, isMainWorktree: false, workspaceStatus: "-", liveTerminalCount: 1,
   agents: [{address: "term_fi", state: "idle", children: []}]},
  {path: "\($r)/folder-main", botHome: false, isMainWorktree: true, workspaceStatus: "-", liveTerminalCount: 1,
   agents: [{address: "term_fm", state: "done", children: []}]},
  {path: "\($r)/folder-bot", botHome: true, isMainWorktree: false, workspaceStatus: "-", liveTerminalCount: 1,
   agents: [{address: "term_fb", state: "done", children: []}]},
  {path: "\($r)/folder-held", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_fh", state: "done", children: []}]},
  {path: "\($r)/gitlocal-clean", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_gc", state: "done", children: []}]},
  {path: "\($r)/gitlocal-dirty", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_gd", state: "done", children: []}]},
  {path: "\($r)/gitlocal-untracked", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_gu", state: "done", children: []}]},
  {path: "\($r)/gitlocal-detached", botHome: false, isMainWorktree: false, workspaceStatus: "in-progress", liveTerminalCount: 1,
   agents: [{address: "term_gdet", state: "done", children: []}]},
  {path: "\($r)/gitlocal-held", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_gh", state: "done", children: []}]},
  {path: $o, botHome: false, isMainWorktree: false, workspaceStatus: "-", liveTerminalCount: 1,
   agents: [{address: "term_single", state: "done", children: []}]}
]}}' > "$sa_fix/ps.json"

jq -n --arg r "$sa_work/root" --arg o "$sa_work/other/single-ws" '{result: {scope: {source: "all"}, page: {hasMore: false, nextCursor: null}, workers: [
  {dispatchId: "ctx_fwa", dispatchStatus: "dispatched", workerState: "ready", agentTerminalHandle: "term_fwa",
   projection: {outcome: "in_progress", workspace: {id: ("folder::" + $r + "/folder-wait")}}},
  {dispatchId: "ctx_fh", dispatchStatus: "completed", workerState: "succeeded", agentTerminalHandle: "term_fh",
   projection: {outcome: "succeeded", workspace: {id: ("folder::" + $r + "/folder-held")}}},
  {dispatchId: "ctx_gh", dispatchStatus: "completed", workerState: "succeeded", agentTerminalHandle: "term_gh",
   projection: {outcome: "succeeded", workspace: {id: ($r + "/gitlocal-held")}}},
  {dispatchId: "ctx_single", dispatchStatus: "completed", workerState: "succeeded", agentTerminalHandle: "term_single",
   projection: {outcome: "succeeded", workspace: {id: $o}}}
]}}' > "$sa_fix/wl1.json"

jq -n '{result: {messages: [
  {type: "worker_done", from_handle: "term_fd", subject: "done", body: "finished notes", payload: null},
  {type: "worker_done", from_handle: "term_fr", subject: "done", body: "kind: report. done.", payload: null},
  {type: "worker_done", from_handle: "term_fi", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_fm", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_fb", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_fh", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_gc", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_gd", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_gu", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_gdet", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_gh", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_single", subject: "done", body: "done", payload: null}
]}}' > "$sa_fix/inbox.json"

jq -n '{result: {items: [{number: 11, status: "in_progress", links: [{kind: "dispatch", ref: "ctx_fh"}]}]}}' > "$sa_fix/items-open-Other Bot.json"
jq -n '{result: {items: [{number: 12, status: "needs_you", links: [{kind: "dispatch", ref: "ctx_gh"}]}]}}' > "$sa_fix/items-open-Test Bot.json"

run_sa() {
  env -u PROJECTS_JSON PATH="$sa_bin:$PATH" FIX="$sa_fix" BOT_HOME="$sa_home" \
    CLEANUP_LEDGER="$sa_home/ledger.tsv" bash "$dir/cleanup.sh" "$@"
}

rm -f "$work/sa-gh.log" "$CLOSE_LOG" "$RM_LOG" "$SET_LOG" "$sa_home/ledger.tsv"
sa_out=$(run_sa --standalone --root "$sa_work/root" 2>&1) || { echo "FAIL standalone dry run exited $?: $sa_out"; fail=1; }
[ ! -e "$work/sa-gh.log" ] || { echo "FAIL gh was called in standalone mode"; fail=1; }
[ ! -e "$CLOSE_LOG" ] || { echo "FAIL standalone dry run closed a terminal"; fail=1; }

for want_line in \
  "CLOSE folder-done (folder)" \
  "CLOSE folder-report (kind report)" \
  "KEEP folder-working (agent working)" \
  "KEEP folder-wait (waits: open dispatch)" \
  "KEEP folder-manual (not every agent done)" \
  "KEEP folder-idle (not every agent done)" \
  "KEEP folder-main (bot home or main worktree)" \
  "KEEP folder-bot (bot home or main worktree)" \
  "KEEP folder-held (item 11 of Other Bot In progress, no retire)" \
  "CLOSE gitlocal-clean (no PR)" \
  "KEEP gitlocal-dirty (1 tracked-file changes)" \
  "KEEP gitlocal-untracked (1 untracked files)" \
  "CLOSE gitlocal-detached (detached)" \
  "KEEP gitlocal-held (item 12 of Test Bot Needs you, no retire)" \
  "RETIRE gitlocal-clean (no PR)"; do
  grep -qxF "$want_line" <<<"$sa_out" || { echo "FAIL standalone missing line: $want_line"; echo "$sa_out"; fail=1; }
done
grep -q 'single-ws' <<<"$sa_out" && { echo "FAIL --root scanned outside root"; fail=1; }
grep -Eq '^(RETIRE|HOLD|REMOVE) folder-' <<<"$sa_out" && { echo "FAIL plain folder retired or removed"; fail=1; }
grep -Eq '^(RETIRE|HOLD|REMOVE) (folder-held|gitlocal-held) ' <<<"$sa_out" && { echo "FAIL held item retired"; fail=1; }

# Standalone --apply --remove: closes finished terminals, never touches status-sync.sh or gh,
# never removes plain folders or held items.
rm -f "$CLOSE_LOG" "$RM_LOG" "$SET_LOG"
sa_apply=$(run_sa --standalone --root "$sa_work/root" --apply --remove 2>&1) || { echo "FAIL standalone apply exited $?: $sa_apply"; fail=1; }
[ ! -e "$SET_LOG" ] || { echo "FAIL standalone apply called status-sync"; fail=1; }
[ ! -e "$RM_LOG" ] || { echo "FAIL standalone apply removed plain folder or unheld fresh retire"; fail=1; }
want_sa_close=$(printf 'path:%s\n' \
  "$sa_work/root/folder-done" \
  "$sa_work/root/folder-report" \
  "$sa_work/root/gitlocal-clean" \
  "$sa_work/root/gitlocal-detached" | sort)
[ "$(sort "$CLOSE_LOG" 2>/dev/null)" = "$want_sa_close" ] || { echo "FAIL standalone apply closed wrong set:"; cat "$CLOSE_LOG" 2>/dev/null; fail=1; }
grep -q $'\tstandalone\t-\t-\t' "$sa_home/ledger.tsv" || grep -q $'\tok\tstandalone\t' "$sa_home/ledger.tsv" || { echo "FAIL standalone ledger missing project=standalone"; fail=1; }

# Automatic fallback when projects.json is absent (no --standalone, no --project, no PROJECTS_JSON).
rm -f "$CLOSE_LOG"
fb_out=$(run_sa --apply 2>&1) || { echo "FAIL standalone fallback exited $?: $fb_out"; fail=1; }
grep -qx 'CLOSE single-ws (folder)' <<<"$fb_out" || { echo "FAIL fallback missed single-ws"; fail=1; }
grep -qx "path:$sa_work/other/single-ws" "$CLOSE_LOG" || { echo "FAIL fallback did not close single-ws"; fail=1; }

# Single plain folder passed directly as --root.
rm -f "$CLOSE_LOG"
single_out=$(run_sa --standalone --root "$sa_work/other/single-ws" --apply 2>&1) || { echo "FAIL single --root exited $?: $single_out"; fail=1; }
grep -qx 'TOTAL 1 CLOSE, 0 KEEP, closed' <<<"$single_out" || { echo "FAIL single --root TOTAL: $single_out"; fail=1; }
[ "$(cat "$CLOSE_LOG")" = "path:$sa_work/other/single-ws" ] || { echo "FAIL single --root closed wrong path"; fail=1; }

# Active-item read failure still aborts standalone cleanup before closing anything.
rm -f "$CLOSE_LOG"
ITEMS_FAIL=1 run_sa --standalone --root "$sa_work/root" --apply > /dev/null 2>&1 && { echo "FAIL standalone ITEMS_FAIL exited 0"; fail=1; }
[ ! -e "$CLOSE_LOG" ] || { echo "FAIL standalone ITEMS_FAIL closed a terminal"; fail=1; }

# Invalid flag combinations exit 2.
run_sa --standalone --project alpha > /dev/null 2>&1 && { echo "FAIL --standalone --project exited 0"; fail=1; }
run_sa --standalone --all-projects > /dev/null 2>&1 && { echo "FAIL --standalone --all-projects exited 0"; fail=1; }
run_sa --standalone --root "$sa_work/does-not-exist" > /dev/null 2>&1 && { echo "FAIL bad --root exited 0"; fail=1; }
[ $fail = 0 ] && echo "ok standalone cleanup cases pass"
exit $fail
