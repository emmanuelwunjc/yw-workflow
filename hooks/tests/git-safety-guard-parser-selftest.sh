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
ok '! denied "$out"' "safe nested backticks on feature branch allowed"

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
ok '! denied "$out"' "safe case inside substitution on feature branch allowed"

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

echo
echo "PARSER SELFTEST RESULT: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
