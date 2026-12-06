#!/usr/bin/env bash
# Round 7 regression self-test for git-safety-guard parser findings (#15).
set -uo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOOK="${HOOK:-$(cd "$DIR/.." && pwd)/git-safety-guard.sh}"
SCRATCH="${TMPDIR:-/tmp}/git-safety-guard-r7-selftest-fixtures"

pass=0; fail=0
ok() { if eval "$1"; then echo "  PASS: $2"; pass=$((pass+1)); else echo "  FAIL: $2"; fail=$((fail+1)); fi; }

run_hook() {
  local cmd="$1" cwd="$2"
  ( cd "$cwd" && jq -n --arg cmd "$cmd" '{tool_input:{command:$cmd}, session_id:"r7-selftest"}' | "$HOOK" )
}
run_hook_home() {
  local cmd="$1" cwd="$2" home_dir="$3"
  ( cd "$cwd" && export HOME="$home_dir" && jq -n --arg cmd "$cmd" '{tool_input:{command:$cmd}, session_id:"r7-selftest"}' | "$HOOK" )
}
denied() { printf '%s' "$1" | jq -e '.hookSpecificOutput.permissionDecision == "deny"' >/dev/null 2>&1; }
denied_complex() {
  denied "$1" && printf '%s' "$1" | jq -re '.hookSpecificOutput.permissionDecisionReason' | grep -q 'Simplify the shell expression or run the git command separately'
}

MAIN_REPO="$SCRATCH/repo"
FEATURE_REPO="$SCRATCH/feature-repo"
HOME_DIR="$SCRATCH/home"
rm -rf "$SCRATCH"
mkdir -p "$HOME_DIR"
git init -q -b main "$MAIN_REPO"
git -C "$MAIN_REPO" config user.email t@example.com
git -C "$MAIN_REPO" config user.name t
git -C "$MAIN_REPO" commit -q --allow-empty -m init
git init -q -b work "$FEATURE_REPO"
git -C "$FEATURE_REPO" config user.email t@example.com
git -C "$FEATURE_REPO" config user.name t
git -C "$FEATURE_REPO" commit -q --allow-empty -m init
git init -q -b work "$HOME_DIR/on-feat"
git -C "$HOME_DIR/on-feat" config user.email t@example.com
git -C "$HOME_DIR/on-feat" config user.name t
git -C "$HOME_DIR/on-feat" commit -q --allow-empty -m init

echo "=== R7 B1: trailing # right after substitutions does not strip rest of line ==="
for c in \
  'echo $(true)# && git commit --no-verify -m x' \
  'echo <(true)#; git commit --no-verify -m x' \
  'echo >(true)#; git commit --no-verify -m x' \
  'echo `true`# && git commit --no-verify -m x' \
  'echo ${HOME}# && git commit --no-verify -m x' \
  'echo $(echo $(true)#) && git commit --no-verify -m x'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied "$out"' "R7 B1 feature block: $c"
done
out="$(run_hook 'echo $(true)#; git commit -m x' "$MAIN_REPO")"
ok 'denied "$out"' "R7 B1 main block: echo \$(true)#; git commit -m x"

echo "=== R7 B2: obfuscated git inside double-quoted substitutions and backticks ==="
for c in \
  'echo "$( ((1)) && g'\''i'\''t commit --no-verify -m x )"' \
  'echo "$( ((1)) && g\it commit --no-verify -m x )"' \
  'for ((i=0;i<1;i++)) { echo "$(g'\''i'\''t commit --no-verify -m x)"; }' \
  "$(printf 'cat <<EOF\n"$(g'\''i'\''t commit --no-verify -m x)"\nEOF')" \
  'echo `\$'\''\x67\x69\x74'\'' commit --no-verify -m x`' \
  'echo "`$'\''\x67\x69\x74'\'' commit --no-verify -m x`"' \
  'echo "$(echo ${x:-$'\''\x67\x69\x74'\''} commit --no-verify -m x)"' \
  'echo "$(echo `\$'\''\x67\x69\x74'\'' commit --no-verify -m x`)"'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied_complex "$out"' "R7 B2 obfuscated sub/backtick blocked: $c"
done

echo "=== R7 B3: unquoted heredoc backslash-newline continuations ==="
hd_split="$(printf 'cat <<EOF\n$\\\n(git commit --no-verify -m x)\nEOF')"
hd_split_git="$(printf 'cat <<EOF\n$\\\n(g\\\nit commit --no-verify -m x)\nEOF')"
hd_even_slash="$(printf 'cat <<EOF\n$\\\\\n(git commit --no-verify -m x)\nEOF')"
out="$(run_hook "$hd_split" "$FEATURE_REPO")"
ok 'denied_complex "$out"' "R7 B3 split \$( in unquoted heredoc blocked"
out="$(run_hook "$hd_split_git" "$FEATURE_REPO")"
ok 'denied_complex "$out"' "R7 B3 split \$( and g\\<nl>it in unquoted heredoc blocked"
out="$(run_hook "$hd_even_slash" "$FEATURE_REPO")"
ok '! denied "$out"' "R7 B3 even backslashes before newline stay literal in heredoc"

echo "=== R7 B4: 5-level nested substitutions fail closed on git ==="
for c in \
  'echo "$(echo "$(echo "$(echo "$(echo "$(git commit --no-verify -m x)")")")")"' \
  'echo "$(echo "$(echo "$(echo "$(echo "$(g'\''i'\''t commit --no-verify -m x)")")")")"'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied_complex "$out"' "R7 B4 5-level nesting blocked: $c"
done
out="$(run_hook 'echo "$(echo "$(echo "$(echo "$(echo "$(date)")")")")"' "$FEATURE_REPO")"
ok '! denied "$out"' "R7 B4 benign 5-level nesting allowed"

echo "=== R7 B5: single-line function bodies and function cd isolation ==="
out="$(run_hook 'function f { git commit --no-verify -m x; }; f' "$FEATURE_REPO")"
ok 'denied "$out"' "R7 B5 function f { git commit --no-verify; } blocked"
out="$(run_hook 'function f { git commit -m x; }; f' "$MAIN_REPO")"
ok 'denied "$out"' "R7 B5 function f { git commit; } on main blocked"
out="$(run_hook 'function f() { git commit --no-verify -m x; }; f' "$FEATURE_REPO")"
ok 'denied "$out"' "R7 B5 function f() { git commit --no-verify; } blocked"
out="$(run_hook "function f { cd \"$FEATURE_REPO\"; }; git commit -m x" "$MAIN_REPO")"
ok 'denied "$out"' "R7 B5 function f { cd feat; } does not update outer cwd on main"
out="$(run_hook "f() { cd \"$FEATURE_REPO\"; }; git commit -m x" "$MAIN_REPO")"
ok 'denied "$out"' "R7 B5 f() { cd feat; } does not update outer cwd on main"
out="$(run_hook "function f { cd \"$MAIN_REPO\"; }; f; git commit -m x" "$FEATURE_REPO")"
ok 'denied "$out"' "R7 B5 function f { cd main; }; f; git commit invalidated from feature"

echo "=== R7 B6: conditional cd inside control flow, &&, ||, and pipelines ==="
for c in \
  "if false; then cd \"$FEATURE_REPO\"; fi; git commit -m x" \
  "if true; then echo ok; else cd \"$FEATURE_REPO\"; fi; git commit -m x" \
  "if true; then echo ok; elif false; then cd \"$FEATURE_REPO\"; fi; git commit -m x" \
  "while false; do cd \"$FEATURE_REPO\"; done; git commit -m x" \
  "until true; do cd \"$FEATURE_REPO\"; done; git commit -m x" \
  "for x in 1; do cd \"$FEATURE_REPO\"; done; git commit -m x" \
  "select x in 1; do cd \"$FEATURE_REPO\"; done; git commit -m x" \
  "case a in b) cd \"$FEATURE_REPO\";; esac; git commit -m x" \
  "false && cd \"$FEATURE_REPO\"; git commit -m x" \
  "false && cd \"$FEATURE_REPO\" || git commit -m x" \
  "true || cd \"$FEATURE_REPO\"; git commit -m x" \
  "true || cd \"$FEATURE_REPO\" && git commit -m x" \
  "echo ok | cd \"$FEATURE_REPO\"; git commit -m x" \
  "cd \"$FEATURE_REPO\" | cat; git commit -m x" \
  "cd \"$FEATURE_REPO\" || true; git commit -m x"; do
  out="$(run_hook "$c" "$MAIN_REPO")"
  ok 'denied "$out"' "R7 B6 conditional cd blocked from main: $c"
done

out="$(run_hook "cd \"$FEATURE_REPO\" && git commit -m x" "$MAIN_REPO")"
ok '! denied "$out"' "R7 B6 unconditional cd feat && git commit allowed from main"
out="$(run_hook_home 'cd ~/on-feat && git commit -m x' "$MAIN_REPO" "$HOME_DIR")"
ok '! denied "$out"' "R7 B6 unconditional cd ~/on-feat && git commit allowed from main"

echo "=== R7 Nit 1 + 19 safe commands: zero false blocks ==="
safe_msg_hd="$(printf 'git commit -m "$(cat <<'\''EOF'\''\nhello\nEOF\n)"')"
safe_top_hd="$(printf "cat <<'EOF'\ngit commit --no-verify\nEOF")"
for c in \
  "$safe_msg_hd" \
  'git add case' \
  'git checkout for' \
  'git commit -m "fix case and ((x))"' \
  'git commit -m "$(date)"' \
  "cd \"$FEATURE_REPO\" && git status" \
  "pushd \"$FEATURE_REPO\" && git status" \
  "git -C \"$FEATURE_REPO\" status" \
  "$safe_top_hd" \
  'for ((i=0; i<2; i++)); do echo "$i"; done' \
  'for ((i=0; i<1; i++)) { echo "$i"; }' \
  'case "$x" in a) echo 1;; esac' \
  'echo $'\''a\nb'\''' \
  'echo $((1+2))' \
  'select x in a b; do echo "$x"; break; done' \
  'coproc { echo hi; }' \
  'function f { echo hi; }; f' \
  'echo "$(for ((i=0; i<2; i++)); do echo $i; done)"'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok '! denied "$out"' "safe command allowed: $c"
done
out="$(run_hook_home 'cd ~/on-feat && git status' "$MAIN_REPO" "$HOME_DIR")"
ok '! denied "$out"' "safe tilde cd to on-feat from main allowed"

echo
echo "R7 SELFTEST RESULT: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
