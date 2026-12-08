#!/bin/bash
# Test the start lock of start.sh against a fake gh and orca. No network. Usage: bash test-start.sh
# Two sweeps start ticket #652 at the same time: exactly one may start a worker.
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir "$T/bin"
# Fake gh: lane comments come from $T/comments. Fake orca: an empty ps; worker-start
# waits a moment (both racers pass the re-reads first) and counts each start.
cat > "$T/bin/gh" <<'GH'
#!/bin/bash
case " $* " in
  *" issue develop "* | *" -X DELETE "*) ;;
  *" pr list "* | *"/git/matching-refs/"*) echo '[]' ;;
  *" --json labels,title "*)
    if [ -f "$T/issue-json" ]; then cat "$T/issue-json"; else echo '{"labels":[{"name":"type:bug"}],"title":"Missing data line"}'; fi ;;
  *" --json body "*)
    if [ -f "$T/issue-body" ]; then cat "$T/issue-body"; else echo '{"body":""}'; fi ;;
  *"/pulls/"*"/reviews "*)
    pr=$(echo "$*" | sed -n 's#.*pulls/\([0-9]*\)/reviews.*#\1#p')
    f="$T/reviews-$pr.json"
    [ -f "$f" ] || f="$T/reviews-json"
    raw=$([ -f "$f" ] && cat "$f" || echo '[]')
    if [[ " $* " == *" --slurp "* ]]; then echo "[$raw]"; else echo "$raw"; fi ;;
  *) cat "$T/comments" 2>/dev/null ;;
esac
exit 0
GH
cat > "$T/bin/orca" <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "worktree create") echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "worktree ps") echo '{"result":{"worktrees":[]}}' ;;
  "orchestration worker-start") sleep 1; echo x >> "$T/starts"; echo "dispatchId=d$$ workspace=id::/w/$$" ;;
esac
ORCA
chmod +x "$T/bin/"*
echo "fix #652" > "$T/spec"
export T PATH="$T/bin:$PATH" HOME="$T/user-home" SUBMIT_WAIT_SECS=0 CLOSE_POLL_SECS=1  # a watcher that start.sh leaves ends with $T
mkdir -p "$HOME"
# A fake bot home and two fake projects. alpha has its own worker rules (a path under BOT_HOME).
export BOT_HOME=$T/home; mkdir -p "$BOT_HOME"; echo "Alpha rule: read ALPHA.md first." > "$BOT_HOME/rules-alpha.txt"
cat > "$T/projects.json" <<J
{"projects": {
  "alpha": {"repo": "o/alpha", "orca_repo_id": "rid-alpha", "worker_rules": "rules-alpha.txt"},
  "beta":  {"repo": "o/beta",  "orca_repo_id": "rid-beta"}}}
J
jq '{projects: {alpha: .projects.alpha}}' "$T/projects.json" > "$T/alpha.json"
export PROJECTS_JSON=$T/alpha.json
fail=0

race() { # $1 = script. Prints how many workers started.
  rm -rf "$T/locks" "$T/starts"
  START_LOCKS="$T/locks" bash "$1" 7 "$T/spec" 652 280 >/dev/null 2>>"$T/err" &
  START_LOCKS="$T/locks" bash "$1" 7 "$T/spec" 652 280 >/dev/null 2>>"$T/err" &
  wait
  wc -l < "$T/starts" 2>/dev/null | tr -d ' ' || echo 0
}
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: want $3, got $2"; fail=1; fi; }

check "two parallel starts: one worker" "$(race "$HERE/start.sh")" 1

# Reviewer starts: "start.sh - <spec> pr-<n>" takes locks/pr-<n>-<spec name>. Two sweeps that both
# see "no-reviewer" on PR 701 start one adversarial reviewer.
cp "$T/spec" "$T/adversarial.txt"
prace() { # $1 = script, $2 = spec (default adversarial.txt), $3 = PR (default 701). Prints how many workers started.
  rm -rf "$T/locks" "$T/starts"
  START_LOCKS="$T/locks" bash "$1" - "$T/${2:-adversarial.txt}" pr-${3:-701} >/dev/null 2>>"$T/err" &
  START_LOCKS="$T/locks" bash "$1" - "$T/${2:-adversarial.txt}" pr-${3:-701} >/dev/null 2>>"$T/err" &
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
mv "$T/bin/gh" "$T/gh.keep"; printf '#!/bin/bash\nexit 1\n' > "$T/bin/gh"; chmod +x "$T/bin/gh"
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
cat > "$T/bin/orca" <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "worktree create") echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "worktree ps") echo '{"result":{"worktrees":[{"path":"/w/x","agents":[{"state":"working","prompt":"Task: fix #652 now"}]}]}}' ;;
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
  printf '#!/bin/bash\ncase "$1 $2" in\n  "worktree create") echo '"'"'{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}'"'"' ;;\n  "worktree ps") echo '"'"'{"result":{"worktrees":[%s]}}'"'"' ;;\n  "orchestration worker-start") echo x >> "$T/starts"; echo "dispatchId=d workspace=id::/w/y" ;;\nesac\n' "$a" > "$T/bin/orca"
}
for st in "" done; do
  rm -rf "$T/starts" "$T/locks"; ps_agent "$st"
  START_LOCKS="$T/locks" bash "$HERE/start.sh" 7 "$T/spec" 652 280 >/dev/null 2>>"$T/err"
  want=$([ -z "$st" ] && echo started || echo none)
  check "a 4-hour-old worked-by, agent state '${st:-none}'" "$( [ -f "$T/starts" ] && echo started || echo none)" "$want"
done
# python3 fails: the start stops (fail closed) and leaves no lock.
rm -rf "$T/starts" "$T/locks"; ps_agent ""
printf '#!/bin/bash\nexit 1\n' > "$T/bin/python3"; chmod +x "$T/bin/python3"
START_LOCKS="$T/locks" bash "$HERE/start.sh" 7 "$T/spec" 652 280 >/dev/null 2>>"$T/err"
check "python3 fails: no start" "$( [ -f "$T/starts" ] && echo started || echo none)" none
check "python3 fails: no lock left" "$( [ -d "$T/locks/652" ] && echo kept || echo dropped)" dropped
rm -f "$T/bin/python3"

# The brief sits unsent in the worker's input box. start.sh sends Enter again, at most 3 times.
# Fake orca: the screen lines come from $T/screen, the read source from $T/source. Each Enter
# is counted. After $T/clear_after Enters the input box is empty (the brief was sent), and the
# sent brief shows as "❯ fix #652" in the history above it.
cat > "$T/bin/orca" <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "worktree create") echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "orchestration worker-start") echo "dispatchId=d workspace=id::/w/y terminal=term_t" ;;
  "terminal read") n=$(cat "$T/enters" 2>/dev/null | wc -l)
    if [ "$n" -ge "$(cat "$T/clear_after")" ]; then f="$T/sent"; else f="$T/screen"; fi
    python3 -c 'import sys, json; print(json.dumps({"result": {"terminal": {"source": sys.argv[2], "tail": open(sys.argv[1]).read().splitlines()}}}))' "$f" "$(cat "$T/source")" ;;
  "terminal send") echo x >> "$T/enters" ;;
esac
ORCA
chmod +x "$T/bin/orca"
printf '  welcome\n───\n❯ [Pasted text #1 +40 lines]\n───\n' > "$T/screen"
printf '❯ fix #652\n  working\n───\n❯\n───\n' > "$T/sent"
echo screen > "$T/source"
submit() { # $1 = Enters needed, $2 = script. Prints "<enters> <exit>".
  rm -f "$T/enters"; echo "$1" > "$T/clear_after"
  SUBMIT_WAIT_SECS=0 bash "${2:-$HERE/start.sh}" - "$T/spec" > "$T/out" 2>>"$T/err"; rc=$?
  echo "$(cat "$T/enters" 2>/dev/null | wc -l | tr -d ' ') $rc"
}
check "brief sent at once: no Enter" "$(submit 0)" "0 0"
check "brief sent after one more Enter" "$(submit 1)" "1 0"
check "brief never sent: 3 Enters, exit 3" "$(submit 99)" "3 3"
check "brief never sent: says so" "$(grep -c 'still unsent in term_t' "$T/out")" 1
# The start records the dispatch and its terminal for close_done.py, which closes it after worker_done.
rm -rf "$BOT_HOME/closing"; echo 0 > "$T/clear_after"
sed -i.bak 's/dispatchId=d /dispatchId=ctx_s /' "$T/bin/orca"; SUBMIT_WAIT_SECS=0 bash "$HERE/start.sh" - "$T/spec" >/dev/null 2>>"$T/err"
check "start records the dispatch's terminal for the close" "$(jq -r .terminal "$BOT_HOME/closing/ctx_s" 2>/dev/null)" term_t
rm -rf "$BOT_HOME/closing"; sed -i.bak 's/dispatchId=ctx_s /dispatchId=d /' "$T/bin/orca"
# Only the last "❯" line is the input box, so the history line "❯ fix #652" is no unsent brief.
check "history line is not an unsent brief" "$(submit 0)" "0 0"
# No rendered screen: send no Enter into a screen that cannot be read.
echo screen-unavailable > "$T/source"
check "no rendered screen: no Enter, exit 3" "$(submit 99)" "0 3"
check "no rendered screen: says so" "$(grep -c 'still unknown in term_t' "$T/out")" 1
# A permission menu also starts with "❯". Enter would pick option 1, so it reads as unknown.
echo screen > "$T/source"
printf 'Do you want to proceed?\n❯ 1. Yes\n  2. No\n' > "$T/screen"
check "menu is not an unsent brief: no Enter" "$(submit 99)" "0 3"
# Antigravity screen uses ">" as the input prompt mark.
printf '  welcome\n───\n> Task: fix #652\n───\n' > "$T/screen"
printf '  working\n───\n>\n───\n' > "$T/sent"
check "agy brief sent at once: no Enter" "$(submit 0)" "0 0"
check "agy brief sent after one more Enter" "$(submit 1)" "1 0"
printf 'Choose:\n> 1. Yes\n  2. No\n' > "$T/screen"
check "agy menu is not an unsent brief: no Enter" "$(submit 99)" "0 3"

# Projects (#243): the worker starts in the named project's Orca repo, with the loop rules and the
# project's own rules in its brief. Two projects and no --project starts nothing.
cat > "$T/bin/orca" <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "worktree create") printf '%s\n' "$@" > "$T/create-args"; echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "orchestration worker-start") printf '%s\n' "$@" > "$T/start-args"; echo "dispatchId=d workspace=id::/w/y" ;;
esac
ORCA
chmod +x "$T/bin/orca"
rm -f "$T/start-args"; bash "$HERE/start.sh" - "$T/spec" >/dev/null 2>>"$T/err"
check "alpha: the Orca repo of alpha" "$(grep -A1 -x -- --repo "$T/create-args" | tail -1)" "id:rid-alpha"
check "alpha: the brief starts with the spec" "$(grep -c -x 'fix #652' "$T/start-args")" 1
check "alpha: the brief holds the loop rules" "$(grep -c 'Standing rules for every loop worker' "$T/start-args")" 1
check "alpha: the brief holds alpha's own rules" "$(grep -c 'Alpha rule: read ALPHA.md first.' "$T/start-args")" 1
export PROJECTS_JSON=$T/projects.json
rm -f "$T/start-args"; bash "$HERE/start.sh" --project beta - "$T/spec" >/dev/null 2>>"$T/err"
check "--project beta: the Orca repo of beta" "$(grep -A1 -x -- --repo "$T/create-args" | tail -1)" "id:rid-beta"
check "--project beta: no alpha rules" "$(grep -c 'Alpha rule' "$T/start-args")" 0
rm -f "$T/start-args"; bash "$HERE/start.sh" - "$T/spec" >/dev/null 2>&1
check "two projects and no --project: exit 2, no start" "$?:$([ -f "$T/start-args" ] && echo started || echo none)" "2:none"
# Owner rule 2026-11-30: each worker runs as a claude CLI terminal. The start makes the workspace with
# the CLI in a terminal, then starts the worker in that terminal. worker-start --agent opens a chat.
cat > "$T/bin/orca" <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "worktree create") printf '%s\n' "$@" > "$T/create-args"; [ -f "$T/create-warn" ] && echo "warning: setup is slow" >&2; cat "$T/create-out" ;;
  "worktree rm") printf '%s\n' "$@" > "$T/rm-args" ;;
  "worktree ps") echo '{"result":{"worktrees":[]}}' ;;
  "orchestration worker-start") printf '%s\n' "$@" > "$T/start-args"; [ -f "$T/start-fails" ] && { echo "error: refused"; exit 1; }
    echo "dispatchId=d workspace=id::/w/y" ;;
esac
ORCA
echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_cli"}}}}' > "$T/create-out"
rm -f "$T/start-args"; bash "$HERE/start.sh" --project alpha 7 "$T/spec" > "$T/out" 2>>"$T/err"
check "terminal: create asks for the claude CLI in a terminal" "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model sonnet --surface terminal')" 1
check "terminal: create makes a top-level workspace" "$(grep -c -x -- --no-parent "$T/create-args")" 1
check "terminal: worker-start uses that terminal" "$(grep -A1 -x -- --terminal "$T/start-args" | tail -1)" term_cli
check "terminal: worker-start opens no chat (no --agent)" "$(grep -c -x -- --agent "$T/start-args")" 0
check "terminal: the item link stays" "$(grep -A1 -x -- --item "$T/start-args" | tail -1)" 7
check "terminal: prints dispatchId and workspace" "$(grep -c -e '^dispatchId=d$' -e '^workspace=/w/y$' "$T/out")" 2
# Active preset agy-week switches worker flags to Antigravity without editing start.sh.
python3 "$HERE/../../tools/yw_models.py" use agy-week --no-automations >/dev/null
rm -f "$T/create-args"; bash "$HERE/start.sh" --project alpha 7 "$T/spec" >/dev/null 2>>"$T/err"
check "agy-week preset: create asks for antigravity gemini-4-hydrogen high terminal" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent antigravity --model gemini-4-hydrogen --effort high --surface terminal')" 1
# Reviewer starts (pr-<n>) use the reviewer role, separate from the worker role.
python3 "$HERE/../../tools/yw_models.py" set reviewer claude opus - terminal >/dev/null
rm -rf "$T/create-args" "$T/locks"; START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha - "$T/adversarial.txt" pr-701 >/dev/null 2>>"$T/err"
check "pr-<n> start uses reviewer role flags" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model opus --surface terminal')" 1
# Hybrid preset rotates evenly across worker pool even with $3 empty and missing $LOCKS; reviewer stays claude sonnet.
python3 "$HERE/../../tools/yw_models.py" reset --no-automations >/dev/null
python3 "$HERE/../../tools/yw_models.py" use hybrid --no-automations >/dev/null
rm -rf "$T/locks"
agents_seq=""
for step in 1 2; do
  rm -f "$T/create-args"
  START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" >/dev/null 2>>"$T/err"
  agents_seq="$agents_seq $(grep -A1 -x -- --agent "$T/create-args" | tail -1)"
done
rm -f "$T/create-args"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha - "$T/adversarial.txt" pr-701 >/dev/null 2>>"$T/err"
hyb_rev=$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model sonnet --surface terminal')
for step in 3 4; do
  rm -f "$T/create-args"
  START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" >/dev/null 2>>"$T/err"
  agents_seq="$agents_seq $(grep -A1 -x -- --agent "$T/create-args" | tail -1)"
done
check "hybrid preset: consecutive worker starts alternate evenly (missing LOCKS, empty \$3)" \
  "$(echo "$agents_seq" | xargs)" "claude antigravity claude antigravity"
check "hybrid preset: pr-<n> reviewer stays claude sonnet terminal" "$hyb_rev" 1
rm -f "$HOME/.yw-models.json"
# builder-ab trial: twenty-only alternation (Sonnet high first), Builder line in spec, builder-ab.log, failover, stop after 10
cat > "$T/trial-projects.json" <<J
{"projects": {
  "twenty": {"repo": "o/twenty", "orca_repo_id": "rid-twenty"},
  "beta":   {"repo": "o/beta",   "orca_repo_id": "rid-beta"}}}
J
ORIG_PROJECTS_JSON=$PROJECTS_JSON
export PROJECTS_JSON=$T/trial-projects.json
python3 "$HERE/../../tools/yw_models.py" use claude --no-automations >/dev/null
python3 "$HERE/../../tools/yw_models.py" set reviewer claude sonnet high --no-automations >/dev/null
python3 "$HERE/../../tools/yw_models.py" trial start builder-ab >/dev/null
echo '{"result":{"worktree":{"path":"/w/y","branch":"refs/heads/ticket-101"},"launch":{"outcome":{"kind":"terminal","handle":"term_cli"}}}}' > "$T/create-out"
rm -rf "$T/locks" "$T/create-args" "$T/start-args" "$BOT_HOME/logs"
bash "$HERE/start.sh" --project twenty 101 "$T/spec" >/dev/null 2>>"$T/err"
check "trial 1/10: uses claude sonnet high" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model sonnet --effort high --surface terminal')" 1
check "trial 1/10: spec carries Builder line" \
  "$(grep -c -x 'Builder: claude / sonnet / high' "$T/start-args")" 1
check "trial 1/10: logged to builder-ab.log" \
  "$(grep -c 'project=twenty ticket=101 branch=ticket-101 agent=claude model=sonnet effort=high trial 1/10$' "$BOT_HOME/logs/builder-ab.log")" 1

echo '{"result":{"worktree":{"path":"/w/y","branch":"refs/heads/ticket-102"},"launch":{"outcome":{"kind":"terminal","handle":"term_cli"}}}}' > "$T/create-out"
rm -f "$T/create-args" "$T/start-args"
bash "$HERE/start.sh" --project twenty 102 "$T/spec" >/dev/null 2>>"$T/err"
check "trial 2/10: uses antigravity gemini-4-hydrogen high" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent antigravity --model gemini-4-hydrogen --effort high --surface terminal')" 1
check "trial 2/10: spec carries Builder line" \
  "$(grep -c -x 'Builder: antigravity / gemini-4-hydrogen / high' "$T/start-args")" 1
check "trial 2/10: logged to builder-ab.log" \
  "$(grep -c 'project=twenty ticket=102 branch=ticket-102 agent=antigravity model=gemini-4-hydrogen effort=high trial 2/10$' "$BOT_HOME/logs/builder-ab.log")" 1

# Reviewer and other project (beta) are unaffected and do not consume slots or write builder-ab.log
rm -f "$T/create-args" "$T/start-args"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project twenty - "$T/adversarial.txt" pr-701 >/dev/null 2>>"$T/err"
check "trial: twenty reviewer stays claude sonnet high" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model sonnet --effort high --surface terminal')" 1
check "trial: twenty reviewer gets no Builder line" \
  "$(grep -c '^Builder:' "$T/start-args")" 0
rm -f "$T/create-args" "$T/start-args"
bash "$HERE/start.sh" --project beta 103 "$T/spec" >/dev/null 2>>"$T/err"
check "trial: beta stays on claude preset (no effort)" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model sonnet --surface terminal')" 1
check "trial: reviewer and beta wrote no builder-ab.log lines" \
  "$(wc -l < "$BOT_HOME/logs/builder-ab.log" | tr -d ' ')" 2

# Two parallel starts on twenty take distinct slots (3/10 and 4/10)
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project twenty 104 "$T/spec" >/dev/null 2>>"$T/err" &
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project twenty 105 "$T/spec" >/dev/null 2>>"$T/err" &
wait
check "trial parallel starts: both logged as 3/10 and 4/10" \
  "$(grep -c 'trial 3/10$' "$BOT_HOME/logs/builder-ab.log"):$(grep -c 'trial 4/10$' "$BOT_HOME/logs/builder-ab.log")" "1:1"

# Failover logs failover and does not advance trial slot; reset resumes at 5/10
python3 "$HERE/../../tools/yw_models.py" failover worker --no-automations >/dev/null
rm -f "$T/create-args"
bash "$HERE/start.sh" --project twenty 106 "$T/spec" >/dev/null 2>>"$T/err"
check "trial failover: uses agy-week worker" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent antigravity --model gemini-4-hydrogen --effort high --surface terminal')" 1
check "trial failover: logs failover and keeps position at 4" \
  "$(grep -c 'project=twenty ticket=106 .* agent=antigravity model=gemini-4-hydrogen effort=high failover$' "$BOT_HOME/logs/builder-ab.log"):$(python3 "$HERE/../../tools/yw_models.py" trial status --json | jq -r .position)" "1:4"
python3 "$HERE/../../tools/yw_models.py" reset worker --no-automations >/dev/null

# Exhaust slots 5..10; 11th start goes back to active preset and logs nothing
for s in 107 108 109 110 111 112; do
  bash "$HERE/start.sh" --project twenty "$s" "$T/spec" >/dev/null 2>>"$T/err"
done
rm -f "$T/create-args"
bash "$HERE/start.sh" --project twenty 113 "$T/spec" >/dev/null 2>>"$T/err"
check "trial after 10: 11th start returns to claude preset and does not log" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model sonnet --surface terminal'):$(wc -l < "$BOT_HOME/logs/builder-ab.log" | tr -d ' ')" "1:11"

# Failed start after slot advance logs failed in builder-ab.log so there are no gaps
python3 "$HERE/../../tools/yw_models.py" trial start builder-ab >/dev/null
rm -f "$BOT_HOME/logs/builder-ab.log"
touch "$T/start-fails"
bash "$HERE/start.sh" --project twenty 114 "$T/spec" >/dev/null 2>>"$T/err"
rc_fail1=$?
rm -f "$T/start-fails"
check "trial failed worker-start: exit 1 and logs trial 1/10 failed" \
  "$rc_fail1:$(grep -c 'project=twenty ticket=114 .* agent=claude model=sonnet effort=high trial 1/10 failed$' "$BOT_HOME/logs/builder-ab.log")" "1:1"
echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"structured","handle":"structworker_x"}}}}' > "$T/create-out"
bash "$HERE/start.sh" --project twenty 115 "$T/spec" >/dev/null 2>>"$T/err"
rc_fail2=$?
echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_cli"}}}}' > "$T/create-out"
check "trial failed worktree launch: exit 1 and logs trial 2/10 failed" \
  "$rc_fail2:$(grep -c 'project=twenty ticket=115 .* agent=antigravity model=gemini-4-hydrogen effort=high trial 2/10 failed$' "$BOT_HOME/logs/builder-ab.log")" "1:1"
python3 "$HERE/../../tools/yw_models.py" trial stop >/dev/null

export PROJECTS_JSON=$ORIG_PROJECTS_JSON
rm -f "$HOME/.yw-models.json" "$BOT_HOME/logs/builder-ab.log"
# A chat came back instead of a terminal: no worker, and the ticket lock is dropped.
echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"structured","handle":"structworker_x"}}}}' > "$T/create-out"; rm -f "$T/rm-args"
rm -rf "$T/start-args" "$T/locks"; START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" 652 652 >/dev/null 2>&1
check "chat instead of terminal: exit 1, no start" "$?:$([ -f "$T/start-args" ] && echo started || echo none)" "1:none"
check "chat instead of terminal: lock dropped" "$( [ -d "$T/locks/652" ] && echo kept || echo dropped)" dropped
check "chat instead of terminal: the new workspace is removed" "$(tr '\n' ' ' < "$T/rm-args" 2>/dev/null)" "worktree rm --worktree path:/w/y --force "
# Owner rule 2026-12-01: a terminal outcome whose handle is no term_ handle (e.g. a chat session) is no
# terminal. No worker, the lock is dropped, and the new workspace is removed.
echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"orca_session_id:abc"}}}}' > "$T/create-out"; rm -f "$T/rm-args"
rm -rf "$T/start-args" "$T/locks"; START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" 652 652 >/dev/null 2>&1
check "chat handle (no term_): exit 1, no start" "$?:$([ -f "$T/start-args" ] && echo started || echo none)" "1:none"
check "chat handle (no term_): lock dropped" "$( [ -d "$T/locks/652" ] && echo kept || echo dropped)" dropped
check "chat handle (no term_): the new workspace is removed" "$(tr '\n' ' ' < "$T/rm-args" 2>/dev/null)" "worktree rm --worktree path:/w/y --force "
# worker-start fails: exit 1, the lock is dropped, and the message names the workspace left behind.
echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_cli"}}}}' > "$T/create-out"
touch "$T/start-fails"; rm -rf "$T/locks" "$T/rm-args"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" 652 652 > "$T/out" 2>&1
check "worker-start fails: exit 1, lock dropped" "$?:$( [ -d "$T/locks/652" ] && echo kept || echo dropped)" "1:dropped"
check "worker-start fails: the new workspace is removed" "$(tr '\n' ' ' < "$T/rm-args" 2>/dev/null)" "worktree rm --worktree path:/w/y --force "
rm -f "$T/start-fails"
# A warning on stderr from worktree create does not break the JSON read: the worker starts.
touch "$T/create-warn"; rm -f "$T/start-args" "$T/rm-args"
bash "$HERE/start.sh" --project alpha 7 "$T/spec" >/dev/null 2>&1
check "create warns on stderr: the worker starts in its terminal" "$(grep -A1 -x -- --terminal "$T/start-args" 2>/dev/null | tail -1)" term_cli
check "create warns on stderr: nothing removed" "$( [ -f "$T/rm-args" ] && echo removed || echo kept)" kept
rm -f "$T/create-warn"
rm "$BOT_HOME/rules-alpha.txt"
rm -f "$T/start-args"; bash "$HERE/start.sh" --project alpha - "$T/spec" >/dev/null 2>&1
check "a missing worker_rules file: exit 2, no start" "$?:$([ -f "$T/start-args" ] && echo started || echo none)" "2:none"

# Branch derivation helper (branch_name.py) and --branch passed to orca worktree create:
check "branch_name: type:bug -> fix" "$(python3 -I "$HERE/branch_name.py" --ticket 42 --title "Missing data line" --labels "type:bug")" "fix/42-missing-data-line"
check "branch_name: type:feature -> feat" "$(python3 -I "$HERE/branch_name.py" --ticket 42 --title "Add generic count tool" --labels "type:feature,P1")" "feat/42-add-generic-count-tool"
check "branch_name: type:docs -> docs" "$(python3 -I "$HERE/branch_name.py" --ticket 42 --title "Update hook guide docs" --labels "type:docs")" "docs/42-update-hook-guide-docs"
check "branch_name: type:nit -> chore" "$(python3 -I "$HERE/branch_name.py" --ticket 42 --title "Clean up old test" --labels "type:nit")" "chore/42-clean-up-old-test"
check "branch_name: type:planning -> docs" "$(python3 -I "$HERE/branch_name.py" --ticket 42 --title "Plan new rollout steps" --labels "type:planning")" "docs/42-plan-new-rollout-steps"
check "branch_name: missing type label defaults to feat" "$(python3 -I "$HERE/branch_name.py" --ticket 42 --title "Handle edge case here" --labels "P1")" "feat/42-handle-edge-case-here"
check "branch_name: short title padded to 3 words" "$(python3 -I "$HERE/branch_name.py" --ticket 42 --title "Fix typo" --labels "type:bug")" "fix/42-fix-typo-work"
check "branch_name: 8 words trimmed to 6" "$(python3 -I "$HERE/branch_name.py" --ticket 42 --title "one two three four five six seven eight" --labels "type:feature")" "feat/42-one-two-three-four-five-six"
check "branch_name: long 6 words trimmed to <= 50 chars" "$(python3 -I "$HERE/branch_name.py" --ticket 42 --title "aaaaaaaa bbbbbbbb cccccccc dddddddd eeeeeee fffffff" --labels "type:feature")" "feat/42-aaaaaaaa-bbbbbbbb-cccccccc-dddddddd-eeeeeee"
check "branch_name: leading digits get letter word" "$(python3 -I "$HERE/branch_name.py" --ticket 42 --title "2026 audit check" --labels "type:nit")" "chore/42-task-2026-audit-check"
check "branch_name: non-ASCII normalized to ASCII" "$(python3 -I "$HERE/branch_name.py" --ticket 42 --title "Fix café résumé parsing" --labels "type:bug")" "fix/42-fix-cafe-resume-parsing"
check "branch_name: empty title padded to 3 words" "$(python3 -I "$HERE/branch_name.py" --ticket 42 --title "" --labels "type:nit")" "chore/42-work-item-task"
long_slug=$(python3 -I "$HERE/branch_name.py" --ticket 42 --title "implement supercalifragilisticexpialidocious internationalization troubleshooting" --labels "type:feature")
check "branch_name: ultra-long 3 words <= 50 char slug" "$(python3 -c 'import sys; b=sys.argv[1]; s=b.split("/",1)[1].split("-",1)[1]; print(len(s)<=50 and len(s.split("-"))==3)' "$long_slug")" "True"

# start.sh passes --branch <derived> while keeping --name loop-... for the folder:
echo "Alpha rule: read ALPHA.md first." > "$BOT_HOME/rules-alpha.txt"
echo '{"labels":[{"name":"type:feature"}],"title":"Enforce branch naming rules via guard"}' > "$T/issue-json"
rm -rf "$T/create-args" "$T/locks"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" 652 652 >/dev/null 2>>"$T/err"
check "start.sh ticket: passes derived --branch" "$(grep -A1 -x -- --branch "$T/create-args" | tail -1)" "feat/652-enforce-branch-naming-rules-via-guard"
check "start.sh ticket: keeps loop-652-* --name" "$(grep -A1 -x -- --name "$T/create-args" | tail -1 | grep -c '^loop-652-')" 1
rm -rf "$T/create-args" "$T/locks"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha - "$T/adversarial.txt" pr-701 >/dev/null 2>>"$T/err"
check "start.sh pr-<n>: passes conforming --branch" "$(grep -A1 -x -- --branch "$T/create-args" | tail -1)" "chore/701-review-pull-request"
check "start.sh pr-<n>: keeps loop-pr701-* --name" "$(grep -A1 -x -- --name "$T/create-args" | tail -1 | grep -c '^loop-pr701-')" 1

# 4-round escalation (#596): round-4 PR escalates, round-3 does not, follow-up inherits, trial skipped, failover wins
echo '[{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"BLOCK 2","submitted_at":"2026-12-07T01:00:00Z"},{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"BLOCK 1","submitted_at":"2026-12-07T02:00:00Z"},{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"REVIEW 0","submitted_at":"2026-12-07T03:00:00Z"}]' > "$T/reviews-43.json"
echo '[{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"BLOCK 3","submitted_at":"2026-12-07T01:00:00Z"},{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"BLOCK 2","submitted_at":"2026-12-07T02:00:00Z"},{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"REVIEW 0","submitted_at":"2026-12-07T03:00:00Z"},{"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"BLOCK 1","submitted_at":"2026-12-07T04:00:00Z"}]' > "$T/reviews-44.json"
cat > "$T/esc-projects.json" <<J
{"projects": {
  "twenty": {"repo": "o/twenty", "orca_repo_id": "rid-twenty"},
  "alpha":  {"repo": "o/alpha",  "orca_repo_id": "rid-alpha"}}}
J
export PROJECTS_JSON=$T/esc-projects.json
python3 "$HERE/../../tools/yw_models.py" use claude --no-automations >/dev/null
rm -rf "$T/create-args" "$T/locks" "$BOT_HOME/logs"
bash "$HERE/start.sh" --project alpha --pr 43 - "$T/spec" >/dev/null 2>>"$T/err"
check "round-3 PR stays on claude sonnet and writes no escalation.log" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model sonnet --surface terminal'):$([ -f "$BOT_HOME/logs/escalation.log" ] && echo 1 || echo 0)" "1:0"

rm -f "$T/create-args"
bash "$HERE/start.sh" --project alpha --pr 44 - "$T/spec" >/dev/null 2>>"$T/err"
check "round-4 PR escalates claude sonnet -> opus" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model opus --surface terminal')" 1
check "round-4 PR logs one line to escalation.log" \
  "$(grep -c 'project=alpha ticket=- pr=44 rounds=4 agent=claude model=opus effort=- escalated$' "$BOT_HOME/logs/escalation.log")" 1

# Reviewer on round-4 PR stays unescalated and writes no escalation.log entry
rm -f "$T/create-args" "$T/locks"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha - "$T/adversarial.txt" pr-44 >/dev/null 2>>"$T/err"
check "reviewer on round-4 PR stays on sonnet and writes no escalation line" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model sonnet --surface terminal'):$(wc -l < "$BOT_HOME/logs/escalation.log" | tr -d ' ')" "1:1"

# Follow-up ticket naming Parent PR: #44 inherits escalation
echo '{"body":"## ELI5\nFollow-up work.\n\nParent PR: #44\n"}' > "$T/issue-body"
echo '{"labels":[{"name":"type:bug"}],"title":"Follow up open findings"}' > "$T/issue-json"
rm -rf "$T/create-args" "$T/locks"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" 600 600 >/dev/null 2>>"$T/err"
check "follow-up ticket inherits Parent PR #44 escalation" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model opus --surface terminal'):$(grep -c 'project=alpha ticket=600 pr=44 rounds=4 agent=claude model=opus effort=- escalated$' "$BOT_HOME/logs/escalation.log")" "1:1"
rm -f "$T/issue-body"

# Antigravity routes: agy-week -> gemini-4-neon high; agy-claude -> claude-opus-5-5-high
python3 "$HERE/../../tools/yw_models.py" use agy-week --no-automations >/dev/null
rm -f "$T/create-args"
bash "$HERE/start.sh" --project alpha --pr 44 - "$T/spec" >/dev/null 2>>"$T/err"
check "round-4 PR under agy-week escalates to gemini-4-neon high terminal" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent antigravity --model gemini-4-neon --effort high --surface terminal')" 1
python3 "$HERE/../../tools/yw_models.py" use agy-claude --no-automations >/dev/null
rm -f "$T/create-args"
bash "$HERE/start.sh" --project alpha --pr 44 - "$T/spec" >/dev/null 2>>"$T/err"
check "round-4 PR under agy-claude escalates to claude-opus-5-5-high terminal" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent antigravity --model claude-opus-5-5-high --surface terminal')" 1

# builder-ab trial: escalated start uses no trial slot; failover wins and logs both
python3 "$HERE/../../tools/yw_models.py" use claude --no-automations >/dev/null
python3 "$HERE/../../tools/yw_models.py" trial start builder-ab >/dev/null
rm -rf "$T/create-args" "$BOT_HOME/logs"
bash "$HERE/start.sh" --project twenty --pr 44 201 "$T/spec" >/dev/null 2>>"$T/err"
check "twenty round-4 escalated start skips builder-ab trial slot and logs to escalation.log" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model opus --surface terminal'):$(python3 "$HERE/../../tools/yw_models.py" trial status --json | jq -r .position):$([ -f "$BOT_HOME/logs/builder-ab.log" ] && echo 1 || echo 0):$(grep -c 'project=twenty ticket=201 pr=44 rounds=4 agent=claude model=opus effort=- escalated$' "$BOT_HOME/logs/escalation.log")" "1:0:0:1"

python3 "$HERE/../../tools/yw_models.py" failover worker --no-automations >/dev/null
rm -f "$T/create-args"
bash "$HERE/start.sh" --project twenty --pr 44 202 "$T/spec" >/dev/null 2>>"$T/err"
check "failover wins over round-4 escalation and logs failover won" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent antigravity --model gemini-4-hydrogen --effort high --surface terminal'):$(python3 "$HERE/../../tools/yw_models.py" trial status --json | jq -r .position):$(grep -c 'project=twenty ticket=202 pr=44 rounds=4 agent=antigravity model=gemini-4-hydrogen effort=high failover (won over escalation)$' "$BOT_HOME/logs/escalation.log")" "1:0:1"
python3 "$HERE/../../tools/yw_models.py" trial stop >/dev/null
python3 "$HERE/../../tools/yw_models.py" reset --no-automations >/dev/null

# A round lookup that fails starts no worker: gh cannot read the reviews or the ticket body, or the
# Parent PR line is unreadable.
no_start() { # $1 = case name, rest = start.sh arguments
  local name=$1 rc=0; shift
  rm -rf "$T/create-args" "$T/locks"
  START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha "$@" >/dev/null 2>&1 || rc=$?
  check "$name: start fails, no worktree, no ticket lock" \
    "$((rc != 0)):$([ -f "$T/create-args" ] && echo 1 || echo 0):$([ -d "$T/locks/600" ] && echo 1 || echo 0)" "1:0:0"
}
echo 'not json' > "$T/reviews-45.json"
no_start "gh fails on the review read" --pr 45 - "$T/spec"
echo 'not json' > "$T/issue-body"
no_start "gh fails on the ticket body read" 7 "$T/spec" 600 600
echo '{"body":"Parent PR: #abc\n"}' > "$T/issue-body"
no_start "unreadable Parent PR line" 7 "$T/spec" 600 600
rm -f "$T/issue-body"

# --over <pr>: the ticket starts over a PR that holds its files and passed review. The verdict is read again.
rev() { echo "{\"id\":$1,\"user\":{\"login\":\"${3:-yiming-reviewer[bot]}\"},\"state\":\"COMMENTED\",\"body\":\"$2\",\"submitted_at\":\"2026-12-07T0$1:00:00Z\"}"; }
say() { echo "You start from main. PR #$1 holds files you change and has passed review. After it merges, rebase onto main before you open your own PR."; }
echo "[$(rev 1 PASS)]" > "$T/reviews-60.json"; echo "[$(rev 1 'BLOCK 1'),$(rev 2 PASS)]" > "$T/reviews-61.json"
rm -rf "$T/start-args" "$T/locks"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha --over 60 --over 61 7 "$T/spec" 600 600 > "$T/out" 2>>"$T/err"
check "a PASS-holder clash starts: the brief names each PR" \
  "$(grep -cxF "$(say 60)" "$T/start-args"):$(grep -cxF "$(say 61)" "$T/start-args")" "1:1"
check "a PASS-holder start prints its line" "$(grep '^PASS_HOLDER' "$T/out" | tr '\n' '|')" \
  "PASS_HOLDER: #600 over PR #60|PASS_HOLDER: #600 over PR #61|"
rm -rf "$T/start-args" "$T/locks"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" 600 600 >/dev/null 2>>"$T/err"
check "a start with no --over has no PASS-holder sentence" "$(grep -c 'has passed review' "$T/start-args")" 0
echo "[$(rev 1 PASS),$(rev 2 'BLOCK 1')]" > "$T/reviews-62.json"
no_start "--over: a later BLOCK after a PASS" --over 62 7 "$T/spec" 600 600
echo "[$(rev 1 PASS someone)]" > "$T/reviews-63.json"
no_start "--over: an untrusted-login PASS" --over 63 7 "$T/spec" 600 600
no_start "--over: a PR in review" --over 64 7 "$T/spec" 600 600
echo 'not json' > "$T/reviews-65.json"
no_start "--over: a gh failure" --over 65 7 "$T/spec" 600 600
no_start "--over: one of two PRs has no PASS" --over 60 --over 64 7 "$T/spec" 600 600
no_start "--over: no ticket" --over 60 - "$T/spec"
no_start "--over: not a number" --over abc 7 "$T/spec" 600 600

# --on <env> and --name (for skill space-cleanup's start_worker.py). The fake orca records every call. No
# server is reached.
cat > "$T/bin/orca" <<'ORCA'
#!/bin/bash
echo "$1 $2" >> "$T/calls"
case "$1 $2" in
  "worktree create") printf '%s\n' "$@" > "$T/create-args"; [ ! -f "$T/hang" ] || { touch "$T/hanging"; sleep 30; }
    echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "worktree ps") echo '{"result":{"worktrees":[]}}' ;;
  "terminal read") echo '{"result":{"terminal":{"source":"screen","tail":["\u276f"]}}}' ;;
  "bot item") printf '%s\n' "$@" > "$T/link-args"; [ ! -f "$T/link-fails" ] || exit 1 ;;
  "repo list") printf '%s\n' "$@" > "$T/list-args"; cat "$T/repos" ;;
  "orchestration worker-start") printf '%s\n' "$@" > "$T/start-args"; [ ! -f "$T/hang" ] || { touch "$T/hanging"; sleep 30; }
    [ ! -f "$T/start-fails" ] || exit 1
    echo "dispatchId=d workspace=id::/w/y" ;;
esac
ORCA
chmod +x "$T/bin/orca"
rm -f "$T/comments" "$T/issue-body" "$T/start-fails" "$T/hang"
python3 "$HERE/../../tools/yw_models.py" reset --no-automations >/dev/null
echo '{"projects": {"alpha": {"repo": "o/alpha", "orca_repo_id": "rid-alpha", "orca_repo_ids": {"EG377": "rid-eg"}}}}' > "$T/on.json"
echo '{"projects": {"alpha": {"repo": "o/alpha", "orca_repo_id": "rid-alpha"}}}' > "$T/noid.json"
repo() { echo "{\"id\":\"$1\",\"gitRemoteIdentity\":{\"canonicalKey\":\"github.com/$2\"}}"; }
arg() { grep -A1 -x -- "$1" "$T/${2:-start-args}" 2>/dev/null | tail -1; }
held() { [ -d "$T/locks/652" ] && echo kept || echo dropped; }
on() { # $1 = projects file, rest = start.sh arguments. Prints the exit code.
  local p=$1; shift; rm -rf "$T/locks" "$T/calls" "$T/start-args" "$T/create-args" "$T/list-args" "$T/link-args"
  PROJECTS_JSON=$T/$p START_LOCKS="$T/locks" bash "$HERE/start.sh" "$@" > "$T/out" 2>&1; echo $?
}
check "--name: exit 0" "$(on on.json --name my-name 7 "$T/spec" 652 652)" 0
check "--name names the local workspace" "$(arg --name create-args)" my-name
check "a started worker keeps the lock" "$(held)" kept
START_LOCKS="$T/locks" PROJECTS_JSON=$T/on.json bash "$HERE/start.sh" 7 "$T/spec" 652 652 >/dev/null 2>&1
check "a refused second start leaves the other run's lock" "$?:$(held)" "1:kept"

check "--on: exit 0" "$(on on.json --on EG377 --name my-name 7 "$T/spec" 652 652)" 0
check "--on reaches worker-start" "$(arg --on):$(arg --worktree):$(arg --name)" "EG377:new-top-level:my-name"
check "--on: repo id from projects.json, with no listing" "$(arg --repo):$([ -f "$T/list-args" ] && echo listed || echo none)" "id:rid-eg:none"
check "--on: model flags, and no flag Orca refuses" "$(grep -cxE -- '--agent|--model' "$T/start-args"):$(grep -cxE -- '--surface|--item|--terminal' "$T/start-args")" "2:0"
check "--on: no local workspace" "$([ -f "$T/create-args" ] && echo made || echo none)" none
check "--on: links the item to the dispatch, keeps the lock" "$(tr '\n' ' ' < "$T/link-args"):$(held)" "bot item link 7 dispatch:d :kept"
touch "$T/link-fails"
check "--on: a failed link warns, exit 0, keeps the lock" \
  "$(on on.json --on EG377 7 "$T/spec" 652 652):$(grep -c 'item 7 is not linked' "$T/out"):$(held)" "0:1:kept"
rm -f "$T/link-fails"
check "--on with item -: no link" "$(on on.json --on EG377 - "$T/spec"):$([ -f "$T/link-args" ] && echo linked || echo none)" "0:none"

echo "{\"result\":{\"repos\":[$(repo rid-other o/beta),$(repo rid-listed O/Alpha)]}}" > "$T/repos"
check "--on=<env>: exit 0" "$(on noid.json --on=EG377 --name=my-name - "$T/spec")" 0
check "--on: repo id from the server's listing" "$(arg --environment list-args):$(arg --repo)" "EG377:id:rid-listed"
for repos in "$(repo rid-other o/beta)" "$(repo a o/alpha),$(repo b o/alpha)"; do
  echo "{\"result\":{\"repos\":[$repos]}}" > "$T/repos"
  check "--on: no single repo id: exit 2, no start, no lock" \
    "$(on noid.json --on EG377 7 "$T/spec" 652 652):$([ -f "$T/start-args" ] && echo started || echo none):$(held):$(grep -c 'set orca_repo_ids.EG377' "$T/out")" "2:none:dropped:1"
done
echo 'not json' > "$T/repos"
check "--on: an unreadable listing starts nothing" "$(on noid.json --on EG377 7 "$T/spec" 652 652):$([ -f "$T/start-args" ] && echo started || echo none)" "2:none"
touch "$T/start-fails"
check "--on: a failed remote start drops the lock" "$(on on.json --on EG377 7 "$T/spec" 652 652):$(held)" "1:dropped"
rm -f "$T/start-fails"
check "--name with no value starts nothing" "$(on on.json 7 "$T/spec" --name):$([ -f "$T/start-args" ] && echo started || echo none)" "2:none"

# TERM or INT on the process group during a start frees the lock, so the next start takes it at once.
cut() { # $1 = signal name, rest = start.sh arguments. Prints "<exit> <lock>".
  rm -rf "$T/locks" "$T/hanging"; touch "$T/hang"
  PROJECTS_JSON=$T/on.json START_LOCKS="$T/locks" python3 -c '
import os, signal, subprocess, sys, time
p = subprocess.Popen(sys.argv[3:], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
for _ in range(200):
    if os.path.exists(sys.argv[2]): break
    time.sleep(0.1)
else: sys.exit("the start never reached orca")
if not os.path.isdir(os.environ["START_LOCKS"] + "/652"): sys.exit("no lock was taken")
os.killpg(p.pid, getattr(signal, "SIG" + sys.argv[1]))
print(p.wait(timeout=20), end="")' "$1" "$T/hanging" bash "$HERE/start.sh" "${@:2}"
  echo " $(held)"; rm -f "$T/hang"
}
check "TERM during a remote start frees the lock" "$(cut TERM --on EG377 7 "$T/spec" 652 652)" "143 dropped"
check "INT during a remote start frees the lock" "$(cut INT --on EG377 7 "$T/spec" 652 652)" "130 dropped"
check "TERM during a local start frees the lock" "$(cut TERM 7 "$T/spec" 652 652)" "143 dropped"

[ $fail = 0 ] || cat "$T/err"; exit $fail
