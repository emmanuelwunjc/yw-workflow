#!/bin/bash
# Run every test of the loop: each tests/test-*.sh under this folder, on fake projects, with no network.
# Usage: bash selftest.sh. Exit 1 when any test fails, and its name and output are printed.
# The tests run at the same time (tools/run_tests_parallel.py).
# -P: skills/orca-loop is a symlink to this folder.
REPO_ROOT=$(cd -P "$(dirname "$0")/../.." && pwd)
cd "$REPO_ROOT" && exec python3 "$REPO_ROOT/tools/run_tests_parallel.py" --glob 'orca/loop/tests/test-*.sh'
