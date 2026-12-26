#!/bin/bash
# usage: start.sh [--project <name>] [--on <env>] [--name <workspace>] [--pr <n>] [--lock-key <key>] [--over <n>]... [--title <text>] <item-number|-> <spec-file> [<ticket> <lane> | pr-<n>]
#   (DRY=1: command only)
# The task title starts with a department word, e.g. "[Build] ..." (task_title.py). "--title <text>" gives it.
# "--name <workspace>" names the new workspace. Without it the name is loop-<tag>-<time>-<pid>.
# "--on <env>" starts the worker on that paired Orca server (`orca host list`), with one
#   `worker-start --on` call that also makes the workspace. The Run and the lock stay here. Orca takes no
#   --item there, so the item is linked after the start (`orca bot item link`; a failed or slow link warns, exit 0).
#   There is no terminal surface choice, and no brief check or close watcher from this script.
#   The repo id on <env> is orca_repo_ids.<env> of the project, else the one repo that
#   `orca repo list --environment <env>` shows with the project's GitHub repo.
# "pr-<n>" (reviewer starts) takes locks/pr-<n>-<spec file name>, so two sweeps start one reviewer of
#   that spec per PR. The lock stays after the start. It drops when the PR has a review newer than the
#   lock, or the lock is 3 hours old.
# "--pr <n>" names the PR that this worker fixes. At 4 non-PASS review rounds on it (or on the "Parent PR:"
#   of <ticket>; --pr wins over that line), tools/yw_models.py gives the escalated model, and one line goes to escalation.log.
# "--over <n>" (once per PR, ticket starts only) names an open PR that holds files the ticket changes and has
#   passed review (free_tickets.py). Its latest trusted verdict is read again: no PASS, or a failed read, starts
#   nothing. The brief tells the worker to rebase after that PR merges, and one PASS_HOLDER line is printed.
# "-" starts the worker with no item link (reviewers), so the item gets no link mail.
# Makes a new workspace in the project's Orca repo (orca_repo_id), outside any parent, with the active
# role's agent, model, effort and surface from tools/yw_models.py in a terminal, starts the worker in that
# terminal, and prints dispatch id and workspace. The brief is the spec, then worker-rules.txt (the standing rules of
# every loop worker), then the project's own rules: the file its worker_rules key names (a relative path is
# under BOT_HOME). A worker_rules key whose file is missing starts nothing.
# <lane> is the issue whose comments say "Ticket #<n> worked by" or "done". Lanes are retired: the sweep
# passes the ticket itself (start.sh <item> <spec> <n> <n>).
# With <ticket>, the worker works on the ticket's linked branch (branch_name.py --ensure): one the sweep
# linked with --take, or a new conforming one. A start that fails frees only a branch it linked itself.
# With <ticket> <lane> (the sweep always passes them), a start lock stops two sweeps from
# starting two workers on one ticket (merge runs 36 and 37 both started #652):
#   locks/<ticket> is taken with mkdir (atomic). It is dropped when the lane has a
#   "Ticket #<n> done" comment newer than the lock, or the lock is 3 hours old.
#   Right before the start it re-reads the lane's "worked by" comments and `orca worktree ps`
#   (the rule is in the comment above the held check. Sweep step 5 calls start.sh with it).
# A run that ends before its worker started (an error, TERM or INT) drops its lock, so another start can
# take it at once. TERM and INT must reach the process group: bash waits for a running child before its trap.
# After the start close_done.py watches the dispatch, and closes the terminal soon after its worker_done.
# After the start it checks the brief left the worker's input box, and sends Enter again
# (3 tries) if not. Exit 3 means the worker started but its brief is still unsent.
# A computer that does not answer gets a WARNING line from live_clash.py and the start goes on. When it is the
#   --on computer, nothing starts there and the exit is 1, a failed start.
# An antigravity start runs agy/probe.py first, and a failed check exits 1. With --on it runs agy/probe_remote.py
# instead, which checks that computer, and a failed check exits 15.
# Without --on, live_limit.py exits 12 at the limit on agents in work, before any lock or branch.
# Without --on, start_queue.py exits 13 when this start must wait, after the lock and clash checks. It leaves no lock or branch.
# A ticket start needs a Loop 1 PASS on the ticket (tools/loop1_verdict.py); SKIP_LOOP1_GATE=1 skips it. Not for --pr, pr-<n>.
# Test: bash test-start.sh (a fake gh and orca, no network).
LOOP=$(cd "$(dirname "$0")" && pwd); . "$LOOP/project.sh" "$@"; set -- ${ARGS[@]+"${ARGS[@]}"}
[ "$ALL_PROJECTS" = 0 ] || { echo "start.sh takes one project"; exit 2; }
PR_FIX= ON= NAME= LOCK_KEY= TITLE= POS=() OVER=()
while [ $# -gt 0 ]; do
  case "$1" in
    --pr) [ $# -ge 2 ] || { echo "--pr needs a PR number" >&2; exit 2; }; PR_FIX=$2; shift 2 ;;
    --pr=*) PR_FIX=${1#*=}; shift ;;
    --lock-key) [ $# -ge 2 ] && [ -n "$2" ] || { echo "--lock-key needs a key" >&2; exit 2; }; LOCK_KEY=$2; shift 2 ;;
    --lock-key=*) LOCK_KEY=${1#*=}; [ -n "$LOCK_KEY" ] || { echo "--lock-key needs a key" >&2; exit 2; }; shift ;;
    --title) if [ $# -ge 2 ]; then TITLE=$2; [ -n "$TITLE" ] || echo "WARNING: empty --title, one is made" >&2; shift 2; else TITLE=; echo "WARNING: --title has no value, one is made" >&2; shift; fi ;;
    --title=*) TITLE=${1#*=}; [ -n "$TITLE" ] || echo "WARNING: empty --title, one is made" >&2; shift ;;
    --on|--name) [ $# -ge 2 ] && [[ "$2" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || { echo "$1 needs a name (letters, digits, . _ -)" >&2; exit 2; }
      if [ "$1" = --on ]; then ON=$2; else NAME=$2; fi; shift 2 ;;
    --on=*|--name=*) set -- "${1%%=*}" "${1#*=}" "${@:2}" ;;
    --over) [ $# -ge 2 ] || { echo "--over needs a PR number" >&2; exit 2; }; OVER+=("$2"); shift 2 ;;
    --over=*) OVER+=("${1#*=}"); shift ;;
    --) shift; POS+=("$@"); break ;;
    *) POS+=("$1"); shift ;;
  esac
done
set -- ${POS[@]+"${POS[@]}"}
if [ -n "$PR_FIX" ]; then
  case "$PR_FIX" in ''|*[!0-9]*|0) echo "--pr needs a positive PR number, got: $PR_FIX" >&2; exit 2 ;; esac
  if [[ "${3:-}" =~ ^pr-[0-9]+$ ]]; then
    echo "--pr cannot be combined with reviewer mode ($3)" >&2; exit 2
  fi
fi
for n in ${OVER[@]+"${OVER[@]}"}; do
  case "$n" in ''|*[!0-9]*|0*) echo "--over needs a positive PR number, got: $n" >&2; exit 2 ;; esac
  [ -n "${4:-}" ] || { echo "--over needs a ticket start: start.sh --over <pr> <item> <spec> <ticket> <lane>" >&2; exit 2; }
done
[ -n "$2" ] || { echo "usage: start.sh [--project <name>] [--on <env>] [--name <workspace>] [--pr <n>] [--over <n>]... <item> <spec-file> [<ticket> <lane> | pr-<n>]"; exit 2; }
[ -s "$2" ] || { echo "spec file is missing or empty: $2 (no worker started)"; exit 2; }
[ -z "$3" ] || [ -n "$4" ] || [[ "$3" =~ ^pr-[0-9]+$ ]] || { echo "a ticket needs its lane: start.sh <item> <spec> <ticket> <lane>"; exit 2; }
# Every project key, one Python process, one per line. orca_repo_id (unless --on) and repo are required.
CFG=$(python3 -I -c '
import sys; sys.path.insert(0, sys.argv[1]); import projects; sys.stdout.reconfigure(encoding="utf-8", newline="\n")
name, on = sys.argv[2:4]; proj = projects.project(name)
def need(key): return projects.show(projects.dig(proj, key, "project " + name)).replace("\n", " ")
def opt(*keys, unset="", v=proj):
    for key in keys: v = v.get(key) if isinstance(v, dict) else None
    return unset if v is None else projects.show(v).replace("\n", " ")
print(opt("orca_repo_ids", on) if on else need("orca_repo_id"), need("repo"), opt("worker_rules"), opt("base", unset="main"), sep="\n")
' "$LOOP" "$PROJECT" "$ON") || exit 2
{ IFS= read -r REPO; IFS= read -r R; IFS= read -r RULES; IFS= read -r BASE; } <<<"$CFG"
[ -z "$REPO" ] || REPO=id:$REPO
ans=$(python3 -I "$LOOP/../../tools/local_review.py" listed "$R"); [ "$? $ans" = "1 not listed" ] || { echo "$R keeps its review reports in a local folder, or local_review is damaged (no worker started)"; exit 1; }
case "$RULES" in "" | /*) ;; *) RULES=$BOT_HOME/$RULES ;; esac
[ -z "$RULES" ] || [ -s "$RULES" ] || { echo "worker_rules of $PROJECT names $RULES, which is missing or empty (no worker started)"; exit 2; }
LOCKS=${START_LOCKS:-$BOT_HOME/locks}
LOCK_MIN=180
# worker-rules.txt names paths as ~/.orca/bots/<bot>/...: the worker gets the real folder.
SPEC="$(cat "$2"; sed -e "s#~/.orca/bots/<bot>#$BOT_HOME#g" "$LOOP/worker-rules.txt" ${RULES:+"$RULES"})"
[ -z "$LOCK_KEY" ] || [[ "$SPEC" == *"[lock:$LOCK_KEY]"* ]] || SPEC="$SPEC"$'\n\n'"[lock:$LOCK_KEY]"
ITEM=(--item "$1"); [ "$1" = - ] && ITEM=()
# The limit on agents in work (skill space-cleanup). --on adds no agent here. Only exit 12 stops, and never a DRY run.
if [ -z "$ON" ]; then lim=0; python3 -I "$LOOP/../../skills/space-cleanup/live_limit.py" --repo "$R" || lim=$?; [ "$lim:$DRY" != 12: ] || exit 12; fi
if [ -n "$DRY" ]; then echo "worker-start ${ITEM[*]} (spec $(echo "$SPEC" | wc -l) lines)"; exit 0; fi

# A repo id is local to one Orca server, so a start on <env> needs that server's own id.
if [ -n "$ON" ] && [ -z "$REPO" ]; then
  rid=$(orca repo list --environment "$ON" --json 2>/dev/null | python3 -c '
import sys, json
want = "github.com/" + sys.argv[1].lower()
ids = [r["id"] for r in json.load(sys.stdin.buffer)["result"]["repos"]
       if ((r.get("gitRemoteIdentity") or {}).get("canonicalKey") or "").lower() == want]
print(ids[0] if len(ids) == 1 else "")' "$R" 2>/dev/null) || rid=
  [ -z "$rid" ] || REPO=id:$rid
fi

# The sweep read the verdicts a while ago: a PR may have a newer BLOCK now.
for n in ${OVER[@]+"${OVER[@]}"}; do
  python3 -I "$LOOP/../../tools/review_rounds.py" --repo "$R" --pr "$n" --latest-pass \
    || { echo "PR #$n: its latest trusted verdict is not PASS, or its reviews cannot be read (no worker started)"; exit 1; }
done

. "$LOOP/atomic-mkdir.sh"
# The lock this run holds with no started worker. Empty after the start, so the lock then stays.
HELD_LOCK=
trap '[ -z "$HELD_LOCK" ] || rm -rf "$HELD_LOCK"' EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
take_lock() { # $1 = lock dir, $2 = busy label, $3 = spec file
  local rc=0
  atomic_mkdir "$1" || rc=$?
  case $rc in
    0) HELD_LOCK=$1; echo "$3 $(date -u +%FT%TZ) pid $$" > "$1/owner" ;;
    2) echo "$2: locked by $(cat "$1/owner" 2>/dev/null) (no worker started)"; exit 1 ;;
    *) echo "$2: could not take lock (no worker started)"; exit 1 ;;
  esac
}

if [[ "${3:-}" =~ ^pr-[0-9]+$ ]]; then
  PRN=${3#pr-}; K=$(basename "$2" .txt); L="$LOCKS/pr-$PRN-$K"
  mkdir -p "$LOCKS"
  if [ -d "$L" ]; then
    m=$(date -r "$L" +%s)
    newest=$(gh pr view "$PRN" -R $R --json reviews --jq '[.reviews[].submittedAt] | max // ""') \
      || { echo "PR $PRN: could not read its reviews (no worker started)"; exit 1; }
    newer=$(python3 -c 'import sys, datetime as d; print(1 if sys.argv[1] and d.datetime.fromisoformat(sys.argv[1].replace("Z", "+00:00")).timestamp() > int(sys.argv[2]) else "")' "$newest" "$m") \
      || { echo "PR $PRN: the lock check failed (no worker started)"; exit 1; }
    if [ -n "$newer" ] || [ $(( $(date +%s) - m )) -gt $(( LOCK_MIN * 60 )) ]; then
      # ponytail: a 1-second window between the mtime read and rm remains, so two sweeps that both
      # see a stale lock can both start (2 starts in 2 of 30 forced races). Sweeps are minutes apart.
      [ "$(date -r "$L" +%s 2>/dev/null)" = "$m" ] && rm -rf "$L"
    fi
  fi
  take_lock "$L" "PR $PRN $K" "$2"
elif [ -n "$3" ]; then
  TK=${3#\#}; L="$LOCKS/$TK"
  # Loop 1: a builder starts only on a ticket whose plan review passed (tools/loop1_verdict.py). $R is the GitHub repo.
  if [ "${SKIP_LOOP1_GATE:-}" = 1 ]; then echo "SKIP_LOOP1_GATE=1 skips the Loop 1 plan-review check for #$TK" >&2
  else v=$(python3 -I "$LOOP/../../tools/loop1_verdict.py" "$TK" -R "$R" 2>&1) \
    || { echo "#$TK: Loop 1 is not PASS: $v (no worker started)"; exit 1; }
  fi
  mkdir -p "$LOCKS"
  comments=$(gh issue view "$4" -R $R --json comments --jq '.comments[] | "\(.createdAt) \(.body | split("\n")[0])"') \
    || { echo "#$TK: could not read lane $4 comments (no worker started)"; exit 1; }
  # Drop a lock that is old or whose worker posted "done" after it was taken.
  # Remove it only if its mtime is unchanged, so a lock another sweep just took survives.
  if [ -d "$L" ]; then
    m=$(date -r "$L" +%s)
    done_after=$(python3 -c '
import sys, re, datetime
t, m = sys.argv[1], int(sys.argv[2])
for line in sys.stdin.buffer:
    ts, _, body = line.decode("utf-8", "replace").partition(" ")
    if re.match(rf"Ticket #{t}\b.*\bdone\b", body) and datetime.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() > m:
        print(1); break' "$TK" "$m" <<<"$comments")
    if [ -n "$done_after" ] || [ $(( $(date +%s) - m )) -gt $(( LOCK_MIN * 60 )) ]; then
      # ponytail: a 1-second window between the mtime read and rm remains; locks are minutes apart in practice.
      [ "$(date -r "$L" +%s 2>/dev/null)" = "$m" ] && rm -rf "$L"
    fi
  fi
  take_lock "$L" "#$TK" "$2"
  refuse() { echo "#$TK: $1 (no worker started)"; exit 1; }
  # Re-read lane "worked by" freshness (held if < 3h old, or older while a working/done agent still names #ticket).
  # A python3 or orca failure stops the start (fail closed).
  held=$(COMMENTS="$comments" python3 -c '
import sys, json, re, os, subprocess, datetime, time
sys.stdout.reconfigure(encoding="utf-8", errors=sys.stdout.errors)
utf8 = lambda s: os.fsencode(s).decode("utf-8", "replace")  # argv and env hold UTF-8 bytes
t, mins, home = sys.argv[1], int(sys.argv[2]), os.path.expanduser(utf8(sys.argv[3]))
by = None
for line in utf8(os.environ["COMMENTS"]).splitlines():
    ts, _, body = line.partition(" ")
    if re.match(rf"Ticket #{t}\b.*\bworked by\b", body): by = (ts, body.strip())
    elif re.match(rf"Ticket #{t}\b.*\bdone\b", body): by = None
if not by:
    print("free"); sys.exit(0)
if time.time() - datetime.datetime.fromisoformat(by[0].replace("Z", "+00:00")).timestamp() < mins * 60:
    print(f"lane says: {by[1]}"); sys.exit(0)
ps = subprocess.run(["orca", "worktree", "ps", "--limit", "100000", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
if ps.returncode != 0: raise SystemExit(1)
agents = {}
for w in json.loads(ps.stdout)["result"]["worktrees"]:
    if w.get("isArchived") or w.get("path") == home: continue
    for a in w.get("agents", []):
        if re.search(rf"#{t}\b", a.get("prompt") or ""): agents.setdefault(a.get("state"), w["path"])
if agents.get("working") or agents.get("done"):
    where = agents.get("working") or agents["done"]
    print(f"lane says: {by[1]}, and an agent in {where} names #{t}")
else:
    print("free")' "$TK" "$LOCK_MIN" "$BOT_HOME") || refuse "the held check failed"
  [ "$held" = free ] || refuse "${held:-the held check printed nothing}"
fi
if [ -n "${TK:-}" ] || [ -n "$PR_FIX" ] || [ -n "$LOCK_KEY" ]; then
  LC_ARGS=(--envs "local${ON:+,$ON}" --repo "$R" ${REPO:+--repo-id "${REPO#id:}"} --exclude-path "$BOT_HOME" --allow-unreachable-remote)
  [ -n "$ON" ] && LC_ARGS+=(--require-env "$ON")
  [ -n "${TK:-}" ] && LC_ARGS+=(--ticket "$TK")
  [ -n "$PR_FIX" ] && LC_ARGS+=(--pr "$PR_FIX")
  [ -n "$LOCK_KEY" ] && LC_ARGS+=(--lock-key "$LOCK_KEY")
  lc_rc=0; python3 -I "$LOOP/live_clash.py" "${LC_ARGS[@]}" || lc_rc=$?
  case $lc_rc in 0) ;; 10|11) exit "$lc_rc" ;;
    14) echo "${TK:+#$TK: }$ON does not answer, so live workers there are not checked and none starts there (no worker started)"; exit 1 ;;
    *) echo "live_clash failed (exit $lc_rc, no worker started)" >&2; exit 11 ;; esac
fi
# The wait queue comes last, so a refused start keeps no note. The EXIT trap drops the lock on a wait.
QUEUE="$LOOP/../../skills/space-cleanup/start_queue.py"; QK=(--repo "$R" --ticket "${3:-}" --pr "$PR_FIX" --spec "$2" --lock-key "$LOCK_KEY" --bot-home "$BOT_HOME")
if [ -z "$ON" ]; then q=0; python3 -I "$QUEUE" check "${QK[@]}" || q=$?; [ "$q" != 13 ] || exit 13; fi

# Every worker runs as a CLI terminal using the active preset from tools/yw_models.py.
# worker-start --agent opens a chat (structworker_*, pty:no) and has no --surface flag. So: make the
# workspace with the CLI in a terminal, then start the worker in that terminal (--terminal keeps
# worker_done mail and the --item link).
# A start that does not finish drops the ticket lock (the EXIT trap), and removes the workspace it made.
b_agent= b_model= b_effort= b_label= b_escalated=0 b_failover_won=0 b_rounds=0 b_esc_pr=- wbranch= NO_GH_LOGIN=0 ITEM_NUM=${1:--}
ab_log() {
  [ -n "${b_label:-}" ] || return 0
  local ab_file=${BUILDER_AB_LOG:-$BOT_HOME/logs/builder-ab.log}
  mkdir -p "$(dirname "$ab_file")"
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) project=$PROJECT ticket=${TK:-$ITEM_NUM} branch=${held:-${wbranch:--}} agent=$b_agent model=$b_model effort=$b_effort $b_label${1:+ $1}" >> "$ab_file"
}
esc_log() {
  [ "$b_escalated" = 1 ] || [ "$b_failover_won" = 1 ] || return 0
  local ab_file=${BUILDER_AB_LOG:-$BOT_HOME/logs/builder-ab.log}
  local esc_file=${ESCALATION_LOG:-$(dirname "$ab_file")/escalation.log}
  local status="escalated"
  [ "$b_failover_won" = 1 ] && status="failover (won over escalation)"
  mkdir -p "$(dirname "$esc_file")"
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) project=$PROJECT ticket=${TK:-$ITEM_NUM} pr=$b_esc_pr rounds=$b_rounds agent=$b_agent model=$b_model effort=$b_effort $status${1:+ $1}" >> "$esc_file"
}
fail() {
  ab_log failed; esc_log failed; [ -n "$wpath" ] && orca worktree rm --worktree "path:$wpath" --force >/dev/null 2>&1
  # Free only the branch this run linked. A branch the caller linked is the caller's to free.
  [ "$how" != took ] || gh api -X DELETE "repos/$R/git/refs/heads/$held" >/dev/null 2>&1 || echo "could not delete $held: free #$TK by hand"
  echo "$1"; exit 1
}
tag=${TK:-${PRN:+pr$PRN}}; wpath= how= held= CHECKOUT_BRANCH=; [ -z "$tag" ] && [ -n "$PR_FIX" ] && tag="pr$PR_FIX"
[ -z "$tag" ] && [ -n "$LOCK_KEY" ] && tag=$(printf '%s' "$LOCK_KEY" | tr -cs 'A-Za-z0-9._-' '-' | sed 's/^-//;s/-$//')
ROLE=worker; [[ "${3:-}" =~ ^pr-[0-9]+$ ]] && ROLE=reviewer
# A title never stops a start.
TT=(); t=$(python3 -I "$LOOP/task_title.py" make --role "$ROLE" --spec-file "$2" --title="$TITLE" --ticket="${TK:-}" --repo="$R" --pr="${PRN:-$PR_FIX}") \
  && [ -n "$t" ] && TT=(--task-title "$t") || echo "WARNING: no task title, the worker starts without one" >&2
mkdir -p "$LOCKS"
# One process: pool sequence number (else ticket or pid), then flags. Line 1: the pick. Then a flag per line.
FLAGS_ARGS=(--project "$PROJECT"); [ "$ROLE" != worker ] || [ -z "$PR_FIX${TK:-}" ] || FLAGS_ARGS+=(${PR_FIX:+--pr "$PR_FIX"} ${TK:+--ticket "$TK"} --repo "$R")
flags_out=$(python3 -I -c '
import contextlib, io, json, os, runpy, sys
tools, locks, role, seed = sys.argv[1:5]; sys.stdout.reconfigure(encoding="utf-8", newline="\n")
try:
    import fcntl
    with open(os.path.join(locks, "pool-seq-" + role), "a+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX); f.seek(0)
        raw = f.read().strip(); n = int(raw) if raw.isdigit() else 0
        f.seek(0); f.truncate(); f.write(str(n + 1) + "\n"); f.flush(); seed = str(n)
except Exception: pass
sys.argv = [tools + "/yw_models.py", "flags", role, "--seed", seed, "--json", *sys.argv[5:]]
with contextlib.redirect_stdout(io.StringIO()) as out:
    try: runpy.run_path(sys.argv[0], run_name="__main__")
    except SystemExit as e:
        if e.code: raise
d = json.loads(out.getvalue()); s = d["spec"]
print(s["agent"], s["model"], s["effort"] or "-", "1" if d.get("escalated") else "0", "1" if d.get("failover_won") else "0", d.get("rounds") or 0, d.get("pr") or "-", d.get("label") or "")
print("\n".join(d["flags"]))
' "$LOOP/../../tools" "$LOCKS" "$ROLE" "${TK:-$$}" "${FLAGS_ARGS[@]}") || fail "could not read model flags for $ROLE"
ROLE_FLAGS=(); { read -r b_agent b_model b_effort b_escalated b_failover_won b_rounds b_esc_pr b_label
  while IFS= read -r _f; do [ -n "$_f" ] && ROLE_FLAGS+=("$_f"); done; } <<<"$flags_out"
[ ${#ROLE_FLAGS[@]} -gt 0 ] || fail "empty model flags for $ROLE"
[ "$b_agent" = antigravity ] && [ "$ROLE" != reviewer ] && [ "${YW_AGY_READ_ONLY:-}" != 1 ] && NO_GH_LOGIN=1
if [ "$NO_GH_LOGIN" = 1 ]; then
  [ -z "$ON" ] || { echo "writing antigravity workers require no-GitHub-login launch and cannot start on $ON (no worker started)"; exit 16; }
  SPEC="$(cat "$2"; [ -n "$RULES" ] && sed -e "s#~/.orca/bots/<bot>#$BOT_HOME#g" "$RULES"; sed -e "s#~/.orca/bots/<bot>#$BOT_HOME#g" "$LOOP/worker-rules-no-gh.txt")"
  [ -z "$LOCK_KEY" ] || [[ "$SPEC" == *"[lock:$LOCK_KEY]"* ]] || SPEC="$SPEC"$'\n\n'"[lock:$LOCK_KEY]"
fi
[ -z "$ON" ] || [ -n "$REPO" ] || { echo "no Orca repo id for $R on $ON: set orca_repo_ids.$ON of project $PROJECT in projects.json. \`orca repo list --environment $ON\` did not show exactly one repo of $R (no worker started)"; exit 2; }
# An antigravity worker starts only when the installed agy setup passes its self-check, before any branch or workspace.
if [ "$b_agent" = antigravity ]; then
  probe=probe.py; [ -z "$ON" ] || probe=probe_remote.py
  why=$(python3 -I "$LOOP/../../agy/$probe" ${ON:+--on "$ON"} 2>&1) || {
    [ -z "$ON" ] || { echo "$why"$'\n'"no antigravity worker starts on $ON (no worker started)"; exit 15; }
    help="A Claude model can do this work. Ask the owner first: the change applies to every start on this computer."
    m=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["reviewer_pairing"]["non_claude_family"]["model"])' "$LOOP/../../tools/models.json")
    [ "$ROLE" != reviewer ] || help="$help"$'\n'"For a reviewer, run these in $(cd "$LOOP/../.." && pwd):
  1. python3 tools/yw_models.py show (note the reviewer setting)
  2. python3 tools/yw_models.py set reviewer claude $m - terminal --no-automations
  3. After the start: python3 tools/yw_models.py reset reviewer --no-automations
Reset goes back to the preset, so set an earlier reviewer setting again."
    fail "$why (no worker started)"$'\n'"$help"; }
fi
[ "$ROLE" = worker ] && SPEC="$SPEC"$'\n\n'"Builder: $b_agent / $b_model / $b_effort"
if [ -n "${TK:-}" ]; then
  # The ticket's linked branch (the hold), or a new one. Orca gives a taken name a suffix and starts it
  # at the base branch, so the brief puts the worker on the held branch itself.
  hold=$(python3 -I "$LOOP/branch_name.py" --ensure --project "$PROJECT" --ticket "$TK") || fail "no branch for #$TK, no worker started"
  read -r how held branch <<<"$hold"
  if [ "$NO_GH_LOGIN" = 1 ]; then
    CHECKOUT_BRANCH=$held
    issue_txt=$(gh issue view "$TK" -R "$R" --json title,body | python3 -I -c 'import json,sys; d=json.load(sys.stdin.buffer); print("Issue #" + sys.argv[1] + ": " + d.get("title","") + "\n\n" + d.get("body",""))' "$TK") || fail "could not read issue #$TK (no worker started)"
    SPEC="$SPEC"$'\n\n'"$issue_txt"
  else
    SPEC="$SPEC"$'\n\n'"Your branch is \`$held\`, linked to #$TK (it marks the ticket taken). Before your first edit run \`git fetch origin $held && git switch $held && git merge --ff --no-edit origin/$held\`. Push only to it and open the PR from it."
  fi
elif [ -n "$PR_FIX" ] && [ "$NO_GH_LOGIN" = 1 ]; then
  branch=$(gh pr view "$PR_FIX" -R "$R" --json headRefName,isCrossRepository | python3 -I -c 'import json,sys; d=json.load(sys.stdin.buffer); h=d.get("headRefName") or ""; sys.exit(1) if d.get("isCrossRepository") or not h else print(h)') || fail "PR #$PR_FIX: fork PR or unreadable branch (no worker started)"
  CHECKOUT_BRANCH=$branch
elif [ -n "${PRN:-}" ]; then
  branch="chore/${PRN}-review-pull-request"
else
  branch="chore/loop-worker-task-branch"
fi
[ "$NO_GH_LOGIN" = 1 ] && [ -n "$CHECKOUT_BRANCH" ] && SPEC="$SPEC"$'\n\n'"Your branch is \`$CHECKOUT_BRANCH\`${TK:+, linked to #$TK (it marks the ticket taken)}${PR_FIX:+ for PR #$PR_FIX}. It is already checked out here. Save your work as local commits on \`$CHECKOUT_BRANCH\` only. Report workspace path, branch \`$CHECKOUT_BRANCH\`, HEAD commit SHA, and proposed PR title and body in worker_done (kind: pr) so the coordinator can publish it."
for n in ${OVER[@]+"${OVER[@]}"}; do
  tail="After it merges, rebase onto $BASE before you open your own PR."
  [ "$NO_GH_LOGIN" = 1 ] && tail="The coordinator will rebase onto $BASE during publish after PR #$n merges."
  SPEC="$SPEC"$'\n\n'"You start from $BASE. PR #$n holds files you change and has passed review. $tail"
done
NAME=${NAME:-loop-${tag:+$tag-}$(date +%s)-$$}
# After a started worker: the lock stays, and the start is logged.
started() {
  HELD_LOCK=; python3 -I "$QUEUE" done "${QK[@]}"
  for n in ${OVER[@]+"${OVER[@]}"}; do echo "PASS_HOLDER: #$TK over PR #$n"; done
  ab_log
  esc_log
}
if [ -n "$ON" ]; then
  # worker-start makes the remote workspace itself. It takes no --surface.
  RFLAGS=()
  for ((i = 0; i < ${#ROLE_FLAGS[@]}; i++)); do
    if [ "${ROLE_FLAGS[i]}" = --surface ]; then i=$((i + 1)); else RFLAGS+=("${ROLE_FLAGS[i]}"); fi
  done
  out=$(orca orchestration worker-start --on "$ON" --worktree new-top-level --repo "$REPO" --name "$NAME" \
    "${RFLAGS[@]}" ${TT[@]+"${TT[@]}"} --spec "$SPEC" 2>&1) || fail "worker-start on $ON failed, lock dropped. Check $ON for a worker in $NAME: $out"
  echo "$out" | grep -o 'dispatchId=[^ ]*' || echo "$out"
  # Orca gives a taken name a suffix, so print the name in the receipt. A path can hold spaces: the text
  # ends at the next key= part or at the end of the line.
  real=$(echo "$out" | sed -n 's/.*workspace=//p' | head -1 \
    | sed 's/ [A-Za-z][A-Za-z0-9_-]*=.*//;s/[[:space:]]*$//;s|.*[/\\]||')
  [ -z "$real" ] || [ "$real" = "$NAME" ] || echo "WARNING: Orca named the workspace on $ON $real, not $NAME" >&2
  echo "workspace=${real:-$NAME} on $ON"
  started
  # Orca takes no --item with --on, so link now; a failure only warns. shutil.which also finds orca.cmd or orca.exe.
  if [ ${#ITEM[@]} -gt 0 ]; then
    did=$(echo "$out" | grep -o 'dispatchId=[^ ]*' | head -1); did=${did#dispatchId=}
    if [ -z "$did" ]; then echo "item $1 is not linked: no dispatch id in the start receipt, link the worker on $ON by hand (\`orca orchestration worker-list --include-remote\` shows dispatch ids)" >&2
    elif ! python3 -I -c 'import shutil, subprocess, sys; sys.exit(subprocess.run([shutil.which("orca") or "orca", *sys.argv[2:]], timeout=float(sys.argv[1])).returncode)' \
        "${LINK_TIMEOUT_SECS:-30}" bot item link "$1" "dispatch:$did" >/dev/null 2>&1; then
      echo "item $1 is not linked: run \`orca bot item link $1 dispatch:$did\`" >&2
    fi
  fi
  exit 0
fi
if [ "$NO_GH_LOGIN" = 1 ]; then
  cr=$(python3 -I "$LOOP/../../agy/no_gh_launch.py" --repo "$REPO" --name "$NAME" --branch "$branch" --model "$b_model" --effort "$b_effort" --checkout-branch "$CHECKOUT_BRANCH" --base-branch "$BASE" --format lines 2>&1) || fail "no-gh launch failed, no worker started: $cr"
  { IFS= read -r term; IFS= read -r wpath; IFS= read -r wbranch; } <<<"$cr"
else
  cr=$(orca worktree create --repo "$REPO" --name "$NAME" --branch "$branch" --no-parent \
    "${ROLE_FLAGS[@]}" --json) || fail "worktree create failed, no worker started: $cr"
  read -r term wpath wbranch < <(python3 -c '
import sys, json, os
sys.stdout.reconfigure(encoding="utf-8")
r = json.loads(os.fsencode(sys.argv[1]))["result"]; o = (r.get("launch") or {}).get("outcome") or {}
b = (r["worktree"].get("branch") or "").removeprefix("refs/heads/")
print(o.get("handle") if o.get("kind") == "terminal" else "-", r["worktree"]["path"], b or "-")' "$cr" 2>/dev/null)
fi
if [ "$wbranch" = "-" ] && [ -d "$wpath" ]; then wbranch=$(git -C "$wpath" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "-"); fi
[ -n "$wpath" ] || fail "worktree create gave no workspace path, no worker started (check orca worktree ps): $cr"
# Owner rule 2026-12-01: every agent is a CLI terminal. A handle that is no term_ handle (e.g. a chat
# session id) is no terminal, whatever kind it says.
[[ "$term" == term_* ]] || fail "worktree create opened no agent terminal (handle ${term:--}) in $wpath, no worker started: $cr"
out=$(orca orchestration worker-start "${ITEM[@]}" --terminal "$term" ${TT[@]+"${TT[@]}"} --spec "$SPEC" 2>&1)
ws=$(echo "$out" | grep -o 'workspace=[^ ]*' | sed 's/.*:://')
[ -n "$ws" ] || fail "worker-start failed, $wpath removed, lock dropped: $out"
echo "$out" | grep -o 'dispatchId=[^ ]*'; echo "workspace=$ws"
started
# Orca keeps a terminal it did not make, so the loop closes it itself after worker_done (close_done.py).
did=$(echo "$out" | grep -o 'dispatchId=[^ ]*' | head -1); did=${did#dispatchId=}
{ [ -n "$did" ] && python3 -I "$LOOP/close_done.py" start "$did" "$term"; } \
  || echo "close: no watcher for $term, close it by hand after worker_done"

exec bash "$LOOP/brief_check.sh" "$term"
