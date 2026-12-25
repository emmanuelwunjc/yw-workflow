#!/bin/bash
# Test post-merge agy sync in merge.sh against fake gh, orca, and agy/sync.py. No network.
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/home" "$T/fake_home" "$T/logs"
export HOME="$T/fake_home" USERPROFILE="$T/fake_home" BOT_HOME="$T/home" MERGE_POLL_SECS=0 MERGE_HEAD_SECS=0

g() { git -c user.name=t -c user.email=t@t -c commit.gpgsign=false "$@"; }
g init -q --bare -b main "$T/origin.git"
g clone -q "$T/origin.git" "$T/clone"
mkdir -p "$T/clone/agy"
cat > "$T/clone/agy/sync.py" <<'PY'
import os, sys
log = os.environ.get("SYNC_LOG")
if log:
    with open(log, "a") as f:
        f.write(f"{os.getcwd()}|{' '.join(sys.argv[1:])}\n")
fail_on = os.environ.get("FAKE_SYNC_FAIL_ON", "")
rc = int(os.environ.get("FAKE_SYNC_RC", "1"))
args = " ".join(sys.argv[1:])
if fail_on and fail_on in args:
    sys.exit(rc)
PY
g -C "$T/clone" add agy/sync.py
g -C "$T/clone" commit -q -m "add sync.py"
g -C "$T/clone" push -q origin main
c1=$(g -C "$T/clone" rev-parse HEAD)

g clone -q "$T/origin.git" "$T/seed"
g -C "$T/seed" commit -q --allow-empty -m "c2"
g -C "$T/seed" push -q origin main
c2=$(g -C "$T/seed" rev-parse HEAD)
g -C "$T/seed" commit -q --allow-empty -m "c3"
c3_unpushed=$(g -C "$T/seed" rev-parse HEAD)

cat > "$T/bin/gh" <<'GH'
#!/bin/bash
echo "$*" >> "$T/gh.log"
case "$1 $2" in
  "pr update-branch") echo "! PR branch already up-to-date" >&2; exit 0 ;;
  "pr view")
    case "$*" in
      *headRefOid*) echo "head1" ;;
      *statusCheckRollup*) echo "1" ;;
      *mergeCommit*)
        [ "${FAKE_MERGE_VIEW_FAIL:-0}" = 1 ] && exit 1
        echo "${FAKE_MERGE_SHA:-}" ;;
    esac ;;
  "pr checks") exit 0 ;;
  "pr merge") exit 0 ;;
esac
GH
printf '#!/bin/bash\nexit 0\n' > "$T/bin/orca"
chmod +x "$T/bin/"*

jq -n --arg d "$T/clone" '{projects: {alpha: {repo: "o/alpha", pr_cap: 1, review_check: false, git_dir: $d, post_merge_agy_sync: true}}}' > "$T/on.json"
jq '.projects.alpha.post_merge_agy_sync = false' "$T/on.json" > "$T/off.json"
jq 'del(.projects.alpha.post_merge_agy_sync)' "$T/on.json" > "$T/omitted.json"
jq '.projects.alpha.post_merge_agy_sync = "yes"' "$T/on.json" > "$T/bad.json"
jq 'del(.projects.alpha.git_dir)' "$T/on.json" > "$T/empty_dir.json"

fail=0
run_case() {
  local name=$1 want_rc=$2 want_msg=$3
  rm -f "$T/gh.log" "$T/sync.log"
  out=$(PATH="$T/bin:$PATH" SYNC_LOG="$T/sync.log" bash "$HERE/merge.sh" 622 1 2>&1); rc=$?
  if [ "$rc" = "$want_rc" ] && grep -q "$want_msg" <<<"$out"; then
    echo "ok   $name"
  else
    echo "FAIL $name (exit $rc, want $want_rc): $out"
    fail=1
  fi
}

# 1. Enabled + clean clone + all 4 sync steps succeed -> exit 0, 4 calls from CLONE_DIR
export PROJECTS_JSON="$T/on.json" FAKE_MERGE_SHA="$c2"
run_case "enabled + clean clone: merges and runs 4 sync calls" 0 "merged #622"
clone_real=$(cd "$T/clone" && pwd -P)
want_log="$clone_real|--apply --scope global
$clone_real|--check --scope global
$clone_real|--apply --scope bots
$clone_real|--check --scope bots"
got_log=$(cat "$T/sync.log" 2>/dev/null || true)
if [ "$got_log" != "$want_log" ]; then
  echo "FAIL sync call log mismatch: $got_log"; fail=1
fi

# 2. Disabled and omitted -> skip sync, exit 0
PROJECTS_JSON="$T/off.json" run_case "disabled: skips sync" 0 "merged #622"
[ -e "$T/sync.log" ] && { echo "FAIL sync ran when disabled"; fail=1; }
PROJECTS_JSON="$T/omitted.json" run_case "omitted: skips sync" 0 "merged #622"
[ -e "$T/sync.log" ] && { echo "FAIL sync ran when omitted"; fail=1; }

# 3. Bad boolean value -> exit 2 before gh
PROJECTS_JSON="$T/bad.json" run_case "bad boolean: exit 2" 2 "post_merge_agy_sync must be true or false"
[ -e "$T/gh.log" ] && { echo "FAIL gh called with bad post_merge_agy_sync"; fail=1; }

# 4. Dirty clone -> exit 10 without running sync
echo dirty > "$T/clone/dirty.txt"
run_case "dirty clone: exits 10 without sync" 10 "AGY_SYNC_FAILED: clone not at merged commit"
[ -e "$T/sync.log" ] && { echo "FAIL sync ran on dirty clone"; fail=1; }
rm "$T/clone/dirty.txt"

# 5. Non-main branch -> exit 10 without running sync
g -C "$T/clone" checkout -qb feat/other
run_case "non-main branch: exits 10 without sync" 10 "AGY_SYNC_FAILED: clone not at merged commit"
[ -e "$T/sync.log" ] && { echo "FAIL sync ran on non-main branch"; fail=1; }
g -C "$T/clone" checkout -q main

# 6. Linked worktree -> exit 10 without running sync
g -C "$T/clone" worktree add -q --detach "$T/wt" main
jq --arg d "$T/wt" '.projects.alpha.git_dir = $d' "$T/on.json" > "$T/wt.json"
PROJECTS_JSON="$T/wt.json" run_case "linked worktree: exits 10 without sync" 10 "AGY_SYNC_FAILED: clone not at merged commit"
[ -e "$T/sync.log" ] && { echo "FAIL sync ran on linked worktree"; fail=1; }
g -C "$T/clone" worktree remove -f "$T/wt"

# 7. Empty git_dir -> exit 10 without running sync
PROJECTS_JSON="$T/empty_dir.json" run_case "empty git_dir: exits 10 without sync" 10 "AGY_SYNC_FAILED: clone not at merged commit"
[ -e "$T/sync.log" ] && { echo "FAIL sync ran on empty git_dir"; fail=1; }

# 8. Merge commit not an ancestor of HEAD -> exit 10 without running sync
FAKE_MERGE_SHA="$c3_unpushed" run_case "merge commit not ancestor: exits 10" 10 "AGY_SYNC_FAILED: clone not at merged commit"
[ -e "$T/sync.log" ] && { echo "FAIL sync ran when merge commit was not an ancestor"; fail=1; }

# 9. Empty merge SHA or gh pr view failure -> exit 10 without running sync
FAKE_MERGE_SHA="" run_case "empty merge SHA: exits 10" 10 "AGY_SYNC_FAILED:"
[ -e "$T/sync.log" ] && { echo "FAIL sync ran on empty merge SHA"; fail=1; }
FAKE_MERGE_VIEW_FAIL=1 run_case "gh pr view mergeCommit fails: exits 10" 10 "AGY_SYNC_FAILED:"
[ -e "$T/sync.log" ] && { echo "FAIL sync ran when gh pr view failed"; fail=1; }

# 10. Failing sync steps -> exit 10 with scope and recovery guidance
FAKE_MERGE_SHA="$c2"
FAKE_SYNC_FAIL_ON="--apply --scope global" FAKE_SYNC_RC=2 \
  run_case "global apply fails (exit 2): exits 10" 10 "AGY_SYNC_FAILED: global apply failed (exit 2); fix and rerun agy/sync.py --apply --scope global"
[ "$(wc -l < "$T/sync.log" | tr -d ' ')" = 1 ] || { echo "FAIL continued after global apply failure"; fail=1; }

# Exit 4 of sync.py is "applied, but the self-check failed": merge.sh stops there too.
rm -f "$T/sync.log"
FAKE_SYNC_FAIL_ON="--apply --scope global" FAKE_SYNC_RC=4 \
  run_case "global apply fails its self-check (exit 4): exits 10" 10 "AGY_SYNC_FAILED: global apply failed (exit 4); fix and rerun agy/sync.py --apply --scope global"
[ "$(wc -l < "$T/sync.log" | tr -d ' ')" = 1 ] || { echo "FAIL went on after a failed self-check"; fail=1; }

FAKE_SYNC_FAIL_ON="--check --scope global" FAKE_SYNC_RC=1 \
  run_case "global check fails (exit 1): exits 10" 10 "AGY_SYNC_FAILED: global check failed (exit 1); fix and rerun agy/sync.py --apply --scope global"

FAKE_SYNC_FAIL_ON="--apply --scope bots" FAKE_SYNC_RC=3 \
  run_case "bots apply fails (exit 3): exits 10" 10 "AGY_SYNC_FAILED: bots apply failed (exit 3); fix and rerun agy/sync.py --apply --scope bots"

FAKE_SYNC_FAIL_ON="--check --scope bots" FAKE_SYNC_RC=1 \
  run_case "bots check fails (exit 1): exits 10" 10 "AGY_SYNC_FAILED: bots check failed (exit 1); fix and rerun agy/sync.py --apply --scope bots"

# 11. Background mode with failing sync -> FINAL: merged #622, AGY_SYNC_FAILED (exit 10)
rm -f "$T/logs/merge-622.log"
PATH="$T/bin:$PATH" SYNC_LOG="$T/sync.log" MERGE_LOG_DIR="$T/logs" \
  FAKE_SYNC_FAIL_ON="--apply --scope bots" FAKE_SYNC_RC=2 \
  bash "$HERE/merge.sh" --bg 622 1 >/dev/null
for i in $(seq 1 500); do tail -1 "$T/logs/merge-622.log" 2>/dev/null | grep -q '^FINAL:' && break; sleep 0.02; done
last=$(tail -1 "$T/logs/merge-622.log" 2>/dev/null || true)
if grep -q "^FINAL: merged #622, AGY_SYNC_FAILED (exit 10)$" <<<"$last"; then
  echo "ok   --bg failing sync logs FINAL: merged #622, AGY_SYNC_FAILED (exit 10)"
else
  echo "FAIL --bg failing sync last line: $last"; fail=1
fi

# 12. Background mode with passing sync -> FINAL: merged #622
rm -f "$T/logs/merge-622.log"
PATH="$T/bin:$PATH" SYNC_LOG="$T/sync.log" MERGE_LOG_DIR="$T/logs" \
  bash "$HERE/merge.sh" --bg 622 1 >/dev/null
for i in $(seq 1 500); do tail -1 "$T/logs/merge-622.log" 2>/dev/null | grep -q '^FINAL:' && break; sleep 0.02; done
last=$(tail -1 "$T/logs/merge-622.log" 2>/dev/null || true)
if grep -q "^FINAL: merged #622$" <<<"$last"; then
  echo "ok   --bg passing sync logs FINAL: merged #622"
else
  echo "FAIL --bg passing sync last line: $last"; fail=1
fi

exit $fail
