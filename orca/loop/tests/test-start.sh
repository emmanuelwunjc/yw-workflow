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
cat "$T/comments" 2>/dev/null; exit 0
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
[ $fail = 0 ] || cat "$T/err"; exit $fail
