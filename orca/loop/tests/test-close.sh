#!/bin/bash
# Test close_done.py against a fake orca. No network. Usage: bash test-close.sh
# The base case closes. Each refusal changes one fact of it, and the terminal must stay.
# The decision table runs in one Python process with an in-memory orca. The CLI, orca() error
# handling, standalone and watcher cases run close_done.py as a real subprocess on the fake orca.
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
    cat "$T/list.json" ;;
  "worktree ps") cat "$T/ps.json" ;;
  "terminal close") [ -e "$T/close-not-ok" ] && { echo '{"ok":false,"result":{}}'; exit 0; }
    [ -e "$T/close-exit-1" ] && { echo '{"ok":true,"result":{}}'; exit 1; }
    echo "$4" >> "$T/closed"; sleep "${CLOSE_SLEEP:-0}"; echo '{"ok":true,"result":{}}' ;;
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
# The base fixtures: a worker that sent worker_done 10 minutes ago and is idle since.
mkdir "$T/base"
ms=$(( ($(date +%s) - 590) * 1000 ))
jq -n --arg start "$(iso 3600)" --arg end "$(iso 600)" '{ok: true, result: {
    dispatch: {status: "completed", assigneeHandle: "term_w", processIncarnation: "repo::/w/y@@aa:inc1", runId: "run_1", dispatchedAt: $start, completedAt: $end},
    worker: {state: "succeeded", worktreeId: "repo::/w/y"},
    terminalResource: {terminalHandle: "term_w", ownerDispatchId: "ctx_1", retainedReason: "external_terminal", releaseState: "not_requested"},
    handedOnTo: null, terminal: {incarnationId: "inc1"},
    observation: {status: "live", exactWorker: true, agentWait: null}}}' > "$T/base/show.json"
jq -n --argjson ms "$ms" '{ok: true, result: {worktrees: [{path: "/w/y", agents: [{address: "term_w", paneKey: "p1", state: "done", stateStartedAt: $ms, prompt: "the task"}]}]}}' > "$T/base/ps.json"
jq -n --arg at "$(iso 600)" '{ok: true, result: {messages: [{id: "m2", sequence: 2, type: "worker_done", from_handle: "term_w", created_at: $at, body: "kind: report. done", payload: "{\"dispatchId\":\"ctx_1\"}"}]}}' > "$T/base/inbox.json"
echo '{"ok":true,"result":{"scope":{"source":"all"},"workers":[{"dispatchId":"ctx_9","terminal":"term_other"},{"dispatchId":"ctx_1","terminal":"term_w"}]}}' > "$T/base/list.json"
base() {
  rm -rf "$T/home" "$T/closed" "$T/close-not-ok" "$T/close-exit-1"; mkdir -p "$T/home/closing"
  echo '{"terminal":"term_w"}' > "$T/home/closing/ctx_1"
  cp "$T/base/"*.json "$T/"
}
edit() { jq "$2" "$T/$1.json" > "$T/tmp" && mv "$T/tmp" "$T/$1.json"; }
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

# The decision table: one Python process, orca() answered from memory, close_done.py state restored per look.
export ISO_10 ISO_400 ISO_600 ISO_3600
python3 -I - "$HERE" <<'PY' || fail=1
import contextlib, copy, io, json, os, re, shutil, sys, time
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import close_done

T = Path(os.environ["T"])
HOME = Path(os.environ["BOT_HOME"])
REC = HOME / "closing" / "ctx_1"
BASE = {n: json.loads((T / "base" / f"{n}.json").read_text()) for n in ("show", "ps", "inbox", "list")}
failed = []

def check(name, got, want):
    if got == want:
        print(f"ok   {name}")
    else:
        print(f"FAIL {name}: want {want}, got {got}")
        failed.append(name)

def fake_orca(*args, **_):
    if args[:2] == ("terminal", "close"):
        closed.append(args[3])
        return {}
    kind = {("orchestration", "worker-show"): "show", ("orchestration", "inbox"): "inbox",
            ("orchestration", "worker-list"): "list", ("worktree", "ps"): "ps"}[args[:2]]
    if kind == "list" and "c2" in args:
        kind = "list2"
    return copy.deepcopy(world[kind]["result"])

def base():
    global world, closed, r, d, res, agents, mail_list
    world, closed = copy.deepcopy(BASE), []
    r = world["show"]["result"]
    d, res = r["dispatch"], r["terminalResource"]
    agents = world["ps"]["result"]["worktrees"][0]["agents"]
    mail_list = world["inbox"]["result"]["messages"]
    shutil.rmtree(HOME, ignore_errors=True)
    REC.parent.mkdir(parents=True)
    REC.write_text(json.dumps({"terminal": "term_w"}))

def run():
    global out
    saved_orca, saved_env, saved_environ = close_done.orca, close_done.ENV, dict(os.environ)
    close_done.orca, close_done.ENV = fake_orca, dict(saved_env)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            close_done.main(["pass"])
    finally:
        close_done.orca, close_done.ENV = saved_orca, saved_env
        os.environ.clear()
        os.environ.update(saved_environ)
        out = buf.getvalue()

def got_closed():
    return "".join(f"{t} " for t in closed)

def closes(name):
    run()
    check(f"{name}: closes", got_closed(), "term_w ")

def stays(name, verdict, reason):  # KEEP drops the record, WAIT keeps it
    run()
    check(f"{name}: no close", got_closed(), "")
    check(f"{name}: {verdict} {reason}", len(re.findall(f"{verdict} ctx_1 .*{re.escape(reason)}", out)), 1)
    check(f"{name}: record", "kept" if REC.exists() else "dropped", "kept" if verdict == "WAIT" else "dropped")

def iso(ago_s):
    return os.environ[f"ISO_{ago_s}"]

def ago(seconds):  # a stateStartedAt, `seconds` ago
    return (int(time.time()) - seconds) * 1000

def agent(state, since):
    agents[0].update(state=state, stateStartedAt=since)

def msg(i, seq, type_, sender, dispatch="", at="2999-01-01T00:00:00Z"):
    return {"id": i, "sequence": seq, "type": type_, "from_handle": sender, "created_at": at,
            "payload": json.dumps({"dispatchId": dispatch}) if dispatch else None}

# It waits on an answer.
base(); r["observation"]["agentWait"] = {"kind": "approval"}; stays("approval prompt", "WAIT", "waits on a prompt")
base(); del r["observation"]["agentWait"]; stays("Orca did not look for a prompt", "WAIT", "did not look")
base(); mail_list.append(msg("m1", 1, "question", "dispatch:ctx_1")); stays("unanswered ask", "WAIT", "m1 has no answer")
mail_list.append(dict(msg("m3", 3, "status", "run:run_1"), thread_id="m1")); run()
check("an answered ask closes", got_closed(), "term_w ")
base(); mail_list.append(msg("m3", 3, "status", "term_w")); stays("mail after worker_done", "WAIT", "status mail after worker_done")
base(); mail_list.clear(); stays("no worker_done", "WAIT", "no worker_done")
base(); d["status"] = "dispatched"; r["worker"]["state"] = "ready"; stays("open dispatch", "WAIT", "not settled")
base(); d["status"] = r["worker"]["state"] = "failed"; stays("failed dispatch", "KEEP", "ended failed")

# Its agent works again.
base(); agents[0]["state"] = "working"; stays("agent working", "WAIT", "is working")
base(); agents[0]["stateStartedAt"] = ago(0); d["completedAt"] = iso(3600)
stays("idle again long after worker_done", "KEEP", "worked again")
base(); d["completedAt"] = iso(10); agents[0]["stateStartedAt"] = ago(0)
stays("idle under 2 minutes", "WAIT", "idle for")
agents[0]["prompt"] = "one more thing"; stays("new prompt after worker_done", "KEEP", "new prompt")
base(); agents.append({"address": "", "parentPaneKey": "p1", "state": "working"}); stays("child agent working", "WAIT", "child agent")
base(); agents.clear(); stays("no agent row", "WAIT", "no agent row")

# The user kept it open.
base(); res["retainedReason"] = "user_requested"; res["releaseState"] = "retained"
stays("kept open", "KEEP", "user_requested")

# It cannot be proved to belong to the settled dispatch.
base(); res["terminalHandle"] = "term_x"; stays("another terminal", "KEEP", "cannot prove")
base(); res["ownerDispatchId"] = "ctx_2"; stays("another owner dispatch", "KEEP", "cannot prove")
base(); r["terminal"]["incarnationId"] = "inc2"; stays("another process in the terminal", "KEEP", "another process")
base(); r["handedOnTo"] = "ctx_2"; stays("handed on", "KEEP", "handed on")
base(); r["observation"]["exactWorker"] = False; stays("not the exact worker", "WAIT", "exact worker")
base(); world["list"]["result"]["workers"][0]["terminal"] = "term_w"; stays("newer dispatch on the terminal", "KEEP", "newer dispatch ctx_9")
base(); world["list"]["result"]["scope"]["source"] = "bound"; stays("worker-list scoped to one Run", "WAIT", "scoped")
base(); del r["dispatch"]; stays("unknown worker-show shape", "WAIT", "KeyError")

# Work after worker_done, seen over several looks. The terminal stays for good.
base(); d["completedAt"] = iso(400)
agent("working", ago(390)); stays("final reply", "WAIT", "is working")
agents[0]["prompt"] = "now also fix the second bug"; stays("new prompt while working", "KEEP", "new prompt")
agent("done", ago(130)); run(); check("new prompt, then done: no close", got_closed(), "")
base(); d["completedAt"] = iso(400)
agent("done", ago(60)); stays("done for 60 s", "WAIT", "idle for")
agent("working", ago(1)); stays("second turn, same prompt", "WAIT", "is working")
agent("done", ago(125)); stays("done again after a second turn", "KEEP", "after it was done")

# Each half of each refusal, alone.
base(); d["assigneeHandle"] = "term_x"; stays("another assignee", "KEEP", "cannot prove")
base(); res["retainedReason"] = "user_requested"; stays("only the reason says kept", "KEEP", "user_requested")
base(); res["releaseState"] = "retained"; stays("only the release state says kept", "KEEP", "release retained")
base(); d["status"] = "pending"; stays("pending dispatch", "WAIT", "not settled")
base(); r["worker"]["state"] = "failed"; stays("only the worker failed", "KEEP", "ended completed/failed")
base(); d["status"] = "failed"; stays("only the dispatch failed", "KEEP", "ended failed/succeeded")
base(); r["observation"]["status"] = "gone"; stays("terminal not live", "WAIT", "exact worker (gone)")
base(); del r["terminal"]["incarnationId"]; stays("no incarnation id", "KEEP", "another process")
base(); world["list"]["result"].update(workers=[{"dispatchId": "ctx_8", "terminal": "term_other"}], nextCursor="c2")
world["list2"] = {"result": {"scope": {"source": "all"}, "workers": [
    {"dispatchId": "ctx_9", "terminal": "term_w"}, {"dispatchId": "ctx_1", "terminal": "term_w"}]}}
stays("newer dispatch on page 2", "KEEP", "newer dispatch ctx_9")

# Mail: what counts as the worker's own, and what holds the close.
base(); mail_list.append(msg("m3", 3, "status", "run:run_1", "ctx_1")); closes("mail to it about the dispatch")
base(); mail_list.append(dict(msg("m3", 3, "status", "term_w"), payload=json.dumps({"dispatchId": "ctx_1", "stopReason": "finished"}))); closes("Orca's own stop mail")
base(); mail_list.append(msg("m1", 1, "decision_gate", "dispatch:ctx_1")); stays("unanswered decision gate", "WAIT", "m1 has no answer")
base(); mail_list.append(msg("m1", 1, "question", "term_w", "ctx_1", "2000-01-01T00:00:00Z")); stays("ask matched by payload alone", "WAIT", "m1 has no answer")
base(); mail_list[0]["payload"] = json.dumps({"dispatchId": "ctx_0"}); stays("worker_done of another dispatch", "WAIT", "no worker_done")
base(); mail_list.append(msg("m1", 1, "question", "term_w", "", "2000-01-01T00:00:00Z")); closes("the terminal's mail from before the dispatch")
base(); mail_list.append(msg("m3", 3, "worker_done", "term_w")); closes("a later worker_done")
base(); mail_list.append(dict(msg("m1", 1, "question", "dispatch:ctx_1"), thread_id="m1")); stays("an ask in its own thread", "WAIT", "m1 has no answer")

# Idle time counts from the later of worker_done and the done state. Only a child of this agent holds it.
base(); d["completedAt"] = iso(600); agent("done", ago(10)); stays("done state is new", "WAIT", "idle for")
base(); d["completedAt"] = iso(10); agent("done", ago(590)); stays("worker_done is new", "WAIT", "idle for")
base(); agents.append({"address": "", "parentPaneKey": "p2", "state": "working"}); closes("another pane's child")
base(); agents.append({"address": "", "parentPaneKey": "p1", "state": "done"}); closes("a done child")
sys.exit(1 if failed else 0)
PY

# orca() error handling, through the real CLI.
base; echo 'not json' > "$T/show.json"; stays "unreadable worker-show" WAIT "failed"
base; touch "$T/close-not-ok"; stays "close answers ok false" WAIT "terminal close failed"
base; touch "$T/close-exit-1"; stays "close exits 1" WAIT "terminal close failed"

# start: the record, then a background watcher that closes with no other call.
# CLOSE_SLEEP holds the fake close open after its write, so a watcher that outlives its case shows.
# Each start has its own BOT_HOME, so no watcher writes into another case. A closing watcher writes its
# row in closed.tsv, then removes its record and logs one line. The row is its last write that this
# test reads, so the case waits for it.
base
BOT_HOME=$T/home-watch1 CLOSE_SLEEP=0.5 CLOSE_POLL_SECS=0.1 python3 -I "$HERE/close_done.py" start ctx_1 term_w
for _ in $(seq 500); do [ -s "$T/home-watch1/logs/closed.tsv" ] && break; sleep 0.02; done
[ -s "$T/home-watch1/logs/closed.tsv" ] || echo "no row came in home-watch1/logs/closed.tsv"
check "start: the watcher closes by itself" "$(closed)" "term_w "
base; touch "$T/close-not-ok"
BOT_HOME=$T/home-watch2 CLOSE_SLEEP=0.5 CLOSE_POLL_SECS=0.1 python3 -c 'import os, signal, subprocess, sys
p = subprocess.Popen([sys.executable, "-I", sys.argv[1], "start", "ctx_1", "term_w"], start_new_session=True); p.wait()
try: os.killpg(p.pid, signal.SIGKILL)
except (ProcessLookupError, PermissionError): pass' "$HERE/close_done.py"
sleep 0.3; rm "$T/close-not-ok"
for _ in $(seq 500); do [ -s "$T/home-watch2/logs/closed.tsv" ] && break; sleep 0.02; done
[ -s "$T/home-watch2/logs/closed.tsv" ] || echo "no row came in home-watch2/logs/closed.tsv"
check "start: the watcher outlives its caller's process group" "$(closed)" "term_w "
BOT_HOME=$T/home-refuse python3 -I "$HERE/close_done.py" start ctx_2 structworker_1 >/dev/null 2>&1
check "start: a chat handle is refused" "$?:$([ -e "$T/home-refuse/closing/ctx_2" ] && echo recorded || echo none)" "1:none"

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
base
CLOSE_SLEEP=0.5 CLOSE_POLL_SECS=0.1 env -u BOT_HOME -u PROJECTS_JSON PATH="$T/bin-sa:$PATH" python3 -I "$HERE/close_done.py" --bot-home "$T/home-sa" start ctx_1 term_w
for _ in $(seq 500); do [ -s "$T/home-sa/logs/closed.tsv" ] && break; sleep 0.02; done
[ -s "$T/home-sa/logs/closed.tsv" ] || echo "no row came in home-sa/logs/closed.tsv"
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
