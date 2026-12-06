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
SCRATCH="${TMPDIR:-/tmp}/git-safety-guard-selftest-fixtures"

pass=0; fail=0
ok() { if eval "$1"; then echo "  PASS: $2"; pass=$((pass+1)); else echo "  FAIL: $2"; fail=$((fail+1)); fi; }

# Runs the hook with $1=command, $2=cwd. Prints the hook's raw JSON stdout.
run_hook() {
  local cmd="$1" cwd="$2"
  ( cd "$cwd" && jq -n --arg cmd "$cmd" '{tool_input:{command:$cmd}, session_id:"selftest"}' | "$HOOK" )
}

run_hook_home() {
  local cmd="$1" cwd="$2" home_dir="$3"
  ( cd "$cwd" && HOME="$home_dir" jq -n --arg cmd "$cmd" '{tool_input:{command:$cmd}, session_id:"selftest"}' | "$HOOK" )
}

run_hook_event_cwd() {
  local cmd="$1" proc_cwd="$2" ev_cwd="$3"
  ( cd "$proc_cwd" && jq -n --arg cmd "$cmd" --arg cwd "$ev_cwd" '{tool_input:{command:$cmd}, cwd:$cwd, session_id:"selftest"}' | "$HOOK" )
}

denied() { printf '%s' "$1" | jq -e '.hookSpecificOutput.permissionDecision == "deny"' >/dev/null 2>&1; }
denied_asks_literal_c() {
  denied "$1" && printf '%s' "$1" | jq -re '.hookSpecificOutput.permissionDecisionReason' | grep -q 'git -C <literal path>'
}
noted_dirty() {
  printf '%s' "$1" | jq -e '.systemMessage | strings | test("uncommitted changes")' >/dev/null 2>&1
}

MAIN_REPO="$SCRATCH/repo"        # on branch "main"
FEATURE_REPO="$SCRATCH/feature-repo"  # on branch "work"

# Fixtures are rebuilt every run so the fixture state can't itself drift and
# produce a false pass/fail; this is deliberately cheap (two tiny repos).
rm -rf "$SCRATCH"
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
ok 'noted_dirty "$out"' "checkout in a dirty tree without prior git status emits a warning"
rm -f "$FEATURE_REPO/dirty.txt" "${TMPDIR:-/tmp}/claude-git-status-seen-selftest-dirty"

echo "=== Issue #15: quoted cd with spaces, tilde cd, pushd, worktree -C ==="
HOME_DIR="$SCRATCH/home"
SPACE_MAIN="$SCRATCH/dir with space/main repo"
SPACE_FEAT="$SCRATCH/dir with space/feat repo"
mkdir -p "$HOME_DIR" "$SCRATCH/dir with space"
git init -q -b main "$HOME_DIR/on-main"
git -C "$HOME_DIR/on-main" -c user.email=t@example.com -c user.name=t commit -q --allow-empty -m init
git init -q -b main "$SPACE_MAIN"
git -C "$SPACE_MAIN" -c user.email=t@example.com -c user.name=t commit -q --allow-empty -m init
git init -q -b work "$SPACE_FEAT"
git -C "$SPACE_FEAT" -c user.email=t@example.com -c user.name=t commit -q --allow-empty -m init
git -C "$MAIN_REPO" worktree add -q "$SCRATCH/wt-feat" -b feat/wt

out="$(run_hook "cd \"$SPACE_MAIN\" && git commit -m x" "$FEATURE_REPO")"
ok 'denied "$out"' "double-quoted cd with spaces to main is denied"

out="$(run_hook "cd '$SPACE_MAIN' && git commit -m x" "$FEATURE_REPO")"
ok 'denied "$out"' "single-quoted cd with spaces to main is denied"

out="$(run_hook "cd \"$SPACE_FEAT\" && git commit -m x" "$MAIN_REPO")"
ok '! denied "$out"' "quoted cd with spaces to feature repo from main is allowed"

out="$(run_hook_home "cd ~/on-main && git commit -m x" "$FEATURE_REPO" "$HOME_DIR")"
ok 'denied "$out"' "tilde cd to repo on main is denied"

out="$(run_hook "pushd $MAIN_REPO && git commit -m x" "$FEATURE_REPO")"
ok 'denied "$out"' "pushd to repo on main is denied"

out="$(run_hook "pushd \"$SPACE_MAIN\" && git commit -m x" "$FEATURE_REPO")"
ok 'denied "$out"' "quoted pushd with spaces to main is denied"

out="$(run_hook "git -C \"$SCRATCH/wt-feat\" commit -m x" "$MAIN_REPO")"
ok '! denied "$out"' "quoted git -C to feature worktree from main is allowed"

out="$(run_hook "git -C \"$SPACE_MAIN\" commit -m x" "$SCRATCH/wt-feat")"
ok 'denied "$out"' "quoted git -C with spaces to main from worktree is denied"

echo "=== Issue #15: unknown or missing cd/pushd/popd targets ==="
for bad_cmd in \
  'cd "$DIR" && git commit -m x' \
  'cd "$DIR" && git push origin feat' \
  'cd - && git commit -m x' \
  "cd $SCRATCH/does-not-exist && git commit -m x" \
  "cd $SCRATCH/does-not-exist && git push origin feat" \
  'popd && git commit -m x' \
  'pushd "$DIR" && git commit -m x'; do
  out="$(run_hook "$bad_cmd" "$FEATURE_REPO")"
  ok 'denied_asks_literal_c "$out"' "unreadable target denied with literal -C hint: $bad_cmd"
done

out="$(run_hook 'cd "$DIR" && git status' "$FEATURE_REPO")"
ok '! denied "$out"' "unknown cd followed by git status is allowed"

out="$(run_hook "cd \"\$DIR\" && git -C \"$FEATURE_REPO\" commit -m x" "$MAIN_REPO")"
ok '! denied "$out"' "explicit git -C to feature repo recovers after unknown cd"

echo "=== Issue #15/#69/#74: last -C wins, non-git -C, commit messages, heredocs ==="
out="$(run_hook "cd $FEATURE_REPO && git -C $MAIN_REPO commit -m x" "$FEATURE_REPO")"
ok 'denied "$out"' "git -C main wins over cd feature"

out="$(run_hook "cd $MAIN_REPO && git -C $FEATURE_REPO commit -m x" "$MAIN_REPO")"
ok '! denied "$out"' "git -C feature wins over cd main"

out="$(run_hook "git -C $FEATURE_REPO -C $MAIN_REPO commit -m x" "$FEATURE_REPO")"
ok 'denied "$out"' "last -C wins over earlier -C"

out="$(run_hook "make -C $MAIN_REPO && git commit -m x" "$FEATURE_REPO")"
ok '! denied "$out"' "make -C main does not redirect git commit"

out="$(run_hook 'git commit -m "fix -C main and --no-verify handling"' "$FEATURE_REPO")"
ok '! denied "$out"' "commit message holding -C main and --no-verify is allowed"

out="$(run_hook 'git commit -am "fix -C main and --no-verify"' "$FEATURE_REPO")"
ok '! denied "$out"' "bundled -am commit message holding --no-verify is allowed"

heredoc_cmd="$(printf "cat <<'EOF'\ncd %s/missing\ngit -C %s commit --no-verify -m x\nEOF" "$SCRATCH" "$MAIN_REPO")"
out="$(run_hook "$heredoc_cmd" "$MAIN_REPO")"
ok '! denied "$out"' "heredoc quoting git commit on main is ignored"

msg_heredoc="$(printf 'git commit -m "$(cat <<'\''EOF'\''\nUse ) and git -C main commit --no-verify\nEOF\n)"')"
out="$(run_hook "$msg_heredoc" "$FEATURE_REPO")"
ok '! denied "$out"' "heredoc inside commit message on feature branch is allowed"
out="$(run_hook "$msg_heredoc" "$MAIN_REPO")"
ok 'denied "$out"' "heredoc inside commit message on main branch is denied"
out="$(run_hook 'git commit -m "$(cat /tmp/msg.txt)"' "$FEATURE_REPO")"
ok '! denied "$out"' "simple command substitution in commit message on feature is allowed"

out="$(run_hook "echo \"git -C $MAIN_REPO commit --no-verify -m x\"" "$MAIN_REPO")"
ok '! denied "$out"' "quoted git command passed to echo is ignored"

out="$(run_hook "gh issue comment 15 --body \"cd $MAIN_REPO && git commit --no-verify -m x\"" "$MAIN_REPO")"
ok '! denied "$out"' "quoted git command passed to gh is ignored"

out="$(run_hook "(cd $MAIN_REPO && true); git commit -m x" "$FEATURE_REPO")"
ok '! denied "$out"' "cd inside subshell does not leak to outer git commit"

echo "=== Issue #16: event cwd and -C on live dirty-tree check ==="
out="$(run_hook_event_cwd 'git commit -m x' "$FEATURE_REPO" "$MAIN_REPO")"
ok 'denied "$out"' "event cwd on main beats process cwd on feature"

out="$(run_hook_event_cwd 'git commit -m x' "$MAIN_REPO" "$FEATURE_REPO")"
ok '! denied "$out"' "event cwd on feature beats process cwd on main"

SECOND_DIRTY="$SCRATCH/second-dirty"
git init -q -b work "$SECOND_DIRTY"
git -C "$SECOND_DIRTY" -c user.email=t@example.com -c user.name=t commit -q --allow-empty -m init
echo "dirty" > "$SECOND_DIRTY/file.txt"
rm -f "${TMPDIR:-/tmp}/claude-git-status-seen-selftest-r5"

out="$( ( cd "$FEATURE_REPO" && jq -n --arg cmd "cd $SECOND_DIRTY && git switch -c feat/x" '{tool_input:{command:$cmd}, session_id:"selftest-r5"}' | "$HOOK" ) )"
ok 'noted_dirty "$out"' "dirty second repo reached by cd with clean session repo emits note"

out="$( ( cd "$SECOND_DIRTY" && jq -n --arg cmd "cd $FEATURE_REPO && git switch -c feat/y" '{tool_input:{command:$cmd}, session_id:"selftest-r5"}' | "$HOOK" ) )"
ok '! noted_dirty "$out"' "clean second repo reached by cd with dirty session repo stays silent"

rm -f "${TMPDIR:-/tmp}/claude-git-status-seen-selftest-r5"

echo "=== Review R1: quoted operators, ANSI-C quotes, procsub, pushd -n, subshell cwd, wrappers ==="
for c in \
  'git commit -m ">" --no-verify' \
  'git commit -m ";" --no-verify' \
  'git commit -m "&&" --no-verify' \
  'git push -o ">" --force origin main' \
  'git commit -m \> --no-verify' \
  'git commit --no-verify -m $'\''it\'\''s'\''' \
  'echo $'\''it\'\''s'\'' && git commit --no-verify -m x' \
  "cd $MAIN_REPO && echo \$'it\\'s' && git commit -m x" \
  'cat <(git commit --no-verify -m x)' \
  'tee >(git commit --no-verify -m x)' \
  "cd $MAIN_REPO && echo \"\$(git commit -m x)\"" \
  "cd $MAIN_REPO && echo \"\`git commit -m x\`\"" \
  'env -S "git commit --no-verify -m x"' \
  'env --split-string="git commit --no-verify -m x"' \
  'bash +o errexit -c "git commit --no-verify -m x"' \
  'timeout -- 5 git commit --no-verify -m x'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied "$out"' "blocked from feature repo: $c"
done

for c in \
  "cat <(true && cd $FEATURE_REPO) && git commit -m x" \
  "pushd -n $FEATURE_REPO && git commit -m x"; do
  out="$(run_hook "$c" "$MAIN_REPO")"
  ok 'denied "$out"' "blocked from main repo: $c"
done

out="$(run_hook "cd -LP $MAIN_REPO && git commit -m x" "$FEATURE_REPO")"
ok 'denied "$out"' "cd -LP to main repo is denied"
out="$(run_hook "cd -LP $FEATURE_REPO && git commit -m x" "$MAIN_REPO")"
ok '! denied "$out"' "cd -LP to feature repo resolves and is allowed"

git init -q -b work "$HOME_DIR/on-feat"
git -C "$HOME_DIR/on-feat" -c user.email=t@example.com -c user.name=t commit -q --allow-empty -m init
out="$(run_hook_home 'cd "~/on-feat" && git commit -m x' "$MAIN_REPO" "$HOME_DIR")"
ok 'denied_asks_literal_c "$out"' "quoted tilde cd does not expand home and denies closed"

out="$(GIT_SAFETY_PYTHON=/usr/bin/false run_hook 'echo hi' "$FEATURE_REPO")"
ok 'denied "$out"' "parser failure fails closed"

bash "$DIR/git-safety-guard-parser-selftest.sh" || fail=$((fail+1))
bash "$DIR/git-safety-guard-r7-selftest.sh" || fail=$((fail+1))

echo
echo "RESULT: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
