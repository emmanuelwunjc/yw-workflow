#!/bin/bash
# Test stall.sh on a temp log. No network. Usage: bash test-stall.sh
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
cd "$T"
export STARTS_LOG="$T/starts.log" BOT_HOME=$T/home
# Two fake projects: alpha runs by default (run), beta (runb) keeps its own stall track.
echo '{"projects": {"alpha": {"repo": "o/alpha"}, "beta": {"repo": "o/beta"}}}' > "$T/projects.json"
export PROJECTS_JSON=$T/projects.json
fail=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: want $3, got $2"; fail=1; fi; }
run() { bash "$HERE/stall.sh" --project alpha "$@" >/dev/null 2>&1; echo $?; }   # exit 1 = STALL
runb() { bash "$HERE/stall.sh" --project beta "$@" >/dev/null 2>&1; echo $?; }
fresh() { rm -f "$STARTS_LOG"; }

fresh; check "one stalled run: no alarm" "$(run 5 0 6 0)" 0
check "two stalled runs in a row: STALL" "$(run 5 0 6 0)" 1
check "the log has one line per run" "$(wc -l < "$STARTS_LOG" | tr -d ' ')" 2
check "a log line holds free and started" "$(tail -1 "$STARTS_LOG" | grep -c 'free=5 started=0')" 1
check "a third stalled run: no second STALL" "$(run 5 0 6 0)" 0
check "a fourth stalled run: no second STALL" "$(run 5 0 6 0)" 0
run 5 1 6 0 >/dev/null; run 5 0 6 0 >/dev/null
check "a new stall after a start: STALL again" "$(run 5 0 6 0)" 1
fresh; run 5 1 6 0 >/dev/null; check "a run that started a worker breaks the pair" "$(run 5 0 6 0)" 0
fresh; run 0 0 6 0 >/dev/null; check "no FREE ticket: no stall" "$(run 0 0 6 0)" 0
fresh; run 3 0 0 0 >/dev/null; check "at the worker cap: no stall" "$(run 3 0 0 0)" 0
fresh; run 3 0 -2 0 >/dev/null; check "room below 0 counts as 0: no stall" "$(run 3 0 -1 0)" 0
check "room below 0 is logged as 0" "$(tail -1 "$STARTS_LOG" | grep -c ' room=0 ')" 1
fresh; run 2 0 6 2 >/dev/null; check "every FREE ticket explained (owner wait, worker, clash): no stall" "$(run 2 0 6 2)" 0
fresh; run 3 0 6 1 >/dev/null; check "one explained of three FREE: STALL" "$(run 3 0 6 1)" 1
fresh; run 5 0 6 0 >/dev/null; echo "2026-11-24 15:00:00 EST pr=793 conflict sent to its worker" >> "$STARTS_LOG"
check "a PR action line between two stalled runs: STALL" "$(run 5 0 6 0)" 1
fresh; check "bad input: exit 2" "$(run 5 x 6 0)" 2
check "bad input writes no log line" "$([ -f "$STARTS_LOG" ] && echo written || echo none)" none
check "minus sign only on room: exit 2" "$(run -5 0 6 0)" 2
fresh; run 5 0 6 0 >/dev/null; check "a stalled alpha run, then a stalled beta run: no STALL for beta" "$(runb 5 0 6 0)" 0
check "alpha's second stalled run with a beta line between: STALL" "$(run 5 0 6 0)" 1
check "a log line names its project" "$(grep -c ' project=beta free=5 ' "$STARTS_LOG")" 1
check "two projects and no --project: exit 2" "$(bash "$HERE/stall.sh" 5 0 6 0 >/dev/null 2>&1; echo $?)" 2
check "no BOT_HOME: exit 2" "$(env -u BOT_HOME bash "$HERE/stall.sh" --project alpha 5 0 6 0 >/dev/null 2>&1; echo $?)" 2
# The PR cap (#364): a run at the cap is the bot's own work (the open PRs), never a STALL to the owner.
cap() { bash "$HERE/stall.sh" --project alpha --cap "$@" 2>&1; }
fresh; cap >/dev/null; out=$(cap); rc=$?
check "two cap runs in a row: no STALL, exit 0" "$rc $(grep -c '^STALL' <<<"$out")" "0 0"
check "a cap run says to work the open PRs" "$(grep -c '^CAP: .*review, fix or merge the open PRs' <<<"$out")" 1
check "a cap run logs stalled=0" "$(tail -1 "$STARTS_LOG" | grep -c ' stalled=0 alarm=0 cap=1')" 1
fresh; run 5 0 6 0 >/dev/null; cap >/dev/null; check "stalled, cap, stalled: no STALL" "$(run 5 0 6 0)" 0
check "stalled, cap, stalled, stalled: STALL" "$(run 5 0 6 0)" 1
check "--cap with counts: exit 2" "$(cap 5 0 6 0 >/dev/null; echo $?)" 2
# A drop "clash with <PR or ticket>" names its number after the four counts (2026-11-30: the sweep held
# tickets "after #2095" though #2095 had closed). A closed PR or ticket holds nothing: that drop is unexplained.
# The fake gh answers gh api repos/<repo>/issues/<n> --jq .state as GitHub does: "closed" for a merged PR.
mkdir -p "$T/bin"; printf '%s\n' '#!/bin/bash' \
  '[ "$1 $2 $4" = "api repos/o/alpha/issues/${2##*/} .state" ] || exit 9; s=$(grep "^${2##*/} " "$GH_STATES" | cut -d" " -f2); [ -n "$s" ] || exit 1; echo "$s"' > "$T/bin/gh"
chmod +x "$T/bin/gh"; export GH_STATES=$T/states PATH="$T/bin:$PATH"
printf '2099 closed\n2100 open\n2101 closed\n2095 closed\n' > "$GH_STATES"   # 2099 a merged PR, 2101 a closed PR, 2095 a closed ticket
fresh; run 3 0 6 3 2099 >/dev/null; check "three drops, one a clash with a MERGED PR, twice: STALL" "$(run 3 0 6 3 2099)" 1
check "the log counts the false clash as unexplained" "$(tail -1 "$STARTS_LOG" | grep -c ' explained=2 ')" 1
fresh; out=$(bash "$HERE/stall.sh" --project alpha 3 0 6 3 2099 2>&1)
check "a clash with a MERGED PR prints a FALSE WAIT line" "$(grep -c '^FALSE WAIT: .*#2099 is closed' <<<"$out")" 1
fresh; run 3 0 6 3 2095 >/dev/null; check "a clash with a CLOSED ticket, twice: STALL" "$(run 3 0 6 3 2095)" 1
fresh; run 3 0 6 3 2101 >/dev/null; check "a clash with a CLOSED PR, twice: STALL" "$(run 3 0 6 3 2101)" 1
fresh; run 3 0 6 3 2100 >/dev/null; check "a clash with an OPEN PR is explained: no stall" "$(run 3 0 6 3 2100)" 0
fresh; run 2 0 6 2 2099 2101 >/dev/null; check "two false clashes of two drops, twice: STALL" "$(run 2 0 6 2 2099 2101)" 1
check "more clash numbers than explained drops: exit 2" "$(run 1 0 6 0 2099)" 2
fresh; run 3 0 6 3 2999 >/dev/null; check "gh cannot read the number: the drop stays explained" "$(run 3 0 6 3 2999)" 0
check "a clash that is not a number: exit 2" "$(run 3 0 6 3 '#2099')" 2
# Guard-refused sweeps (#334): exit 1 from start-guard.sh take leaves the queue to the guard holder, never a STALL.
fresh; out=$(bash "$HERE/stall.sh" --project alpha --guard-refused 5 0 6 0 2>&1); rc=$?
out2=$(bash "$HERE/stall.sh" --project alpha --guard-refused 5 0 6 0 2>&1); rc2=$?
check "two guard-refused runs in a row: no STALL, exit 0" "$rc $rc2 $(grep -c '^STALL' <<<"$out$out2")" "0 0 0"
check "a guard-refused run logs counts, stalled=0, and guard_refused=1" "$(tail -1 "$STARTS_LOG" | grep -c ' project=alpha free=5 started=0 room=6 explained=0 stalled=0 alarm=0 guard_refused=1$')" 1
fresh; run 5 0 6 0 >/dev/null; run --guard-refused 5 0 6 0 >/dev/null
check "stalled, guard-refused, stalled: no STALL" "$(run 5 0 6 0)" 0
check "stalled, guard-refused, stalled, stalled: STALL" "$(run 5 0 6 0)" 1
fresh; out=$(bash "$HERE/stall.sh" --project alpha --guard-refused 3 0 6 3 2099 2>&1); rc=$?
check "guard-refused with a closed clash: exit 0, no FALSE WAIT, no STALL" "$rc $(grep -c '^FALSE WAIT\|^STALL' <<<"$out")" "0 0"
fresh; check "--guard-refused without counts: exit 2" "$(run --guard-refused)" 2
check "--guard-refused with --cap: exit 2" "$(run --guard-refused --cap)" 2
check "--cap with --guard-refused: exit 2" "$(run --cap --guard-refused)" 2
check "invalid --guard-refused calls write no log line" "$([ -f "$STARTS_LOG" ] && echo written || echo none)" none
fresh; unset STARTS_LOG; run 5 0 6 0 >/dev/null
check "the default log is BOT_HOME/logs/starts.log" "$(grep -c ' project=alpha free=5 ' "$BOT_HOME/logs/starts.log")" 1
exit $fail
