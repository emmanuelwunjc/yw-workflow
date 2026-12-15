#!/bin/bash
t0=$(date +%s.%N)
# Fake-data test of free_tickets.sh, slots.py, slot.sh and precheck.sh. The cases are in free_cases_*.sh
# (fixtures in free_test_lib.sh). Each runs in its own temp folder, all at the same time.
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=parallel_lib.sh
. "$here/parallel_lib.sh"
par_dir=$(mktemp -d); trap 'rm -rf "$par_dir"' EXIT
for s in core liveness slots trial passholder; do par_start "$s" bash -c 'a=$(date +%s.%N); bash "$0"; r=$?; echo "TIMING $0 $(echo "$(date +%s.%N) - $a" | bc)s"; exit $r' "$here/free_cases_$s.sh"; done
par_wait; fail=$?
[ $fail = 0 ] && echo "test-free ok"
echo "TIMING test-free $(echo "$(date +%s.%N) - $t0" | bc)s rc=$fail"; exit 1
