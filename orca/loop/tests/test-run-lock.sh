#!/bin/bash
# Test the one-run lock and the call time limit (run-lock.sh) of cleanup.sh, status-sync.sh and
# pr_wait.sh, with a fake gh and orca. No network. Usage: bash test-run-lock.sh
# The cases are independent, so each group runs in the background with its own BOT_HOME and lock
# folder (g<N> under the temp folder). A group prints its checks to g<N>/log. They are shown in order at the end.
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
REAL_PS=$(command -v ps)
REAL_READLINK=$(command -v readlink)
REAL_MKDIR=$(command -v mkdir)
REAL_PYTHON3=$(command -v python3)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/ws"; cd "$T"
echo '{"projects": {"alpha": {"repo": "o/alpha", "ws_root": "'"$T/ws"'", "git_dir": "'"$T"'", "retire_hold_days": 7, "labels": {"owner_wait": "needs-owner"}}}}' > projects.json
export PROJECTS_JSON=$T/projects.json PATH="$T/bin:$PATH"
# Short waits for the test: the .take retry and the TERM-to-KILL grace. run-lock.sh keeps 0.2 and 5 when unset.
export RUN_LOCK_RETRY_SECS=0.02 LOOP_KILL_GRACE_SECS=1
# The fake gh and orca answer with empty lists. FAKE_SLEEP makes each call wait first (a slow or hung call).
# While $BOT_HOME/hold exists, each call also waits (29 to 30 s at most), so a run keeps its lock.
cat > bin/gh <<'SH'
#!/bin/bash
echo "gh $*" >> "$BOT_HOME/calls"; sleep "${FAKE_SLEEP:-0}"
while [ -e "$BOT_HOME/hold" ] && [ $SECONDS -lt 30 ]; do sleep 0.05; done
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
while [ -e "$BOT_HOME/hold" ] && [ $SECONDS -lt 30 ]; do sleep 0.05; done
echo '{"result":{"truncated":false,"worktrees":[],"workers":[],"messages":[],"bots":[],"items":[],"scope":{"source":"all"},"page":{"hasMore":false}}}'
SH
chmod +x bin/*
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: want $3, got $2"; : > "$T/failed"; fi; }
me="$$ $(LC_ALL=C TZ=UTC0 ps -o lstart= -p $$)"   # a live holder: this test's own shell
STALE="999999 Thu Jan  1 00:00:00 1970"           # pid 999999 is out of range on macOS
# A ps that prints nothing for one pid, a readlink that reports a stale lock once, a mkdir that exits 0 on a dir that exists.
mkdir "$T/psshim" "$T/shim" "$T/racymkdir" "$T/pyfail"
cat > "$T/psshim/ps" <<SH
#!/bin/bash
case " \$* " in *" -p \${PS_BLANK_PID:-x} "*) exit 1 ;; esac
exec "$REAL_PS" "\$@"
SH
cat > "$T/shim/readlink" <<SH
#!/bin/bash
[ -e "\$BOT_HOME/shim-used" ] || { touch "\$BOT_HOME/shim-used"; echo "$STALE"; exit 0; }
exec "$REAL_READLINK" "\$@"
SH
printf '#!/bin/bash\nexec "%s" -p "$@"\n' "$REAL_MKDIR" > "$T/racymkdir/mkdir"
# python3 fails, or os.mkdir hits a non-EEXIST error during .take creation.
cat > "$T/pyfail/python3" <<SH
#!/bin/bash
if [ "\${1:-}" = "-c" ]; then
  case "\${2:-}" in *os.mkdir*) exit "\${FAKE_MKDIR_PY_RC:-1}" ;; esac
fi
exec "$REAL_PYTHON3" "\$@"
SH
chmod +x "$T"/psshim/ps "$T"/shim/readlink "$T"/racymkdir/mkdir "$T"/pyfail/python3
# race <script>: 6 runs at once. It prints "<winners>:<busy>" (exit 0 and exit 3). PATH_PREFIX goes in front of PATH.
race() {
  local i
  rm -f "$G"/race* "$BOT_HOME/calls"; touch "$BOT_HOME/hold"
  for i in 1 2 3 4 5 6; do (PATH="${PATH_PREFIX:+$PATH_PREFIX:}$PATH" bash "$HERE/$1.sh" --project alpha >/dev/null 2>&1; echo $? > "$G/race$i") & done
  while [ "$(cat "$G"/race* 2>/dev/null | grep -c .)" -lt 5 ] && [ "$(cat "$BOT_HOME/calls" 2>/dev/null | grep -c .)" -lt 2 ]; do sleep 0.02; done
  rm -f "$BOT_HOME/hold"; wait
  echo "$(cat "$G"/race* | grep -c '^0$'):$(cat "$G"/race* | grep -c '^3$')"
}

g_scripts() { # <script>: a live holder, a dead pid and a reused pid
  local s=$1 out rc
  ln -sfn "$me" "$L/$s-alpha"
  out=$(bash "$HERE/$s.sh" --project alpha 2>&1); rc=$?
  check "$s.sh: a live run holds the lock: exit 3" "$rc" 3
  check "$s.sh: one line names the script, project and holder" \
    "$(grep -c "^BUSY $s.sh --project alpha: another run (pid $$, started .*) holds $L/$s-alpha" <<<"$out"):$(grep -c . <<<"$out")" 1:1
  check "$s.sh: busy, so no gh or orca call" "$([ -e "$BOT_HOME/calls" ] && echo called || echo none)" none
  check "$s.sh: busy, so the holder's lock stays" "$(readlink "$L/$s-alpha")" "$me"
  rm -f "$L/$s-alpha"
  # A lock of a dead process is taken over.
  ln -s "$STALE" "$L/$s-alpha"
  bash "$HERE/$s.sh" --project alpha >/dev/null 2>&1; rc=$?
  check "$s.sh: a stale lock of a dead pid is taken over: the run goes on" "$rc" 0
  check "$s.sh: the run removes its own lock at the end" "$([ -L "$L/$s-alpha" ] && echo left || echo gone)" gone
  # A live pid with another start time is a reused pid: the lock is stale.
  ln -s "$$ Thu Jan  1 00:00:00 1970" "$L/$s-alpha"
  bash "$HERE/$s.sh" --project alpha >/dev/null 2>&1
  check "$s.sh: a reused pid (other start time) is a stale lock" "$?" 0
}
g_tz() { # A real run in another time zone and locale holds its lock for a run in C and UTC.
  touch "$BOT_HOME/hold"
  TZ=Asia/Tokyo LC_ALL=de_DE.UTF-8 bash "$HERE/pr_wait.sh" --project alpha >/dev/null 2>&1 &
  for _ in $(seq 1 250); do [ -L "$L/pr_wait-alpha" ] && break; sleep 0.02; done
  TZ=UTC LC_ALL=C bash "$HERE/pr_wait.sh" --project alpha >/dev/null 2>&1
  check "a holder in another TZ and locale: the second run exits 3" "$?" 3
  rm -f "$BOT_HOME/hold"; wait
}
g_ps() { # A ps that prints nothing: for a live holder, the lock holds (kill -0). For the run itself, it stops.
  local out
  ln -sfn "$me" "$L/pr_wait-alpha"
  PS_BLANK_PID=$$ PATH="$T/psshim:$PATH" bash "$HERE/pr_wait.sh" --project alpha >/dev/null 2>&1
  check "ps cannot read a live holder: the lock holds (exit 3)" "$?:$(readlink "$L/pr_wait-alpha")" "3:$me"
  rm -f "$L/pr_wait-alpha"
  out=$(PATH="$T/psshim:$PATH" bash -c 'export PS_BLANK_PID=$$; exec bash "$0" --project alpha' "$HERE/pr_wait.sh" 2>&1)
  check "ps cannot read the run's own start: ERROR, exit 1, no lock" "$?:$(grep -c '^ERROR pr_wait.sh: ps cannot read' <<<"$out"):$(ls "$L")" "1:1:"
}
g_take() { # Only the run that holds <lock>.take removes a stale lock: with .take held by another run, it waits and gives up.
  local out
  ln -sfn "$STALE" "$L/pr_wait-alpha"; mkdir "$L/pr_wait-alpha.take"
  out=$(bash "$HERE/pr_wait.sh" --project alpha 2>&1)
  check "a stale lock while .take is held: exit 3, could not take" "$?:$(grep -c 'could not take' <<<"$out")" 3:1
}
g_shim() { # The run under .take reads the lock again: a lock that went live in between stays.
  ln -sfn "$me" "$L/pr_wait-alpha"
  PATH="$T/shim:$PATH" bash "$HERE/pr_wait.sh" --project alpha >/dev/null 2>&1
  check "a lock that went live before the take: exit 3, and it stays" "$?:$(readlink "$L/pr_wait-alpha")" "3:$me"
}
g_other() { # A run removes only its own lock: a lock another run took in the meantime stays.
  touch "$BOT_HOME/hold"
  bash "$HERE/pr_wait.sh" --project alpha >/dev/null 2>&1 &
  for _ in $(seq 1 250); do [ -L "$L/pr_wait-alpha" ] && break; sleep 0.02; done
  ln -sfn "$me" "$L/pr_wait-alpha"; rm -f "$BOT_HOME/hold"; wait
  check "the end of a run leaves another run's lock" "$(readlink "$L/pr_wait-alpha")" "$me"
}
g_two() { # Two real runs at once: the second exits at once, the first goes on.
  local start out rc
  touch "$BOT_HOME/hold"
  ( bash "$HERE/pr_wait.sh" --project alpha > "$G/first" 2>&1; echo $? > "$G/first.rc" ) &
  for _ in $(seq 1 250); do [ -L "$L/pr_wait-alpha" ] && break; sleep 0.02; done
  start=$SECONDS; out=$(bash "$HERE/pr_wait.sh" --project alpha 2>&1); rc=$?
  check "two runs at once: the second exits 3" "$rc" 3
  # Allow 4-core CI scheduling delay while staying well under the 30 s hold cap.
  check "two runs at once: the second exits at once" "$([ $((SECONDS - start)) -le 5 ] && echo fast || echo slow)" fast
  check "two runs at once: the second says BUSY" "$(grep -c '^BUSY pr_wait.sh --project alpha' <<<"$out")" 1
  rm -f "$BOT_HOME/hold"; wait
  check "two runs at once: the first run ends with exit 0" "$(cat "$G/first.rc")" 0
  check "two runs at once: no lock is left" "$(ls "$L")" ""
}
# Many runs race for one lock: exactly one wins. race() holds the winner in its first fake call until
# the other five runs end, so a late run finds the lock held. A second call means two winners.
g_race_free() {
  check "6 runs at once: exactly one runs" "$(race pr_wait)" 1:5
}
g_race_stale() {
  ln -sfn "$STALE" "$L/pr_wait-alpha"
  check "6 runs at once on a stale lock: exactly one runs" "$(race pr_wait)" 1:5
}
g_racy() { # Atomic os.mkdir regression (#483): a racy mkdir in PATH (exiting 0 on existing dirs) cannot break .take exclusion.
  local out rc
  ln -sfn "$STALE" "$L/pr_wait-alpha"; mkdir -p "$L/pr_wait-alpha.take"
  out=$(PATH="$T/racymkdir:$PATH" bash "$HERE/pr_wait.sh" --project alpha 2>&1); rc=$?
  check "racy mkdir in PATH: held .take still blocks stale lock takeover (exit 3)" "$rc:$(grep -c 'could not take' <<<"$out")" "3:1"
  rmdir "$L/pr_wait-alpha.take"
  check "racy mkdir in PATH: 6 runs at once on a stale lock, exactly one wins" "$(PATH_PREFIX=$T/racymkdir race pr_wait)" "1:5"
}
g_race_cleanup() { # Concurrent stale lock contention under set -euo pipefail (cleanup.sh).
  ln -sfn "$STALE" "$L/cleanup-alpha"
  check "6 cleanup.sh runs (set -euo pipefail) on a stale lock: one wins" "$(race cleanup)" "1:5"
}
g_errors() { # Error paths offline.
  local s rc
  for s in pr_wait cleanup; do
    rm -f "$BOT_HOME/calls"
    ln -sfn "$STALE" "$L/$s-alpha"
    PATH="$T/pyfail:$PATH" bash "$HERE/$s.sh" --project alpha > "$G/out" 2> "$G/err"; rc=$?
    check "$s.sh: python3 fails on .take: exit 1, ERROR on stderr, no calls" "$rc:$(grep -c '^ERROR ' "$G/err"):$([ -e "$BOT_HOME/calls" ] && echo called || echo none)" "1:1:none"
    rm -f "$L/$s-alpha"
  done
  ln -sfn "$STALE" "$L/cleanup-alpha"
  FAKE_MKDIR_PY_RC=3 PATH="$T/pyfail:$PATH" bash "$HERE/cleanup.sh" --project alpha > "$G/out" 2> "$G/err"; rc=$?
  check "cleanup.sh: non-EEXIST os.mkdir exit 3 on .take: exit 1, ERROR on stderr" "$rc:$(grep -c '^ERROR ' "$G/err")" "1:1"
  rm -f "$L/cleanup-alpha"
  if [ "$(id -u)" -ne 0 ]; then
    ln -sfn "$STALE" "$L/cleanup-alpha"; chmod 500 "$L"
    bash "$HERE/cleanup.sh" --project alpha > "$G/out" 2> "$G/err"; rc=$?
    chmod 700 "$L"; rm -f "$L/cleanup-alpha"
    check "cleanup.sh: unwritable locks dir (EACCES) on .take: exit 1, ERROR on stderr" "$rc:$(grep -c '^ERROR ' "$G/err")" "1:1"
  fi
}
g_hung() { # <script>: run it with a limit of 1 s and keep its exit code, seconds and output for the checks. The caller sets FAKE_*.
  local start=$SECONDS out rc
  out=$(LOOP_CALL_SECS=1 perl -e 'alarm 30; exec @ARGV' bash "$HERE/$1.sh" --project alpha 2>&1); rc=$?
  printf '%s\n' "$rc" > "$G/rc"; printf '%s\n' $((SECONDS - start)) > "$G/secs"; printf '%s\n' "$out" > "$G/out"
}
run_group() { # <name> <function> [args]: the function runs in the background, in its own BOT_HOME and lock folder
  local g=$T/g$1; shift
  mkdir -p "$g/home/locks"
  ( cd "$g"; G=$g BOT_HOME=$g/home L=$g/home/locks; export BOT_HOME; "$@" ) > "$g/log" 2>&1 &
}
for s in cleanup status-sync pr_wait; do run_group "s_$s" g_scripts "$s"; done
FAKE_SLEEP=31.7 run_group h1 g_hung pr_wait
FAKE_SLEEP=31.7 run_group h2 g_hung status-sync
FAKE_SLEEP=31.7 run_group h3 g_hung cleanup
FAKE_STUBBORN=1 run_group h4 g_hung status-sync
for f in tz ps take shim other two race_free race_stale racy race_cleanup errors; do run_group "$f" "g_$f"; done
wait
for g in s_cleanup s_status-sync s_pr_wait tz ps take shim other two race_free race_stale racy race_cleanup errors; do cat "$T/g$g/log"; done

# A hung call is cut at the limit (LOOP_CALL_SECS), and the run fails and says which call.
cut() { [ "$(cat "$T/g$1/secs")" -le "$2" ] && echo cut || echo hung; }
check "a hung gh call: the run fails (exit 1)" "$(cat "$T/gh1/rc")" 1
check "a hung gh call: cut within a few seconds" "$(cut h1 4)" cut
check "a hung gh call: one TIMEOUT line names the call" "$(grep -c '^TIMEOUT after 1s: gh pr list' "$T/gh1/out")" 1
check "a hung call: no lock is left" "$(ls "$T/gh1/home/locks")" ""
check "a hung orca call in status-sync.sh: the run fails" "$([ "$(cat "$T/gh2/rc")" != 0 ] && echo failed || echo passed)" failed
check "a hung orca call in status-sync.sh: cut within a few seconds" "$(cut h2 4)" cut
check "a hung orca call in status-sync.sh: says TIMEOUT" "$(grep -c '^TIMEOUT after 1s: orca worktree ps' "$T/gh2/out")" 1
check "a hung orca call in cleanup.sh: the run fails and is cut" "$([ "$(cat "$T/gh3/rc")" != 0 ] && [ "$(cut h3 4)" = cut ] && echo cut || echo "rc $(cat "$T/gh3/rc")")" cut
check "a hung orca call in cleanup.sh: says TIMEOUT" "$(grep -c '^TIMEOUT after 1s: orca worktree ps' "$T/gh3/out")" 1
# A call that ignores TERM gets KILL one grace period later (1 s here), and the TERM goes to its whole process group.
# $SECONDS counts whole seconds, so 1 s call + 1 s grace reads as 1 to 3 s. The fake lives 20 s: a cut under 6 s is the KILL.
check "a call that ignores TERM: cut by KILL after the grace (TIMEOUT, 1 s to 6 s)" "$(grep -c '^TIMEOUT after 1s: orca' "$T/gh4/out"):$([ "$(cat "$T/gh4/secs")" -ge 1 ] && [ "$(cat "$T/gh4/secs")" -le 6 ] && echo cut || echo "rc $(cat "$T/gh4/rc"), $(cat "$T/gh4/secs") s")" 1:cut
check "the TERM reaches the call's child (its process group)" "$(cat "$T/gh4/home/child-term" 2>/dev/null)" term
# The cut kills the whole process group of the call, so the fake's own sleep goes too.
# Checked once, after every group ends: the stubborn case also runs a sleep 31.7 until its KILL.
sleep 0.5
check "a cut call leaves no process behind" "$(pgrep -fx 'sleep 31.7' | grep -c .)" 0
# Production defaults stay 0.2 s and 5 s when the two test variables are unset.
check "run-lock.sh keeps the 0.2 s .take retry default" "$(grep -c 'RUN_LOCK_RETRY_SECS:-0.2}' "$HERE/run-lock.sh")" 1
check "run-lock.sh keeps the 5 s TERM-to-KILL grace default" "$(grep -c 'LOOP_KILL_GRACE_SECS:-5}' "$HERE/run-lock.sh")" 1
[ -e "$T/failed" ] || echo "test-run-lock ok"
[ ! -e "$T/failed" ]
