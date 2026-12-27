#!/bin/bash
# Cases of start.sh: start locks, reviewer and conflict starts, stale locks, working-agent and python3 checks.
set -u
TESTS=$(cd "$(dirname "$0")" && pwd); HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=start_test_lib.sh
. "$TESTS/start_test_lib.sh"

race() { # $1 = script. Prints how many workers started.
  rm -rf "$T/locks" "$T/starts"
  FAKE_RACE_SLEEP=1 START_LOCKS="$T/locks" bash "$1" 7 "$T/spec" 652 280 >/dev/null 2>>"$T/err" &
  FAKE_RACE_SLEEP=1 START_LOCKS="$T/locks" bash "$1" 7 "$T/spec" 652 280 >/dev/null 2>>"$T/err" &
  wait
  wc -l < "$T/starts" 2>/dev/null | tr -d ' ' || echo 0
}

check "two parallel starts: one worker" "$(race "$HERE/start.sh")" 1

# Reviewer starts: "start.sh - <spec> pr-<n>" takes locks/pr-<n>-<spec name>. Two sweeps that both see "no-reviewer" on PR 701 start one adversarial reviewer.
prace() { # $1 = script, $2 = spec (default adversarial.txt), $3 = PR (default 701). Prints how many workers started.
  rm -rf "$T/locks" "$T/starts"
  FAKE_RACE_SLEEP=1 START_LOCKS="$T/locks" bash "$1" - "$T/${2:-adversarial.txt}" pr-${3:-701} >/dev/null 2>>"$T/err" &
  FAKE_RACE_SLEEP=1 START_LOCKS="$T/locks" bash "$1" - "$T/${2:-adversarial.txt}" pr-${3:-701} >/dev/null 2>>"$T/err" &
  wait
  wc -l < "$T/starts" 2>/dev/null | tr -d ' ' || echo 0
}
check "two parallel reviewer starts on one PR: one worker" "$(prace "$HERE/start.sh")" 1
# Sweep step 7.2 "conflict": two sweeps that both see "WAIT 774 conflict" start one conflict worker.
cp "$T/spec" "$T/conflict.txt"
check "two parallel conflict starts on one PR: one worker" "$(prace "$HERE/start.sh" conflict.txt 774)" 1
# The lock drops when a review newer than the lock is on the PR, or after 3 hours.
rm -rf "$T/starts"; mkdir -p "$T/locks/pr-701-adversarial"
echo "2999-01-01T00:00:00Z" > "$T/comments"
START_LOCKS="$T/locks" bash "$HERE/start.sh" - "$T/adversarial.txt" pr-701 >/dev/null 2>>"$T/err"
check "a review newer than the lock drops it" "$(wc -l < "$T/starts" 2>/dev/null | tr -d ' ')" 1
rm -rf "$T/starts"; mkdir -p "$T/locks/pr-701-adversarial"
echo "2000-01-01T00:00:00Z" > "$T/comments"
START_LOCKS="$T/locks" bash "$HERE/start.sh" - "$T/adversarial.txt" pr-701 >/dev/null 2>>"$T/err"
check "an older review keeps the lock" "$( [ -f "$T/starts" ] && echo started || echo none)" none
touch -t 202601010000 "$T/locks/pr-701-adversarial"
START_LOCKS="$T/locks" bash "$HERE/start.sh" - "$T/adversarial.txt" pr-701 >/dev/null 2>>"$T/err"
check "a 3-hour-old reviewer lock is dropped" "$(wc -l < "$T/starts" 2>/dev/null | tr -d ' ')" 1
rm -f "$T/comments"
# gh fails while a reviewer lock exists: no start (fail closed).
rm -rf "$T/starts"; mkdir -p "$T/locks/pr-701-adversarial"; touch -t 202601010000 "$T/locks/pr-701-adversarial"
mv "$T/bin/gh" "$T/gh.keep"; printf '#!/bin/bash\nexit 1\n' | wbin gh
START_LOCKS="$T/locks" bash "$HERE/start.sh" - "$T/adversarial.txt" pr-701 >/dev/null 2>>"$T/err"
check "gh fails on a reviewer lock: no start" "$( [ -f "$T/starts" ] && echo started || echo none)" none
mv "$T/gh.keep" "$T/bin/gh"

# A lock is dropped once the lane says the ticket is done, and after 3 hours.
rm -rf "$T/starts"; mkdir -p "$T/locks/652"; touch -t 202601010000 "$T/locks/652"
START_LOCKS="$T/locks" bash "$HERE/start.sh" 7 "$T/spec" 652 280 >/dev/null 2>>"$T/err"
check "a 3-hour-old lock is dropped" "$(wc -l < "$T/starts" | tr -d ' ')" 1
rm -rf "$T/starts"; mkdir -p "$T/locks/652"
echo "2999-01-01T00:00:00Z Ticket #652 done: PR #700" > "$T/comments"
START_LOCKS="$T/locks" bash "$HERE/start.sh" 7 "$T/spec" 652 280 >/dev/null 2>>"$T/err"
check "a lock is dropped after the done comment" "$(wc -l < "$T/starts" | tr -d ' ')" 1
# A fresh "worked by" with no later "done" stops the start, and leaves no lock behind.
rm -rf "$T/starts" "$T/locks"
echo "$(date -u +%FT%TZ) Ticket #652 worked by razorbill, since now" > "$T/comments"
START_LOCKS="$T/locks" bash "$HERE/start.sh" 7 "$T/spec" 652 280 >/dev/null 2>>"$T/err"
check "a live worked-by comment stops the start" "$( [ -f "$T/starts" ] && echo started || echo none)" none
check "the refused start drops its lock" "$( [ -d "$T/locks/652" ] && echo kept || echo dropped)" dropped
# A working agent whose task names #652 stops the start.
rm -f "$T/comments"
wbin orca <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "worktree create") echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "worktree ps") echo '{"result":{"worktrees":[{"path":"/w/x","agents":[{"state":"working","prompt":"Task: fix #652 now"}]}],"truncated":false}}' ;;
  "orchestration worker-start") echo x >> "$T/starts"; echo "dispatchId=d workspace=id::/w/y" ;;
esac
ORCA
START_LOCKS="$T/locks" bash "$HERE/start.sh" 7 "$T/spec" 652 280 >/dev/null 2>>"$T/err"
check "a working agent on #652 stops the start" "$( [ -f "$T/starts" ] && echo started || echo none)" none
# A "worked by" older than 3 hours with no "done": stale, unless an agent (working or done) still names #652.
old=$(date -u -v-4H +%FT%TZ 2>/dev/null || date -u -d '4 hours ago' +%FT%TZ)
echo "$old Ticket #652 worked by razorbill, since then" > "$T/comments"
ps_agent() { # $1 = agent state, or "" for an empty ps
  if [ -n "$1" ]; then a='{"path":"/w/x","agents":[{"state":"'$1'","prompt":"Task: fix #652 now"}]}'; else a=; fi
  printf '#!/bin/bash\ncase "$1 $2" in\n  "worktree create") echo '"'"'{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}'"'"' ;;\n  "worktree ps") echo '"'"'{"result":{"worktrees":[%s],"truncated":false}}'"'"' ;;\n  "orchestration worker-start") echo x >> "$T/starts"; echo "dispatchId=d workspace=id::/w/y" ;;\nesac\n' "$a" | wbin orca
}
for st in "" done; do
  rm -rf "$T/starts" "$T/locks"; ps_agent "$st"
  START_LOCKS="$T/locks" bash "$HERE/start.sh" 7 "$T/spec" 652 280 >/dev/null 2>>"$T/err"
  want=$([ -z "$st" ] && echo started || echo none)
  check "a 4-hour-old worked-by, agent state '${st:-none}'" "$( [ -f "$T/starts" ] && echo started || echo none)" "$want"
done
# python3 fails: the start stops (fail closed) and leaves no lock.
rm -rf "$T/starts" "$T/locks"; ps_agent ""
printf '#!/bin/bash\nexit 1\n' | wbin python3
SKIP_LOOP1_GATE=1 START_LOCKS="$T/locks" bash "$HERE/start.sh" 7 "$T/spec" 652 280 >/dev/null 2>>"$T/err"
check "python3 fails: no start" "$( [ -f "$T/starts" ] && echo started || echo none)" none
check "python3 fails: no lock left" "$( [ -d "$T/locks/652" ] && echo kept || echo dropped)" dropped
rm -f "$T/bin/python3"

# The ticket argument is a positive whole number, else exit 2 before any lock. The folder beside $LOCKS stays.
rm -f "$T/comments"
bad_ticket() { # $1 = ticket, $2 = SKIP_LOOP1_GATE. Prints the exit code, the worker and the two old folders.
  local rc=0
  rm -rf "$T/starts" "$T/locks" "$T/victim"; mkdir -p "$T/locks/keep" "$T/victim"
  touch -t 202601010000 "$T/locks/keep" "$T/locks" "$T/victim"
  SKIP_LOOP1_GATE=$2 START_LOCKS="$T/locks" bash "$HERE/start.sh" 7 "$T/spec" "$1" 280 >/dev/null 2>&1 || rc=$?
  echo "$rc:$([ -f "$T/starts" ] && echo started || echo none):$([ -d "$T/victim" ] && echo kept || echo gone):$(ls "$T/locks" | tr '\n' ' ')"
}
for n in ../victim keep/../../victim . .. keep 0 007 652x '##652' '652 ' $'652\n..' pr-0; do
  for skip in 0 1; do check "ticket '$n' (skip $skip): exit 2, nothing changes" "$(bad_ticket "$n" $skip)" "2:none:kept:keep "; done
done
for n in 652 '#652'; do
  rm -rf "$T/starts" "$T/locks"
  START_LOCKS="$T/locks" bash "$HERE/start.sh" 7 "$T/spec" "$n" 280 >/dev/null 2>>"$T/err"
  check "ticket '$n' still starts" "$( [ -f "$T/starts" ] && echo started || echo none)" started
done

# drop_unchanged_lock removes only a direct child of $LOCKS whose mtime did not change.
drop() { # $1 = $LOCKS, $2 = folder, $3 = mtime (default: now on disk). Prints the exit code and what is left.
  local rc=0
  LOCKS=$1 bash -c '. "$1/start_lock.sh" && drop_unchanged_lock "$2" "$3"' _ "$HERE" "$2" "${3:-$(date -r "$2" +%s)}" >/dev/null 2>&1 || rc=$?
  echo "$rc:$(cd "$T/drop" && find . -mindepth 1 | LC_ALL=C sort | tr '\n' ' ')"
}
drop_setup() { rm -rf "$T/drop"; mkdir -p "$T/drop/locks/652" "$T/drop/out"; }
all="./locks ./locks/652 ./out "
D=$T/drop
drop_setup; check "drop: a lock in \$LOCKS goes" "$(drop "$D/locks" "$D/locks/652")" "0:./locks ./out "
drop_setup; check "drop: a changed mtime stays" "$(drop "$D/locks" "$D/locks/652" 1)" "1:$all"
for p in out locks locks/. locks/.. locks/652/ locks/652/.. locks/../out; do
  drop_setup; check "drop: $p stays" "$(drop "$D/locks" "$D/$p")" "1:$all"
done
drop_setup; check "drop: an empty \$LOCKS removes nothing" "$(drop "" "$D/locks/652")" "1:$all"
drop_setup; ln -s . "$D/locks/self"
check "drop: a link to \$LOCKS itself stays" "$(drop "$D/locks" "$D/locks/self")" "1:./locks ./locks/652 ./locks/self ./out "
drop_setup; ln -s locks "$D/alias"
check "drop: \$LOCKS through a link still drops its lock" "$(drop "$D/alias" "$D/locks/652")" "0:./alias ./locks ./out "

[ $fail = 0 ] || [ ! -f "$T/err" ] || cat "$T/err"; exit $fail
