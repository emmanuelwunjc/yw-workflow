# Sourced by cleanup.sh, status-sync.sh and pr_wait.sh after project.sh (yw-workflow #354).
#   run_lock     one run at a time per script and project. The lock is the symlink
#                $BOT_HOME/locks/<script>-<project> (RUN_LOCKS moves the folder). Its
#                target is "<pid> <start time of that pid>": `ln -s` makes it in one step,
#                and stock macOS has no flock. A second run prints one BUSY line and exits 3.
#                A lock whose pid is dead, or alive with another start time (a reused pid),
#                is stale: it is removed and taken over. The EXIT trap removes the lock.
#                A script with its own EXIT trap calls run_unlock in it.
#   RUN_LOCK_RETRY_SECS (default 0.2) is the wait between .take tries. Tests shorten it.
#   tl <s> cmd   runs cmd, cut at <s> seconds: TERM to its process group, KILL 5 s later (LOOP_KILL_GRACE_SECS),
#                one `TIMEOUT after <s>s: <cmd>` line on stderr, exit 124 (stock macOS has
#                no timeout binary, so perl does it).
#   gh, orca     every shell call is `tl $LOOP_CALL_SECS` (default 300, set below). A call that waits on a
#                write that must not stop halfway (orca worktree rm) uses `command orca`.
#                pr_wait.sh's Python gh calls use the same limit through subprocess.
# Diagnosis of 2026-11-29: runs overlapped on a machine at load 191 on 10 cores, and
# each run took 30 minutes in place of 2. No call was blocked, but none had a limit.
# The start time in one format for every caller: ps prints local time in the locale's words.
. "$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)/atomic-mkdir.sh"
run_lock_start() { LC_ALL=C TZ=UTC0 ps -o lstart= -p "$1" 2>/dev/null || true; }
run_lock() {
  local dir=${RUN_LOCKS:-$BOT_HOME/locks} me held pid now rc
  RUN_LOCK=$dir/$(basename "$0" .sh)-$PROJECT
  me="$$ $(run_lock_start $$)"
  [ "$me" != "$$ " ] || { echo "ERROR $(basename "$0"): ps cannot read the start time of this run, so no lock is taken. Stop." >&2; exit 1; }
  mkdir -p "$dir"
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if ln -s "$me" "$RUN_LOCK" 2>/dev/null; then RUN_LOCK_ME=$me; trap run_unlock EXIT; return 0; fi
    held=$(readlink "$RUN_LOCK") || continue
    pid=${held%% *} now=$(run_lock_start "${held%% *}")
    # Held: the same pid and start time. A live pid that ps cannot read also holds it.
    if [ "$held" = "$pid $now" ] || { [ -z "$now" ] && kill -0 "$pid" 2>/dev/null; }; then
      echo "BUSY $(basename "$0") --project $PROJECT: another run (pid $pid, started ${held#* }) holds $RUN_LOCK. This run exits." >&2
      exit 3
    fi
    # Stale. Only the run that holds <lock>.take removes a lock, and only the stale one it
    # read, so a new live lock is never removed. A .take over 1 minute old is from a run
    # that died in these two lines.
    find "$RUN_LOCK.take" -maxdepth 0 -mmin +1 -exec rmdir {} \; 2>/dev/null || true
    rc=0
    atomic_mkdir "$RUN_LOCK.take" || rc=$?
    case $rc in
      0)
        [ "$(readlink "$RUN_LOCK" 2>/dev/null)" = "$held" ] && rm -f "$RUN_LOCK"
        rmdir "$RUN_LOCK.take"
        ;;
      2)
        sleep "${RUN_LOCK_RETRY_SECS:-0.2}"
        ;;
      *)
        echo "ERROR $(basename "$0") --project $PROJECT: could not take $RUN_LOCK.take. This run exits." >&2
        exit 1
        ;;
    esac
  done
  echo "BUSY $(basename "$0") --project $PROJECT: could not take $RUN_LOCK in 10 tries. This run exits." >&2
  exit 3
}
run_unlock() { [ "$(readlink "$RUN_LOCK" 2>/dev/null)" = "${RUN_LOCK_ME:-}" ] && rm -f "$RUN_LOCK"; return 0; }
tl() {
  local g=${LOOP_KILL_GRACE_SECS:-5}
  case $g in ''|*[!0-9]*) g=5 ;; esac
  [ "$g" -ge 1 ] || g=5   # alarm 0 cancels the timer, so a zero grace would never send KILL
  perl -e '
    my $s = shift; my $g = shift; my $p = fork; defined $p or die "tl: fork: $!\n";
    if (!$p) { setpgrp(0, 0); exec { $ARGV[0] } @ARGV; print STDERR "tl: cannot run $ARGV[0]: $!\n"; exit 127 }
    my $cut = 0;
    $SIG{ALRM} = sub { kill($cut++ ? "KILL" : "TERM", -$p); alarm $g };
    alarm $s;
    while (waitpid($p, 0) == -1) { last unless $!{EINTR} }
    my $rc = $?; alarm 0;
    if ($cut) { kill "KILL", -$p; print STDERR "TIMEOUT after ${s}s: @ARGV\n"; exit 124 }
    exit($rc & 127 ? 128 + ($rc & 127) : $rc >> 8);
  ' "$1" "$g" "${@:2}"
}
# The one default of the limit. pr_wait.sh's Python reads it from the environment.
export LOOP_CALL_SECS=${LOOP_CALL_SECS:-300}
gh() { tl "$LOOP_CALL_SECS" gh "$@"; }
orca() { tl "$LOOP_CALL_SECS" orca "$@"; }
export -f tl gh orca
