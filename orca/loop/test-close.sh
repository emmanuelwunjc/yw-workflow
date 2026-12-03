#!/bin/bash
# Test close_done.py against a fake orca. No network. Usage: bash test-close.sh
# The base case closes. Each refusal changes one fact of it, and the terminal must stay.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir "$T/bin"
cat > "$T/bin/orca" <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "orchestration worker-show") cat "$T/show.json" ;;
  "orchestration inbox") cat "$T/inbox.json" ;;
  "orchestration worker-list") env | grep -c '^ORCA_TERMINAL_HANDLE=' > "$T/bound"; cat "$T/list.json" ;;
  "worktree ps") cat "$T/ps.json" ;;
  "terminal close") [ -e "$T/close-fails" ] && { echo '{"ok":false}'; exit 1; }; echo "$4" >> "$T/closed"; echo '{"ok":true,"result":{}}' ;;
esac
ORCA
chmod +x "$T/bin/orca"
export T PATH="$T/bin:$PATH" BOT_HOME=$T/home ORCA_TERMINAL_HANDLE=term_boss
fail=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: want $3, got $2"; fail=1; fi; }
iso() { python3 -c 'import sys,datetime as d; print((d.datetime.now(d.timezone.utc)-d.timedelta(seconds=int(sys.argv[1]))).strftime("%Y-%m-%dT%H:%M:%SZ"))' "$1"; }
base() { # a worker that sent worker_done 10 minutes ago and is idle since
  rm -rf "$T/home" "$T/closed" "$T/close-fails"; mkdir -p "$T/home/closing"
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
check "worker-list runs unbound from the caller's Run" "$(cat "$T/bound")" 0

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
base; touch "$T/close-fails"; stays "close fails" WAIT "terminal close failed"

# start: the record, then a background watcher that closes with no other call.
base; rm -r "$T/home"
CLOSE_POLL_SECS=0.1 python3 -I "$HERE/close_done.py" start ctx_1 term_w
for _ in $(seq 100); do [ -e "$T/closed" ] && break; sleep 0.1; done
check "start: the watcher closes by itself" "$(closed)" "term_w "
python3 -I "$HERE/close_done.py" start ctx_2 structworker_1 >/dev/null 2>&1
check "start: a chat handle is refused" "$?:$([ -e "$T/home/closing/ctx_2" ] && echo recorded || echo none)" "1:none"
exit $fail
