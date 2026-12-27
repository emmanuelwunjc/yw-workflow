"""Rule 4: agent processes, and child processes they left behind, that no terminal and no Orca chat holds.

How a held process is told apart from an orphan. A process is held, and never touched, when any of
these is true of it, of a parent or of a child:
  - it has a controlling terminal (tty),
  - it owns an Orca chat lease that is not "released" (agent-session-domain.db in the Orca data folder).
A candidate must also be started by Orca (ORCA_AGENT_SESSION_ID or ORCA_TERMINAL_HANDLE in its
environment), have a released lease or a gone terminal, run inside a workspace, and hang from pid 1
or the Orca provider wrapper. When the leases cannot be read, nothing is stopped.
A child process (orphan_child_names) passes the same checks and is orphan_child_hours old. It can also run in a
scratch folder outside each workspace, and it never runs in a bot home or beside an agent in work.
"""
import fnmatch
import json
import os
import re
import signal
import sqlite3
import time
from pathlib import Path

from workspaces import HOUR, agents, all_done, bot_home, quiet_hours, run


def etime_seconds(text):
    days, _, rest = text.rpartition("-")
    total = 0
    for part in rest.split(":"):
        total = total * 60 + int(part)
    return int(days or 0) * 86400 + total


def table():
    """pid -> {ppid, tty, age, lstart, comm, name, command}."""
    heads, commands = run(["ps", "-axo", "pid=,ppid=,tty=,etime=,lstart=,comm="]), run(["ps", "-axo", "pid=,command="])
    if heads is None or commands is None:
        raise RuntimeError("ps failed")
    full = dict(line.strip().partition(" ")[::2] for line in commands.splitlines())
    procs = {}
    for line in heads.splitlines():
        parts = line.strip().split(None, 9)
        if len(parts) == 10:
            pid, ppid, tty, etime = parts[:4]
            lstart, comm = " ".join(parts[4:9]), parts[9]
            procs[int(pid)] = {"ppid": int(ppid), "tty": tty.strip("?-"), "age": etime_seconds(etime),
                               "lstart": lstart, "comm": comm,
                               "name": os.path.basename(comm), "command": full.get(pid, "").strip()}
    return procs


def leases(cfg):
    """session id -> (claim status, owner pid, updatedAt). Raises when it cannot be read."""
    data = os.environ.get("ORCA_USER_DATA_PATH") or os.path.expanduser(cfg["orca_data_dir"])
    db = sqlite3.connect((Path(data) / "agent-session-domain.db").as_uri() + "?mode=ro", uri=True)
    try:
        rows = db.execute("select session_id, record_json from agent_session_records").fetchall()
    finally:
        db.close()
    out = {}
    for sid, raw in rows:
        record = json.loads(raw)
        lease = record.get("lease") or {}
        out[sid] = (lease.get("claimStatus"), (lease.get("ownerProcess") or {}).get("pid"), record.get("updatedAt"))
    return out


def ancestors(pid, procs):
    seen = set()
    while pid in procs and pid > 1 and pid not in seen:
        seen.add(pid)
        yield pid
        pid = procs[pid]["ppid"]


def descendants(pid, procs):
    found, todo = [], [pid]
    while todo:
        parent = todo.pop()
        kids = [p for p, row in procs.items() if row["ppid"] == parent and p != parent and p not in found]
        found += kids
        todo += kids
    return found


def orca_ids(pid):
    env = run(["ps", "eww", "-o", "command=", "-p", str(pid)]) or ""
    sid = re.search(r"(?:^|\s)ORCA_AGENT_SESSION_ID=([\w-]+)", env)
    term = re.search(r"(?:^|\s)ORCA_TERMINAL_HANDLE=(term_[\w-]+)", env)
    return sid and sid.group(1), term and term.group(1)


def cwd_of(pid):
    out = run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"]) or ""
    return next((line[1:] for line in out.splitlines() if line.startswith("n")), None)


def workspace_of(cwd, worktrees):
    inside = [w for w in worktrees if w.get("path") and (cwd + "/").startswith(w["path"].rstrip("/") + "/")]
    return max(inside, key=lambda w: len(w["path"]), default=None)


def orphans(snap, cfg):
    """[(pid, [(pid, (lstart, comm))], workspace path)]."""
    procs, held = table(), leases(cfg)
    owners = {pid for claim, pid, _ in held.values() if claim != "released" and pid}
    mine = set(ancestors(os.getpid(), procs))
    live_terminals = {t.get("handle") for t in snap["terminals"]}

    def is_agent(pid):
        row = procs[pid]
        if row["name"] in cfg["agent_process_names"]:
            return True
        return row["name"] == "node" and any(m in row["command"] for m in cfg["node_command_markers"])

    def is_child(pid):
        return cfg["orphan_child_hours"] > 0 and any(
            fnmatch.fnmatch(procs[pid]["name"], p) for p in cfg["orphan_child_names"])

    def is_held(pid):
        return pid in owners or pid in mine or bool(procs[pid]["tty"])

    out = []
    for pid, row in procs.items():
        child = not is_agent(pid)  # first: a plugin server is a node process too, and keeps orphan_idle_hours
        if child and not is_child(pid):
            continue
        if row["tty"] or row["age"] < cfg["orphan_child_hours" if child else "orphan_idle_hours"] * HOUR:
            continue
        parent = procs.get(row["ppid"])
        wrapped = bool(parent) and parent["name"] in cfg["wrapper_process_names"]
        if row["ppid"] != 1 and not wrapped:
            continue
        pids = ([row["ppid"]] if wrapped else []) + [pid] + descendants(pid, procs)
        if any(is_held(p) for p in pids) or any(is_held(p) for p in ancestors(pid, procs)):
            continue
        sid, term = orca_ids(pid)
        if not (sid or term) or term in live_terminals:
            continue
        cwd = cwd_of(pid)
        w = cwd and workspace_of(cwd, snap["worktrees"])
        if not w and not (child and cwd and cfg["scratch_folder_name"] in Path(cwd).parts):
            continue
        if child and (bot_home({"path": cwd}, cfg) or w and (bot_home(w, cfg) or not all_done(w))):
            continue
        if sid:
            claim, _, updated = held.get(sid, (None, None, None))
            rows = [a for x in snap["worktrees"] for a in agents(x) if a.get("orcaSessionId") == sid]
            if claim != "released" or not updated or any(a.get("state") != "done" for a in rows):
                continue
            idle = (time.time() - updated / 1000) / HOUR
        elif w:
            idle = quiet_hours(w, snap) if all_done(w) else None
        else:
            idle = row["age"] / HOUR
        if idle is not None and idle >= cfg["orphan_idle_hours"]:
            out.append((pid, [(p, (procs[p]["lstart"], procs[p]["comm"])) for p in pids], w["path"] if w else cwd))
    return out


def identity(pid):
    """(lstart, comm) of a running process. None when it ended. A reused pid gives another value."""
    out = (run(["ps", "-o", "stat=,lstart=,comm=", "-p", str(pid)]) or "").strip().split(None, 6)
    return (" ".join(out[1:6]), out[6]) if len(out) == 7 and not out[0].startswith("Z") else None


def _signal(targets, sig, grace):
    """Send sig to each target that is still the same process. Returns the ones that still run."""
    for pid, born in targets.items():
        if identity(pid) == born:
            try:
                os.kill(pid, sig)
            except OSError:
                pass  # the check below says whether it runs
    end = time.time() + grace
    while True:
        left = {pid: born for pid, born in targets.items() if identity(pid) == born}
        if not left or time.time() >= end:
            return left
        time.sleep(0.2)


def _targets(tree):
    """Normalize plain [pid], [(pid, identity)], or {pid: identity} into {pid: identity}."""
    items = tree.items() if isinstance(tree, dict) else tree
    out = {}
    for item in items:
        if isinstance(item, int):
            if born := identity(item):
                out[item] = born
        else:
            pid, born = item
            if born:
                out[pid] = born
    return out


def stop(tree, cfg):
    """TERM, wait, KILL what is left. Returns (signal that ended it or "failed", pids that still run)."""
    left = _signal(_targets(tree), signal.SIGTERM, cfg["kill_grace_seconds"])
    if not left:
        return "TERM", []
    left = _signal(left, signal.SIGKILL, cfg["kill_grace_seconds"])
    return ("failed" if left else "KILL"), sorted(left)
