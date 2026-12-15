#!/usr/bin/env bash
t0=$(date +%s.%N)
# Regression tests for cleanup.sh: workspace names and --root paths with spaces,
# nested --root discovery, symlinked --root, and local-only repo REMOVE guard.
set -u
tests_dir=$(cd "$(dirname "$0")" && pwd)
dir=$(cd "$tests_dir/.." && pwd)
# shellcheck source=cleanup_test_lib.sh
. "$tests_dir/cleanup_test_lib.sh"

# shellcheck source=parallel_lib.sh
. "$tests_dir/parallel_lib.sh"
# Each suite runs in its own subshell, with its own home, fixtures and close and remove logs.

# sp_setup <tag>: workspace names and --root paths with spaces, in a folder of its own for each suite.
sp_setup() {
sp_work="$work/space cases $1"
sp_root="$sp_work/my root"
sp_home="$work/home-spaces-$1"
sp_fix="$work/fix-spaces-$1"
mkdir -p "$sp_root/my folder ws" "$sp_root/my" "$sp_home" "$sp_fix"
g init -q "$sp_work/repo"
g -C "$sp_work/repo" commit -q --allow-empty -m init
g -C "$sp_work/repo" worktree add -q --detach "$sp_root/my git ws" HEAD
sp_sha=$(g -C "$sp_root/my git ws" rev-parse --short HEAD)

jq -n --arg r "$sp_root" '{result: {truncated: false, worktrees: [
  {path: "\($r)/my folder ws", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_sp_folder", state: "done", children: []}]},
  {path: "\($r)/my", botHome: false, isMainWorktree: false, workspaceStatus: "in-progress", liveTerminalCount: 1,
   agents: [{address: "term_sp_my", state: "working", children: []}]},
  {path: "\($r)/my git ws", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_sp_git", state: "done", children: []}]}
]}}' > "$sp_fix/ps.json"
jq -n --arg r "$sp_root" '{result: {truncated: false, worktrees: [
  {path: "\($r)/my folder ws", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_sp_folder", state: "done", children: []}]},
  {path: "\($r)/my", botHome: false, isMainWorktree: false, workspaceStatus: "in-progress", liveTerminalCount: 1,
   agents: [{address: "term_sp_my", state: "working", children: []}]}
]}}' > "$sp_fix/ps-noroot.json"
echo '{"result": {"scope": {"source": "all"}, "page": {"hasMore": false, "nextCursor": null}, "workers": []}}' > "$sp_fix/wl1.json"
jq -n '{result: {messages: [
  {type: "worker_done", from_handle: "term_sp_folder", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_sp_git", subject: "done", body: "done", payload: null}
]}}' > "$sp_fix/inbox.json"

want_sp_close=$(printf 'path:%s\n' "$sp_root/my folder ws" "$sp_root/my git ws" | sort)
}

run_sp() {
  env -u PROJECTS_JSON PATH="$sa_bin:$PATH" FIX="$sp_fix" BOT_HOME="$sp_home" \
    CLEANUP_LEDGER="$sp_home/ledger.tsv" bash "$dir/cleanup.sh" "$@"
}

sp_a_suite() {
fail=0; CLOSE_LOG=$work/closed-spa RM_LOG=$work/rm-spa
sp_setup a

# 1) Plain folder and git worktree with spaces under --root with spaces; sibling "my" stays untouched.
rm -f "$CLOSE_LOG" "$RM_LOG" "$sp_home/ledger.tsv"
sp_dry=$(run_sp --standalone --root "$sp_root" 2>&1) || { echo "FAIL spaces dry run exited $?: $sp_dry"; fail=1; }
for want_line in \
  "CLOSE my folder ws (folder)" \
  "KEEP my (agent working)" \
  "CLOSE my git ws (detached)" \
  "RETIRE my git ws (detached)" \
  "REASON 1 agent working"; do
  grep -qxF "$want_line" <<<"$sp_dry" || { echo "FAIL spaces dry run missing line: $want_line"; echo "$sp_dry"; fail=1; }
done
rm -f "$CLOSE_LOG" "$RM_LOG" "$sp_home/ledger.tsv"
sp_apply=$(run_sp --standalone --root "$sp_root" --apply 2>&1) || { echo "FAIL spaces --apply exited $?: $sp_apply"; fail=1; }
[ "$(sort "$CLOSE_LOG" 2>/dev/null)" = "$want_sp_close" ] || { echo "FAIL spaces --apply closed wrong set:"; cat "$CLOSE_LOG" 2>/dev/null; fail=1; }
grep -qxF "path:$sp_root/my" "$CLOSE_LOG" 2>/dev/null && { echo "FAIL spaces --apply touched sibling my"; fail=1; }
grep -qxF "closed my folder ws" <<<"$sp_apply" || { echo "FAIL spaces --apply stdout missing closed my folder ws"; fail=1; }
grep -qxF "retired my git ws" <<<"$sp_apply" || { echo "FAIL spaces --apply stdout missing retired my git ws"; fail=1; }
grep -q $'\tmy folder ws\tclose-terminal\t\t-\tok\tstandalone\t-\t-$' "$sp_home/ledger.tsv" || { echo "FAIL ledger missing full name my folder ws close-terminal"; cat "$sp_home/ledger.tsv"; fail=1; }
grep -q $'\tmy git ws\tretire\tdetached\t'"$sp_sha"$'\tok\tstandalone\tdone\tretired$' "$sp_home/ledger.tsv" || { echo "FAIL ledger missing full name my git ws retire"; cat "$sp_home/ledger.tsv"; fail=1; }
grep -q $'\tmy\tclose-terminal\t' "$sp_home/ledger.tsv" && { echo "FAIL ledger recorded truncated close-terminal for my"; fail=1; }

# 2) Standalone without --root closes a workspace name with spaces using the exact path.
rm -f "$CLOSE_LOG" "$sp_home/ledger.tsv"
sp_noroot=$(PS=ps-noroot.json run_sp --standalone --apply 2>&1) || { echo "FAIL spaces without --root exited $?: $sp_noroot"; fail=1; }
[ "$(cat "$CLOSE_LOG" 2>/dev/null)" = "path:$sp_root/my folder ws" ] || { echo "FAIL spaces without --root closed wrong path:"; cat "$CLOSE_LOG" 2>/dev/null; fail=1; }
grep -qxF "closed my folder ws" <<<"$sp_noroot" || { echo "FAIL spaces without --root stdout missing closed my folder ws"; fail=1; }

[ $fail = 0 ] && echo "ok standalone workspace names with spaces pass"
return $fail
}

sp_b_suite() {
fail=0; CLOSE_LOG=$work/closed-spb RM_LOG=$work/rm-spb
sp_setup b
# 3) --apply --remove on a git worktree with spaces in its name without word-splitting.
rm -f "$CLOSE_LOG" "$RM_LOG" "$sp_home/ledger.tsv"
lg 8 "my git ws" retire ok standalone done retired > "$sp_home/ledger.tsv"
sp_rm=$(RM_MOVE=1 run_sp --standalone --root "$sp_root" --apply --remove 2>&1) || { echo "FAIL spaces --apply --remove exited $?: $sp_rm"; fail=1; }
[ "$(sort -u "$CLOSE_LOG" 2>/dev/null)" = "$want_sp_close" ] || { echo "FAIL spaces --remove closed wrong set:"; cat "$CLOSE_LOG" 2>/dev/null; fail=1; }
[ "$(cat "$RM_LOG" 2>/dev/null)" = "path:$sp_root/my git ws" ] || { echo "FAIL spaces --remove removed wrong path:"; cat "$RM_LOG" 2>/dev/null; fail=1; }
grep -qxF "removed my git ws" <<<"$sp_rm" || { echo "FAIL spaces --remove stdout missing removed my git ws"; fail=1; }
grep -q $'\tmy git ws\tremove\tdetached, held 8d\t'"$sp_sha"$'\tok\tstandalone\tretired\tremoved$' "$sp_home/ledger.tsv" || { echo "FAIL ledger missing full name my git ws remove"; cat "$sp_home/ledger.tsv"; fail=1; }

# Failed terminal close on a workspace with spaces must not retire it.
mv "$sp_root/my git ws.rm" "$sp_root/my git ws"
rm -f "$CLOSE_LOG" "$RM_LOG" "$sp_home/ledger.tsv"
CLOSE_FAIL=1 run_sp --standalone --root "$sp_root" --apply > /dev/null 2>&1 && { echo "FAIL CLOSE_FAIL spaces exited 0"; fail=1; }
grep -q $'\tmy git ws\tretire\t' "$sp_home/ledger.tsv" && { echo "FAIL CLOSE_FAIL retired my git ws"; fail=1; }
grep -q $'\tmy git ws\tclose-terminal\t\t'"$sp_sha"$'\tfailed\tstandalone\t-\t-$' "$sp_home/ledger.tsv" || { echo "FAIL CLOSE_FAIL ledger missing failed close for my git ws"; cat "$sp_home/ledger.tsv"; fail=1; }

[ $fail = 0 ] && echo "ok standalone spaces --remove and failed close pass"
return $fail
}

ns_suite() {
fail=0; CLOSE_LOG=$work/closed-ns RM_LOG=$work/rm-ns
# Regression tests: standalone --root nested workspaces, symlinked --root, and local-only repo REMOVE guard.
ns_work="$work/nested"
ns_root="$ns_work/real-root"
ns_sym="$ns_work/sym-root"
ns_home="$work/home-nested"
ns_fix="$work/fix-nested"
mkdir -p "$ns_root/sub/nested-ws" "$ns_root/sub/deep/deeper-ws" "$ns_root/sym-target-ws" \
  "$ns_work/real-root-sibling/outside-ws" "$ns_home" "$ns_fix"
ln -s "$ns_root" "$ns_sym"
ln -s "$ns_root/sym-target-ws" "$ns_work/sym-single"

jq -n --arg r "$ns_root" --arg sr "$ns_sym" --arg sib "$ns_work/real-root-sibling/outside-ws" '{result: {truncated: false, worktrees: [
  {path: "\($r)/sub/nested-ws", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_ns1", state: "done", children: []}]},
  {path: "\($r)/sub/deep/deeper-ws", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_ns2", state: "done", children: []}]},
  {path: "\($sr)/sym-target-ws", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_ns3", state: "done", children: []}]},
  {path: $sib, botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_sib", state: "done", children: []}]}
]}}' > "$ns_fix/ps.json"
echo '{"result": {"scope": {"source": "all"}, "page": {"hasMore": false, "nextCursor": null}, "workers": []}}' > "$ns_fix/wl1.json"
jq -n '{result: {messages: [
  {type: "worker_done", from_handle: "term_ns1", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_ns2", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_ns3", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_sib", subject: "done", body: "done", payload: null}
]}}' > "$ns_fix/inbox.json"

run_ns() {
  env -u PROJECTS_JSON PATH="$sa_bin:$PATH" FIX="$ns_fix" BOT_HOME="$ns_home" \
    CLEANUP_LEDGER="$ns_home/ledger.tsv" bash "$dir/cleanup.sh" "$@"
}

rm -f "$CLOSE_LOG" "$ns_home/ledger.tsv"
ns_dry=$(run_ns --standalone --root "$ns_root" 2>&1) || { echo "FAIL nested --root exited $?: $ns_dry"; fail=1; }
for want_line in \
  "CLOSE nested-ws (folder)" \
  "CLOSE deeper-ws (folder)" \
  "CLOSE sym-target-ws (folder)" \
  "TOTAL 3 CLOSE, 0 KEEP, dry run"; do
  grep -qxF "$want_line" <<<"$ns_dry" || { echo "FAIL nested --root missing line: $want_line"; echo "$ns_dry"; fail=1; }
done
grep -qE 'outside-ws|\bsub\b' <<<"$ns_dry" && { echo "FAIL nested --root included outside or parent folder: $ns_dry"; fail=1; }

rm -f "$CLOSE_LOG" "$ns_home/ledger.tsv"
ns_sym_apply=$(run_ns --standalone --root "$ns_sym" --apply 2>&1) || { echo "FAIL symlinked --root exited $?: $ns_sym_apply"; fail=1; }
want_ns_close=$(printf 'path:%s\n' "$ns_root/sub/nested-ws" "$ns_root/sub/deep/deeper-ws" "$ns_sym/sym-target-ws" | sort)
[ "$(sort "$CLOSE_LOG" 2>/dev/null)" = "$want_ns_close" ] || { echo "FAIL symlinked --root closed wrong set:"; cat "$CLOSE_LOG" 2>/dev/null; fail=1; }

rm -f "$CLOSE_LOG" "$ns_home/ledger.tsv"
ns_single_sym=$(run_ns --standalone --root "$ns_work/sym-single" --apply 2>&1) || { echo "FAIL symlinked single --root exited $?: $ns_single_sym"; fail=1; }
[ "$(cat "$CLOSE_LOG" 2>/dev/null)" = "path:$ns_sym/sym-target-ws" ] || { echo "FAIL symlinked single --root closed wrong path:"; cat "$CLOSE_LOG" 2>/dev/null; fail=1; }
[ $fail = 0 ] && echo "ok standalone nested --root and symlinked --root pass"

return $fail
}

lg_suite() {
fail=0; CLOSE_LOG=$work/closed-lg RM_LOG=$work/rm-lg
lg_work="$work/local-guard"
lg_root="$lg_work/root"
lg_home="$work/home-lg"
lg_fix="$work/fix-lg"
mkdir -p "$lg_root" "$lg_home" "$lg_fix"
g init -q "$lg_root/local-init-repo"
g -C "$lg_root/local-init-repo" commit -q --allow-empty -m init
g init -q "$lg_work/originless-parent"
g -C "$lg_work/originless-parent" commit -q --allow-empty -m init
g -C "$lg_work/originless-parent" worktree add -q --detach "$lg_root/local-linked-wt" HEAD

jq -n --arg r "$lg_root" '{result: {truncated: false, worktrees: [
  {path: "\($r)/local-init-repo", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_linit", state: "done", children: []}]},
  {path: "\($r)/local-linked-wt", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_llink", state: "done", children: []}]}
]}}' > "$lg_fix/ps.json"
echo '{"result": {"scope": {"source": "all"}, "page": {"hasMore": false, "nextCursor": null}, "workers": []}}' > "$lg_fix/wl1.json"
jq -n '{result: {messages: [
  {type: "worker_done", from_handle: "term_linit", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_llink", subject: "done", body: "done", payload: null}
]}}' > "$lg_fix/inbox.json"

run_lg() {
  env -u PROJECTS_JSON PATH="$sa_bin:$PATH" FIX="$lg_fix" BOT_HOME="$lg_home" \
    CLEANUP_LEDGER="$lg_home/ledger.tsv" bash "$dir/cleanup.sh" "$@"
}

rm -f "$CLOSE_LOG" "$RM_LOG" "$lg_home/ledger.tsv"
lg_retire=$(run_lg --standalone --root "$lg_root" 2>&1) || { echo "FAIL local-guard initial dry run exited $?: $lg_retire"; fail=1; }
grep -qx 'RETIRE local-init-repo (no PR)' <<<"$lg_retire" || { echo "FAIL local-init-repo did not retire initially: $lg_retire"; fail=1; }
grep -qx 'RETIRE local-linked-wt (detached)' <<<"$lg_retire" || { echo "FAIL local-linked-wt did not retire initially: $lg_retire"; fail=1; }

{ lg 8 local-init-repo retire ok standalone done retired
  lg 8 local-linked-wt retire ok standalone done retired; } > "$lg_home/ledger.tsv"
lg_aged=$(run_lg --standalone --root "$lg_root" 2>&1) || { echo "FAIL local-guard aged dry run exited $?: $lg_aged"; fail=1; }
grep -qx 'HOLD local-init-repo (retired 8d ago, local-only repo, no remove)' <<<"$lg_aged" || { echo "FAIL local-init-repo missing HOLD line: $lg_aged"; fail=1; }
grep -q '^REMOVE local-init-repo ' <<<"$lg_aged" && { echo "FAIL local-init-repo emitted REMOVE: $lg_aged"; fail=1; }
grep -qx 'REMOVE local-linked-wt (detached, held 8d)' <<<"$lg_aged" || { echo "FAIL local-linked-wt missing REMOVE line: $lg_aged"; fail=1; }

rm -f "$CLOSE_LOG" "$RM_LOG"
lg_apply=$(RM_MOVE=1 run_lg --standalone --root "$lg_root" --apply --remove 2>&1) || { echo "FAIL local-guard --apply --remove exited $?: $lg_apply"; fail=1; }
[ "$(cat "$RM_LOG" 2>/dev/null)" = "path:$lg_root/local-linked-wt" ] || { echo "FAIL local-guard removed wrong set:"; cat "$RM_LOG" 2>/dev/null; fail=1; }
[ -d "$lg_root/local-init-repo/.git" ] || { echo "FAIL local-init-repo was removed from disk"; fail=1; }
grep -q $'\tlocal-init-repo\tremove\t' "$lg_home/ledger.tsv" && { echo "FAIL ledger recorded remove for local-init-repo"; fail=1; }
grep -q $'\tlocal-linked-wt\tremove\t.*\tok\tstandalone\tretired\tremoved$' "$lg_home/ledger.tsv" || { echo "FAIL ledger missing remove for local-linked-wt"; fail=1; }

[ $fail = 0 ] && echo "ok standalone local-only repo guard pass"
return $fail
}

par_dir=$work
par_start spa sp_a_suite; par_start spb sp_b_suite; par_start ns ns_suite; par_start lg lg_suite
par_wait; rc=$?; echo "TIMING test-cleanup-edges $(echo "$(date +%s.%N) - $t0" | bc)s rc=$rc"; exit 1
