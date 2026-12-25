#!/usr/bin/env python3
"""Close the terminal of a finished loop worker, soon after its worker_done.

Orca closes a finished worker's terminal by itself only when worker-start made that terminal. A loop
worker is a claude CLI terminal made first and passed with --terminal, so Orca marks it
external_terminal and keeps it (2026-12-02: 34 of 45 live terminals held a worker record).

usage: close_done.py [--bot-home <path>] start <dispatch> <terminal>   record it, and watch it in the background
       close_done.py [--bot-home <path>] watch <dispatch>              look every CLOSE_POLL_SECS until the record goes
       close_done.py [--bot-home <path>] pass                          look once at every record (after a restart)

Only a record proves that the start path made the terminal, so pass only a terminal you created for
that dispatch. A record is $BOT_HOME/closing/<dispatch>. Each look prints one line:
  CLOSED <dispatch> <terminal>   the terminal is closed, and the record goes
  KEEP <dispatch> <reason>       never close it: the record goes
  WAIT <dispatch> <reason>       not now: look again
$BOT_HOME/logs/closed.tsv gets "<workspace> TAB <worker_done kind>" per close, for cleanup.sh, because
a closed terminal has no agent row to read them from.
Test: bash test-close.sh (a fake orca, no network).
"""
import datetime
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

POLL = float(os.environ.get("CLOSE_POLL_SECS", "30"))
GRACE = float(os.environ.get("CLOSE_GRACE_SECS", "120"))  # idle time first, as Orca's own release
# The agent's final reply ends soon after worker_done. An idle stretch that starts later is new work.
SETTLE = 600
# ponytail: a watcher gives up after 48 hours and keeps its record. `pass` still reads it.
WATCH_SECS = 48 * 3600
# With these set, worker-list lists one Run only, so a newer dispatch on the terminal can hide.
ENV = {k: v for k, v in os.environ.items()
       if k not in ("ORCA_TERMINAL_HANDLE", "ORCA_PANE_KEY", "ORCA_AGENT_SESSION_ID")}


class Wait(Exception):
    pass


class Keep(Exception):
    pass


def orca(*args, env=ENV, timeout=120):
    """One `orca ... --json` call. skills/space-cleanup imports this, so keep env and timeout open."""
    try:
        out = subprocess.run(["orca", *args, "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout)
        reply = json.loads(out.stdout)
        if out.returncode or reply.get("ok") is False:
            raise ValueError((out.stderr or out.stdout).strip()[-200:])
        return reply["result"]
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as e:
        raise Wait(f"orca {' '.join(args[:2])} failed: {e}")


def epoch(iso):
    s = iso.strip().replace("Z", "+00:00").replace(" ", "T")
    s = re.sub(r"\.(\d+)", lambda m: "." + (m.group(1) + "000000")[:6], s, count=1)
    t = datetime.datetime.fromisoformat(s)
    return (t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)).timestamp()


def payload(message):
    try:
        return json.loads(message.get("payload") or "{}")
    except ValueError:
        return {}


def newer_dispatch(dispatch, term):
    """worker-list is newest first: a row above ours with the same terminal is a newer dispatch."""
    cursor = None
    while True:
        page = orca("orchestration", "worker-list", "--limit", "100", *(["--cursor", cursor] if cursor else []))
        if page["scope"]["source"] != "all":
            raise Wait("worker-list is scoped to one Run")
        for row in page["workers"]:
            if row.get("dispatchId") == dispatch:
                return None
            if row.get("terminal") == term:
                return row.get("dispatchId")
        cursor = page.get("nextCursor")
        if not cursor:
            raise Wait("worker-list does not list this dispatch")


def check(dispatch, rec):
    """Returns (workspace, kind) when the terminal may close. Else raises Wait or Keep."""
    term = rec["terminal"]
    show = orca("orchestration", "worker-show", "--dispatch", dispatch, "--full")
    d, res, seen = show["dispatch"], show.get("terminalResource") or {}, show.get("observation") or {}
    if res.get("terminalHandle") != term or res.get("ownerDispatchId") != dispatch or d.get("assigneeHandle") != term:
        raise Keep(f"cannot prove that {term} belongs to this dispatch")
    # external_terminal is the one reason this script answers. user_requested is `worker-keep-open`.
    if res.get("retainedReason") != "external_terminal" or res.get("releaseState") != "not_requested":
        raise Keep(f"Orca holds it: {res.get('retainedReason')}, release {res.get('releaseState')}")
    if show.get("handedOnTo"):
        raise Keep("its terminal was handed on to another dispatch")
    status, state = d.get("status"), (show.get("worker") or {}).get("state")
    if status in ("pending", "dispatched"):
        raise Wait("the dispatch is not settled")
    if (status, state) != ("completed", "succeeded"):
        raise Keep(f"the dispatch ended {status}/{state}: a person reads it first")
    live = show.get("terminal") or {}
    if seen.get("status") != "live" or seen.get("exactWorker") is not True:
        raise Wait(f"Orca cannot see this exact worker ({seen.get('status')})")
    if not live.get("incarnationId") or not str(d.get("processIncarnation")).endswith(":" + live["incarnationId"]):
        raise Keep("the terminal runs another process than the one of this dispatch")
    done_at = epoch(d["completedAt"])

    worktrees = orca("worktree", "ps", "--limit", "100000")["worktrees"]
    agents = []
    mine_path = ""
    for w in worktrees:
        for a in w.get("agents") or []:
            agents.append(a)
            if a.get("address") == term:
                mine_path = str(w.get("path") or "")
    mine = next((a for a in agents if a.get("address") == term), None)
    if not mine:
        raise Wait("no agent row for the terminal")
    # The record keeps the prompt of the first look after the dispatch settles, in any state. Another one
    # means somebody gave the agent more work.
    if rec.setdefault("prompt", mine.get("prompt")) != mine.get("prompt"):
        raise Keep("its agent got a new prompt after worker_done")
    if mine.get("state") == "done":
        since = mine["stateStartedAt"] / 1000
        if since > done_at + SETTLE:
            raise Keep("its agent worked again after worker_done")
        # A second "done" is a second turn. A Stop hook that continues a turn after "done" keeps it too.
        if rec.setdefault("done_since", mine["stateStartedAt"]) != mine["stateStartedAt"]:
            raise Keep("its agent worked again after it was done")

    if "agentWait" not in seen:
        raise Wait("Orca did not look for a prompt that waits")
    if seen["agentWait"] is not None:
        raise Wait("it waits on a prompt only a person can answer")

    senders = (term, f"dispatch:{dispatch}")
    mail = orca("orchestration", "inbox", "--run", d["runId"], "--full", "--limit", "100000")["messages"]
    sent = [m for m in mail if payload(m).get("dispatchId") == dispatch or m.get("from_handle") == f"dispatch:{dispatch}"
            or (m.get("from_handle") == term and epoch(m["created_at"]) >= epoch(d["dispatchedAt"]))]
    done = max((m for m in sent if m["type"] == "worker_done" and payload(m).get("dispatchId") == dispatch),
               key=lambda m: m["sequence"], default=None)
    if not done:
        raise Wait("no worker_done mail from it")
    for m in sent:
        # Orca writes its own "waiting" and "stopped" mail (stopReason). agentWait covers a live wait.
        if m.get("from_handle") not in senders or "stopReason" in payload(m):
            continue
        if m["sequence"] > done["sequence"] and m["type"] != "worker_done":
            raise Wait(f"it sent {m['type']} mail after worker_done")
        if m["type"] in ("question", "decision_gate") and not any(
                r.get("thread_id") == m["id"] and r["id"] != m["id"] for r in mail):
            raise Wait(f"its ask {m['id']} has no answer")

    if mine.get("state") != "done":
        raise Wait(f"its agent is {mine.get('state')}")
    if any(a.get("parentPaneKey") == mine.get("paneKey") and a.get("state") != "done" for a in agents):
        raise Wait("a child agent of it is not done")
    idle = time.time() - max(done_at, mine["stateStartedAt"] / 1000)
    if idle < GRACE:
        raise Wait(f"idle for {idle:.0f} s of {GRACE:.0f}")
    newer = newer_dispatch(dispatch, term)
    if newer:
        raise Keep(f"the newer dispatch {newer} uses its terminal")
    kind = re.match(r"kind: (pr|report|review)\b", done.get("body") or "")
    ws_id = str(
        (show.get("worker") or {}).get("worktreeId")
        or (d.get("resource") or {}).get("worktreeId")
        or ((d.get("projection") or {}).get("workspace") or {}).get("id")
        or ""
    )
    workspace = ws_id.partition("::")[2] if "::" in ws_id else ws_id
    if not workspace:
        workspace = mine_path
    return workspace, kind.group(1) if kind else ""


def home():
    bot = os.environ.get("BOT_HOME")
    if not bot:
        sys.exit("BOT_HOME is not set: export the bot's home folder")
    return Path(bot)


def look(path):
    """One look at one record. Prints its line. Returns the line."""
    dispatch = path.name
    rec = None
    before = None
    try:
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""
        rec = json.loads(raw)
        if not isinstance(rec, dict):
            raise Keep("corrupt closing record: expected JSON object")
        before = dict(rec)
        workspace, kind = check(dispatch, rec)
        orca("terminal", "close", "--terminal", rec["terminal"])
        log = home() / "logs" / "closed.tsv"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as f:
            f.write(f"{workspace}\t{kind}\n")
        line = f"CLOSED {dispatch} {rec['terminal']}"
    except (json.JSONDecodeError, UnicodeDecodeError) as why:
        line = f"KEEP {dispatch} corrupt closing record: {why}"
    except Keep as why:
        line = f"KEEP {dispatch} {why}"
    except (Wait, KeyError, TypeError, ValueError) as why:  # an unknown shape never closes anything
        line = f"WAIT {dispatch} {why!r}" if not isinstance(why, Wait) else f"WAIT {dispatch} {why}"
    if line.startswith("WAIT"):
        if rec != before and path.exists():
            path.write_text(json.dumps(rec), encoding="utf-8")
    else:
        path.unlink(missing_ok=True)
    print(f"{datetime.datetime.now(datetime.timezone.utc):%FT%TZ} {line}", flush=True)
    return line


def watch(path):
    end, last = time.time() + WATCH_SECS, ""
    sink = sys.stdout
    while path.exists() and time.time() < end:
        # The log gets a line only when the reason changes.
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
        try:
            line = look(path)
        finally:
            sys.stdout.close()
            sys.stdout = sink
        if line and re.sub(r"\d+", "", line) != re.sub(r"\d+", "", last):
            print(f"{datetime.datetime.now(datetime.timezone.utc):%FT%TZ} {line}", flush=True)
            last = line
        if path.exists():
            time.sleep(POLL)


def main(argv):
    bot_home = None
    rest = []
    i = 0
    while i < len(argv):
        if argv[i] == "--bot-home" and i + 1 < len(argv):
            bot_home = argv[i + 1]
            i += 2
        elif argv[i].startswith("--bot-home="):
            bot_home = argv[i].split("=", 1)[1]
            i += 1
        else:
            rest.append(argv[i])
            i += 1
    if bot_home is not None:
        if not bot_home:
            sys.exit("--bot-home needs a folder path")
        os.environ["BOT_HOME"] = bot_home
        ENV["BOT_HOME"] = bot_home
    argv = rest
    records = home() / "closing"
    if argv[:1] == ["start"] and len(argv) == 3 and argv[2].startswith("term_"):
        records.mkdir(parents=True, exist_ok=True)
        (records / argv[1]).write_text(json.dumps({"terminal": argv[2]}), encoding="utf-8")
        log = home() / "logs" / "close.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as f:  # its own session, so it outlives the shell call of the sweep
            subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "watch", argv[1]],
                             stdin=subprocess.DEVNULL, stdout=f, stderr=f, start_new_session=True)
    elif argv[:1] == ["watch"] and len(argv) == 2:
        watch(records / argv[1])
    elif argv == ["pass"]:
        for path in sorted(records.glob("*")):
            look(path)
    else:
        sys.exit(__doc__.split("\n\n")[2])


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    main(sys.argv[1:])
