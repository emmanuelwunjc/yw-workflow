#!/bin/bash
# Merge a reviewed PR of the project's repo: update the branch, wait for CI, squash-merge the head it read,
# and log on the item. Use only after an independent reviewer posted a pass.
# With "review_check": true in the project's projects.json entry, it also merges only when
# tools/review_verdict.py finds a PASS from the Reviewer bot for the change at the head (#344).
# The key is off when missing. Turn it on only when bot:reviewer is reachable and reviews the project's PRs.
# With the key off, the caller vouches for the head merge.sh reads first (the passed head). A later head,
# e.g. after the update from main, merges only with the same change or a Reviewer bot PASS (#628).
# Usage: merge.sh [--project <name>] [--bg] <pr> <item-number>
# Test: bash test-merge.sh (a fake gh, no network).
# Background: merge.sh --bg <pr> <item-number> returns at once and logs to
# ${MERGE_LOG_DIR:-$BOT_HOME/logs}/merge-<pr>.log. The CI wait can pass a 120 s tool limit.
# The log's last line starts with "FINAL:" when the merge is over (merged, or not merged and why).
# It runs in its own session, so it outlives the chat that started it (#358).
LOOP=$(cd "$(dirname "$0")" && pwd)
[ -n "${BOT_HOME:-}" ] || { echo "BOT_HOME is not set: export the bot's home folder, e.g. BOT_HOME=~/.orca/bots/<bot>" >&2; exit 2; }
for arg in "$@"; do [ "$arg" != --all-projects ] || { echo "merge.sh takes one project"; exit 2; }; done
# One Python start takes --project out of the arguments and reads every project value used below.
# It stands in for project.sh, which starts Python once for the name and once per pget.
# A change to how project.sh reads its arguments belongs here too.
CFG=$(python3 -I -c 'import shlex, sys
sys.path.insert(0, sys.argv[1])
import projects
sys.stdout.reconfigure(encoding="utf-8", errors=sys.stdout.errors)
name, rest = projects.from_argv(sys.argv[2:])
if "--project" in rest:
    print("--project needs a name", file=sys.stderr)
    sys.exit(2)
p = projects.project(name)
values = {"PROJECT": name, "R": p.get("repo", ""), "CHECK": p.get("review_check", False),
          "PR_CAP": p.get("pr_cap", ""), "CLONE_DIR": p.get("git_dir", ""), "BASE": p.get("base", ""),
          "POST_MERGE_AGY_SYNC": p.get("post_merge_agy_sync", False)}
out = [k + "=" + shlex.quote(projects.show(v)) for k, v in values.items()]
print("; ".join(out + [" ".join(["set", "--"] + [shlex.quote(a) for a in rest])]))' "$LOOP" "$@") || exit 2
eval "$CFG"
# A repo in the local_review table is merged only with its own tool (#886). Only the answer
# `not listed` with exit 1 goes on: Python exits 1 too when the reader cannot load.
rc=0; ans=$(python3 -I "$LOOP/../../tools/local_review.py" named "$R") || rc=$?
[ "$rc $ans" = "1 not listed" ] || { echo "not merged" >&2; exit 1; }
if [ "$1" = --bg ]; then
  shift
  [ -n "$1" ] && [ -n "$2" ] || { echo "usage: merge.sh [--project <name>] --bg <pr> <item-number>"; exit 2; }
  LOG_DIR=${MERGE_LOG_DIR:-$BOT_HOME/logs}; mkdir -p "$LOG_DIR"; LOG=$LOG_DIR/merge-$1.log
  # Detach: fork, then setsid in the child, so the merge has its own session and process group.
  # A plain `nohup ... &` stays in the starter's group, and dies when the chat turn that started it
  # ends (2026-11-29, twenty PRs 1741, 1742, 1749). Stock macOS has no setsid binary, so python3 does it.
  # caffeinate -i (macOS) stops idle sleep during the wait. A closed lid still sleeps the computer:
  # the merge then waits. It goes on when the computer wakes, or ends FINAL: not merged if gh fails on wake.
  CAF=(); command -v caffeinate >/dev/null && CAF=(caffeinate -i)
  python3 -I -c 'import os, sys
if os.fork(): os._exit(0)
os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])' ${CAF[@]+"${CAF[@]}"} bash -c 'bash "$0" --project "$3" "$1" "$2"; rc=$?
    if [ $rc = 0 ]; then echo "FINAL: merged #$1"; elif [ $rc = 10 ]; then echo "FINAL: merged #$1, AGY_SYNC_FAILED (exit 10)"; else echo "FINAL: not merged #$1 (exit $rc), see the line above"; fi' \
    "$0" "$1" "$2" "$PROJECT" > "$LOG" 2>&1 < /dev/null
  echo "merge of #$1 runs in the background. Log: $LOG. Done when its last line starts with FINAL:"
  exit 0
fi
set -e
PR=$1; ITEM=$2
[ -n "$PR" ] && [ -n "$ITEM" ] || { echo "usage: merge.sh [--project <name>] <pr> <item-number>"; exit 2; }
[ -n "$R" ] || { echo "projects: no key 'repo' in project $PROJECT" >&2; exit 2; }
case "$CHECK" in true|false) ;; *) echo "review_check must be true or false, not '$CHECK': not merged"; exit 2 ;; esac
case "$POST_MERGE_AGY_SYNC" in true|false) ;; *) echo "post_merge_agy_sync must be true or false, not '$POST_MERGE_AGY_SYNC': not merged"; exit 2 ;; esac
POLL=${MERGE_POLL_SECS:-10}

head_sha() { gh pr view "$PR" -R $R --json headRefOid --jq .headRefOid; }

# Update the branch, then wait for the new head and its checks.
# Checks reach a new head late, and `gh pr checks` reports "no checks" on stderr,
# so the wait reads statusCheckRollup (the checks of the current head) instead (PRs 622, 632).
update_and_wait() {
  local old out n i
  old=$(head_sha)
  [ -n "${PASSED+set}" ] || PASSED=$old
  if out=$(gh pr update-branch "$PR" -R $R 2>&1) && ! grep -q "already up-to-date" <<<"$out"; then
    for i in $(seq 1 30); do [ "$(head_sha)" != "$old" ] && break; sleep "${MERGE_HEAD_SECS:-2}"; done
  fi
  echo "$out" | tail -1
  for i in $(seq 1 60); do
    n=$(gh pr view "$PR" -R $R --json statusCheckRollup --jq '.statusCheckRollup | length')
    [ "${n:-0}" -gt 0 ] && break; sleep "$POLL"
  done
  [ "${n:-0}" -gt 0 ] || { echo "no checks on the head of #$PR after $((60 * POLL))s: not merged"; exit 1; }
  # ponytail: waits for the first check only; a workflow that registers later can be missed by --watch.
  gh pr checks "$PR" -R $R --watch --fail-fast >/dev/null || { echo "CI did not pass on #$PR: not merged"; exit 1; }
}

# Read the head first, check the verdict at that head (--head), then merge only that head.
# A push at any point makes the check or GitHub refuse (--match-head-commit), so an unchecked head never merges.
# Return non-zero when the head moved or the merge failed, so the caller can try again.
# Exit when the check refuses a head that stayed.
check_and_merge() {
  local head out
  head=$(head_sha) && [ -n "$head" ] || { echo "could not read the head of #$PR: not merged"; exit 1; }
  if [ "$CHECK" = true ]; then
    REVIEWED=$(python3 "$LOOP/../../tools/review_verdict.py" "$PR" -R $R --head "$head") || {
      [ "$(head_sha)" != "$head" ] && return 1
      echo "$REVIEWED"; echo "the merge check refused #$PR: not merged"; exit 1; }
  elif [ "$head" != "$PASSED" ]; then
    out=$(python3 "$LOOP/../../tools/review_verdict.py" "$PR" -R $R --head "$head" --passed "$PASSED") || {
      [ "$(head_sha)" != "$head" ] && return 1
      echo "$out"
      echo "#$PR moved from the passed head $PASSED to $head, with no matching diff and no PASS for the new head: not merged. The caller vouches for the head merge.sh reads first. Review $head, then run merge.sh again."
      exit 1; }
  fi
  out=$(gh pr merge "$PR" -R $R --squash --match-head-commit "$head" 2>&1) && return 0
  echo "$out"
  grep -qiE "not up to date|was modified" <<<"$out" || [ "$(head_sha)" != "$head" ] || {
    echo "merge of #$PR failed: not merged"; exit 1; }
  return 1
}

# Several merges run at once (#365, twenty PRs 1846, 1830, 1828): each merge moves the base, so the
# others fail "not up to date" and must update and wait for CI again. In each round at least one of
# them merges, so N merges at once need at most N tries. The sweep starts no work once more than
# pr_cap PRs are open, so pr_cap + 1 tries covers the usual case. A PR still behind after that is not
# merged (exit 1) and stays open. No script merges it again: the bot must run merge.sh again.
# MERGE_TRIES overrides.
[ -n "${MERGE_TRIES:-}$PR_CAP" ] || { echo "projects: no key 'pr_cap' in project $PROJECT" >&2; exit 2; }
TRIES=${MERGE_TRIES:-$((PR_CAP + 1))}
case "$TRIES" in ''|*[!0-9]*|0) echo "MERGE_TRIES must be a whole number of 1 or more, got: $TRIES"; exit 2 ;; esac
try=0
while :; do
  try=$((try + 1))
  update_and_wait
  check_and_merge && break
  [ "$try" -lt "$TRIES" ] || { echo "#$PR still out of date after $TRIES tries: not merged"; exit 1; }
done
sync_clone() {
  local dir=$CLONE_DIR base=${BASE:-main} gd gcd gd_abs gcd_abs branch status err
  CLONE_SYNCED=0
  [ -n "$dir" ] || return 0
  if [ ! -d "$dir" ] || [ "$(git -C "$dir" rev-parse --is-inside-work-tree 2>/dev/null || true)" != true ]; then
    echo "clone sync skipped: $dir is not a git checkout"
    return 0
  fi
  gd=$(git -C "$dir" rev-parse --git-dir 2>/dev/null || true)
  gcd=$(git -C "$dir" rev-parse --git-common-dir 2>/dev/null || true)
  if [ -n "$gd" ] && [ -n "$gcd" ]; then
    gd_abs=$(cd "$dir" && cd "$gd" 2>/dev/null && pwd -P || true)
    gcd_abs=$(cd "$dir" && cd "$gcd" 2>/dev/null && pwd -P || true)
  fi
  if [ -z "${gd_abs:-}" ] || [ "$gd_abs" != "${gcd_abs:-}" ]; then
    echo "clone sync skipped: $dir is a worktree"
    return 0
  fi
  branch=$(git -C "$dir" symbolic-ref --short -q HEAD 2>/dev/null || true)
  if [ "$branch" != "$base" ]; then
    echo "clone sync skipped: $dir is on ${branch:-detached HEAD}, not $base"
    return 0
  fi
  if ! status=$(git -C "$dir" status --porcelain 2>&1); then
    echo "clone sync skipped: git status failed in $dir: $(echo "$status" | tail -1)"
    return 0
  fi
  if [ -n "$status" ]; then
    echo "clone sync skipped: $dir has local changes"
    return 0
  fi
  if ! err=$(git -C "$dir" fetch -q origin "+refs/heads/$base:refs/remotes/origin/$base" 2>&1); then
    echo "clone sync skipped: git fetch origin $base failed in $dir: $(echo "$err" | tail -1)"
    return 0
  fi
  if ! err=$(git -C "$dir" merge --ff-only "refs/remotes/origin/$base" 2>&1); then
    echo "clone sync skipped: $dir could not fast-forward to origin/$base: $(echo "$err" | tail -1)"
    return 0
  fi
  CLONE_SYNCED=1
  echo "clone synced: $dir ($base at $(git -C "$dir" rev-parse --short HEAD 2>/dev/null || echo unknown))"
}
run_agy_sync_step() {
  local scope=$1 step=$2 rc=0
  (cd "$CLONE_DIR" && python3 "$CLONE_DIR/agy/sync.py" "--$step" --scope "$scope") || rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "AGY_SYNC_FAILED: $scope $step failed (exit $rc); fix and rerun agy/sync.py --apply --scope $scope"
    exit 10
  fi
}
post_merge_agy_sync() {
  local merge_sha=""
  [ "$POST_MERGE_AGY_SYNC" = true ] || return 0
  if [ -z "$CLONE_DIR" ] || [ "${CLONE_SYNCED:-0}" != 1 ]; then
    echo "AGY_SYNC_FAILED: clone not at merged commit"
    exit 10
  fi
  merge_sha=$(gh pr view "$PR" -R $R --json mergeCommit --jq '.mergeCommit.oid // ""' 2>/dev/null || true)
  if [ -z "$merge_sha" ]; then
    echo "AGY_SYNC_FAILED: could not read merge commit for #$PR"
    exit 10
  fi
  if ! git -C "$CLONE_DIR" merge-base --is-ancestor "$merge_sha" HEAD 2>/dev/null; then
    echo "AGY_SYNC_FAILED: clone not at merged commit"
    exit 10
  fi
  run_agy_sync_step global apply
  run_agy_sync_step global check
  run_agy_sync_step bots apply
  run_agy_sync_step bots check
}
if [ "$CHECK" = true ]; then
  TEXT="PR $PR merged (squash) after a Reviewer bot PASS of commit $REVIEWED and a passing CI."
else
  TEXT="PR $PR merged (squash) after a passing CI. The merge check is off for this project (review_check), so no verdict was read."
fi
orca bot item comment "$ITEM" --text "$TEXT" >/dev/null ||
  echo "WARNING: merged, but the item comment failed (item $ITEM). Copy this line to the item by hand: $TEXT"
sync_clone
post_merge_agy_sync
echo "merged #$PR"
