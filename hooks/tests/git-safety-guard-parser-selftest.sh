#!/usr/bin/env bash
# Companion regression self-test for Round 2 parser, wrapper, and jq findings (#15).
set -uo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOOK="${HOOK:-$(cd "$DIR/.." && pwd)/git-safety-guard.sh}"
SCRATCH="${TMPDIR:-/tmp}/git-safety-guard-parser-selftest-fixtures"

pass=0; fail=0
ok() { if eval "$1"; then echo "  PASS: $2"; pass=$((pass+1)); else echo "  FAIL: $2"; fail=$((fail+1)); fi; }

run_hook() {
  local cmd="$1" cwd="$2"
  ( cd "$cwd" && jq -n --arg cmd "$cmd" '{tool_input:{command:$cmd}, session_id:"parser-selftest"}' | "$HOOK" )
}
denied() { printf '%s' "$1" | jq -e '.hookSpecificOutput.permissionDecision == "deny"' >/dev/null 2>&1; }
denied_complex() {
  denied "$1" && printf '%s' "$1" | jq -re '.hookSpecificOutput.permissionDecisionReason' | grep -q 'Simplify the shell expression or run the git command separately'
}

MAIN_REPO="$SCRATCH/repo"
FEATURE_REPO="$SCRATCH/feature-repo"
rm -rf "$SCRATCH"
git init -q -b main "$MAIN_REPO"
git -C "$MAIN_REPO" config user.email t@example.com
git -C "$MAIN_REPO" config user.name t
git -C "$MAIN_REPO" commit -q --allow-empty -m init
git init -q -b work "$FEATURE_REPO"
git -C "$FEATURE_REPO" config user.email t@example.com
git -C "$FEATURE_REPO" config user.name t
git -C "$FEATURE_REPO" commit -q --allow-empty -m init

echo "=== Blocking 1: ANSI-C hex, octal, unicode, control, and out-of-range escapes ==="
for c in \
  'git $'\''\x63ommit'\'' --no-verify -m x' \
  'git $'\''\143ommit'\'' --no-verify -m x' \
  'git commit $'\''\x2d\x2dno-verify'\'' -m x' \
  'git $'\''\u0063ommit'\'' --no-verify -m x' \
  'git $'\''\U00000063ommit'\'' --no-verify -m x' \
  'echo $'\''\U12345678\uD800\cA\c\\\a\b\e\E\f\v\?'\'' && git commit --no-verify -m x'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied "$out"' "ANSI-C escape bypass blocked: $c"
done

out="$(run_hook 'git $'\''\x63ommit'\'' -m x' "$MAIN_REPO")"
ok 'denied "$out"' "ANSI-C hex commit on main is denied"
out="$(run_hook 'git commit -m $'\''\a\b\e\E\f\v\?\cA'\''' "$FEATURE_REPO")"
ok '! denied "$out"' "safe ANSI-C escapes in commit message on feature branch allowed"
echo "=== Blocking 2: nested backtick command substitutions ==="
for c in \
  "cd $MAIN_REPO && echo \`echo \\\`git commit -m x\\\`\`" \
  "cd $MAIN_REPO && echo \"\`echo \\\`git commit -m x\\\`\`\"" \
  "cd $MAIN_REPO && echo \`echo \\\`echo \\\\\\\`git commit -m x\\\\\\\`\\\`\`" \
  'echo "`echo \"hi\"`" && git commit --no-verify -m x'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied "$out"' "nested backtick blocked: $c"
done

out="$(run_hook 'echo "`echo \`echo ok\``" && git commit -m x' "$FEATURE_REPO")"
ok 'denied_complex "$out"' "nested backtick with git fails closed"
echo "=== Blocking 3: case/esac inside command and process substitutions ==="
for c in \
  'echo "$(case a in a) git commit --no-verify -m x;; esac)"' \
  'cat <(case a in a) git commit --no-verify -m x;; esac)' \
  'tee >(case a in a) git commit --no-verify -m x;; esac)' \
  'echo "$(case a in (a|b) git commit --no-verify -m x;; esac)"' \
  'echo "$(case a in @(a|b)) echo ok;& b) git commit --no-verify -m x;;& c) true;; esac)"' \
  'echo "$(case a in "a)") echo ok;; *) case b in b) git commit --no-verify -m x;; esac;; esac)"' \
  'echo "$(case a in a) echo $(echo ok); git commit --no-verify -m x; esac)"' \
  'echo "$(case a in (a) (true); git commit --no-verify -m x;; esac)"' \
  'echo "$(case a in esac; git commit --no-verify -m x)"' \
  "$(printf 'echo "$(case a in a) cat <<'\''EOF'\''\n)\nEOF\ngit commit --no-verify -m x;; esac)"')" \
  "$(printf 'echo "$(case a in a) echo "x" # )\ngit commit --no-verify -m x;; esac)"')"; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied "$out"' "case inside substitution blocked: $c"
done

out="$(run_hook 'echo "$(case a in a) echo ok;; esac)" && git commit -m x' "$FEATURE_REPO")"
ok 'denied_complex "$out"' "case inside substitution with git fails closed"
echo "=== Blocking 4: shell -c flags and env -P / -u / -iu / -C ==="
for c in \
  'bash -c -- "git commit --no-verify -m x"' \
  'bash -c -l "git commit --no-verify -m x"' \
  'bash -c -o errexit -- "git commit --no-verify -m x"' \
  'bash -lc "git commit --no-verify -m x"' \
  'bash -co errexit "git commit --no-verify -m x"' \
  'env -P /usr/bin git commit --no-verify -m x' \
  'env -P/usr/bin git commit --no-verify -m x' \
  'env -iu HOME git commit --no-verify -m x' \
  'env -uHOME git commit --no-verify -m x' \
  'env -P /usr/bin -S "git commit --no-verify -m x"' \
  "env -iC $MAIN_REPO git commit -m x"; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied "$out"' "wrapper bypass blocked: $c"
done

out="$(run_hook 'bash script.sh -c "git commit --no-verify -m x"' "$FEATURE_REPO")"
ok '! denied "$out"' "bash script.sh -c does not treat -c arg as script"
for c in 'bash -c' 'env -P' 'env -u'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok '! denied "$out"' "truncated wrapper flags do not crash: $c"
done
echo "=== Nit 1: jq fails closed on malformed JSON objects without array .commands ==="
STUB_PY="$SCRATCH/stub_py.sh"
for payload in '{}' '{"commands":null}' '{"commands":"bad"}' '[]'; do
  cat > "$STUB_PY" <<EOF
#!/usr/bin/env bash
printf '%s\n' '$payload'
EOF
  chmod +x "$STUB_PY"
  out="$(GIT_SAFETY_PYTHON="$STUB_PY" run_hook 'echo hi' "$FEATURE_REPO")"
  ok 'denied "$out"' "malformed parser payload fails closed: $payload"
done

echo "=== Round 3 B1: ANSI-C NUL truncation and post-quote concatenation ==="
for c in \
  'git commit $'\''--no-verify\x00junk'\'' -m x' \
  'git $'\''commit\x00junk'\'' --no-verify -m x' \
  'git $'\''commit\x0junk'\'' --no-verify -m x' \
  'git $'\''commit\0junk'\'' --no-verify -m x' \
  'git $'\''commit\00junk'\'' --no-verify -m x' \
  'git $'\''commit\000junk'\'' --no-verify -m x' \
  'git $'\''commit\400junk'\'' --no-verify -m x' \
  'git $'\''commit\u0000junk'\'' --no-verify -m x' \
  'git $'\''commit\U00000000junk'\'' --no-verify -m x' \
  'git $'\''commit\c@junk'\'' --no-verify -m x' \
  'git $'\''commit\c`junk'\'' --no-verify -m x' \
  'git $'\''com\x00'\''mit --no-verify -m x' \
  'git $'\''com\x00\'\''ignored'\''mit --no-verify -m x' \
  'git $'\''com\x00\\ignored'\''mit --no-verify -m x'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied "$out"' "ANSI-C NUL truncation blocked: $c"
done

out="$(run_hook 'git $'\''commit\^@junk'\'' --no-verify -m x' "$FEATURE_REPO")"
ok '! denied "$out"' "literal backslash-caret-at does not truncate at NUL"
out="$(run_hook 'git commit -m $'\''ok\x00--no-verify'\''' "$FEATURE_REPO")"
ok '! denied "$out"' "ANSI-C NUL inside commit message on feature branch allowed"
echo "=== Round 3 B2: case inside functions, time -p, and coproc substitutions ==="
for c in \
  'echo "$(f() { case a in a) git commit --no-verify -m x;; esac; }; f)"' \
  'cat <(f() { case a in a) git commit --no-verify -m x;; esac; }; f)' \
  'tee >(f() { case a in a) git commit --no-verify -m x;; esac; }; f)' \
  'echo "$(f() case a in a) git commit --no-verify -m x;; esac; f)"' \
  'echo "$(function f { case a in a) git commit --no-verify -m x;; esac; }; f)"' \
  'echo "$(function f() { case a in a) git commit --no-verify -m x;; esac; }; f)"' \
  'echo "$(function f case a in a) git commit --no-verify -m x;; esac; f)"' \
  'echo "$(time -p case a in a) git commit --no-verify -m x;; esac)"' \
  'echo "$(time -- case a in a) git commit --no-verify -m x;; esac)"' \
  'echo "$(! time -p case a in a) git commit --no-verify -m x;; esac)"' \
  'echo "$(coproc case a in a) git commit --no-verify -m x;; esac)"' \
  'echo "$(coproc MYNAME case a in a) git commit --no-verify -m x;; esac)"' \
  'echo "$(coproc MYNAME { case a in a) git commit --no-verify -m x;; esac; })"'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied "$out"' "case in function/time/coproc substitution blocked: $c"
done

for c in \
  'echo "$(echo case)" && git commit -m x' \
  'echo "$(case a in esac; echo ok)" && git commit -m x' \
  'echo "$(case a in "esac") echo ok;; esac)" && git commit -m x' \
  'echo "$(case a in (esac) echo ok;; esac)" && git commit -m x' \
  'echo "$(case a in a|esac) echo ok;; esac)" && git commit -m x' \
  'echo "$(x=(1 2); echo $((1+2)); ((1)))" && git commit -m x'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied_complex "$out"' "complex substitution with git fails closed: $c"
done

echo "=== Round 3 Nit 1: exec, command, builtin, nohup, and time flags ==="
for c in \
  'exec -c git commit --no-verify -m x' \
  'exec -l git commit --no-verify -m x' \
  'exec -a foo git commit --no-verify -m x' \
  'exec -afoo git commit --no-verify -m x' \
  'exec -cl git commit --no-verify -m x' \
  'exec -la foo git commit --no-verify -m x' \
  'exec -cla foo git commit --no-verify -m x' \
  'exec -- git commit --no-verify -m x' \
  'command -p git commit --no-verify -m x' \
  'command -- git commit --no-verify -m x' \
  'command -p -- git commit --no-verify -m x' \
  'builtin -- command -p git commit --no-verify -m x' \
  'nohup -- git commit --no-verify -m x' \
  'time -p git commit --no-verify -m x' \
  'time -- git commit --no-verify -m x'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied "$out"' "wrapper flag bypass blocked: $c"
done

for c in \
  'command -v git commit --no-verify -m x' 'command -V git commit --no-verify -m x' \
  'command -pv git commit --no-verify -m x' 'command -pV git commit --no-verify -m x' \
  'exec -a' 'exec -z git commit --no-verify -m x'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok '! denied "$out"' "non-executing lookup or invalid wrapper option allowed: $c"
done
echo "=== Round 4 B1: space before () and leading ( in case pattern ==="
for c in \
  'echo "$(f () { case a in a) git commit --no-verify -m x;; esac; }; f)"' \
  'cat <(f () { case a in a) git commit --no-verify -m x;; esac; }; f)' \
  'tee >(f () { case a in a) git commit --no-verify -m x;; esac; }; f)' \
  'echo "$(case a in (a) echo ok;; esac)" "x" && git commit --no-verify -m x' \
  'echo "$(case a in @(a|b)) echo ok;; esac)" "x" && git commit --no-verify -m x'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied "$out"' "empty extglob prefix bypass blocked: $c"
done

for c in \
  'echo "$(f () { case a in a) echo ok;; esac; }; f)" && git commit -m x' \
  'echo "$(case a in @(a|b)) echo ok;; esac)" && git commit -m x'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied_complex "$out"' "spaced function or extglob case with git fails closed: $c"
done

echo "=== Round 4 B2: for/select do without semicolon inside substitutions ==="
for c in \
  'echo "$(for x do case a in a) git commit --no-verify -m x;; esac; done)"' \
  'cat <(for x do case a in a) git commit --no-verify -m x;; esac; done)' \
  'tee >(for x do case a in a) git commit --no-verify -m x;; esac; done)' \
  'echo "$(for ((i=0; i<1; i++)) do case a in a) git commit --no-verify -m x;; esac; done)"' \
  'cat <(for ((i=0; i<1; i++)) do case a in a) git commit --no-verify -m x;; esac; done)' \
  'tee >(for ((i=0; i<1; i++)) do case a in a) git commit --no-verify -m x;; esac; done)' \
  'echo "$(select x do case a in a) git commit --no-verify -m x;; esac; done)"' \
  'cat <(select x do case a in a) git commit --no-verify -m x;; esac; done)' \
  'tee >(select x do case a in a) git commit --no-verify -m x;; esac; done)' \
  'echo "$(for (( (i=0); i<1; i++ )) do case a in a) git commit --no-verify -m x;; esac; done)"' \
  'echo "$(for x in do; do case a in a) git commit --no-verify -m x;; esac; done)"' \
  'echo "$(for x "do" case a in a) echo ok)" "x" && git commit --no-verify -m x'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied "$out"' "for/select do substitution blocked: $c"
done

for c in \
  'echo "$(for x do echo ok; done)" && git commit -m x' \
  'echo "$(for x in do; do echo ok; done)" && git commit -m x'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied_complex "$out"' "for-do substitution with git fails closed: $c"
done
echo "=== Round 4 B3: ANSI-C \\c\\' escape keeps quote open ==="
for c in \
  'git $'\''com\x00\c\'\''ignored'\''mit --no-verify -m x' \
  'echo $'\''a\c\'\'''\'' && git commit --no-verify -m x' \
  'echo $'\''a\c\\'\'' && git commit --no-verify -m x' \
  'echo $'\''a\c\\\'\'''\'' && git commit --no-verify -m x'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied "$out"' "ANSI-C \\c\\' escape blocked: $c"
done

for c in \
  'echo $'\''a\c\'\'''\'' && git commit -m x' \
  'echo $'\''a\c\\\'\'''\'' && git commit -m x'; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok '! denied "$out"' "safe ANSI-C \\c\\' allowed: $c"
done
echo "=== Fail-closed pivot: arithmetic, procsub, param, obfuscated git, heredoc, benign ==="
for c in \
  'echo "$(for (( case = 0; case < 1; case++ )) do echo ok; done)" "x" && git commit --no-verify -m x' \
  'echo "$(for (( case=0; case<1; case++ )) do echo ok; done)" "x" && git commit --no-verify -m x' \
  'echo "$( (( case = 0 )) )" "x" && git commit --no-verify -m x' \
  'echo "$(echo $(( case = 0 )))" "x" && git commit --no-verify -m x' \
  'echo "$(for ((i=0; i<1; i++)) { case a in a) git commit --no-verify -m x;; esac; })"' \
  'cat <(for ((i=0; i<1; i++)) { case a in a) git commit --no-verify -m x;; esac; })' \
  'tee >(for ((i=0; i<1; i++)) { case a in a) git commit --no-verify -m x;; esac; })' \
  'for ((i=0; i<1; i++)) { git commit --no-verify -m x; }' \
  '(( $(git commit --no-verify -m x) ))' \
  'echo "$(echo ${x#*)})" && git commit --no-verify -m x' \
  'echo "$(echo "${x#*)}")" && git commit --no-verify -m x' \
  'echo "$(for ((i=0;i<1;i++)) { true; })" && g"i"t commit --no-verify -m x' \
  'echo "$(for ((i=0;i<1;i++)) { true; })" && g\it commit --no-verify -m x' \
  'echo "$(for ((i=0;i<1;i++)) { true; })" && $'\''\x67\x69\x74'\'' commit --no-verify -m x' \
  'echo "$(echo $'\''a\c\'\'''\'')" && git commit --no-verify -m x' \
  'echo "unterminated && git commit --no-verify -m x' \
  'echo $'\''unterminated && git commit --no-verify -m x' \
  'echo "$(unterminated && git commit --no-verify -m x' \
  'echo `unterminated && git commit --no-verify -m x' \
  "$(printf 'echo "$(cat <<EOF\n$(git commit --no-verify -m x)\nEOF\n)"')" \
  "$(printf 'echo "$(cat <<EOF\nhi\nEOF)" && git commit --no-verify -m x')"; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied_complex "$out"' "fail-closed complex syntax blocked: $c"
done
for c in \
  "$(printf 'echo "$(cat <<EOF\nhi\nEOF\ngit commit --no-verify -m x)"')" \
  "$(printf 'echo "$(cat <<EOF\n)\nEOF\ngit commit --no-verify -m x)"')"; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok 'denied "$out"' "heredoc in subshell trailing git blocked: $c"
done
for c in \
  'git commit -m "fix ((x))"' 'git commit -m "fix case and ((x))"' 'git add case' 'git checkout for' \
  'git commit -m "$(date)"' 'echo "$(git rev-parse HEAD)"' 'for ((i=0; i<3; i++)); do echo "$i"; done' \
  'case "$x" in a) echo 1;; esac' 'echo $'\''a\nb'\''' 'echo $((1+2))' \
  'echo "$(for ((i=0; i<2; i++)); do echo $i; done)"' \
  "$(printf "cat <<'EOF'\n\$(for ((...)))\ngit commit --no-verify\nEOF")"; do
  out="$(run_hook "$c" "$FEATURE_REPO")"
  ok '! denied "$out"' "normal git or benign non-git allowed: $c"
done
echo
echo "PARSER SELFTEST RESULT: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
