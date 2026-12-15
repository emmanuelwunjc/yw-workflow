#!/usr/bin/env bash
# Self-test for git-safety-guard.sh. Run after editing it:
#   bash git-safety-guard-selftest.sh
#
# Feeds crafted PreToolUse JSON payloads to the hook from specific working
# directories (mirroring how Claude Code actually invokes it) and asserts
# whether the result was a deny.
set -uo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOOK="${HOOK:-$(cd "$DIR/.." && pwd)/git-safety-guard.sh}"
# A folder per run, and TMPDIR points into it, so the hook's marker files are
# not shared with a test that runs at the same time.
SCRATCH="$(mktemp -d)" || exit 1
trap 'rm -rf "$SCRATCH"' EXIT
export TMPDIR="$SCRATCH"

pass=0; fail=0
ok() { if eval "$1"; then echo "  PASS: $2"; pass=$((pass+1)); else echo "  FAIL: $2"; fail=$((fail+1)); fi; }

# Runs the hook with $1=command, $2=cwd. Prints the hook's raw JSON stdout.
run_hook() {
  local cmd="$1" cwd="$2"
  ( cd "$cwd" && jq -n --arg cmd "$cmd" '{tool_input:{command:$cmd}, session_id:"selftest"}' | "$HOOK" )
}

denied() { printf '%s' "$1" | jq -e '.hookSpecificOutput.permissionDecision == "deny"' >/dev/null 2>&1; }

MAIN_REPO="$SCRATCH/repo"        # on branch "main"
FEATURE_REPO="$SCRATCH/feature-repo"  # on branch "work"

# Fixtures are rebuilt every run so the fixture state can't itself drift and
# produce a false pass/fail; this is deliberately cheap (two tiny repos).
git init -q -b scratch "$MAIN_REPO"
git -C "$MAIN_REPO" config user.email t@t.com
git -C "$MAIN_REPO" config user.name t
git -C "$MAIN_REPO" commit -q --allow-empty -m init
git -C "$MAIN_REPO" branch -m scratch main
git -C "$MAIN_REPO" config alias.cm "commit --no-verify"

git init -q -b work "$FEATURE_REPO"
git -C "$FEATURE_REPO" config user.email t@t.com
git -C "$FEATURE_REPO" config user.name t
git -C "$FEATURE_REPO" commit -q --allow-empty -m init

echo "=== Regression: existing rules still fire ==="
out="$(run_hook 'git commit --no-verify -m x' "$FEATURE_REPO")"
ok 'denied "$out"' "rule 1: --no-verify still denied"

out="$(run_hook 'git commit -m x' "$MAIN_REPO")"
ok 'denied "$out"' "rule 2: direct commit to main (matching cwd) still denied"

out="$(run_hook 'git push --force origin HEAD:main' "$MAIN_REPO")"
ok 'denied "$out"' "rule 3: force-push HEAD:main still denied"

out="$(run_hook 'git commit -m x' "$FEATURE_REPO")"
ok '! denied "$out"' "commit on a feature branch is NOT denied"

echo "=== Bypass 2: git -C <other repo on main> commit ==="
out="$(run_hook "git -C $MAIN_REPO commit --allow-empty -m x" "$FEATURE_REPO")"
ok 'denied "$out"' "git -C targeting a repo on main is denied"

echo "=== Bypass 3: force-push via +refspec, no --force flag ==="
out="$(run_hook 'git push origin +main' "$MAIN_REPO")"
ok 'denied "$out"' "+refspec force-push to main is denied"

echo "=== Bypass 4: force-push with a fully-qualified ref path ==="
out="$(run_hook 'git push --force origin main:refs/heads/main' "$MAIN_REPO")"
ok 'denied "$out"' "force-push to refs/heads/main is denied"

echo "=== Bypass 5: core.hooksPath used to disable hooks instead of --no-verify ==="
out="$(run_hook 'git -c core.hooksPath=/dev/null commit -m x' "$FEATURE_REPO")"
ok 'denied "$out"' "core.hooksPath override on commit is denied"

echo "=== Bypass 6: alias that expands to --no-verify ==="
out="$(run_hook 'git cm -m x' "$MAIN_REPO")"
ok 'denied "$out"' "alias expanding to --no-verify is denied"

echo "=== False-positive guards: normal usage must not be denied ==="
out="$(run_hook "git -C $FEATURE_REPO log --oneline -5" "$MAIN_REPO")"
ok '! denied "$out"' "git -C <feature repo> log from main is NOT denied"

out="$(run_hook "git -C $FEATURE_REPO commit --allow-empty -m x" "$MAIN_REPO")"
ok '! denied "$out"' "git -C <feature repo> commit (not main) is NOT denied"

out="$(run_hook 'git push origin feature-branch' "$MAIN_REPO")"
ok '! denied "$out"' "plain push to a non-main branch is NOT denied"

out="$(run_hook 'git push --force origin feature-branch' "$MAIN_REPO")"
ok '! denied "$out"' "force-push to a non-main branch is NOT denied"

out="$(run_hook 'git status' "$MAIN_REPO")"
ok '! denied "$out"' "git status is never denied"

out="$(run_hook 'git add -A' "$SCRATCH")"
ok '! denied "$out"' "git add outside any git repo is NOT denied"

echo "=== Rule 5: dirty working tree note without prior git status ==="
rm -f "${TMPDIR:-/tmp}/claude-git-status-seen-selftest-dirty"
echo "uncommitted" > "$FEATURE_REPO/dirty.txt"
out="$( ( cd "$FEATURE_REPO" && jq -n --arg cmd 'git checkout -b other' '{tool_input:{command:$cmd}, session_id:"selftest-dirty"}' | "$HOOK" ) )"
ok 'printf "%s" "$out" | jq -e ".systemMessage | strings | test(\"uncommitted changes\")" >/dev/null 2>&1' "checkout in a dirty tree without prior git status emits a warning"
rm -f "$FEATURE_REPO/dirty.txt" "${TMPDIR:-/tmp}/claude-git-status-seen-selftest-dirty"

echo
echo "RESULT: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
