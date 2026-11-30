#!/bin/bash
# Test start-guard.sh on a temp locks folder. No network. Usage: bash test-start-guard.sh
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
export START_LOCKS="$T/locks"
# The cases below without a session run as a shell outside Orca. The #363 cases set one per call.
unset ORCA_AGENT_SESSION_ID
fail=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: want $3, got $2"; fail=1; fi; }
g() { bash "$HERE/start-guard.sh" "$@" >/dev/null 2>&1; echo $?; }

check "take with no locks folder yet: taken" "$(g take)" 0
check "a second take while held: refused" "$(g take)" 1
check "release" "$(g release)" 0
check "take after release: taken" "$(g take)" 0
touch -t "$(date -v-11M +%Y%m%d%H%M)" "$START_LOCKS/sweep-start/owner"
check "a guard over 10 minutes old is dropped: taken" "$(g take)" 0
touch -t "$(date -v-9M +%Y%m%d%H%M)" "$START_LOCKS/sweep-start/owner"
check "a guard under 10 minutes old holds: refused" "$(g take)" 1
g release >/dev/null
check "no or a wrong argument: exit 2" "$(g; g wait)" "$(printf '2\n2')"
# A wrapper passes --project to every loop script (twenty sweep, 2026-11-25: "usage: start-guard.sh take|release").
check "--project <name> take: taken" "$(g --project twenty take)" 0
check "--project=<name> take while held: refused" "$(g --project=twenty take)" 1
check "--project <name> release" "$(g --project twenty release)" 0
check "--project alone: exit 2" "$(g --project)" 2

# Review NIT 1 (2026-11-24): five sweeps ran at once and WORKERS read 9/8. Many takers race: one wins.
for r in 1 2 3 4 5; do
  for i in 1 2 3 4 5 6 7 8; do (g take > "$T/race$r-$i") & done; wait
  check "race $r: 8 takers at once, exactly one wins" "$(cat "$T"/race$r-* | grep -c '^0$')" 1
  g release >/dev/null
done
# yw-workflow #363 (twenty, 2026-11-29): the sweeps at 23:52 and 23:55 found the guard held by a live sweep
# and dropped their queues. A refused take leaves its queue to the holder, whose release then says so.
G=$START_LOCKS/sweep-start
as() { local who=$1; shift; ORCA_AGENT_SESSION_ID=$who bash "$HERE/start-guard.sh" "$@" >/dev/null 2>&1; echo $?; }
old() { touch -t "$(date -v-11M +%Y%m%d%H%M)" "$@"; }
check "queue: sweep A takes" "$(as A take)" 0
check "queue: the guard names its owner" "$(cat "$G/owner")" A
check "queue: sweep B is refused, exit 1" "$(as B take)" 1
check "queue: the refused take leaves a mark in the guard" "$(ls "$G" | tr '\n' ' ')" "owner queued "
check "queue: B releases after its refused take: exit 1" "$(as B release)" 1
check "queue: and A's guard and the mark stay" "$(ls "$G" | tr '\n' ' ')" "owner queued "
out=$(ORCA_AGENT_SESSION_ID=A bash "$HERE/start-guard.sh" release 2>&1); rc=$?
check "queue: A's release frees the guard, exit 3" "$rc $([ -d "$G" ] && echo held)" "3 "
check "queue: A's release prints a QUEUED line" "$(echo "$out" | grep -c '^QUEUED:')" 1
check "queue: A takes again for the re-run, exit 0" "$(as A take)" 0
check "queue: A's release with no new mark: exit 0" "$(as A release)" 0
check "release with no guard: exit 0" "$(as A release)" 0
check "release with no guard and no session: exit 0" "$(g release)" 0
# With no session the owner is unknown: release frees the guard and exits 0, as before #363.
g take >/dev/null; g take >/dev/null
check "no session: a release after a refused take frees the guard, exit 0" "$(g release; [ -d "$G" ] && echo held)" 0
# A refused take whose guard is gone when it writes the mark (a release ran between) takes the guard itself.
mkdir -p "$G"; chmod 500 "$G"
check "queue: the mark cannot be written, the guard is still held: exit 1" "$(as B take)" 1
chmod 700 "$G"; rmdir "$G"
fake=$T/fakebin; mkdir -p "$fake"
printf '#!/bin/bash\n/bin/rm -rf "%s"; exec /usr/bin/touch "$@"\n' "$G" > "$fake/touch"; chmod +x "$fake/touch"
mkdir "$G"; echo A > "$G/owner"
check "queue: the guard is released before the mark is written: taken, exit 0" "$(PATH=$fake:$PATH as B take)" 0
check "queue: and B owns it" "$(cat "$G/owner" 2>/dev/null)" B
as B release >/dev/null
# A dead sweep's guard (owner file over 10 minutes old) with a fresh mark in it is taken over.
as A take >/dev/null; as B take >/dev/null; old "$G/owner"
check "stale owner, fresh mark: taken over, exit 0" "$(as C take)" 0
check "stale owner, fresh mark: the new guard is C's and clean" "$(ls "$G" | tr '\n' ' ')$(cat "$G/owner")" "owner C"
check "the dead sweep's release removes nothing: exit 1" "$(as A release; cat "$G/owner")" "$(printf '1\nC')"
as C release >/dev/null
# A guard from before #363 has no owner file: its own age counts.
mkdir "$G"; old "$G"
check "a guard with no owner file over 10 minutes old: taken over" "$(as A take)" 0
as A release >/dev/null
mkdir "$G"
check "a guard with no owner file under 10 minutes old: refused" "$(as A take)" 1
check "a guard with no owner file and the mark of that refused take: release frees it, exit 3" "$(as A release; [ -d "$G" ] && echo held)" 3
check "no BOT_HOME and no START_LOCKS: exit 2" "$(env -u START_LOCKS -u BOT_HOME bash "$HERE/start-guard.sh" take >/dev/null 2>&1; echo $?)" 2
[ $fail = 0 ] && echo "test-start-guard ok"
exit $fail
