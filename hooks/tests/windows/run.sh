#!/usr/bin/env bash
# Run the hook self-tests on Windows, under Git Bash. Usage, from the repo root:
#   hooks/tests/windows/run.sh [test file ...]
#
# Each test gets a throwaway user profile, and the real gh, orca, agy and gcloud
# leave PATH, so no test can reach your settings or your accounts.
# See "Windows" in docs/HOOKS.md.
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$here/../../.." || exit 1
tests=("$@")
[ "${#tests[@]}" -gt 0 ] || tests=(hooks/tests/*-selftest.*)

clean_path=""
IFS=: read -r -a folders <<< "$PATH"
for folder in "${folders[@]}"; do
  real=0
  for program in gh orca agy gcloud; do
    for suffix in .exe .cmd ""; do
      [ -f "$folder/$program$suffix" ] && real=1
    done
  done
  [ "$real" -eq 0 ] && clean_path="${clean_path:+$clean_path:}$folder"
done

scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
passed=0 failed=0 skipped=0
for test in "${tests[@]}"; do
  sandbox="$scratch/$(basename "$test")"
  mkdir -p "$sandbox/home" "$sandbox/appdata" "$sandbox/local" "$sandbox/gh"
  (
    unset "${!ORCA_@}" "${!CLAUDE@}" GH_TOKEN GITHUB_TOKEN 2>/dev/null
    export PATH="$clean_path" HOME="$sandbox/home"
    export USERPROFILE="$(cygpath -w "$sandbox/home")"
    export APPDATA="$(cygpath -w "$sandbox/appdata")"
    export LOCALAPPDATA="$(cygpath -w "$sandbox/local")"
    export GH_CONFIG_DIR="$(cygpath -w "$sandbox/gh")"
    export PYTHONPATH="$(cygpath -w "$here")"
    export PYTHONUTF8=1 PYTHONIOENCODING=utf-8 GIT_CONFIG_NOSYSTEM=1
    "./$test"
  ) > "$sandbox/log" 2>&1 < /dev/null
  status=$?
  if [ "$status" -eq 0 ]; then
    passed=$((passed + 1)); echo "pass $test"
  elif grep -q 'WinError 1314' "$sandbox/log"; then
    skipped=$((skipped + 1)); echo "skip $test (needs symlinks: turn on Developer Mode)"
  else
    failed=$((failed + 1)); echo "FAIL $test (exit $status)"
    tail -n "${TAIL:-5}" "$sandbox/log" | sed 's/^/     /'
  fi
done
echo "self-tests: $passed passed, $failed failed, $skipped skipped"
[ "$failed" -eq 0 ]
