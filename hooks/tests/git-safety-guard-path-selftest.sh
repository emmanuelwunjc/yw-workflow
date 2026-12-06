#!/usr/bin/env bash
# Companion path-helper self-tests for hooks/git-safety-guard.sh and hooks/git_safety_path.py.
set -uo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOOK="${HOOK:-$(cd "$DIR/.." && pwd)/git-safety-guard.sh}"
SCRATCH="${TMPDIR:-/tmp}/git-safety-guard-path-fixtures"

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

rm -rf "$SCRATCH"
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
out="$(run_hook "(cd \"$FEAT_SP\" && git status) && git commit -m x" "$MAIN_SP")"
ok 'denied "$out"' 'subshell cd to feature does not leak to outer main'
out="$(run_hook "cd \"$FEAT_SP\" | git commit -m x" "$MAIN_SP")"
ok 'denied "$out"' 'pipeline cd to feature does not leak to git commit'
out="$(run_hook "if true; then cd \"$FEAT_SP\"; fi; git commit -m x" "$MAIN_SP")"
ok 'denied "$out"' 'conditional if cd to feature does not mask main'
out="$(run_hook "test -d \"$FEAT_SP\" && cd \"$FEAT_SP\"; git commit -m x" "$MAIN_SP")"
ok 'denied "$out"' 'conditional && ; cd to feature does not mask main'
out="$(run_hook "git -C \"$MAIN_SP\" commit -m x && git -C \"$FEAT_SP\" commit -m y" "$FEAT_SP")"
ok 'denied "$out"' 'compound command checks all resolved git directories'
out="$(run_hook "bash -c \"git -C $MAIN_HOME commit -m x\"" "$FEAT_SP")"
ok 'denied "$out"' 'bash -c fallback preserves origin/main guard floor'
nv='--no-verify'
out="$(run_hook "eval \"git commit $nv -m x\"" "$FEAT_SP")"
ok 'denied "$out"' 'eval fallback preserves --no-verify guard floor'
out="$(run_hook 'echo "$(git commit -m x)"' "$MAIN_SP")"
ok 'denied "$out"' 'command substitution fallback preserves main guard floor'

rm -rf "$SCRATCH"
echo
echo "RESULT: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
