#!/bin/bash
# usage: stall.sh [--project <name>] [--guard-refused] <free> <started> <room> <explained> [<clash n>...] | --cap   (STARTS_LOG=<path> moves the log)
# The sweep's stall tripwire (retro of 2026-11-24: the sweep said "started no worker" for hours).
#   <free>       the count of FREE: lines of the free work check
#   <started>    the workers this run started
#   <room>       the most workers this run may start: the number on the SLOTS: line of the free work
#                check (slots.py computes it, and its head comment defines it). A room below 0 counts as 0.
#   <explained>  the FREE tickets it dropped as "waits on the owner", "has a worker" or "clash with"
#   <clash n>    the number of each "clash with <PR or ticket>" drop, one per drop (so at most <explained>).
#                Pass no ticket kept in this run. stall.sh reads its state with gh api .../issues/<n>, which
#                answers for a PR and a ticket. A closed one (a merged or closed PR, a closed ticket) holds
#                nothing: that drop counts as unexplained, and a "FALSE WAIT:" line names it (2026-11-30: a
#                sweep held tickets "after #2095" though #2095 had closed). A number gh cannot read stays explained.
# A run is stalled when started = 0, room >= 1, and explained < free (so free >= 1).
# It appends one line to $BOT_HOME/logs/starts.log. It reads only its own "project=<name> free=" lines,
# because the sweep also logs PR actions there, and each project stalls on its own.
# The "alarm=1" field marks a stall already named.
# Exit 1 and a "STALL:" line when this run and the run before it are both stalled, once per stall:
# the alarm stays set while the stall goes on, and clears on the first run that is not stalled.
#   --guard-refused  start-guard.sh take exited 1 in this sweep: another sweep holds the guard and got
#                    this run's queue. Logs the run with stalled=0 guard_refused=1, never fires STALL:, and
#                    breaks a stall pair.
#   --cap        in place of the four counts: the free work check printed a CAP: line (too many open PRs).
#                A cap run is never stalled, so it never fires and it breaks a stall pair. It prints one
#                CAP: line: the bot moves the open PRs (sweep step 6), and the cap itself never goes to
#                Needs you (#364: a cap stall went to the owner as Needs you on 2026-11-30).
# Exit 2: bad input. Test: bash test-stall.sh
set -u
LOOP=$(cd "$(dirname "$0")" && pwd); . "$LOOP/project.sh" "$@"; set -- ${ARGS[@]+"${ARGS[@]}"}
[ "$ALL_PROJECTS" = 0 ] || { echo "stall.sh takes one project" >&2; exit 2; }
LOG=${STARTS_LOG:-$BOT_HOME/logs/starts.log}
guard_refused=0
if [ "${1:-}" = --guard-refused ]; then
  guard_refused=1
  shift
fi
if [ "${1:-}" = --cap ]; then
  [ "$guard_refused" = 0 ] && [ $# -eq 1 ] || { sed -n '2p' "$0" >&2; exit 2; }
  mkdir -p "$(dirname "$LOG")"
  echo "$(TZ=America/New_York date '+%F %T %Z') project=$PROJECT free=0 started=0 room=0 explained=0 stalled=0 alarm=0 cap=1" >> "$LOG"
  echo "CAP: at the open PR cap. Start nothing. The bot must review, fix or merge the open PRs (sweep step 6). The cap itself never goes to Needs you"
  exit 0
fi
[ $# -ge 4 ] || { sed -n '2p' "$0" >&2; exit 2; }
for n in "$1" "$2" "$4" "${3#-}" "${@:5}"; do case "$n" in ''|*[!0-9]*) echo "not a count: $n" >&2; exit 2 ;; esac; done
[ $(($# - 4)) -le "$4" ] || { echo "more clash numbers ($(($# - 4))) than explained drops ($4)" >&2; exit 2; }
room=$3; [ "$room" -ge 0 ] || room=0
explained=$4
if [ "$guard_refused" = 0 ] && [ $# -gt 4 ]; then
  . "$LOOP/run-lock.sh"; R=$(pget repo) || exit 2
  for n in "${@:5}"; do
    [ "$(gh api "repos/$R/issues/$n" --jq .state 2>/dev/null)" = closed ] || continue
    explained=$((explained - 1))
    echo "FALSE WAIT: a FREE ticket was dropped as a clash with #$n, but #$n is closed. It holds nothing: start the ticket"
  done
fi
mkdir -p "$(dirname "$LOG")"
stalled=0; [ "$guard_refused" = 0 ] && [ "$2" -eq 0 ] && [ "$room" -ge 1 ] && [ "$explained" -lt "$1" ] && stalled=1
# The last run: was it stalled, and was its stall already named?
prev=$(grep " project=$PROJECT free=" "$LOG" 2>/dev/null | tail -1 | grep -o 'stalled=[01] alarm=[01]')
alarm=0; fire=0
if [ $stalled = 1 ] && [ "${prev%% *}" = stalled=1 ]; then
  alarm=1; [ "${prev##* }" = alarm=1 ] || fire=1
fi
extra=""; [ "$guard_refused" = 1 ] && extra=" guard_refused=1"
echo "$(TZ=America/New_York date '+%F %T %Z') project=$PROJECT free=$1 started=$2 room=$room explained=$explained stalled=$stalled alarm=$alarm$extra" >> "$LOG"
[ $fire = 1 ] || exit 0
echo "STALL: two sweeps in a row had $1 FREE tickets and room for $room workers, and started none"
exit 1
