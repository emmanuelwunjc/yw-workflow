#!/bin/bash
# Run every test of the loop: each tests/test-*.sh under this folder, on fake projects, with no network.
# Usage: bash selftest.sh. Exit 1 when any test fails, and its name is printed.
D=$(cd "$(dirname "$0")" && pwd); fail=0
for t in "$D"/tests/test-*.sh; do
  if out=$(bash "$t" 2>&1); then
    echo "ok   $(basename "$t")"
  else
    echo "FAIL $(basename "$t")"
    printf '%s\n' "$out"
    fail=1
  fi
done
exit $fail
