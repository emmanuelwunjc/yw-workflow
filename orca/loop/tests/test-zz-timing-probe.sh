#!/bin/bash
# TEMPORARY: prints old and new quota watchdog timings, then fails so the runner shows the output.
cd "$(dirname "$0")" || exit 1
git fetch -q --depth 1 origin main && git show FETCH_HEAD:orca/loop/tests/test-quota-watchdog.sh > zz-old.sh
for i in 1 2 3; do
  for f in zz-old.sh test-quota-watchdog.sh; do
    s=$(date +%s.%N); bash "$f" >/dev/null 2>&1; rc=$?; e=$(date +%s.%N)
    echo "TIMING round=$i file=$f rc=$rc secs=$(awk "BEGIN{printf \"%.2f\", $e-$s}")"
  done
done
bash test-quota-watchdog.sh 2>&1 | grep -c '^ok' | sed 's/^/TIMING checks=/'
rm -f zz-old.sh
exit 1
