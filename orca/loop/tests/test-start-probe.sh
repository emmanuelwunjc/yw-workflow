#!/bin/bash
# The agy self-check of start.sh (agy/probe.py): an antigravity worker starts only when it passes, and
# for a worker on another computer: --on asks there (agy/probe_remote.py). A fake gh, orca and agy plugin, no
# network. Usage: bash test-start-probe.sh
set -u
TESTS=$(cd "$(dirname "$0")" && pwd); HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=start_test_lib.sh
. "$TESTS/start_test_lib.sh"
use_recording_orca
mv "$T/bin/orca" "$T/bin/orca.base"
wbin orca <<'ORCA'
#!/bin/bash
case "$*" in
  "repo list"*|"terminal create"*|"terminal close"*|"terminal read"*--environment*) exec python3 "$FAKE_ORCA" "$@" ;;
  "terminal read"*) echo '{"result":{"terminal":{"source":"screen","tail":["❯"]}}}'; exit 0 ;;
esac
exec "$T/bin/orca.base" "$@"
ORCA
mv "$T/bin/gh" "$T/bin/gh.base"
wbin gh <<'GH'
#!/bin/bash
echo "$*" >> "$T/gh.log"
exec "$T/bin/gh.base" "$@"
GH
echo '{"projects": {"alpha": {"repo": "o/alpha", "orca_repo_id": "rid-alpha", "orca_repo_ids": {"remote-a": "rid-remote"}}}}' > "$T/on.json"
export PROJECTS_JSON=$T/on.json
export FAKE_ORCA=$HERE/../../hooks/tests/fake_remote_orca.py FAKE_LOG=$T FAKE_REMOTE=pass
models() { python3 "$HERE/../../tools/yw_models.py" "$@" >/dev/null; }
start() { # arguments of start.sh, run from the bot home. Sets RC, and $T/out holds what it printed.
  rm -rf "$T/locks" "$T/create-args" "$T/start-args" "$T/probes" "$T/gh.log" "$T/remote.log"
  (cd "$BOT_HOME" && START_LOCKS="$T/locks" bash "${LOOP_DIR:-$HERE}/start.sh" "$@") > "$T/out" 2>&1; RC=$?
}
made() { # what the last start made: a worker, a workspace, a lock, a branch
  local got=
  [ ! -f "$T/start-args" ] || got="$got worker"
  [ ! -f "$T/create-args" ] || got="$got workspace"
  [ -z "$(find "$T/locks" -mindepth 1 -type d 2>/dev/null)" ] || got="$got lock"
  ! grep -q '^issue develop' "$T/gh.log" 2>/dev/null || got="$got branch"
  echo "${got:- nothing}"
}
asked() { [ -f "$T/probes" ] && echo asked || echo no; }
says() { grep -c -F -- "$1" "$T/out"; }
remote() { cat "$T/remote.log" 2>/dev/null | grep -c -- "^$1" || true; } # calls of one kind to the other computer

# A reviewer of Claude work is antigravity by default.
start - "$T/adversarial.txt" pr-701
check "a passing check: the reviewer starts" "$RC:$(made):$(asked)" "0: worker workspace lock:asked"
check "a passing check: it is an antigravity reviewer" "$(grep -A1 -x -- --agent "$T/create-args" | tail -1)" antigravity

fake_agy fail
start - "$T/adversarial.txt" pr-701
check "a failed check: nothing is made" "$RC:$(made):$(asked)" "1: nothing:asked"
check "a failed check: the reason" "$(says fake-guard-error)" 1
check "a failed check: a Claude model can do the work" "$(says 'A Claude model can do this work')" 1
check "a failed check: ask the owner" "$(says 'Ask the owner first')" 1
check "a failed check: the change is for every start" "$(says 'applies to every start on this computer')" 1
check "a failed check: reset goes back to the preset" "$(says 'goes back to the preset')" 1
cmds=$(sed -n 's/^ *[0-9]\. .*\(python3 tools\/yw_models\.py [^()]*[^() ]\).*/\1/p' "$T/out")
check "a failed reviewer check: the show, set and reset commands, in order" "$(echo "$cmds" | cut -d' ' -f3- | tr '\n' ';')" \
  "show;set reviewer claude sonnet - terminal --no-automations;reset reviewer --no-automations;"
# The set command that it prints gives a reviewer that needs no check.
(cd "$HERE/../.." && eval "$(echo "$cmds" | sed -n 2p)" >/dev/null)
start - "$T/adversarial.txt" pr-701
check "after the printed set command, a Claude reviewer starts with no check" "$RC:$(made):$(asked)" "0: worker workspace lock:no"
(cd "$HERE/../.." && eval "$(echo "$cmds" | sed -n 3p)" >/dev/null)

# A ticket worker is antigravity only after a failover.
models failover worker --quota anthropic --no-automations
start 7 "$T/spec" 652 652
check "a failed check on a ticket start: no branch, workspace or lock" "$RC:$(made):$(asked)" "1: nothing:asked"
check "a failed worker check: no reviewer commands" "$(says 'yw_models.py')" 0
DRY=1 start 7 "$T/spec" 652 652
check "DRY=1 runs no check" "$RC:$(asked)" "0:no"
fake_agy fail # the local check would refuse: with --on it does not run
start --on remote-a 7 "$T/spec" 652 652
check "--on writing antigravity: exit 16 before branch, workspace, or remote check" \
  "$RC:$(made):$(asked):$(remote 'terminal create')" "16: nothing:no:0"
YW_AGY_READ_ONLY=1 start --on remote-a 7 "$T/spec" 652 652
check "--on read-only, a passed remote check: one worker there, no local check" \
  "$RC:$(made):$(asked):$(grep -c -x -- --on "$T/start-args")" "0: worker lock branch:no:1"
check "--on: one remote check, and its terminal is closed" "$(remote 'terminal create'):$(remote 'terminal close')" "1:1"
check "another project: probe.py of yw-workflow runs" \
  "$(grep -c -- '^terminal create.*--worktree path:/clone/yw-workflow .*agy/probe.py' "$T/remote.log")" 1
fake_agy
for mode in failed badhash old silent noclone twoclones; do
  YW_AGY_READ_ONLY=1 FAKE_REMOTE=$mode start --on remote-a 7 "$T/spec" 652 652
  check "--on, $mode: exit 15, nothing is made and no local check runs" "$RC:$(made):$(asked)" "15: nothing:no"
done
# No line in the time limit: a copy of the plugin with a short limit.
mkdir "$T/copy" && (cd "$HERE/../.." && cp -R .claude-plugin agy hooks orca skills tools "$T/copy/")
sed -i.bak 's/^TIME_LIMIT_SECONDS = .*/TIME_LIMIT_SECONDS = 3/' "$T/copy/agy/probe_remote.py"
YW_AGY_READ_ONLY=1 LOOP_DIR=$T/copy/orca/loop FAKE_REMOTE=noline start --on remote-a 7 "$T/spec" 652 652
check "--on, no line in the time limit: exit 15, nothing is made" "$RC:$(made):$(remote 'terminal close')" "15: nothing:1"
models reset worker --no-automations

# A Claude start runs no check.
fake_agy fail
for on in "" "--on remote-a"; do
  start $on 7 "$T/spec" 652 652
  check "a Claude start ${on:-local} runs no check" "$RC:$(asked):$(remote 'terminal create')" "0:no:0"
done
exit $fail
