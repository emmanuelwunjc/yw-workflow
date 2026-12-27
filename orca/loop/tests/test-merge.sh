#!/bin/bash
# Test merge.sh against a fake gh and orca. No network. Usage: bash test-merge.sh
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir "$T/bin"
# Fake gh. FAKE_* env vars set the scenario. Each call is logged to $T/log.
# One clock ticks on every gh call. The head is "new" once the clock passes FAKE_HEAD_AFTER.
# The old head carries passing checks, so a script that does not wait for the new head
# reads them and merges the old head. The new head gets checks after FAKE_CHECKS_AFTER rollup reads.
# Two fake projects. The fake gh refuses any repo but $FAKE_REPO (default o/alpha).
# alpha turns the merge check on. beta has no review_check key, so the check is off.
cat > "$T/projects.json" <<J
{"projects": {"alpha": {"repo": "o/alpha", "pr_cap": 2, "review_check": true}, "beta": {"repo": "o/beta", "pr_cap": 0}}}
J
jq '{projects: {alpha: .projects.alpha}}' "$T/projects.json" > "$T/alpha.json"
jq '{projects: {alpha: (.projects.alpha | del(.review_check))}}' "$T/projects.json" > "$T/off.json"
jq '{projects: {alpha: (.projects.alpha | .review_check = "yes")}}' "$T/projects.json" > "$T/bad.json"
export PROJECTS_JSON=$T/alpha.json BOT_HOME=$T/home
cat > "$T/bin/gh" <<'GH'
#!/bin/bash
echo "$*" >> "$T/log"
case "$*" in *"-R ${FAKE_REPO:-o/alpha}"*|*"repos/${FAKE_REPO:-o/alpha}/"*) ;; *) echo "fake gh: wrong repo: $*" >&2; exit 1 ;; esac
# Counters use builtins only (no subshell, no cat): each call is one bash process. n holds the result.
r() { n=0; [ -f "$T/$1" ] && read -r n < "$T/$1"; }
c() { r "$1"; n=$((n + 1)); echo $n > "$T/$1"; }
c clock; tick=$n
[ "$tick" -gt "$FAKE_HEAD_AFTER" ] || [ -e "$T/moved" ] && head=new || head=old
checks() { [ "$head" = old ] && return; r rollup; [ "$n" -gt "$FAKE_CHECKS_AFTER" ]; }
case "$1 $2" in
  # After a merge was tried, a retry gets "already up-to-date": this head never moves again,
  # so the merge would only poll it 30 times.
  "pr update-branch") [ -e "$T/merges" ] && FAKE_UPDATE_OUT="! PR branch already up-to-date"
    echo "$FAKE_UPDATE_OUT" >&2; exit 0 ;;
  "pr view")
    case "$*" in
      *headRefOid*) c head; [ "${FAKE_EMPTY_HEAD:-0}" = 1 ] && echo "" || echo $head ;;
      *statusCheckRollup*) [ $head = new ] && c rollup; checks && echo 1 || echo 0 ;;
    esac ;;
  "pr checks") checks || { echo "no checks reported" >&2; exit 1; }
    # For the detach case: stdin the merge reads, and a caffeinate in the merge's process group.
    [ "${FAKE_CHECK_STDIN:-0}" = 1 ] && read -t 1 x && echo "stdin: $x" >> "$T/log"
    command -v caffeinate >/dev/null && pgrep -g "$(ps -o pgid= -p $$ | tr -d ' ')" caffeinate >/dev/null &&
      echo "caffeinate in the merge group" >> "$T/log"
    : > "$T/checks-ran"
    [ -n "${FAKE_CHECKS_SECS:-}" ] && sleep "$FAKE_CHECKS_SECS"
    [ "${FAKE_CI_FAIL:-0}" = 1 ] && exit 1; exit 0 ;;
  "pr merge") # FAKE_STALE=<n>: the first n merges fail as out of date. FAKE_MERGE_ERR: every merge fails so.
    [ -n "${FAKE_MERGE_ERR:-}" ] && { echo "$FAKE_MERGE_ERR" >&2; exit 1; }
    c merges; [ "$n" -le "${FAKE_STALE:-0}" ] &&
      { echo "${FAKE_STALE_MSG:-X Pull request o/alpha#622 is not mergeable: the head branch is not up to date with the base branch}" >&2; exit 1; }
    # GitHub refuses a merge whose --match-head-commit is not the head.
    [ "${FAKE_MERGE_FAIL:-0}" = 1 ] && exit 1
    case "$*" in *"--match-head-commit $head"*) echo $head > "$T/merged"; exit 0 ;; *) exit 1 ;; esac ;;
  # The review check (tools/review_verdict.py). FAKE_REVIEWS sets the reviews.
  # Every commit has the same change, so a PASS on the old head holds on the new one.
  "api repos/"*)
    case "$2" in
      */reviews) v=${FAKE_REVIEWS:-'[{"id":1,"state":"COMMENTED","body":"PASS","commit_id":"old","user":{"login":"'$BOT'"}}]'}
        [ "${FAKE_MOVE_IN_CHECK:-}" = reviews ] && touch "$T/moved" ;;
      */pulls/*) v='{"head":{"sha":"'$head'"},"base":{"ref":"main"}}'
        # FAKE_MOVE_IN_CHECK=reviews or pulls: a push lands right after the check reads that.
        [ "${FAKE_MOVE_IN_CHECK:-}" = pulls ] && touch "$T/moved" ;;
      */issues/*/events) v='[]' ;;
      */compare/*) line=b  # FAKE_CHANGED=1: the new head holds another change than the old one.
        [ "${FAKE_CHANGED:-0}" = 1 ] && case "$2" in *...new) line=c ;; esac
        v='{"merge_base_commit":{"sha":"m"},"files":[{"filename":"a","status":"modified","sha":"'$line'","patch":"@@ -1 +1 @@\n-a\n+'$line'"}]}' ;;
    esac
    case "$*" in *--slurp*) echo "[$v]" ;; *) echo "$v" ;; esac ;;
esac
GH
printf '#!/bin/bash\necho "$*" >> "$T/orca.log"\nexit ${FAKE_ORCA_RC:-0}\n' > "$T/bin/orca"
# The one login whose PASS counts, read from the check itself.
export BOT=$(cd "$HERE/../../tools" && python3 -c 'import review_verdict; print(review_verdict.REVIEWER_LOGIN)')
# FAKE_NO_TOOL=1: the review check does not run. Each other python3 call is real.
printf '#!/bin/bash\ncase "${1:-}" in */review_verdict.py) [ "${FAKE_NO_TOOL:-0}" = 1 ] && exit 127 ;; esac\nexec "%s" "$@"\n' \
  "$(command -v python3)" > "$T/bin/python3"
chmod +x "$T/bin/"*

fail=0
run() { # name expected-exit expected-output-substring [--project <name>]
  rm -f "$T/log" "$T/head" "$T/rollup" "$T/clock" "$T/merged" "$T/merges" "$T/moved" "$T/orca.log"
  out=$(PATH="$T/bin:$PATH" T="$T" MERGE_POLL_SECS=0 MERGE_HEAD_SECS=0 bash "$HERE/merge.sh" "${@:4}" 622 1 2>&1); rc=$?
  if [ "$rc" = "$2" ] && grep -q "$3" <<<"$out"; then echo "ok   $1"; else echo "FAIL $1 (exit $rc): $out"; fail=1; fi
}
export FAKE_UPDATE_OUT="✓ PR branch updated"
# By default the head is new and has checks at once, so a case costs few fake gh calls.
# The late head, late checks case sets higher counts.
export FAKE_HEAD_AFTER=1 FAKE_CHECKS_AFTER=0
# To keep the wall time short, the foreground cases run at the same time as the rest of this file,
# in a subshell with their own folder. Its exit status is read at the end.
mkdir "$T/fg"; cp -R "$T/bin" "$T"/*.json "$T/fg"
( T=$T/fg PROJECTS_JSON=$T/alpha.json  # left to right: the second $T is the new folder
# The bug on PRs 622 and 632: the head moves late and checks appear late.
FAKE_HEAD_AFTER=6 FAKE_CHECKS_AFTER=3 run "late head, late checks: merges" 0 "merged #622"
[ "$(cat "$T/merged" 2>/dev/null)" = new ] || { echo "FAIL merged before the new head had checks"; fail=1; }
# CI fails on the new head: stop, do not merge.
FAKE_CI_FAIL=1 FAKE_HEAD_AFTER=6 FAKE_CHECKS_AFTER=0 run "ci fails: stops" 1 "CI did not pass"
[ -e "$T/merged" ] && { echo "FAIL merge called after CI failed"; fail=1; }
# Checks never appear: stop, do not merge.
FAKE_HEAD_AFTER=0 FAKE_CHECKS_AFTER=999 run "no checks ever: stops" 1 "no checks on the head"
grep -q "pr merge" "$T/log" && { echo "FAIL merge called with no checks"; fail=1; }
# Branch already up to date: the head never moves, no wait for a new head.
FAKE_UPDATE_OUT="! PR branch already up-to-date" FAKE_HEAD_AFTER=999 FAKE_CHECKS_AFTER=0 run "already up to date: merges" 0 "merged #622"
# Two head reads: one before the update, one before the merge. A wait would add more.
[ "$(cat "$T/head")" = 2 ] || { echo "FAIL waited for a new head on an up-to-date branch"; fail=1; }
# The newest verdict is not PASS (#344): stop, do not merge.
FAKE_REVIEWS='[{"id":1,"state":"COMMENTED","body":"PASS","commit_id":"old","user":{"login":"'$BOT'"}},{"id":2,"state":"COMMENTED","body":"BLOCK 1","commit_id":"old","user":{"login":"'$BOT'"}}]' \
  run "newest verdict BLOCK 1: stops" 1 "the merge check refused"
grep -q "pr merge" "$T/log" && { echo "FAIL merge called with no PASS"; fail=1; }
# A push lands after the check reads the PR: GitHub refuses the first merge, the retry checks the new head, then merges it.
FAKE_MOVE_IN_CHECK=pulls FAKE_UPDATE_OUT="! PR branch already up-to-date" FAKE_HEAD_AFTER=999 FAKE_CHECKS_AFTER=0 \
  run "head moves after the check: checks again, then merges" 0 "merged #622"
[ "$(cat "$T/merged" 2>/dev/null)" = new ] || { echo "FAIL the new head did not merge"; fail=1; }
[ "$(grep -c '/reviews' "$T/log")" = 2 ] || { echo "FAIL the new head merged without a second check"; fail=1; }
[ "$(cat "$T/rollup" 2>/dev/null || echo 0)" -gt 0 ] || { echo "FAIL the retry did not wait for CI on the new head"; fail=1; }
# A push lands before the check reads the PR: the check refuses the moved head (--head), no merge of the old
# head is tried, and the retry checks and merges the new head.
FAKE_MOVE_IN_CHECK=reviews FAKE_UPDATE_OUT="! PR branch already up-to-date" FAKE_HEAD_AFTER=999 FAKE_CHECKS_AFTER=0 \
  run "head moves during the check: retries, then merges" 0 "merged #622"
[ "$(cat "$T/merged" 2>/dev/null)" = new ] || { echo "FAIL the new head did not merge"; fail=1; }
[ "$(grep -c 'pr merge' "$T/log")" = 1 ] || { echo "FAIL a merge of the unchecked old head was tried"; fail=1; }
[ "$(cat "$T/rollup" 2>/dev/null || echo 0)" -gt 0 ] || { echo "FAIL the retry did not wait for CI on the new head"; fail=1; }
grep -q "Reviewer bot PASS of commit old" "$T/orca.log" || { echo "FAIL the item does not name the reviewed commit"; fail=1; }
# Merge fails on a non-stale error: exit 1 with its own reason, never a false "merged".
FAKE_MERGE_FAIL=1 FAKE_UPDATE_OUT="! PR branch already up-to-date" FAKE_HEAD_AFTER=999 FAKE_CHECKS_AFTER=0 \
  run "merge fails: stops" 1 "merge of #622 failed: not merged"
# The head cannot be read: stop before the check.
FAKE_EMPTY_HEAD=1 FAKE_UPDATE_OUT="! PR branch already up-to-date" FAKE_HEAD_AFTER=999 FAKE_CHECKS_AFTER=0 \
  run "empty head: stops" 1 "could not read the head"
grep -q "pr merge\|/reviews" "$T/log" && { echo "FAIL the check or the merge ran on an empty head"; fail=1; }
# A PASS from a login other than the Reviewer app: stop, do not merge.
FAKE_REVIEWS='[{"id":1,"state":"COMMENTED","body":"PASS","commit_id":"old","user":{"login":"someone"}}]' \
  run "PASS from another login: stops" 1 "counts only from"
grep -q "pr merge" "$T/log" && { echo "FAIL merge called on a PASS from another login"; fail=1; }
# No verdict review at all: stop, do not merge.
FAKE_REVIEWS='[]' run "no verdict: stops" 1 "no PASS"
grep -q "pr merge" "$T/log" && { echo "FAIL merge called with no verdict"; fail=1; }
# The check cannot read GitHub, or does not run: stop, do not merge.
FAKE_REVIEWS='<html>' run "bad GitHub data: stops" 1 "the merge check refused"
grep -q "pr merge" "$T/log" && { echo "FAIL merge called on bad GitHub data"; fail=1; }
FAKE_NO_TOOL=1 run "the check does not run: stops" 1 "the merge check refused"
grep -q "pr merge" "$T/log" && { echo "FAIL merge called when the check did not run"; fail=1; }

# The check is off (no review_check key): merge as before, read no review, and say so on the item.
export PROJECTS_JSON=$T/off.json
FAKE_REVIEWS='[]' run "check off, no verdict: merges" 0 "merged #622"
grep -q "/reviews" "$T/log" && { echo "FAIL the check ran with review_check off"; fail=1; }
grep -q "merge check is off" "$T/orca.log" || { echo "FAIL the item does not say the check is off"; fail=1; }
# The check is off, and the update gives a head with another change and no PASS (#628): stop.
FAKE_CHANGED=1 FAKE_REVIEWS='[]' \
  run "check off, updated head has another change and no PASS: stops" 1 "with no matching diff and no PASS for the new head"
grep -Fq "The caller vouches for the head merge.sh reads first" <<<"$out" ||
  { echo "FAIL stop message does not state the header rule"; fail=1; }
grep -q "pr merge" "$T/log" && { echo "FAIL merged an updated head with no PASS"; fail=1; }
# The check is off and the merge fails: exit 1, never a false "merged".
FAKE_MERGE_FAIL=1 FAKE_UPDATE_OUT="! PR branch already up-to-date" FAKE_HEAD_AFTER=999 FAKE_CHECKS_AFTER=0 \
  run "check off, merge fails: stops" 1 "merge of #622 failed: not merged"
[ -e "$T/orca.log" ] && { echo "FAIL the item was told about a merge that failed"; fail=1; }
# A review_check value other than true or false: stop, do not merge.
export PROJECTS_JSON=$T/bad.json
run "review_check is 'yes': stops" 2 "must be true or false"
[ -e "$T/log" ] && { echo "FAIL gh called with a bad review_check"; fail=1; }
export PROJECTS_JSON=$T/alpha.json

# Several merges at once (#365): each merge moves the base, so the others fail "not up to date".
# The bound is pr_cap + 1 tries (alpha: pr_cap 2, so 3 tries).
FAKE_STALE=2 run "out of date twice: updates, waits, merges" 0 "merged #622"
[ "$(grep -c 'pr update-branch' "$T/log") $(grep -c 'pr merge' "$T/log")" = "3 3" ] ||
  { echo "FAIL want 3 branch updates and 3 merge calls on 2 stale merges"; fail=1; }
FAKE_STALE=1 FAKE_STALE_MSG="GraphQL: Base branch was modified. Review and try the merge again." \
  run "base branch was modified: tries again, merges" 0 "merged #622"
FAKE_STALE=3 run "out of date past the bound: stops" 1 "still out of date after 3 tries"
[ -e "$T/merged" ] && { echo "FAIL merged past the bound"; fail=1; }
FAKE_MERGE_ERR="GraphQL: Pull request is not mergeable" \
  run "another merge error: no retry" 1 "not mergeable"
[ "$(grep -c 'pr merge' "$T/log")" = 1 ] || { echo "FAIL retried a merge that failed for another reason"; fail=1; }
FAKE_STALE=1 MERGE_TRIES=1 run "MERGE_TRIES=1: one try only" 1 "after 1 tries"
for bad in abc 0 2.5; do
  MERGE_TRIES=$bad run "MERGE_TRIES=$bad: exit 2" 2 "whole number of 1 or more"
  [ -e "$T/log" ] && { echo "FAIL MERGE_TRIES=$bad called gh"; fail=1; }
done
exit $fail ) & fg=$!

# Background mode: returns at once, the log ends with a FINAL: line.
bg() { # name expected-final-substring [--project <name>]
  rm -f "$T/log" "$T/head" "$T/rollup" "$T/clock" "$T/merged" "$T/merges" "$T/moved" "$T/orca.log" "$T/logs/merge-622.log"
  out=$(PATH="$T/bin:$PATH" T="$T" MERGE_LOG_DIR="$T/logs" MERGE_POLL_SECS=0 MERGE_HEAD_SECS=0 bash "$HERE/merge.sh" "${@:3}" --bg 622 1 2>&1)
  grep -q "Log: $T/logs/merge-622.log" <<<"$out" || { echo "FAIL $1: no log path printed: $out"; fail=1; return; }
  for i in $(seq 1 500); do tail -1 "$T/logs/merge-622.log" 2>/dev/null | grep -q '^FINAL:' && break; sleep 0.02; done
  last=$(tail -1 "$T/logs/merge-622.log" 2>/dev/null)
  if grep -q "$2" <<<"$last"; then echo "ok   $1"; else echo "FAIL $1: last line: $last"; fail=1; fi
}
bg "background merge: FINAL merged" "^FINAL: merged #622"
FAKE_CI_FAIL=1 bg "background CI fail: FINAL not merged" "^FINAL: not merged #622 (exit 1)"
grep -q "CI did not pass" "$T/logs/merge-622.log" || { echo "FAIL background log lacks the reason"; fail=1; }
# The item comment fails after the merge: FINAL still says merged, and the log says the comment failed.
FAKE_ORCA_RC=1 bg "background merge, comment fails: FINAL merged" "^FINAL: merged #622"
grep -q "item comment failed" "$T/logs/merge-622.log" || { echo "FAIL background log does not say the comment failed"; fail=1; }
# The bug of 2026-11-29: a --bg merge died with the chat that started it, in its CI wait, with no
# FINAL: line. The starter runs in its own process group. Once the merge is in its CI wait, the
# whole group gets KILL, as when a chat turn ends. The merge must still write its FINAL: line.
# The same case checks that --bg returns before the CI wait ends, that the merge reads no stdin of
# its starter, and that caffeinate (where it exists) runs with the merge, not only with the starter.
rm -f "$T/log" "$T/head" "$T/rollup" "$T/clock" "$T/merged" "$T/merges" "$T/logs/merge-622.log" "$T/returned" "$T/checks-ran"
PATH="$T/bin:$PATH" T="$T" MERGE_LOG_DIR="$T/logs" MERGE_POLL_SECS=0 MERGE_HEAD_SECS=0 \
  FAKE_CHECK_STDIN=1 FAKE_CHECKS_SECS=0.5 \
  perl -e 'setpgrp(0, 0); exec @ARGV' \
  bash -c 'echo leaked | bash "$1" --bg 622 1 > /dev/null; touch "$T/returned"; sleep 60' _ "$HERE/merge.sh" &
starter=$!
for i in $(seq 1 500); do grep -q "pr checks" "$T/log" 2>/dev/null && break; sleep 0.02; done
grep -q "pr checks" "$T/log" 2>/dev/null || { echo "FAIL detach case: the merge never reached its CI wait"; fail=1; }
# The fake gh touches checks-ran once it has logged stdin and caffeinate, then waits 0.5 s in its CI wait.
for i in $(seq 1 500); do [ -e "$T/checks-ran" ] && [ -e "$T/returned" ] && break; sleep 0.02; done
[ -e "$T/checks-ran" ] || { echo "FAIL detach case: the fake gh never finished its stdin and caffeinate checks"; fail=1; }
[ -e "$T/returned" ] && [ ! -e "$T/merged" ] || { echo "FAIL merge.sh --bg did not return before the CI wait ended"; fail=1; }
kill -KILL -- -"$starter" 2>/dev/null; wait "$starter" 2>/dev/null
grep -q "^stdin:" "$T/log" && { echo "FAIL the background merge read its starter's stdin"; fail=1; }
if command -v caffeinate >/dev/null && ! grep -q "caffeinate in the merge group" "$T/log"; then
  echo "FAIL caffeinate does not run in the background merge's process group"; fail=1
fi
for i in $(seq 1 500); do tail -1 "$T/logs/merge-622.log" 2>/dev/null | grep -q '^FINAL:' && break; sleep 0.02; done
if tail -1 "$T/logs/merge-622.log" | grep -q "^FINAL: merged #622"; then echo "ok   background merge outlives its starter's process group"
else echo "FAIL background merge died with its starter's process group: $(tail -1 "$T/logs/merge-622.log")"; fail=1; fi
# Projects (#243): merge.sh works on the named project's repo, in the foreground and in the background.
export PROJECTS_JSON=$T/projects.json
FAKE_REPO=o/beta run "--project beta: merges beta's PR" 0 "merged #622" --project beta
FAKE_REPO=o/beta bg "--project beta in the background: FINAL merged" "^FINAL: merged #622" --project beta
# The bound comes from the project's pr_cap: beta has pr_cap 0, so 1 try.
FAKE_REPO=o/beta FAKE_STALE=1 run "--project beta, pr_cap 0: one try" 1 "after 1 tries" --project beta
run "two projects and no --project: exit 2" 2 "name one with --project"
[ -e "$T/log" ] && { echo "FAIL gh called with two projects and no --project"; fail=1; }

# Clone sync after merge (#362): fast-forward only on a clean base-branch clone, never touch
# other branches, dirty trees, worktrees, or diverged history.
g() { git -c user.name=t -c user.email=t@t -c commit.gpgsign=false "$@"; }
g init -q --bare -b main "$T/origin.git"
g clone -q "$T/origin.git" "$T/clone"
g -C "$T/clone" commit -q --allow-empty -m c1
g -C "$T/clone" push -q origin main
c1=$(g -C "$T/clone" rev-parse HEAD)
# Push new commits from a separate seed clone so $T/clone lags behind origin/main.
g clone -q "$T/origin.git" "$T/seed"
g -C "$T/seed" commit -q --allow-empty -m c2
g -C "$T/seed" push -q origin main
c2=$(g -C "$T/seed" rev-parse HEAD)

jq --arg d "$T/clone" '{projects: {alpha: (.projects.alpha + {git_dir: $d})}}' "$T/projects.json" > "$T/sync.json"
export PROJECTS_JSON=$T/sync.json
FAKE_REPO=o/alpha run "clean main clone fast-forwards after merge" 0 "clone synced:"
if [ "$(g -C "$T/clone" log -1 --format=%H)" != "$c2" ] || [ "$(g -C "$T/clone" rev-parse origin/main)" != "$c2" ]; then
  echo "FAIL clean main clone did not fast-forward to origin/main ($c2)"; fail=1
fi

# Background mode also syncs the clean main clone and keeps FINAL: merged as the last line.
g -C "$T/seed" commit -q --allow-empty -m c3
g -C "$T/seed" push -q origin main
c3=$(g -C "$T/seed" rev-parse HEAD)
FAKE_REPO=o/alpha bg "background merge syncs clean main clone" "^FINAL: merged #622"
if ! grep -q "clone synced:" "$T/logs/merge-622.log" || [ "$(g -C "$T/clone" log -1 --format=%H)" != "$c3" ]; then
  echo "FAIL background merge did not fast-forward clean main clone"; fail=1
fi

# Dirty working tree: skipped with one clear log line, local change preserved, merge still exits 0.
g -C "$T/seed" commit -q --allow-empty -m c4
g -C "$T/seed" push -q origin main
c4=$(g -C "$T/seed" rev-parse HEAD)
echo dirty > "$T/clone/untracked.txt"
FAKE_REPO=o/alpha run "dirty clone is skipped" 0 "clone sync skipped:.*has local changes"
if [ "$(g -C "$T/clone" log -1 --format=%H)" != "$c3" ] || [ "$(cat "$T/clone/untracked.txt")" != dirty ]; then
  echo "FAIL dirty clone was modified or updated"; fail=1
fi
rm "$T/clone/untracked.txt"

# Non-main branch: skipped with one clear log line, HEAD stays on the other branch.
g -C "$T/clone" checkout -qb feat/other
FAKE_REPO=o/alpha run "non-main branch is skipped" 0 "clone sync skipped:.*not main"
if [ "$(g -C "$T/clone" symbolic-ref --short HEAD)" != feat/other ] || [ "$(g -C "$T/clone" log -1 --format=%H)" != "$c3" ]; then
  echo "FAIL non-main branch clone was touched"; fail=1
fi

# Linked worktree on main: skipped and left untouched.
g -C "$T/clone" worktree add -q "$T/wt" main
jq --arg d "$T/wt" '{projects: {alpha: (.projects.alpha + {git_dir: $d})}}' "$T/projects.json" > "$T/sync-wt.json"
PROJECTS_JSON=$T/sync-wt.json FAKE_REPO=o/alpha \
  run "linked worktree on main is skipped" 0 "clone sync skipped:.*worktree"
if [ "$(g -C "$T/wt" log -1 --format=%H)" != "$c3" ]; then
  echo "FAIL linked worktree was updated"; fail=1
fi
g -C "$T/clone" worktree remove -f "$T/wt"

# Diverged local main: fast-forward fails cleanly, emits one clear log line, merge still exits 0.
g -C "$T/clone" checkout -q main
g -C "$T/clone" commit -q --allow-empty -m local1
local1=$(g -C "$T/clone" rev-parse HEAD)
FAKE_REPO=o/alpha run "diverged main is skipped" 0 "clone sync skipped:.*could not fast-forward"
if [ "$(g -C "$T/clone" log -1 --format=%H)" != "$local1" ]; then
  echo "FAIL diverged main was altered"; fail=1
fi

# Configured non-main base branch (e.g. trunk): fast-forwards trunk cleanly.
g -C "$T/seed" checkout -qb trunk
g -C "$T/seed" commit -q --allow-empty -m t1
g -C "$T/seed" push -q origin trunk
g -C "$T/clone" fetch -q origin trunk
g -C "$T/clone" checkout -q -b trunk origin/trunk
g -C "$T/seed" commit -q --allow-empty -m t2
g -C "$T/seed" push -q origin trunk
t2=$(g -C "$T/seed" rev-parse HEAD)
jq --arg d "$T/clone" '{projects: {alpha: (.projects.alpha + {git_dir: $d, base: "trunk"})}}' "$T/projects.json" > "$T/sync-base.json"
PROJECTS_JSON=$T/sync-base.json FAKE_REPO=o/alpha \
  run "configured base branch fast-forwards" 0 "clone synced:.*(trunk at"
if [ "$(g -C "$T/clone" log -1 --format=%H)" != "$t2" ]; then
  echo "FAIL configured base branch trunk did not fast-forward"; fail=1
fi
wait "$fg" || fail=1
exit $fail
