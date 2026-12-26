#!/bin/bash
# Test start-guard.sh on a temp locks folder. No network. Usage: bash test-start-guard.sh
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
REAL_RM=$(command -v rm)
REAL_TOUCH=$(command -v touch)
ago_ts() { date -v-"$1"M +%Y%m%d%H%M 2>/dev/null || date -d "$1 minutes ago" +%Y%m%d%H%M; }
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
touch -t "$(ago_ts 11)" "$START_LOCKS/sweep-start/owner"
check "a guard over 10 minutes old is dropped: taken" "$(g take)" 0
touch -t "$(ago_ts 9)" "$START_LOCKS/sweep-start/owner"
check "a guard under 10 minutes old holds: refused" "$(g take)" 1
g release >/dev/null
check "no or a wrong argument: exit 2" "$(g; g wait)" "$(printf '2\n2')"
# A wrapper passes --project to every loop script (twenty sweep, 2026-11-25: "usage: start-guard.sh take|release").
check "--project <name> take: taken" "$(g --project demo-app take)" 0
check "--project=<name> take while held: refused" "$(g --project=demo-app take)" 1
check "--project <name> release" "$(g --project demo-app release)" 0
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
old() { touch -t "$(ago_ts 11)" "$@"; }
check "queue: sweep A takes" "$(as A take)" 0
check "queue: the guard names its owner" "$(cat "$G/owner")" A
check "queue: sweep B is refused, exit 1" "$(as B take)" 1
check "queue: the refused take leaves a mark in the guard" "$(ls "$G" | tr '\n' ' ')" "owner queued "
check "queue: B releases after its refused take: exit 1" "$(as B release)" 1
check "queue: and A's guard and the mark stay" "$(ls "$G" | tr '\n' ' ')" "owner queued "
out=$(ORCA_AGENT_SESSION_ID=A bash "$HERE/start-guard.sh" release 2>&1); rc=$?
check "queue: A's release frees the guard, exit 3" "$rc $([ -d "$G" ] && echo held)" "3 "
check "queue: A's release prints a QUEUED line" "$(echo "$out" | grep -c '^QUEUED:')" 1
check "queue: A's QUEUED line tells holder to finish current run's report steps first" "$(echo "$out" | grep -c "Finish the current run's report steps first, then run the sweep again")" 1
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
printf '#!/bin/bash\n"%s" -rf "%s"; exec "%s" "$@"\n' "$REAL_RM" "$G" "$REAL_TOUCH" > "$fake/touch"; chmod +x "$fake/touch"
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
# Round 2 review: a mark written just before the holder's release must not be lost. A fake rm runs a take of B
# first, as a release that removed the mark before its rmdir would meet it.
fakerm=$T/fakerm; mkdir -p "$fakerm"
printf '#!/bin/bash\nORCA_AGENT_SESSION_ID=B bash "%s" take >/dev/null 2>&1; exec "%s" "$@"\n' "$HERE/start-guard.sh" "$REAL_RM" > "$fakerm/rm"; chmod +x "$fakerm/rm"
as A take >/dev/null
check "a mark written during the release: QUEUED, exit 3" "$(PATH=$fakerm:$PATH as A release)" 3
check "a mark written during the release: the guard is free" "$([ -d "$G" ] && echo held)" ""
# Round 3 review: a take of C whose mark lands inside the loop, between its test for a mark and its rm of one.
# The stub runs the take only on an rm that names the mark, and logs its exit code. Each logged take must
# have got the guard (0), or the release must exit 3, so no refused take loses its queue.
printf '#!/bin/bash\ncase "$*" in *queued*) ORCA_AGENT_SESSION_ID=C bash "%s" take >/dev/null 2>&1; echo $? >> "%s/clog" ;; esac\nexec "%s" "$@"\n' "$HERE/start-guard.sh" "$T" "$REAL_RM" > "$fakerm/rm"
for pre in none B; do
  rm -f "$T/clog"; as A take >/dev/null; [ $pre = B ] && as B take >/dev/null
  rc=$(PATH=$fakerm:$PATH as A release)
  lost=$(grep -c '^1$' "$T/clog" 2>/dev/null)
  check "a mark inside the release loop (first mark: $pre): no queue lost" "$([ "${lost:-0}" = 0 ] || [ "$rc" = 3 ] && echo kept)" kept
  as C release >/dev/null
done
# A fake rm that writes a new mark each time it removes something, N times: the loop needs more rmdirs.
marks() { rm -f "$T/n"; printf '#!/bin/bash\n"%s" "$@"; n=$(cat "%s/n" 2>/dev/null || echo 0); [ "$n" -lt %s ] && { echo $((n+1)) > "%s/n"; "%s" "%s/queued"; }; exit 0\n' "$REAL_RM" "$T" "$1" "$T" "$REAL_TOUCH" "$G" > "$fakerm/rm"; }
marks 2; as A take >/dev/null; as B take >/dev/null
check "two more marks during the release: the loop frees the guard, exit 3" "$(PATH=$fakerm:$PATH as A release; [ -d "$G" ] && echo held)" 3
marks 3; as A take >/dev/null
check "three marks during the release: the last rmdir frees the guard, exit 3" "$(PATH=$fakerm:$PATH as A release; [ -d "$G" ] && echo held)" 3
# A guard that rmdir cannot remove (a file nobody knows) fails the release loudly, and the guard stays.
as A take >/dev/null; touch "$G/other"
check "a guard release cannot remove: exit 1" "$(as A release)" 1
check "a guard release cannot remove: an ERROR line" "$(ORCA_AGENT_SESSION_ID=A bash "$HERE/start-guard.sh" release 2>&1 >/dev/null | grep -c '^ERROR:')" 1
rm -rf "$G"
# With no session, release frees only a guard that names no owner.
as A take >/dev/null
check "a release with no session on A's guard: exit 1, the guard stays" "$(g release; [ -d "$G" ] && echo held)" "$(printf '1\nheld')"
# A take with no session on a guard that names no owner (from before #363) still leaves its mark.
rm -rf "$G"; mkdir "$G"
check "a take with no session on a guard with no owner: exit 1, and the mark is left" "$(g take; ls "$G")" "$(printf '1\nqueued')"
rm -rf "$G"; as A take >/dev/null
# The holder's own second take leaves no mark, so its release gets no false QUEUED.
check "A takes again while A holds it: exit 1" "$(as A take)" 1
check "and leaves no mark" "$(ls "$G")" owner
check "and A's release exits 0" "$(as A release)" 0
check "no BOT_HOME and no START_LOCKS: exit 2" "$(env -u START_LOCKS -u BOT_HOME bash "$HERE/start-guard.sh" take >/dev/null 2>&1; echo $?)" 2
# Atomic os.mkdir regression (#483): a racy mkdir in PATH (exiting 0 on existing dirs) cannot grant two takes,
# and 8 concurrent session takers still yield one winner and a queued mark.
REAL_MKDIR=$(command -v mkdir)
REAL_RMDIR=$(command -v rmdir)
racymkdir=$T/racymkdir; mkdir -p "$racymkdir"
printf '#!/bin/bash\nexec "%s" -p "$@"\n' "$REAL_MKDIR" > "$racymkdir/mkdir"; chmod +x "$racymkdir/mkdir"
mkdir -p "$START_LOCKS"
for i in 1 2 3 4 5 6 7 8; do (PATH="$racymkdir:$PATH" as "S$i" take > "$T/srace-$i") & done; wait
check "racy mkdir in PATH: 8 session takers at once, one wins" "$(cat "$T"/srace-* | grep -c '^0$'):$(cat "$T"/srace-* | grep -c '^1$')" "1:7"
check "racy mkdir in PATH: losers leave queued mark" "$([ -e "$G/queued" ] && echo queued || echo none)" queued
winner=$(cat "$G/owner" 2>/dev/null)
check "racy mkdir in PATH: winner release exits 3 (QUEUED)" "$(as "$winner" release)" 3
# Error paths offline: python3 fails, or lock parent is not a directory (ENOTDIR, independent of uid).
pyfail=$T/pyfail; mkdir -p "$pyfail"
printf '#!/bin/bash\nexit 1\n' > "$pyfail/python3"; chmod +x "$pyfail/python3"
PATH="$pyfail:$PATH" bash "$HERE/start-guard.sh" take > "$T/out" 2> "$T/err"; rc=$?
check "python3 fails on take: exit 1, ERROR on stderr, no held message" "$rc:$(grep -c '^ERROR:' "$T/err"):$(grep -c 'held by another sweep' "$T/out")" "1:1:0"
check "python3 fails on take: leaves no guard" "$([ -d "$G" ] && echo held || echo none)" none
touch "$T/notdir"
START_LOCKS="$T/notdir" bash "$HERE/start-guard.sh" take > "$T/out" 2> "$T/err"; rc=$?
check "non-EEXIST os.mkdir error (ENOTDIR): exit 1, ERROR on stderr, no held message" "$rc:$(grep -c '^ERROR:' "$T/err"):$(grep -c 'held by another sweep' "$T/out")" "1:1:0"
# Release race (#366): a new sweep C takes the guard right after A's rmdir removes it.
fakermdir=$T/fakermdir; mkdir -p "$fakermdir"
printf '#!/bin/bash\n"%s" "$@" || exit 1\nORCA_AGENT_SESSION_ID=C PATH="%s" bash "%s/start-guard.sh" take >/dev/null 2>&1\nexit 0\n' "$REAL_RMDIR" "$PATH" "$HERE" > "$fakermdir/rmdir"; chmod +x "$fakermdir/rmdir"
as A take >/dev/null
PATH="$fakermdir:$PATH" ORCA_AGENT_SESSION_ID=A bash "$HERE/start-guard.sh" release > "$T/out" 2> "$T/err"; rc=$?
check "release race (#366): plain release exits 0, no ERROR, C owns guard" "$rc:$(grep -c '^ERROR:' "$T/err"):$(cat "$G/owner" 2>/dev/null)" "0:0:C"
as C release >/dev/null
as A take >/dev/null; as B take >/dev/null
PATH="$fakermdir:$PATH" ORCA_AGENT_SESSION_ID=A bash "$HERE/start-guard.sh" release > "$T/out" 2> "$T/err"; rc=$?
check "release race (#366): queued release exits 3, QUEUED, no ERROR, C owns guard" "$rc:$(grep -c '^QUEUED:' "$T/out"):$(grep -c '^ERROR:' "$T/err"):$(cat "$G/owner" 2>/dev/null)" "3:1:0:C"
as C release >/dev/null
marks 3; as A take >/dev/null
PATH="$fakerm:$fakermdir:$PATH" ORCA_AGENT_SESSION_ID=A bash "$HERE/start-guard.sh" release > "$T/out" 2> "$T/err"; rc=$?
check "release race (#366): extra rmdir after 3 marks exits 3, QUEUED, C owns guard" "$rc:$(grep -c '^QUEUED:' "$T/out"):$(grep -c '^ERROR:' "$T/err"):$(cat "$G/owner" 2>/dev/null)" "3:1:0:C"
as C release >/dev/null
# Nit 1 (#366): freed=1 inside the loop stops the extra rmdir from deleting C's new empty dir before owner is written.
printf '#!/bin/bash\n[ -e "%s/mid" ] && exec "%s" "$@"\ntouch "%s/mid"\n"%s" "$@" || exit 1\n"%s" "%s"\n' "$T" "$REAL_RMDIR" "$T" "$REAL_RMDIR" "$REAL_MKDIR" "$G" > "$fakermdir/rmdir"
as A take >/dev/null
rm -f "$T/mid"
PATH="$fakermdir:$PATH" ORCA_AGENT_SESSION_ID=A bash "$HERE/start-guard.sh" release > "$T/out" 2> "$T/err"; rc=$?
check "release race (#366): freed=1 in loop preserves new empty guard dir" "$rc:$([ -d "$G" ] && echo held || echo gone)" "0:held"
rmdir "$G" 2>/dev/null || true
# Stale takeover right before rmdir (#366): rmdir never freed the guard, so release reports ERROR and C keeps it.
printf '#!/bin/bash\nif [ ! -e "%s/stole" ]; then touch "%s/stole"; touch -t "%s" "%s"; ORCA_AGENT_SESSION_ID=C PATH="%s" bash "%s/start-guard.sh" take >/dev/null 2>&1; fi\nexec "%s" "$@"\n' "$T" "$T" "$(ago_ts 11)" "$G" "$PATH" "$HERE" "$REAL_RMDIR" > "$fakermdir/rmdir"
as A take >/dev/null; as B take >/dev/null; old "$G" "$G/owner"
rm -f "$T/stole"
PATH="$fakermdir:$PATH" ORCA_AGENT_SESSION_ID=A bash "$HERE/start-guard.sh" release > "$T/out" 2> "$T/err"; rc=$?
check "stale takeover before rmdir (#366): exits 1, ERROR, no QUEUED, C owns guard" "$rc:$(grep -c '^ERROR:' "$T/err"):$(grep -c '^QUEUED:' "$T/out"):$(cat "$G/owner" 2>/dev/null)" "1:1:0:C"
as C release >/dev/null
printf '#!/bin/bash\nif [ ! -e "%s/stole2" ]; then touch "%s/stole2"; touch -t "%s" "%s"; ORCA_AGENT_SESSION_ID=C PATH="%s" bash "%s/start-guard.sh" take >/dev/null 2>&1; ORCA_AGENT_SESSION_ID=C PATH="%s" bash "%s/start-guard.sh" release >/dev/null 2>&1; fi\nexec "%s" "$@"\n' "$T" "$T" "$(ago_ts 11)" "$G" "$PATH" "$HERE" "$PATH" "$HERE" "$REAL_RMDIR" > "$fakermdir/rmdir"
as A take >/dev/null; old "$G" "$G/owner"; rm -f "$T/stole2"
PATH="$fakermdir:$PATH" ORCA_AGENT_SESSION_ID=A bash "$HERE/start-guard.sh" release > "$T/out" 2> "$T/err"; rc=$?
check "stale takeover and release before rmdir (#366): exits 1, ERROR, guard gone" "$rc:$(grep -c '^ERROR:' "$T/err"):$([ -d "$G" ] && echo held || echo gone)" "1:1:gone"
[ $fail = 0 ] && echo "test-start-guard ok"
exit $fail
