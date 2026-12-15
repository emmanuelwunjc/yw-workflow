#!/bin/bash
# Test close_done.py against a fake orca. No network. Usage: bash test-close.sh
# The base case closes. Each refusal changes one fact of it, and the terminal must stay.
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir "$T/bin"
cat > "$T/bin/orca" <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "orchestration worker-show") cat "$T/show.json" ;;
  "orchestration inbox") cat "$T/inbox.json" ;;
  "orchestration worker-list") env | grep -cE '^ORCA_(TERMINAL_HANDLE|PANE_KEY|AGENT_SESSION_ID)=' > "$T/bound"
    if [[ " $* " == *" --cursor c2 "* ]]; then cat "$T/list2.json"; else cat "$T/list.json"; fi ;;
  "worktree ps") cat "$T/ps.json" ;;
  "terminal close") [ -e "$T/close-not-ok" ] && { echo '{"ok":false,"result":{}}'; exit 0; }
    [ -e "$T/close-exit-1" ] && { echo '{"ok":true,"result":{}}'; exit 1; }
    echo "$4" >> "$T/closed"; echo '{"ok":true,"result":{}}' ;;
esac
ORCA
chmod +x "$T/bin/orca"
export T PATH="$T/bin:$PATH" BOT_HOME=$T/home ORCA_TERMINAL_HANDLE=term_boss ORCA_PANE_KEY=p_boss ORCA_AGENT_SESSION_ID=s_boss
fail=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: want $3, got $2"; fail=1; fi; }
# One python3 call computes every relative UTC timestamp the cases use (seconds ago: 10 400 600 3600).
# The smallest gap to the 120 s idle limit is over 100 s, so a slow run does not move a case.
ISO_OFFSETS="10 400 600 3600"
eval "$(python3 -c 'import sys,datetime as d; n=d.datetime.now(d.timezone.utc)
for o in sys.argv[1:]: print("ISO_%s=%s" % (o, (n-d.timedelta(seconds=int(o))).strftime("%Y-%m-%dT%H:%M:%SZ")))' $ISO_OFFSETS)"
iso() { local v="ISO_$1"; echo "${!v:?no precomputed timestamp for $1 s ago}"; }
base() { # a worker that sent worker_done 10 minutes ago and is idle since
  rm -rf "$T/home" "$T/closed" "$T/close-not-ok" "$T/close-exit-1"; mkdir -p "$T/home/closing"
  echo '{"terminal":"term_w"}' > "$T/home/closing/ctx_1"
  ms=$(( ($(date +%s) - 590) * 1000 ))
  jq -n --arg start "$(iso 3600)" --arg end "$(iso 600)" '{ok: true, result: {
    dispatch: {status: "completed", assigneeHandle: "term_w", processIncarnation: "repo::/w/y@@aa:inc1", runId: "run_1", dispatchedAt: $start, completedAt: $end},
    worker: {state: "succeeded", worktreeId: "repo::/w/y"},
    terminalResource: {terminalHandle: "term_w", ownerDispatchId: "ctx_1", retainedReason: "external_terminal", releaseState: "not_requested"},
    handedOnTo: null, terminal: {incarnationId: "inc1"},
    observation: {status: "live", exactWorker: true, agentWait: null}}}' > "$T/show.json"
  jq -n --argjson ms "$ms" '{ok: true, result: {worktrees: [{path: "/w/y", agents: [{address: "term_w", paneKey: "p1", state: "done", stateStartedAt: $ms, prompt: "the task"}]}]}}' > "$T/ps.json"
  jq -n --arg at "$(iso 600)" '{ok: true, result: {messages: [{id: "m2", sequence: 2, type: "worker_done", from_handle: "term_w", created_at: $at, body: "kind: report. done", payload: "{\"dispatchId\":\"ctx_1\"}"}]}}' > "$T/inbox.json"
  echo '{"ok":true,"result":{"scope":{"source":"all"},"workers":[{"dispatchId":"ctx_9","terminal":"term_other"},{"dispatchId":"ctx_1","terminal":"term_w"}]}}' > "$T/list.json"
}
edit() { jq "$2" "$T/$1.json" > "$T/tmp" && mv "$T/tmp" "$T/$1.json"; }
mail() { edit inbox ".result.messages += [$1]"; } # one more message
msg() { # id, sequence, type, from, payload dispatch ("" for none), [created_at]
  jq -cn --arg i "$1" --argjson s "$2" --arg t "$3" --arg f "$4" --arg d "$5" --arg at "${6:-2999-01-01T00:00:00Z}" \
    '{id: $i, sequence: $s, type: $t, from_handle: $f, created_at: $at, payload: (if $d == "" then null else ({dispatchId: $d} | tojson) end)}'; }
ago() { echo $(( ($(date +%s) - $1) * 1000 )); } # a stateStartedAt, $1 seconds ago
agent() { edit ps ".result.worktrees[0].agents[0] |= (.state = \"$1\" | .stateStartedAt = $2)"; }
closes() { run; check "$1: closes" "$(closed)" "term_w "; }
run() { out=$(python3 -I "$HERE/close_done.py" pass 2>&1); }
closed() { cat "$T/closed" 2>/dev/null | tr '\n' ' '; }
rec() { [ -e "$T/home/closing/ctx_1" ] && echo kept || echo dropped; }
stays() { # name, verdict (KEEP drops the record, WAIT keeps it), reason
  run; check "$1: no close" "$(closed)" ""
  check "$1: $2 $3" "$(grep -c "$2 ctx_1 .*$3" <<<"$out")" 1
  check "$1: record" "$(rec)" "$([ "$2" = WAIT ] && echo kept || echo dropped)"
}

base; run
check "a settled, idle worker: its terminal closes" "$(closed)" "term_w "
check "the record goes" "$(rec)" dropped
check "cleanup learns the workspace and the kind" "$(cat "$T/home/logs/closed.tsv")" "$(printf '/w/y\treport')"
check "worker-list runs with none of the caller's Run variables" "$(cat "$T/bound")" 0

# It waits on an answer.
base; edit show '.result.observation.agentWait = {kind: "approval"}'; stays "approval prompt" WAIT "waits on a prompt"
base; edit show 'del(.result.observation.agentWait)'; stays "Orca did not look for a prompt" WAIT "did not look"
base; mail '{id: "m1", sequence: 1, type: "question", from_handle: "dispatch:ctx_1", created_at: "2999-01-01T00:00:00Z", payload: null}'
stays "unanswered ask" WAIT "m1 has no answer"
mail '{id: "m3", sequence: 3, type: "status", from_handle: "run:run_1", thread_id: "m1", created_at: "2999-01-01T00:00:00Z", payload: null}'; run
check "an answered ask closes" "$(closed)" "term_w "
base; mail '{id: "m3", sequence: 3, type: "status", from_handle: "term_w", created_at: "2999-01-01T00:00:00Z", payload: null}'
stays "mail after worker_done" WAIT "status mail after worker_done"
base; edit inbox '.result.messages = []'; stays "no worker_done" WAIT "no worker_done"
base; edit show '.result.dispatch.status = "dispatched" | .result.worker.state = "ready"'; stays "open dispatch" WAIT "not settled"
base; edit show '.result.dispatch.status = "failed" | .result.worker.state = "failed"'; stays "failed dispatch" KEEP "ended failed"

# Its agent works again.
base; edit ps '.result.worktrees[0].agents[0].state = "working"'; stays "agent working" WAIT "is working"
base; edit ps ".result.worktrees[0].agents[0].stateStartedAt = $(( ($(date +%s)) * 1000 ))"
edit show ".result.dispatch.completedAt = \"$(iso 3600)\""; stays "idle again long after worker_done" KEEP "worked again"
base; edit show ".result.dispatch.completedAt = \"$(iso 10)\""; edit ps ".result.worktrees[0].agents[0].stateStartedAt = $(( $(date +%s) * 1000 ))"
stays "idle under 2 minutes" WAIT "idle for"
edit ps '.result.worktrees[0].agents[0].prompt = "one more thing"'; stays "new prompt after worker_done" KEEP "new prompt"
base; edit ps '.result.worktrees[0].agents += [{address: "", parentPaneKey: "p1", state: "working"}]'; stays "child agent working" WAIT "child agent"
base; edit ps '.result.worktrees[0].agents = []'; stays "no agent row" WAIT "no agent row"

# The user kept it open.
base; edit show '.result.terminalResource.retainedReason = "user_requested" | .result.terminalResource.releaseState = "retained"'
stays "kept open" KEEP "user_requested"

# It cannot be proved to belong to the settled dispatch.
base; edit show '.result.terminalResource.terminalHandle = "term_x"'; stays "another terminal" KEEP "cannot prove"
base; edit show '.result.terminalResource.ownerDispatchId = "ctx_2"'; stays "another owner dispatch" KEEP "cannot prove"
base; edit show '.result.terminal.incarnationId = "inc2"'; stays "another process in the terminal" KEEP "another process"
base; edit show '.result.handedOnTo = "ctx_2"'; stays "handed on" KEEP "handed on"
base; edit show '.result.observation.exactWorker = false'; stays "not the exact worker" WAIT "exact worker"
base; edit list '.result.workers[0].terminal = "term_w"'; stays "newer dispatch on the terminal" KEEP "newer dispatch ctx_9"
base; edit list '.result.scope.source = "bound"'; stays "worker-list scoped to one Run" WAIT "scoped"
base; echo 'not json' > "$T/show.json"; stays "unreadable worker-show" WAIT "failed"
base; edit show 'del(.result.dispatch)'; stays "unknown worker-show shape" WAIT "KeyError"
base; touch "$T/close-not-ok"; stays "close answers ok false" WAIT "terminal close failed"
base; touch "$T/close-exit-1"; stays "close exits 1" WAIT "terminal close failed"

# Work after worker_done, seen over several looks. The terminal stays for good.
base; edit show ".result.dispatch.completedAt = \"$(iso 400)\""
agent working "$(ago 390)"; stays "final reply" WAIT "is working"
edit ps '.result.worktrees[0].agents[0].prompt = "now also fix the second bug"'; stays "new prompt while working" KEEP "new prompt"
agent done "$(ago 130)"; run; check "new prompt, then done: no close" "$(closed)" ""
base; edit show ".result.dispatch.completedAt = \"$(iso 400)\""
agent done "$(ago 60)"; stays "done for 60 s" WAIT "idle for"
agent working "$(ago 1)"; stays "second turn, same prompt" WAIT "is working"
agent done "$(ago 125)"; stays "done again after a second turn" KEEP "after it was done"

# Each half of each refusal, alone.
base; edit show '.result.dispatch.assigneeHandle = "term_x"'; stays "another assignee" KEEP "cannot prove"
base; edit show '.result.terminalResource.retainedReason = "user_requested"'; stays "only the reason says kept" KEEP "user_requested"
base; edit show '.result.terminalResource.releaseState = "retained"'; stays "only the release state says kept" KEEP "release retained"
base; edit show '.result.dispatch.status = "pending"'; stays "pending dispatch" WAIT "not settled"
base; edit show '.result.worker.state = "failed"'; stays "only the worker failed" KEEP "ended completed/failed"
base; edit show '.result.dispatch.status = "failed"'; stays "only the dispatch failed" KEEP "ended failed/succeeded"
base; edit show '.result.observation.status = "gone"'; stays "terminal not live" WAIT "exact worker (gone)"
base; edit show 'del(.result.terminal.incarnationId)'; stays "no incarnation id" KEEP "another process"
base; edit list '.result.workers = [{dispatchId: "ctx_8", terminal: "term_other"}] | .result.nextCursor = "c2"'
echo '{"ok":true,"result":{"scope":{"source":"all"},"workers":[{"dispatchId":"ctx_9","terminal":"term_w"},{"dispatchId":"ctx_1","terminal":"term_w"}]}}' > "$T/list2.json"
stays "newer dispatch on page 2" KEEP "newer dispatch ctx_9"

# Mail: what counts as the worker's own, and what holds the close.
base; mail "$(msg m3 3 status run:run_1 ctx_1)"; closes "mail to it about the dispatch"
base; mail "$(msg m3 3 status term_w ctx_1 | jq -c '.payload = ({dispatchId: "ctx_1", stopReason: "finished"} | tojson)')"; closes "Orca's own stop mail"
base; mail "$(msg m1 1 decision_gate dispatch:ctx_1 "")"; stays "unanswered decision gate" WAIT "m1 has no answer"
base; mail "$(msg m1 1 question term_w ctx_1 2000-01-01T00:00:00Z)"; stays "ask matched by payload alone" WAIT "m1 has no answer"
base; edit inbox '.result.messages[0].payload = ({dispatchId: "ctx_0"} | tojson)'; stays "worker_done of another dispatch" WAIT "no worker_done"
base; mail "$(msg m1 1 question term_w "" 2000-01-01T00:00:00Z)"; closes "the terminal's mail from before the dispatch"
base; mail "$(msg m3 3 worker_done term_w "")"; closes "a later worker_done"
base; mail "$(msg m1 1 question dispatch:ctx_1 "" | jq -c '.thread_id = "m1"')"; stays "an ask in its own thread" WAIT "m1 has no answer"

# Idle time counts from the later of worker_done and the done state. Only a child of this agent holds it.
base; edit show ".result.dispatch.completedAt = \"$(iso 600)\""; agent done "$(ago 10)"; stays "done state is new" WAIT "idle for"
base; edit show ".result.dispatch.completedAt = \"$(iso 10)\""; agent done "$(ago 590)"; stays "worker_done is new" WAIT "idle for"
base; edit ps '.result.worktrees[0].agents += [{address: "", parentPaneKey: "p2", state: "working"}]'; closes "another pane's child"
base; edit ps '.result.worktrees[0].agents += [{address: "", parentPaneKey: "p1", state: "done"}]'; closes "a done child"

# start: the record, then a background watcher that closes with no other call.
base; rm -r "$T/home"
CLOSE_POLL_SECS=0.1 python3 -I "$HERE/close_done.py" start ctx_1 term_w
for _ in $(seq 100); do [ -e "$T/closed" ] && break; sleep 0.1; done
check "start: the watcher closes by itself" "$(closed)" "term_w "
base; rm -r "$T/home"; touch "$T/close-not-ok"
CLOSE_POLL_SECS=0.1 python3 -c 'import os, signal, subprocess, sys
p = subprocess.Popen([sys.executable, "-I", sys.argv[1], "start", "ctx_1", "term_w"], start_new_session=True); p.wait()
try: os.killpg(p.pid, signal.SIGKILL)
except (ProcessLookupError, PermissionError): pass' "$HERE/close_done.py"
sleep 0.3; rm "$T/close-not-ok"
for _ in $(seq 100); do [ -e "$T/closed" ] && break; sleep 0.1; done
check "start: the watcher outlives its caller's process group" "$(closed)" "term_w "
python3 -I "$HERE/close_done.py" start ctx_2 structworker_1 >/dev/null 2>&1
check "start: a chat handle is refused" "$?:$([ -e "$T/home/closing/ctx_2" ] && echo recorded || echo none)" "1:none"

# Standalone Core Bot Kit workspaces: no projects.json, no gh/git on PATH, plain folder or local-only git,
# optional missing worktreeId / no :: prefix, non-kind worker_done body, and --bot-home flag.
mkdir -p "$T/bin-sa"
ln -sf "$T/bin/orca" "$T/bin-sa/orca"
printf '#!/bin/bash\nexit 127\n' > "$T/bin-sa/gh"
printf '#!/bin/bash\nexit 127\n' > "$T/bin-sa/git"
chmod +x "$T/bin-sa/gh" "$T/bin-sa/git"

# Plain folder workspace (folder:: prefix) and non-kind worker_done body.
base
edit show ".result.worker.worktreeId = \"folder::/w/plain\" | .result.dispatch.completedAt = \"$(iso 600 | sed 's/Z/.12Z/')\""
edit ps '.result.worktrees[0].path = "/w/plain"'
edit inbox '.result.messages[0].body = "finished organizing notes"'
PATH="$T/bin-sa:$PATH" PROJECTS_JSON= run
check "standalone plain folder: closes without projects.json or gh" "$(closed)" "term_w "
check "standalone plain folder: closed.tsv records folder path and empty kind" "$(cat "$T/home/logs/closed.tsv")" "$(printf '/w/plain\t')"

# Plain folder workspace with omitted worktreeId falls back to worktree ps path.
base
edit show '.result.worker.worktreeId = null'
edit ps '.result.worktrees[0].path = "/w/plain-nopath"'
edit inbox '.result.messages[0].body = "done"'
PATH="$T/bin-sa:$PATH" PROJECTS_JSON= run
check "standalone omitted worktreeId: closes" "$(closed)" "term_w "
check "standalone omitted worktreeId: closed.tsv uses ps path" "$(cat "$T/home/logs/closed.tsv")" "$(printf '/w/plain-nopath\t')"

# Local-only git workspace with plain path worktreeId (no :: prefix) and --bot-home flag without BOT_HOME env.
base
edit show '.result.worker.worktreeId = "/w/local-git"'
edit ps '.result.worktrees[0].path = "/w/local-git"'
edit inbox '.result.messages[0].body = "kind: report. local commit checked."'
out=$(env -u BOT_HOME -u PROJECTS_JSON PATH="$T/bin-sa:$PATH" python3 -I "$HERE/close_done.py" --bot-home "$T/home" pass 2>&1)
check "standalone --bot-home pass: closes without BOT_HOME env" "$(closed)" "term_w "
check "standalone --bot-home pass: closed.tsv records path and kind" "$(cat "$T/home/logs/closed.tsv")" "$(printf '/w/local-git\treport')"

# --bot-home works with start background watcher when BOT_HOME env is unset.
base; rm -r "$T/home"
CLOSE_POLL_SECS=0.1 env -u BOT_HOME -u PROJECTS_JSON PATH="$T/bin-sa:$PATH" python3 -I "$HERE/close_done.py" --bot-home "$T/home" start ctx_1 term_w
for _ in $(seq 100); do [ -e "$T/closed" ] && break; sleep 0.1; done
check "standalone --bot-home start: watcher closes without BOT_HOME env" "$(closed)" "term_w "

# Corrupt JSON records in $BOT_HOME/closing/ are dropped with KEEP without aborting remaining records.
base
printf '{not valid json' > "$T/home/closing/ctx_0_corrupt"
printf '[]' > "$T/home/closing/ctx_0_array"
run; rc=$?
check "corrupt closing JSON: pass exits 0" "$rc" 0
check "corrupt closing JSON: remaining valid record closes" "$(closed)" "term_w "
check "corrupt closing JSON: invalid JSON gets KEEP" "$(grep -c 'KEEP ctx_0_corrupt corrupt closing record' <<<"$out")" 1
check "corrupt closing JSON: non-object JSON gets KEEP" "$(grep -c 'KEEP ctx_0_array corrupt closing record' <<<"$out")" 1
check "corrupt closing JSON: corrupt records removed" "$([ ! -e "$T/home/closing/ctx_0_corrupt" ] && [ ! -e "$T/home/closing/ctx_0_array" ] && echo dropped || echo kept)" dropped

# Invalid UTF-8 bytes in $BOT_HOME/closing/ are dropped with KEEP without aborting remaining records.
base
printf '\377\376\375' > "$T/home/closing/ctx_0_badutf8"
run; rc=$?
check "corrupt closing UTF-8: pass exits 0" "$rc" 0
check "corrupt closing UTF-8: remaining valid record closes" "$(closed)" "term_w "
check "corrupt closing UTF-8: invalid bytes get KEEP" "$(grep -c 'KEEP ctx_0_badutf8 corrupt closing record' <<<"$out")" 1
check "corrupt closing UTF-8: bad UTF-8 record removed" "$([ ! -e "$T/home/closing/ctx_0_badutf8" ] && echo dropped || echo kept)" dropped
exit $fail
