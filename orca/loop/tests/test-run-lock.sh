#!/bin/bash
# Test the one-run lock and the call time limit (run-lock.sh) of cleanup.sh, status-sync.sh and
# pr_wait.sh, with a fake gh and orca. No network. Usage: bash test-run-lock.sh
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
REAL_PS=$(command -v ps)
REAL_READLINK=$(command -v readlink)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/home" "$T/ws"; cd "$T"
echo '{"projects": {"alpha": {"repo": "o/alpha", "ws_root": "'"$T/ws"'", "git_dir": "'"$T"'", "retire_hold_days": 7, "labels": {"owner_wait": "needs-owner"}}}}' > projects.json
export PROJECTS_JSON=$T/projects.json BOT_HOME=$T/home PATH="$T/bin:$PATH"
L=$T/home/locks
# The fake gh and orca answer with empty lists. FAKE_SLEEP makes each call wait first (a slow or hung call).
# While $BOT_HOME/hold exists, each call also waits (9 to 10 s at most), so a run keeps its lock.
cat > bin/gh <<'SH'
#!/bin/bash
echo "gh $*" >> "$BOT_HOME/calls"; sleep "${FAKE_SLEEP:-0}"
while [ -e "$BOT_HOME/hold" ] && [ $SECONDS -lt 10 ]; do sleep 0.05; done
echo '[]'
SH
cat > bin/orca <<'SH'
#!/bin/bash
echo "orca $*" >> "$BOT_HOME/calls"
# FAKE_STUBBORN: the call ignores TERM, and its child records a TERM it gets. It lets go of the
# test's pipe and ends by itself after 20 s, so a tl with no KILL fails the test and leaves nothing.
if [ -n "${FAKE_STUBBORN:-}" ]; then
  exec >/dev/null 2>&1
  bash -c 'trap "echo term >> \"$BOT_HOME/child-term\"; exit 1" TERM; sleep 31.7 & wait' &
  trap '' TERM; for _ in $(seq 1 100); do sleep 0.2; done; exit 1
fi
sleep "${FAKE_SLEEP:-0}"
while [ -e "$BOT_HOME/hold" ] && [ $SECONDS -lt 10 ]; do sleep 0.05; done
echo '{"result":{"truncated":false,"worktrees":[],"workers":[],"messages":[],"bots":[],"items":[],"scope":{"source":"all"},"page":{"hasMore":false}}}'
SH
chmod +x bin/*
fail=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: want $3, got $2"; fail=1; fi; }
me="$$ $(LC_ALL=C TZ=UTC0 ps -o lstart= -p $$)"   # a live holder: this test's own shell

for s in cleanup status-sync pr_wait; do
  rm -f "$BOT_HOME/calls"
  mkdir -p "$L"; ln -sfn "$me" "$L/$s-alpha"
  out=$(bash "$HERE/$s.sh" --project alpha 2>&1); rc=$?
  check "$s.sh: a live run holds the lock: exit 3" "$rc" 3
  check "$s.sh: one line names the script, project and holder" \
    "$(grep -c "^BUSY $s.sh --project alpha: another run (pid $$, started .*) holds $L/$s-alpha" <<<"$out"):$(grep -c . <<<"$out")" 1:1
  check "$s.sh: busy, so no gh or orca call" "$([ -e "$BOT_HOME/calls" ] && echo called || echo none)" none
  check "$s.sh: busy, so the holder's lock stays" "$(readlink "$L/$s-alpha")" "$me"
  rm -f "$L/$s-alpha"
  # A lock of a dead process (pid 999999 is out of range on macOS) is taken over.
  ln -s "999999 Thu Jan  1 00:00:00 1970" "$L/$s-alpha"
  bash "$HERE/$s.sh" --project alpha >/dev/null 2>&1; rc=$?
  check "$s.sh: a stale lock of a dead pid is taken over: the run goes on" "$rc" 0
  check "$s.sh: the run removes its own lock at the end" "$([ -L "$L/$s-alpha" ] && echo left || echo gone)" gone
  # A live pid with another start time is a reused pid: the lock is stale.
  ln -s "$$ Thu Jan  1 00:00:00 1970" "$L/$s-alpha"
  bash "$HERE/$s.sh" --project alpha >/dev/null 2>&1
  check "$s.sh: a reused pid (other start time) is a stale lock" "$?" 0
done

# A real run in another time zone and locale holds its lock for a run in C and UTC.
touch "$BOT_HOME/hold"
TZ=Asia/Tokyo LC_ALL=de_DE.UTF-8 bash "$HERE/pr_wait.sh" --project alpha >/dev/null 2>&1 &
for _ in $(seq 1 50); do [ -L "$L/pr_wait-alpha" ] && break; sleep 0.1; done
TZ=UTC LC_ALL=C bash "$HERE/pr_wait.sh" --project alpha >/dev/null 2>&1
check "a holder in another TZ and locale: the second run exits 3" "$?" 3
rm -f "$BOT_HOME/hold"; wait; rm -f "$L/pr_wait-alpha"
# A ps that prints nothing: for a live holder, the lock holds (kill -0). For the run itself, it stops.
mkdir "$T/psshim"; cat > "$T/psshim/ps" <<SH
#!/bin/bash
case " \$* " in *" -p \${PS_BLANK_PID:-x} "*) exit 1 ;; esac
exec "$REAL_PS" "\$@"
SH
chmod +x "$T/psshim/ps"; ln -sfn "$me" "$L/pr_wait-alpha"
PS_BLANK_PID=$$ PATH="$T/psshim:$PATH" bash "$HERE/pr_wait.sh" --project alpha >/dev/null 2>&1
check "ps cannot read a live holder: the lock holds (exit 3)" "$?:$(readlink "$L/pr_wait-alpha")" "3:$me"
rm -f "$L/pr_wait-alpha"
out=$(PATH="$T/psshim:$PATH" bash -c 'export PS_BLANK_PID=$$; exec bash "$0" --project alpha' "$HERE/pr_wait.sh" 2>&1)
check "ps cannot read the run's own start: ERROR, exit 1, no lock" "$?:$(grep -c '^ERROR pr_wait.sh: ps cannot read' <<<"$out"):$(ls "$L")" "1:1:"
# Only the run that holds <lock>.take removes a stale lock: with .take held by another run, it waits and gives up.
ln -sfn "999999 Thu Jan  1 00:00:00 1970" "$L/pr_wait-alpha"; mkdir "$L/pr_wait-alpha.take"
out=$(bash "$HERE/pr_wait.sh" --project alpha 2>&1)
check "a stale lock while .take is held: exit 3, could not take" "$?:$(grep -c 'could not take' <<<"$out")" 3:1
rmdir "$L/pr_wait-alpha.take"
# The run under .take reads the lock again: a lock that went live in between stays.
# The readlink shim prints a stale target on its first call only.
mkdir "$T/shim"; cat > "$T/shim/readlink" <<SH
#!/bin/bash
[ -e "\$BOT_HOME/shim-used" ] || { touch "\$BOT_HOME/shim-used"; echo "999999 Thu Jan  1 00:00:00 1970"; exit 0; }
exec "$REAL_READLINK" "\$@"
SH
chmod +x "$T/shim/readlink"; ln -sfn "$me" "$L/pr_wait-alpha"
PATH="$T/shim:$PATH" bash "$HERE/pr_wait.sh" --project alpha >/dev/null 2>&1
check "a lock that went live before the take: exit 3, and it stays" "$?:$(readlink "$L/pr_wait-alpha")" "3:$me"
rm -f "$L/pr_wait-alpha" "$BOT_HOME/shim-used"
# A run removes only its own lock: a lock another run took in the meantime stays.
touch "$BOT_HOME/hold"
bash "$HERE/pr_wait.sh" --project alpha >/dev/null 2>&1 &
for _ in $(seq 1 50); do [ -L "$L/pr_wait-alpha" ] && break; sleep 0.1; done
ln -sfn "$me" "$L/pr_wait-alpha"; rm -f "$BOT_HOME/hold"; wait
check "the end of a run leaves another run's lock" "$(readlink "$L/pr_wait-alpha")" "$me"
rm -f "$L/pr_wait-alpha"

# Two real runs at once: the second exits at once, the first goes on.
touch "$BOT_HOME/hold"
( bash "$HERE/pr_wait.sh" --project alpha > "$T/first" 2>&1; echo $? > "$T/first.rc" ) &
for _ in $(seq 1 50); do [ -L "$L/pr_wait-alpha" ] && break; sleep 0.1; done
start=$SECONDS; out=$(bash "$HERE/pr_wait.sh" --project alpha 2>&1); rc=$?
check "two runs at once: the second exits 3" "$rc" 3
check "two runs at once: the second exits at once" "$([ $((SECONDS - start)) -le 1 ] && echo fast || echo slow)" fast
check "two runs at once: the second says BUSY" "$(grep -c '^BUSY pr_wait.sh --project alpha' <<<"$out")" 1
rm -f "$BOT_HOME/hold"; wait
check "two runs at once: the first run ends with exit 0" "$(cat "$T/first.rc")" 0
check "two runs at once: no lock is left" "$(ls "$L")" ""
# Many runs race for one free lock: exactly one wins.
# The winner must hold its lock while the others try: well above the 0.2 s .take retry.
export FAKE_SLEEP=0.8
for i in 1 2 3 4 5 6; do (bash "$HERE/pr_wait.sh" --project alpha >/dev/null 2>&1; echo $? > "$T/race$i") & done; wait
check "6 runs at once: exactly one runs" "$(cat "$T"/race* | grep -c '^0$'):$(cat "$T"/race* | grep -c '^3$')" 1:5
# Many runs race for one stale lock: exactly one wins.
ln -sfn "999999 Thu Jan  1 00:00:00 1970" "$L/pr_wait-alpha"; rm -f "$T"/race*
for i in 1 2 3 4 5 6; do (bash "$HERE/pr_wait.sh" --project alpha >/dev/null 2>&1; echo $? > "$T/race$i") & done; wait
check "6 runs at once on a stale lock: exactly one runs" "$(cat "$T"/race* | grep -c '^0$'):$(cat "$T"/race* | grep -c '^3$')" 1:5
# Atomic os.mkdir regression (#483): a racy mkdir in PATH (exiting 0 on existing dirs) cannot break .take exclusion.
REAL_MKDIR=$(command -v mkdir)
REAL_PYTHON3=$(command -v python3)
mkdir -p "$T/racymkdir"
printf '#!/bin/bash\nexec "%s" -p "$@"\n' "$REAL_MKDIR" > "$T/racymkdir/mkdir"; chmod +x "$T/racymkdir/mkdir"
ln -sfn "999999 Thu Jan  1 00:00:00 1970" "$L/pr_wait-alpha"; mkdir -p "$L/pr_wait-alpha.take"
out=$(PATH="$T/racymkdir:$PATH" bash "$HERE/pr_wait.sh" --project alpha 2>&1); rc=$?
check "racy mkdir in PATH: held .take still blocks stale lock takeover (exit 3)" "$rc:$(grep -c 'could not take' <<<"$out")" "3:1"
rmdir "$L/pr_wait-alpha.take"
rm -f "$T"/race*
for i in 1 2 3 4 5 6; do (PATH="$T/racymkdir:$PATH" bash "$HERE/pr_wait.sh" --project alpha >/dev/null 2>&1; echo $? > "$T/race$i") & done; wait
check "racy mkdir in PATH: 6 runs at once on a stale lock, exactly one wins" "$(cat "$T"/race* | grep -c '^0$'):$(cat "$T"/race* | grep -c '^3$')" "1:5"
# Concurrent stale lock contention under set -euo pipefail (cleanup.sh).
ln -sfn "999999 Thu Jan  1 00:00:00 1970" "$L/cleanup-alpha"; rm -f "$T"/race*
for i in 1 2 3 4 5 6; do (bash "$HERE/cleanup.sh" --project alpha >/dev/null 2>&1; echo $? > "$T/race$i") & done; wait
check "6 cleanup.sh runs (set -euo pipefail) on a stale lock: one wins" "$(cat "$T"/race* | grep -c '^0$'):$(cat "$T"/race* | grep -c '^3$')" "1:5"
unset FAKE_SLEEP
# Error paths offline: python3 fails or os.mkdir hits a non-EEXIST error during .take creation.
mkdir -p "$T/pyfail"
cat > "$T/pyfail/python3" <<SH
#!/bin/bash
if [ "\${1:-}" = "-c" ]; then
  case "\${2:-}" in *os.mkdir*) exit "\${FAKE_MKDIR_PY_RC:-1}" ;; esac
fi
exec "$REAL_PYTHON3" "\$@"
SH
chmod +x "$T/pyfail/python3"
for s in pr_wait cleanup; do
  rm -f "$BOT_HOME/calls"
  ln -sfn "999999 Thu Jan  1 00:00:00 1970" "$L/$s-alpha"
  PATH="$T/pyfail:$PATH" bash "$HERE/$s.sh" --project alpha > "$T/out" 2> "$T/err"; rc=$?
  check "$s.sh: python3 fails on .take: exit 1, ERROR on stderr, no calls" "$rc:$(grep -c '^ERROR ' "$T/err"):$([ -e "$BOT_HOME/calls" ] && echo called || echo none)" "1:1:none"
  rm -f "$L/$s-alpha"
done
ln -sfn "999999 Thu Jan  1 00:00:00 1970" "$L/cleanup-alpha"
FAKE_MKDIR_PY_RC=3 PATH="$T/pyfail:$PATH" bash "$HERE/cleanup.sh" --project alpha > "$T/out" 2> "$T/err"; rc=$?
check "cleanup.sh: non-EEXIST os.mkdir exit 3 on .take: exit 1, ERROR on stderr" "$rc:$(grep -c '^ERROR ' "$T/err")" "1:1"
rm -f "$L/cleanup-alpha"
if [ "$(id -u)" -ne 0 ]; then
  ln -sfn "999999 Thu Jan  1 00:00:00 1970" "$L/cleanup-alpha"; chmod 500 "$L"
  bash "$HERE/cleanup.sh" --project alpha > "$T/out" 2> "$T/err"; rc=$?
  chmod 700 "$L"; rm -f "$L/cleanup-alpha"
  check "cleanup.sh: unwritable locks dir (EACCES) on .take: exit 1, ERROR on stderr" "$rc:$(grep -c '^ERROR ' "$T/err")" "1:1"
fi

# A hung call is cut at the limit (LOOP_CALL_SECS), and the run fails and says which call.
export FAKE_SLEEP=31.7 LOOP_CALL_SECS=1
start=$SECONDS; out=$(bash "$HERE/pr_wait.sh" --project alpha 2>&1); rc=$?
check "a hung gh call: the run fails (exit 1)" "$rc" 1
check "a hung gh call: cut within a few seconds" "$([ $((SECONDS - start)) -le 4 ] && echo cut || echo hung)" cut
check "a hung gh call: one TIMEOUT line names the call" "$(grep -c '^TIMEOUT after 1s: gh pr list' <<<"$out")" 1
check "a hung call: no lock is left" "$(ls "$L")" ""
start=$SECONDS; out=$(bash "$HERE/status-sync.sh" --project alpha 2>&1); rc=$?
check "a hung orca call in status-sync.sh: the run fails" "$([ "$rc" != 0 ] && echo failed || echo passed)" failed
check "a hung orca call in status-sync.sh: cut within a few seconds" "$([ $((SECONDS - start)) -le 4 ] && echo cut || echo hung)" cut
check "a hung orca call in status-sync.sh: says TIMEOUT" "$(grep -c '^TIMEOUT after 1s: orca worktree ps' <<<"$out")" 1
start=$SECONDS; out=$(bash "$HERE/cleanup.sh" --project alpha 2>&1); rc=$?
check "a hung orca call in cleanup.sh: the run fails and is cut" "$([ "$rc" != 0 ] && [ $((SECONDS - start)) -le 4 ] && echo cut || echo "rc $rc")" cut
check "a hung orca call in cleanup.sh: says TIMEOUT" "$(grep -c '^TIMEOUT after 1s: orca worktree ps' <<<"$out")" 1
# The cut kills the whole process group of the call, so the fake's own sleep goes too.
sleep 0.5
check "a cut call leaves no process behind" "$(pgrep -fx 'sleep 31.7' | grep -c .)" 0
unset FAKE_SLEEP
# A call that ignores TERM gets KILL 5 s later, and the TERM goes to its whole process group.
rm -f "$BOT_HOME/child-term"; start=$SECONDS
out=$(FAKE_STUBBORN=1 perl -e 'alarm 30; exec @ARGV' bash "$HERE/status-sync.sh" --project alpha 2>&1); rc=$?
t=$((SECONDS - start))
check "a call that ignores TERM: cut by KILL 5 s after TERM (TIMEOUT, 5 s to 15 s)" "$(grep -c '^TIMEOUT after 1s: orca' <<<"$out"):$([ $t -ge 5 ] && [ $t -le 15 ] && echo cut || echo "rc $rc, $t s")" 1:cut
check "the TERM reaches the call's child (its process group)" "$(cat "$BOT_HOME/child-term" 2>/dev/null)" term
unset LOOP_CALL_SECS
[ $fail = 0 ] && echo "test-run-lock ok"
exit $fail
