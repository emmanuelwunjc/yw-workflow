#!/bin/bash
# Test start-guard.sh on a temp locks folder. No network. Usage: bash test-start-guard.sh
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
export START_LOCKS="$T/locks"
fail=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: want $3, got $2"; fail=1; fi; }
g() { bash "$HERE/start-guard.sh" "$@" >/dev/null 2>&1; echo $?; }

check "take with no locks folder yet: taken" "$(g take)" 0
check "a second take while held: refused" "$(g take)" 1
check "release after a refused take: QUEUED, exit 3" "$(g release)" 3
check "release again: exit 0" "$(g release)" 0
check "take after release: taken" "$(g take)" 0
touch -t "$(date -v-11M +%Y%m%d%H%M)" "$START_LOCKS/sweep-start"
check "a guard over 10 minutes old is dropped: taken" "$(g take)" 0
touch -t "$(date -v-9M +%Y%m%d%H%M)" "$START_LOCKS/sweep-start"
check "a guard under 10 minutes old holds: refused" "$(g take)" 1
g release >/dev/null; g release >/dev/null
check "no or a wrong argument: exit 2" "$(g; g wait)" "$(printf '2\n2')"
# A wrapper passes --project to every loop script (twenty sweep, 2026-11-25: "usage: start-guard.sh take|release").
check "--project <name> take: taken" "$(g --project twenty take)" 0
check "--project=<name> take while held: refused" "$(g --project=twenty take)" 1
check "--project <name> release after a refused take: exit 3" "$(g --project twenty release)" 3
check "--project <name> release" "$(g --project twenty release)" 0
check "--project alone: exit 2" "$(g --project)" 2

# Review NIT 1 (2026-11-24): five sweeps ran at once and WORKERS read 9/8. Many takers race: one wins.
for r in 1 2 3 4 5; do
  for i in 1 2 3 4 5 6 7 8; do (g take > "$T/race$r-$i") & done; wait
  check "race $r: 8 takers at once, exactly one wins" "$(cat "$T"/race$r-* | grep -c '^0$')" 1
  g release >/dev/null; g release >/dev/null
done
# yw-workflow #363 (twenty, 2026-11-29): the sweeps at 23:52 and 23:55 found the guard held by a live sweep
# and dropped their queues. A refused take leaves its queue to the holder, whose release then says so.
G=$START_LOCKS/sweep-start
check "queue: the holder takes" "$(g take)" 0
check "queue: a second sweep is refused, exit 1" "$(g take)" 1
check "queue: the refused take leaves a mark in the guard" "$(ls -A "$G")" queued
out=$(bash "$HERE/start-guard.sh" release 2>&1); rc=$?
check "queue: the holder's release keeps the guard, exit 3" "$rc $([ -d "$G" ] && echo held)" "3 held"
check "queue: the release prints a QUEUED line" "$(echo "$out" | grep -c '^QUEUED:')" 1
check "queue: the mark is gone after that release" "$(ls -A "$G")" ""
check "queue: the release after the re-run frees the guard, exit 0" "$(g release; [ -d "$G" ] && echo held)" 0
# A refused take whose guard is gone when it writes the mark (a release ran between) takes the guard itself.
mkdir -p "$G"; chmod 500 "$G"
check "queue: the mark cannot be written, the guard is still held: exit 1" "$(g take)" 1
chmod 700 "$G"; rmdir "$G"
fake=$T/fakebin; mkdir -p "$fake"
printf '#!/bin/bash\n/bin/rmdir "%s" 2>/dev/null; exec /usr/bin/touch "$@"\n' "$G" > "$fake/touch"; chmod +x "$fake/touch"
mkdir "$G"
check "queue: the guard is released before the mark is written: taken, exit 0" "$(PATH=$fake:$PATH g take)" 0
check "queue: and the taker holds it" "$([ -d "$G" ] && echo held)" held
g release >/dev/null
# A dead sweep's guard (over 10 minutes old) with a mark in it is taken over.
mkdir -p "$G"; touch "$G/queued"; touch -t "$(date -v-11M +%Y%m%d%H%M)" "$G"
check "stale guard with a mark: taken over, exit 0" "$(g take)" 0
check "stale guard with a mark: the new guard is clean" "$(ls -A "$G")" ""
g release >/dev/null
# A guard renewed by a QUEUED release holds for 10 more minutes.
g take >/dev/null; g take >/dev/null; touch -t "$(date -v-11M +%Y%m%d%H%M)" "$G"
g release >/dev/null
check "a QUEUED release renews the guard: a new take is refused" "$(g take)" 1
rm -rf "$G"
check "no BOT_HOME and no START_LOCKS: exit 2" "$(env -u START_LOCKS -u BOT_HOME bash "$HERE/start-guard.sh" take >/dev/null 2>&1; echo $?)" 2
[ $fail = 0 ] && echo "test-start-guard ok"
exit $fail
