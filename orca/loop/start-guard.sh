#!/bin/bash
# One sweep at a time counts slots and starts workers (review NIT 1, 2026-11-24: five sweeps ran at once,
# each passed slot.sh, and WORKERS read 9/8). The sweep takes it before step 5.2 of its first ticket and
# releases it after its last step 5.5, also when it stops early.
# Usage: start-guard.sh [--project <name>] take|release
# --project is taken and has no effect, so a wrapper can pass it to every loop script (yw-workflow #301).
# take: exit 0 when taken. Exit 1 when another sweep holds it: the take leaves the mark <guard>/queued, so its
#   queue goes to the holder (yw-workflow #363: on 2026-11-29 the twenty sweeps at 23:52 and 23:55 found a live
#   sweep starting 5 workers since 23:51, and dropped 6 kept tickets). When the guard is gone before the mark is
#   written, the take tries again. A guard over 10 minutes old is from a sweep that died, so it is dropped first,
#   with its mark: the taker's own count holds that queue, because each sweep counts the free tickets anew.
# release: exit 0 when the guard is freed. Exit 3 when a refused take left its mark: the guard stays held and
#   renewed, the mark is removed, and a QUEUED: line tells the holder to count and start again, then release.
#   rmdir fails while the mark is in the guard, so a mark written up to the release is never missed.
# Why the refused sweep leaves its queue and does not wait: a hold of 5 starts lasts about 5 minutes, and the
#   sweep's shell calls stop at 120 s. A wait that long needs a background call, and a wait that ends loses the
#   queue. The run-lock.sh pid check does not fit: take and release are two short calls, with no live process
#   of the sweep between them, so the age is the only sign of a dead sweep.
# ponytail: a holder that gets a QUEUED line on each release serves each sweep that comes, and ends when the
#   sweeps stop. Add a round limit when one holder runs for an hour.
# ponytail: two sweeps that both see one stale guard can both drop it, one after the other took a new one.
# The window is one stale guard per 10 minutes and a few milliseconds wide.
# One guard for all projects of the bot: the starts share one machine. It lives in $BOT_HOME/locks
# (START_LOCKS moves it, for tests).
[ -n "${START_LOCKS:-}" ] || [ -n "${BOT_HOME:-}" ] || { echo "BOT_HOME is not set: export the bot's home folder" >&2; exit 2; }
L=${START_LOCKS:-$BOT_HOME/locks}/sweep-start
case "${1:-}" in --project) shift; shift ;; --project=*) shift ;; esac
case "${1:-}" in
  take)
    mkdir -p "$(dirname "$L")"
    find "$L" -maxdepth 0 -mmin +10 -exec rm -rf {} \; 2>/dev/null
    for _ in 1 2 3; do
      mkdir "$L" 2>/dev/null && exit 0
      since=$(date -r "$L" +%H:%M 2>/dev/null)
      if touch "$L/queued" 2>/dev/null; then
        echo "sweep-start held by another sweep since $since: start no worker in this run. Your queue is left to that sweep: it counts and starts again before it releases."
        exit 1
      fi
    done
    echo "sweep-start held by another sweep since $since: start no worker in this run"
    exit 1 ;;
  release)
    rmdir "$L" 2>/dev/null && exit 0
    [ -e "$L/queued" ] || exit 0
    rm -f "$L/queued"; touch "$L"
    echo "QUEUED: another sweep found the guard held and left its queue to you. Keep the guard: count and start again (the free work check, keep, start), then release again."
    exit 3 ;;
  *) echo "usage: start-guard.sh [--project <name>] take|release" >&2; exit 2 ;;
esac
