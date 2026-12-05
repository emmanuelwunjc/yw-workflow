#!/bin/bash
# One sweep at a time counts slots and starts workers (review NIT 1, 2026-11-24: five sweeps ran at once,
# each passed slot.sh, and WORKERS read 9/8). The sweep takes it before step 5.2 of its first ticket and
# releases it after its last step 5.5, also when it stops early.
# Usage: start-guard.sh [--project <name>] take|release
# --project is taken and has no effect, so a wrapper can pass it to every loop script (yw-workflow #301).
# take: exit 0 when taken. The guard keeps its owner in <guard>/owner: the sweep's Orca session
#   (ORCA_AGENT_SESSION_ID), which every shell call of one sweep chat shares. Exit 1 when another sweep holds it:
#   the take leaves the mark <guard>/queued, so its queue goes to the holder (yw-workflow #363: on 2026-11-29 the
#   twenty sweeps at 23:52 and 23:55 found a live sweep starting 5 workers since 23:51, and started none). When
#   the guard is gone before the mark is written, the take tries again, so it takes the guard itself.
#   A take from the session that holds the guard exits 1 and leaves no mark: that run took it already.
#   A guard whose owner file is over 10 minutes old is from a sweep that died, so it is dropped first, with its
#   mark: the taker's own count holds that queue, because each sweep counts the free tickets anew. The age is
#   the owner file's, so a mark does not make a dead sweep's guard look new.
# release: exit 0 when the guard is freed, or was not there. Exit 1 when another session owns it: nothing is
#   removed (on 2026-11-25 a twenty sweep released after its refused take and removed a live guard).
#   Exit 3 when a refused take left its mark: the guard is freed too, and a QUEUED: line tells the holder to finish
#   the current run's report steps first, then run the sweep again, through take. A sweep that does not act on exit 3 is left as before this change: the queue
#   waits for the next sweep. With no session in the environment, release frees only a guard that names no
#   owner, and never exits 3.
#   release removes the mark only after its rmdir failed on it, so a mark written up to the rmdir that frees
#   the guard is never missed. A take whose mark comes after that rmdir finds no guard and takes it itself.
#   Marks that keep coming through three passes and one last rmdir give exit 1 and an ERROR: line, and the
#   guard and the last mark stay until the guard is stale.
#   release checks whether its own rmdir freed the guard instead of testing [ -d "$L" ], so a new sweep taking
#   the guard right after rmdir does not cause a false ERROR. When no guard exists, release exits 0 up front.
#   If a stale guard is taken over before rmdir succeeds, rmdir fails (freed stays 0), so release prints ERROR and exits 1.
# Why the refused sweep leaves its queue and does not wait: a hold of 5 starts lasts about 5 minutes, and the
#   sweep's shell calls stop at 120 s. A wait that long needs a background call, and a wait that ends loses the
#   queue. The run-lock.sh pid check does not fit: take and release are two short calls, with no live process
#   of the sweep between them, so the age is the only sign of a dead sweep.
# ponytail: two sweeps in one Orca session (e.g. subagents of one chat) share an owner, so the owner check
#   cannot tell them apart. Add a token that take prints and release takes when that happens.
# ponytail: two sweeps that both see one stale guard can both drop it, one after the other took a new one.
# The window is one stale guard per 10 minutes and a few milliseconds wide.
# One guard for all projects of the bot: the starts share one machine. It lives in $BOT_HOME/locks
# (START_LOCKS moves it, for tests).
[ -n "${START_LOCKS:-}" ] || [ -n "${BOT_HOME:-}" ] || { echo "BOT_HOME is not set: export the bot's home folder" >&2; exit 2; }
LOOP=$(cd "$(dirname "$0")" && pwd)
. "$LOOP/atomic-mkdir.sh"
L=${START_LOCKS:-$BOT_HOME/locks}/sweep-start
case "${1:-}" in --project) shift; shift ;; --project=*) shift ;; esac
ME=${ORCA_AGENT_SESSION_ID:-}
case "${1:-}" in
  take)
    mkdir -p "$(dirname "$L")"
    f=$L/owner; [ -e "$f" ] || f=$L
    [ -n "$(find "$f" -maxdepth 0 -mmin +10 2>/dev/null)" ] && rm -rf "$L"
    for _ in 1 2 3; do
      rc=0
      atomic_mkdir "$L" || rc=$?
      case $rc in
        0) printf '%s\n' "$ME" > "$L/owner"; exit 0 ;;
        2) ;;
        *) echo "ERROR: could not take lock $L" >&2; exit 1 ;;
      esac
      f=$L/owner; [ -e "$f" ] || f=$L
      since=$(date -r "$f" +%H:%M 2>/dev/null)
      if [ -n "$ME" ] && [ "$(cat "$L/owner" 2>/dev/null)" = "$ME" ]; then
        echo "sweep-start is held by this session since $since: this run took it already. Start no second run."
        exit 1
      fi
      if touch "$L/queued" 2>/dev/null; then
        echo "sweep-start held by another sweep since $since: start no worker in this run, and do not release. Your queue is left to that sweep: its release tells it to run again."
        exit 1
      fi
    done
    echo "sweep-start held by another sweep since $since: start no worker in this run, and do not release."
    exit 1 ;;
  release)
    [ -d "$L" ] || exit 0
    o=$(cat "$L/owner" 2>/dev/null)
    if [ -n "$o" ] && [ "$o" != "$ME" ]; then
      echo "NOT HELD: sweep-start is owned by session $o, and this run is ${ME:-no session}. Nothing removed: release only after a take that exited 0."
      exit 1
    fi
    rm -f "$L/owner"
    q=0 freed=0
    for _ in 1 2 3; do
      if rmdir "$L" 2>/dev/null; then freed=1; break; fi
      [ -e "$L/queued" ] && { q=1; rm -f "$L/queued"; }
    done
    # The last pass removed a mark: one more rmdir, so the loop never ends on a removed mark.
    [ $freed = 1 ] || { rmdir "$L" 2>/dev/null && freed=1; }
    [ $freed = 1 ] || { echo "ERROR: cannot remove $L" >&2; exit 1; }
    if [ $q = 1 ] && [ -n "$ME" ]; then
      echo "QUEUED: another sweep found the guard held and left its queue to you. The guard is free. Finish the current run's report steps first, then run the sweep again from step 1: count, keep, take the guard, start, release."
      exit 3
    fi
    exit 0 ;;
  *) echo "usage: start-guard.sh [--project <name>] take|release" >&2; exit 2 ;;
esac
