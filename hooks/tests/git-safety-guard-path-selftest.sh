#!/usr/bin/env bash
# Companion path-helper self-tests for hooks/git-safety-guard.sh and hooks/git_safety_path.py.
# Two layers: end-to-end calls run the real hook (decisions, notes, the shell
# fallback floor, aliases), then one Python process checks the parser's exact
# output for the command matrix.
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
    ( cd "$cwd" && jq -n --arg c "$cmd" --arg d "$ev_cwd" '{tool_name:"Bash",cwd:$d,tool_input:{command:$c},session_id:"selftest-p"}' | HOME="$HOME_DIR" USERPROFILE="$HOME_DIR" "$HOOK" )
  else
    ( cd "$cwd" && jq -n --arg c "$cmd" '{tool_name:"Bash",tool_input:{command:$c},session_id:"selftest-p"}' | HOME="$HOME_DIR" USERPROFILE="$HOME_DIR" "$HOOK" )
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
  r="${r_br%:*}"; br="${r_br##*:}"
  git init -q -b "$br" "$r"
  git -C "$r" config user.email test@example.com
  git -C "$r" config user.name test
  git -C "$r" commit -q --allow-empty -m init
done
git -C "$MAIN_SP" worktree add -q "$WT_DIR" -b feat/wt

echo "=== deny, allow, fail closed, event cwd ==="
out="$(run_hook "cd \"$MAIN_SP\" && git commit -m x" "$FEAT_SP")"
ok 'denied "$out"' 'double-quoted cd with spaces to main is denied'
out="$(run_hook "git -C \"$WT_DIR\" commit -m x" "$MAIN_SP")"
ok '! denied "$out"' 'quoted git -C to feature worktree from main is allowed'
out="$(run_hook 'cd "$DIR" && git commit -m x' "$FEAT_SP")"
ok 'denied "$out" && deny_hint "$out"' 'fail closed with hint: dynamic cd before commit'
out="$(run_hook "git -C $MAIN_HOME commit -m x && git -C $WT_DIR commit -m y" "$FEAT_SP")"
ok 'denied "$out"' 'compound command checks all resolved git directories'
nv='--no-verify'
# Newlines, tabs, quotes and $() must reach the hook intact.
hd_after=$'cat <<-\'EOF\'\n\tit\'s "$(x)" git -C '"$FEAT_SP"$' commit -m x\n\tEOF\ngit commit -m y'
out="$(run_hook "$hd_after" "$MAIN_SP")"
ok 'denied "$out"' 'git commit after heredoc on main is denied'
out="$(run_hook 'git commit -m x' "$FEAT_SP" "$MAIN_SP")"
ok 'denied "$out"' 'event cwd on main overrides process cwd on feature'
out="$(run_hook 'git commit -m x' "$MAIN_SP" "$FEAT_SP")"
ok '! denied "$out"' 'event cwd on feature overrides process cwd on main'

echo "=== aliases behind global flags ==="
git -C "$FEAT_SP" config alias.cm "commit $nv"
git -C "$FEAT_SP" config alias.hp "-c core.hooksPath=/dev/null commit"
out="$(run_hook 'git -c user.name=x cm -m x' "$FEAT_SP")"
ok 'denied "$out"' 'alias to --no-verify behind git -c is denied'
out="$(run_hook 'git hp -m x' "$FEAT_SP")"
ok 'denied "$out"' 'alias that sets core.hooksPath is denied'

echo "=== #16: dirty second repo note ==="
rm -f "${TMPDIR:-/tmp}/claude-git-status-seen-selftest-p"
echo dirty > "$FEAT_SP/dirty.txt"
out="$(run_hook "cd \"$FEAT_SP\" && git switch -c feat/z" "$MAIN_SP")"
ok 'has_note "$out"' 'dirty second repo reached via cd emits dirty-tree note'
out="$(run_hook 'git -C /tmp/no_such_dir_15_xyz checkout -b b2' "$FEAT_SP")"
ok '! has_note "$out"' 'missing -C checkout does not emit dirty-tree note for session dir'
rm -f "$FEAT_SP/dirty.txt"; echo dirty > "$MAIN_SP/dirty.txt"
out="$(run_hook "cd \"$FEAT_SP\" && git switch -c feat/w" "$MAIN_SP")"
ok '! has_note "$out"' 'clean second repo with dirty session dir is silent'
rm -f "$MAIN_SP/dirty.txt"

echo "=== shell fallback floor ==="
out="$(run_hook "bash -c \"git -C $MAIN_HOME commit -m x\"" "$FEAT_SP")"
ok 'denied "$out"' 'bash -c fallback preserves origin/main guard floor'
out="$(run_hook "eval \"git commit $nv -m x\"" "$FEAT_SP")"
ok 'denied "$out"' 'eval fallback preserves --no-verify guard floor'
out="$(run_hook 'echo "$(git commit -m x)"' "$MAIN_SP")"
ok 'denied "$out"' 'command substitution fallback preserves main guard floor'
for c in 'sudo git commit -m x' 'echo x | xargs git commit -m x'; do
  out="$(run_hook "$c" "$MAIN_SP")"
  ok 'denied "$out"' "wrapper before git on main is denied: $c"
done
out="$(run_hook "cd \"$MAIN_SP\" && eval \"git commit -m x\"" "$FEAT_SP")"
ok 'denied "$out"' 'cd main && eval git commit is denied'
out="$(run_hook 'cd ~/on-main && bash -c "git commit -m x"' "$FEAT_SP")"
ok 'denied "$out"' 'cd ~/on-main && bash -c git commit is denied'
out="$(run_hook "git -C \"$MAIN_SP\" commit -m x && echo \"\$(true)\" && git -C \"$FEAT_SP\" status" "$FEAT_SP")"
ok 'denied "$out"' 'earlier git -C main commit with later subshell and status is denied'
out="$(run_hook "cd \"$FEAT_SP\" && git commit -m \"\$(date)\"" "$MAIN_SP")"
ok '! denied "$out"' 'cd feature && git commit with $(date) from main stays allowed'

echo "=== #560: a shell that reads git text from a here-string or a pipe ==="
# expect <deny|allow> <cwd> <command>...
expect() {
  local want="$1" cwd="$2" c got; shift 2
  for c in "$@"; do
    out="$(run_hook "$c" "$cwd")"
    got=allow; denied "$out" && got=deny
    ok '[ "$got" = "$want" ]' "$want: $c"
  done
}
for s in bash sh zsh dash ksh; do
  expect deny "$MAIN_SP" "$s <<< \"git commit -m x\""
done
expect deny "$MAIN_SP" 'echo "git commit -m x" | bash' 'echo "git commit -m x" |& bash -s' \
  $'echo "git commit -m x" |\nbash' 'bash -eo pipefail <<< "git commit -m x"'
expect allow "$MAIN_SP" 'bash x.sh <<< "git commit -m x"' 'echo "git commit" | bash x.sh' \
  'echo "git commit" | grep commit' 'cat <<< "git commit -m x"' 'grep foo <<< "git commit"' \
  'bash <<< "echo hi"; git status'
expect deny "$FEAT_SP" "bash <<< \"git commit $nv -m x\""

echo "=== #560: hooks.json starts the guard for a shell ==="
# The one filter matches each command whose text holds git, so also a shell that reads git text.
ok 'jq -e '\''[.hooks.PreToolUse[] | select(.matcher == "Bash") | .hooks[] | select(.command | endswith("/git-safety-guard.sh")) | .if] == ["Bash(*git*)"]'\'' "$DIR/../hooks.json" >/dev/null' \
  "hooks.json runs the guard if Bash(*git*)"

echo "=== #560: git commit -n is --no-verify ==="
expect deny "$FEAT_SP" 'git commit -n -m x' 'git commit -nm x' 'git commit -an -m x' \
  "git -C \"$WT_DIR\" commit -n -m x" \
  'git commit -m x -n' 'git commit -S -n -m x'
expect allow "$FEAT_SP" 'git commit -m "-n"' 'git commit -mn' 'git commit -m x -- -n' \
  'git commit --author "-n <n@example.com>" -m x' 'git log -n 1' 'git push -n'

DASH_MAIN="$MAIN_SP/-dir"
git init -q -b main "$DASH_MAIN"

echo "=== parser matrix (one Python process) ==="
batch="$(HOME="$HOME_DIR" USERPROFILE="$HOME_DIR" MAIN_SP="$MAIN_SP" FEAT_SP="$FEAT_SP" MAIN_HOME="$MAIN_HOME" \
  PARENT_DIR="$PARENT_DIR" CHILD_MAIN="$CHILD_MAIN" WT_DIR="$WT_DIR" DASH_MAIN="$DASH_MAIN" \
  PYTHONDONTWRITEBYTECODE=1 "${GIT_SAFETY_PYTHON:-python3}" - "$(dirname "$HOOK")" <<'PY'
import os, sys
sys.stdout.reconfigure(newline="\n")
sys.path.insert(0, sys.argv[1])
from git_safety_path import analyze_command

W = os.environ["WT_DIR"]  # as typed: it goes into commands unquoted
M, F, H, P, C, WT, DASH = (os.path.normpath(os.environ[k]) for k in (
    "MAIN_SP", "FEAT_SP", "MAIN_HOME", "PARENT_DIR", "CHILD_MAIN", "WT_DIR", "DASH_MAIN"))
MISSING = "/tmp/no_such_dir_15_xyz"
NV = "--no-verify"
total = [0, 0]


def check(name, good, got):
    total[0 if good else 1] += 1
    print(f"  PASS: {name}" if good else f"  FAIL: {name}: {got}")


def denies(name, cmd, cwd=F):
    got = analyze_command(cmd, cwd)
    check(name, got["action"] == "deny" and "git -C <literal path>" in got["reason"], got)


def parsed(name, cmd, cwd, *want, keeps=""):
    """want: one (subcommand, directory) per git invocation, in order."""
    got = analyze_command(cmd, cwd)
    seen = [(c["subcmd"], c["dirs"]) for c in got.get("commands", [])]
    good = got["action"] == "parsed" and seen == [(s, [d] if d else []) for s, d in want]
    check(name, good and all(keeps in c["norm_cmd"] for c in got["commands"]), got)


def falls_back(name, cmd, cwd, *dirs):
    got = analyze_command(cmd, cwd)
    check(name, got["action"] == "fallback" and got["fallback_dirs"] == list(dirs), got)


# #15: quoted cd, spaces, ~, pushd
parsed("single-quoted cd with spaces", f"cd '{M}' && git commit -m x", F, ("commit", M))
parsed("cd ~/on-main", "cd ~/on-main && git commit -m x", F, ("commit", H))
parsed("cd -- to main", f"cd -- '{M}' && git commit -m x", F, ("commit", M))
parsed("pushd to main", f'pushd "{M}" && git commit -m x', F, ("commit", M))
parsed("pushd -n skips cwd update", f'pushd -n "{M}" && git commit -m x', F, ("commit", F))
parsed("pushd + popd returns to main", f'pushd "{F}" && popd && git commit -m x', M, ("commit", M))
parsed("pushd -- -dir resolves literal path", "pushd -- -dir && git commit -m x", M, ("commit", DASH))

# #15 / #74: dynamic, missing, or unreadable targets fail closed
for bad in ('cd "$DIR" && git push origin feat/x', "cd - && git commit -m x",
            "pushd +1 && git commit -m x", "cd $(pwd) && git commit -m x",
            "cd `pwd` && git commit -m x", f"cd {MISSING} && git commit -m x",
            'git -C "$DIR" commit -m x', f"git -C {MISSING} commit -m x",
            f"git -C {MISSING} push origin feat/x", 'git commit -m "unterminated quote'):
    denies(f"fail closed with hint: {bad}", bad)
parsed("dynamic cd before git status is allowed", 'cd "$DIR" && git status', F, ("status", None))

# #27 / #69: git -C quoted, attached, chained, make -C, -m -C main
parsed("attached quoted git -C to worktree", f'git -C"{W}" commit -m x', M, ("commit", WT))
parsed("quoted git -C to main from worktree", f'git -C "{M}" commit -m x', W, ("commit", M))
parsed("git -C ~/on-main", "git -C ~/on-main commit -m x", F, ("commit", H))
parsed("last absolute git -C overrides cd", f'cd "{M}" && git -C "{F}" commit -m x', M, ("commit", F))
parsed("git -C main overrides cd feature", f'cd "{F}" && git -C "{M}" commit -m x', F, ("commit", M))
parsed("sequential git -C uses last target", f'git -C "{M}" -C "{F}" commit -m x', M, ("commit", F))
parsed("relative second -C resolves from first", f'git -C "{P}" -C child-main commit -m x', F, ("commit", C))
parsed("make -C does not redirect git", f'make -C "{M}" && git commit -m x', F, ("commit", F))
parsed("commit message mentioning -C main", 'git commit -m "mentions -C main"', F, ("commit", F))

# #69 / #74: heredocs and quoted strings in non-git commands
parsed("echo quoted git command is ignored", f"echo \"git -C '{M}' commit -m x\"", F)
parsed("python3 -c quoted git command is ignored", f"python3 -c 'cd \"{M}\" && git commit -m x'", F)
parsed("jq probe command is ignored", "jq -n --arg c 'git -C /main commit -m x' '{c:$c}'", F)
parsed("complete quoted heredoc body is ignored", f"cat <<'EOF'\ngit -C {M} commit -m x\nEOF", F)
parsed("tab-stripped heredoc body is ignored", "cat <<-'EOF'\n\tgit -C /main commit -m x\n\tEOF", F)
denies("unterminated heredoc with git fails closed", "cat <<'EOF'\ngit -C /main commit -m x")

# Operators, subshells, conditionals
parsed("quoted semicolon does not split", f"echo ';' && cd \"{M}\" && git commit -m x", F, ("commit", M))
parsed("quoted && does not mask commit", "echo '&&' && git commit -m x", M, ("commit", M))
parsed("subshell cd does not leak", f"(true; cd {W} && git status) && git commit -m x", M,
       ("status", WT), ("commit", M))


def reaches_main(name, cmd):
    got = analyze_command(cmd, M)
    seen = [c["dirs"] for c in got.get("commands", [])]
    check(name, got["action"] == "parsed" and len(seen) == 1 and M in seen[0], got)


reaches_main("pipeline cd does not leak", f"cd {W} | git commit -m x")
reaches_main("conditional if cd does not mask main", f"if true; then true; cd {W}; fi; git commit -m x")
reaches_main("conditional && ; cd does not mask main", f"test -d {W} && cd {W}; git commit -m x")

# Blocking 1: fd redirections and process substitutions
for c in ("2>/dev/null git commit -m x", "1>>/tmp/log_15 git commit -m x",
          "&>/dev/null git commit -m x", "2>&- git commit -m x"):
    parsed(f"fd redir before git: {c}", c, M, ("commit", M))
for op in ("<", ">"):
    parsed(f"process substitution {op}(git -C main commit)", f'cat {op}(git -C "{M}" commit -m x)', F,
           ("commit", M))
parsed("process substitution cd does not leak", f'cat <(cd "{M}" && git status) && git commit -m x', F,
       ("status", M), ("commit", F))
parsed("2>&1 before git --no-verify is kept", f"2>&1 git commit {NV} -m x", F, ("commit", F), keeps=NV)
parsed("quoted 2>1 is preserved", 'echo "2>1" && git commit -m x', F, ("commit", F))

# Blocking 2: wrapper options and safety floor
for c in ("command -p git commit -m x", "exec -a g git commit -m x", "time -p git commit -m x",
          "env -u HOME git commit -m x", "nice -n 5 git commit -m x"):
    parsed(f"wrapper before git: {c}", c, M, ("commit", M))
for c in ("env -S git commit -m x", "sudo git commit -m x", "timeout 5 git commit -m x",
          "echo x | xargs git commit -m x"):
    falls_back(f"wrapper falls back to the session dir: {c}", c, M, M)
parsed("command -p git --no-verify is kept", f"command -p git commit {NV} -m x", F, ("commit", F),
       keeps=NV)
parsed("attached env -C main", f'env -C"{M}" git commit -m x', F, ("commit", M))
parsed("env --chdir=main", f'env --chdir="{M}" git commit -m x', F, ("commit", M))
parsed("env -C feature from main", f'env -C "{F}" git commit -m x', M, ("commit", F))


falls_back("pushd main && bash -c keeps main", f'pushd "{M}" && bash -c "git commit -m x"', F, M)


# Blocking 3: || after a succeeding cd must keep main in play
def keeps_main(name, cmd):
    got = analyze_command(cmd, F)
    dirs = [d for c in got.get("commands", []) for d in c["dirs"]]
    check(name, got["action"] == "parsed" and M in dirs, got)


keeps_main("cd main || cd feat; git commit", f'cd "{M}" || cd "{F}"; git commit -m x')
keeps_main("cd main || cd feat && git commit", f'cd "{M}" || cd "{F}" && git commit -m x')
keeps_main("cd main && true || cd feat; git commit", f'cd "{M}" && true || cd "{F}"; git commit -m x')
parsed("cd feature && git commit from main", f'cd "{F}" && git commit -m x', M, ("commit", F))

print(f"BATCH {total[0]} {total[1]}")
PY
)"
printf '%s\n' "$batch" | grep -v '^BATCH '
# No summary line means the batch crashed, which must fail the run.
if [[ "$batch" =~ BATCH\ ([0-9]+)\ ([0-9]+)$ ]]; then
  pass=$((pass+BASH_REMATCH[1])); fail=$((fail+BASH_REMATCH[2]))
else
  echo "  FAIL: parser matrix did not finish"; fail=$((fail+1))
fi

echo
echo "RESULT: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
