#!/bin/bash
# Test of start.sh against a fake gh and orca. No network. The cases are in start_cases_*.sh (setup in
# start_test_lib.sh). Each runs in its own temp folder, all at the same time.
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=parallel_lib.sh
. "$here/parallel_lib.sh"
par_dir=$(mktemp -d); trap 'rm -rf "$par_dir"' EXIT
for s in locks submit models errors_branch escalation remote; do par_start "$s" bash "$here/start_cases_$s.sh"; done
par_wait; fail=$?
[ $fail = 0 ] && echo "test-start ok"
exit $fail
