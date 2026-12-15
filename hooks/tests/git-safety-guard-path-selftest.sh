#!/usr/bin/env bash
# Companion path-helper self-tests for hooks/git-safety-guard.sh and hooks/git_safety_path.py.
set -uo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOOK="${HOOK:-$(cd "$DIR/.." && pwd)/git-safety-guard.sh}"
# A folder per run, and TMPDIR points into it (see git-safety-guard-selftest.sh).
SCRATCH="$(mktemp -d)" || exit 1
trap 'rm -rf "$SCRATCH"' EXIT
export TMPDIR="$SCRATCH"

pass=0; fail=0
ok() { if eval "$1"; then echo "  PASS: $2"; pass=$((pass+1)); else echo "  FAIL: $2"; fail=$((fail+1)); fi; }
denied() { printf '%s' "$1" | jq -e '.hookSpecificOutput.permissionDecision == "deny"' >/dev/null 2>&1; }
deny_hint() { printf '%s' "$1" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""' | grep -qF 'git -C <literal path>'; }
has_note() { printf '%s' "$1" | jq -e '.systemMessage | strings | test("uncommitted changes")' >/dev/null 2>&1; }

run_hook() {
  local cmd="$1" cwd="$2" ev_cwd="${3:-}"
  if [ -n "$ev_cwd" ]; then
    ( cd "$cwd" && jq -n --arg c "$cmd" --arg d "$ev_cwd" '{tool_name:"Bash",cwd:$d,tool_input:{command:$c},session_id:"selftest-p"}' | HOME="$HOME_DIR" "$HOOK" )
  else
    ( cd "$cwd" && jq -n --arg c "$cmd" '{tool_name:"Bash",tool_input:{command:$c},session_id:"selftest-p"}' | HOME="$HOME_DIR" "$HOOK" )
  fi
}

HOME_DIR="$SCRATCH/home"
MAIN_SP="$SCRATCH/main with space"
FEAT_SP="$SCRATCH/feat with space"
MAIN_HOME="$HOME_DIR/on-main"
PARENT_DIR="$SCRATCH/parent"
CHILD_MAIN="$PARENT_DIR/child-main"
WT_DIR="$SCRATCH/wt-feat"
mkdir -p "$HOME_DIR" "$PARENT_DIR"

for r_br in "$MAIN_SP:main" "$FEAT_SP:feat/x" "$MAIN_HOME:main" "$CHILD_MAIN:main"; do
  r="${r_br%%:*}"; br="${r_br##*:}"
  git init -q -b "$br" "$r"
  git -C "$r" config user.email test@example.com
  git -C "$r" config user.name test
  git -C "$r" commit -q --allow-empty -m init
done
git -C "$MAIN_SP" worktree add -q "$WT_DIR" -b feat/wt

echo "=== #15: quoted cd, spaces, ~, pushd ==="
out="$(run_hook "cd \"$MAIN_SP\" && git commit -m x" "$FEAT_SP")"
ok 'denied "$out"' 'double-quoted cd with spaces to main is denied'
out="$(run_hook "cd '$MAIN_SP' && git commit -m x" "$FEAT_SP")"
ok 'denied "$out"' 'single-quoted cd with spaces to main is denied'
out="$(run_hook 'cd ~/on-main && git commit -m x' "$FEAT_SP")"
ok 'denied "$out"' 'cd ~/on-main is denied'
out="$(run_hook "cd -- '$MAIN_SP' && git commit -m x" "$FEAT_SP")"
ok 'denied "$out"' 'cd -- to main is denied'
out="$(run_hook "pushd \"$MAIN_SP\" && git commit -m x" "$FEAT_SP")"
ok 'denied "$out"' 'pushd to main is denied'
out="$(run_hook "pushd -n \"$MAIN_SP\" && git commit -m x" "$FEAT_SP")"
ok '! denied "$out"' 'pushd -n skips cwd update on feature branch'
out="$(run_hook "pushd \"$FEAT_SP\" && popd && git commit -m x" "$MAIN_SP")"
ok 'denied "$out"' 'pushd + popd returns to main and is denied'

echo "=== #15 / #74: dynamic, missing, or unreadable targets fail closed ==="
for bad in \
  'cd "$DIR" && git commit -m x' \
  'cd "$DIR" && git push origin feat/x' \
  'cd - && git commit -m x' \
  'pushd +1 && git commit -m x' \
  'cd $(pwd) && git commit -m x' \
  'cd `pwd` && git commit -m x' \
  'cd /tmp/no_such_dir_15_xyz && git commit -m x' \
  'git -C "$DIR" commit -m x' \
  'git -C /tmp/no_such_dir_15_xyz commit -m x' \
  'git -C /tmp/no_such_dir_15_xyz push origin feat/x' \
  'git commit -m "unterminated quote'
do
  out="$(run_hook "$bad" "$FEAT_SP")"
  ok 'denied "$out" && deny_hint "$out"' "fail closed with hint: $bad"
done
out="$(run_hook 'cd "$DIR" && git status' "$FEAT_SP")"
ok '! denied "$out"' 'dynamic cd before git status is allowed'

echo "=== #27 / #69: git -C quoted, attached, chained, make -C, -m -C main ==="
out="$(run_hook "git -C \"$WT_DIR\" commit -m x" "$MAIN_SP")"
ok '! denied "$out"' 'quoted git -C to feature worktree from main is allowed'
out="$(run_hook "git -C\"$WT_DIR\" commit -m x" "$MAIN_SP")"
ok '! denied "$out"' 'attached quoted git -C to feature worktree is allowed'
out="$(run_hook "git -C \"$MAIN_SP\" commit -m x" "$WT_DIR")"
ok 'denied "$out"' 'quoted git -C to main from worktree is denied'
out="$(run_hook "git -C ~/on-main commit -m x" "$FEAT_SP")"
ok 'denied "$out"' 'git -C ~/on-main is denied'
out="$(run_hook "cd \"$MAIN_SP\" && git -C \"$FEAT_SP\" commit -m x" "$MAIN_SP")"
ok '! denied "$out"' 'last absolute git -C overrides cd'
out="$(run_hook "cd \"$FEAT_SP\" && git -C \"$MAIN_SP\" commit -m x" "$FEAT_SP")"
ok 'denied "$out"' 'git -C main overrides cd feature'
out="$(run_hook "git -C \"$MAIN_SP\" -C \"$FEAT_SP\" commit -m x" "$MAIN_SP")"
ok '! denied "$out"' 'sequential git -C uses last absolute target'
out="$(run_hook "git -C \"$PARENT_DIR\" -C child-main commit -m x" "$FEAT_SP")"
ok 'denied "$out"' 'relative second -C resolves from first -C'
out="$(run_hook "make -C \"$MAIN_SP\" && git commit -m x" "$FEAT_SP")"
ok '! denied "$out"' 'make -C main does not redirect git commit'
out="$(run_hook 'git commit -m "mentions -C main"' "$FEAT_SP")"
ok '! denied "$out"' 'commit message mentioning -C main leaves target unchanged'

echo "=== #69 / #74: heredocs and quoted strings in non-git commands ==="
out="$(run_hook "echo \"git -C '$MAIN_SP' commit -m x\"" "$FEAT_SP")"
ok '! denied "$out"' 'echo quoted git command is ignored'
out="$(run_hook "python3 -c 'cd \"$MAIN_SP\" && git commit -m x'" "$FEAT_SP")"
ok '! denied "$out"' 'python3 -c quoted git command is ignored'
out="$(run_hook "jq -n --arg c 'git -C /main commit -m x' '{c:\$c}'" "$FEAT_SP")"
ok '! denied "$out"' 'coordinator probe jq command is ignored'
hd_quoted=$'cat <<\'EOF\'\ngit -C '"$MAIN_SP"$' commit -m x\nEOF'
out="$(run_hook "$hd_quoted" "$FEAT_SP")"
ok '! denied "$out"' 'complete quoted heredoc body is ignored'
hd_tabs=$'cat <<-\'EOF\'\n\tgit -C /main commit -m x\n\tEOF'
out="$(run_hook "$hd_tabs" "$FEAT_SP")"
ok '! denied "$out"' 'tab-stripped heredoc body is ignored'
hd_after=$'cat <<\'EOF\'\ngit -C '"$FEAT_SP"$' commit -m x\nEOF\ngit commit -m y'
out="$(run_hook "$hd_after" "$MAIN_SP")"
ok 'denied "$out"' 'git commit after heredoc on main is denied'
hd_unterm=$'cat <<\'EOF\'\ngit -C /main commit -m x'
out="$(run_hook "$hd_unterm" "$FEAT_SP")"
ok 'denied "$out"' 'unterminated heredoc with git fails closed'

echo "=== #16 part 1 & 2: event cwd and dirty second repo note ==="
out="$(run_hook 'git commit -m x' "$FEAT_SP" "$MAIN_SP")"
ok 'denied "$out"' 'event cwd on main overrides process cwd on feature'
out="$(run_hook 'git commit -m x' "$MAIN_SP" "$FEAT_SP")"
ok '! denied "$out"' 'event cwd on feature overrides process cwd on main'
rm -f "${TMPDIR:-/tmp}/claude-git-status-seen-selftest-p"
echo dirty > "$FEAT_SP/dirty.txt"
out="$(run_hook "cd \"$FEAT_SP\" && git switch -c feat/z" "$MAIN_SP")"
ok 'has_note "$out"' 'dirty second repo reached via cd emits dirty-tree note'
rm -f "$FEAT_SP/dirty.txt"; echo dirty > "$MAIN_SP/dirty.txt"
out="$(run_hook "cd \"$FEAT_SP\" && git switch -c feat/w" "$MAIN_SP")"
ok '! has_note "$out"' 'clean second repo with dirty session dir is silent'
rm -f "$MAIN_SP/dirty.txt"

echo "=== Operators, subshells, conditionals, compound commands, fallback ==="
out="$(run_hook "echo ';' && cd \"$MAIN_SP\" && git commit -m x" "$FEAT_SP")"
ok 'denied "$out"' 'quoted semicolon does not split echo from cd main'
out="$(run_hook "echo '&&' && git commit -m x" "$MAIN_SP")"
ok 'denied "$out"' 'quoted && does not mask commit on main'
out="$(run_hook "(true; cd $WT_DIR && git status) && git commit -m x" "$MAIN_SP")"
ok 'denied "$out"' 'subshell cd to feature does not leak to outer main'
out="$(run_hook "cd $WT_DIR | git commit -m x" "$MAIN_SP")"
ok 'denied "$out"' 'pipeline cd to feature does not leak to git commit'
out="$(run_hook "if true; then true; cd $WT_DIR; fi; git commit -m x" "$MAIN_SP")"
ok 'denied "$out"' 'conditional if cd to feature does not mask main'
out="$(run_hook "test -d $WT_DIR && cd $WT_DIR; git commit -m x" "$MAIN_SP")"
ok 'denied "$out"' 'conditional && ; cd to feature does not mask main'
out="$(run_hook "git -C $MAIN_HOME commit -m x && git -C $WT_DIR commit -m y" "$FEAT_SP")"
ok 'denied "$out"' 'compound command checks all resolved git directories'
out="$(run_hook "bash -c \"git -C $MAIN_HOME commit -m x\"" "$FEAT_SP")"
ok 'denied "$out"' 'bash -c fallback preserves origin/main guard floor'
nv='--no-verify'
out="$(run_hook "eval \"git commit $nv -m x\"" "$FEAT_SP")"
ok 'denied "$out"' 'eval fallback preserves --no-verify guard floor'
out="$(run_hook 'echo "$(git commit -m x)"' "$MAIN_SP")"
ok 'denied "$out"' 'command substitution fallback preserves main guard floor'

echo "=== Blocking 1: fd redirections and process substitutions ==="
for c in \
  '2>/dev/null git commit -m x' \
  '1>>/tmp/log_15 git commit -m x' \
  '&>/dev/null git commit -m x' \
  '2>&- git commit -m x'
do
  out="$(run_hook "$c" "$MAIN_SP")"
  ok 'denied "$out"' "fd redir before git on main is denied: $c"
done
out="$(run_hook '2>&1 git commit --no-verify -m x' "$FEAT_SP")"
ok 'denied "$out"' '2>&1 before git --no-verify is denied'
out="$(run_hook "cat <(git -C \"$MAIN_SP\" commit -m x)" "$FEAT_SP")"
ok 'denied "$out"' 'process substitution <(git -C main commit) is denied'
out="$(run_hook "cat >(git -C \"$MAIN_SP\" commit -m x)" "$FEAT_SP")"
ok 'denied "$out"' 'process substitution >(git -C main commit) is denied'
out="$(run_hook "cat <(cd \"$MAIN_SP\" && git status) && git commit -m x" "$FEAT_SP")"
ok '! denied "$out"' 'process substitution cd main does not leak to outer feature'
out="$(run_hook 'echo "2>1" && git commit -m x' "$FEAT_SP")"
ok '! denied "$out"' 'quoted 2>1 is preserved on feature'

echo "=== Blocking 2: wrapper options and safety floor ==="
for c in \
  'command -p git commit -m x' \
  'exec -a g git commit -m x' \
  'time -p git commit -m x' \
  'env -u HOME git commit -m x' \
  'nice -n 5 git commit -m x' \
  'env -S git commit -m x' \
  'sudo git commit -m x' \
  'timeout 5 git commit -m x' \
  'echo x | xargs git commit -m x'
do
  out="$(run_hook "$c" "$MAIN_SP")"
  ok 'denied "$out"' "wrapper before git on main is denied: $c"
done
out="$(run_hook 'command -p git commit --no-verify -m x' "$FEAT_SP")"
ok 'denied "$out"' 'command -p git --no-verify is denied'
out="$(run_hook "env -C\"$MAIN_SP\" git commit -m x" "$FEAT_SP")"
ok 'denied "$out"' 'attached env -C main is denied'
out="$(run_hook "env --chdir=\"$MAIN_SP\" git commit -m x" "$FEAT_SP")"
ok 'denied "$out"' 'env --chdir=main is denied'
out="$(run_hook "env -C \"$FEAT_SP\" git commit -m x" "$MAIN_SP")"
ok '! denied "$out"' 'env -C feature from main is allowed'

echo "=== Blocking 3: conditional || after succeeding cd/pushd ==="
out="$(run_hook "cd \"$MAIN_SP\" || cd \"$FEAT_SP\"; git commit -m x" "$FEAT_SP")"
ok 'denied "$out"' 'cd main || cd feat; git commit is denied'
out="$(run_hook "cd \"$MAIN_SP\" || cd \"$FEAT_SP\" && git commit -m x" "$FEAT_SP")"
ok 'denied "$out"' 'cd main || cd feat && git commit is denied'
out="$(run_hook "cd \"$MAIN_SP\" && true || cd \"$FEAT_SP\"; git commit -m x" "$FEAT_SP")"
ok 'denied "$out"' 'cd main && true || cd feat; git commit is denied'
out="$(run_hook "cd \"$FEAT_SP\" && git commit -m x" "$MAIN_SP")"
ok '! denied "$out"' 'cd feature && git commit from main stays allowed'

echo "=== Blocking 4: fallback preserves cd/pushd and earlier git -C ==="
out="$(run_hook "cd \"$MAIN_SP\" && eval \"git commit -m x\"" "$FEAT_SP")"
ok 'denied "$out"' 'cd main && eval git commit is denied'
out="$(run_hook 'cd ~/on-main && bash -c "git commit -m x"' "$FEAT_SP")"
ok 'denied "$out"' 'cd ~/on-main && bash -c git commit is denied'
out="$(run_hook "pushd \"$MAIN_SP\" && bash -c \"git commit -m x\"" "$FEAT_SP")"
ok 'denied "$out"' 'pushd main && bash -c git commit is denied'
out="$(run_hook "git -C \"$MAIN_SP\" commit -m x && echo \"\$(true)\" && git -C \"$FEAT_SP\" status" "$FEAT_SP")"
ok 'denied "$out"' 'earlier git -C main commit with later subshell and status is denied'
out="$(run_hook "cd \"$FEAT_SP\" && git commit -m \"\$(date)\"" "$MAIN_SP")"
ok '! denied "$out"' 'cd feature && git commit with $(date) from main stays allowed'

echo "=== Nits: pushd -- -dir and missing -C dirty-tree silence ==="
DASH_MAIN="$MAIN_SP/-dir"
git init -q -b main "$DASH_MAIN"
git -C "$DASH_MAIN" config user.email test@example.com
git -C "$DASH_MAIN" config user.name test
git -C "$DASH_MAIN" commit -q --allow-empty -m init
out="$(run_hook 'pushd -- -dir && git commit -m x' "$MAIN_SP")"
ok 'denied "$out"' 'pushd -- -dir resolves literal path on main'
rm -f "${TMPDIR:-/tmp}/claude-git-status-seen-selftest-p"
echo dirty > "$FEAT_SP/dirty.txt"
out="$(run_hook 'git -C /tmp/no_such_dir_15_xyz checkout -b b2' "$FEAT_SP")"
ok '! has_note "$out"' 'missing -C checkout does not emit dirty-tree note for session dir'
rm -f "$FEAT_SP/dirty.txt"

echo
echo "RESULT: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
