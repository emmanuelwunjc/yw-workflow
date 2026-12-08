#!/usr/bin/env python3
"""Space cleanup for every Orca project and bot on this machine.

usage: cleanup.py             dry run: print what would happen
       cleanup.py --apply     do it, and write the ledger
       cleanup.py --precheck  exit 0 when a run is worth starting (no tokens)
       cleanup.py --placement exit 0 when the next worker fits on this machine, else it goes to EG377
Thresholds: config.json beside this file (SPACE_CLEANUP_CONFIG names another).
macOS and Linux only. Test: python3 test_cleanup.py
"""
import fcntl
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "orca" / "loop")]
import processes  # noqa: E402
import workspaces as ws  # noqa: E402
from close_done import Wait, orca  # noqa: E402


def config():
    return json.loads(Path(os.environ.get("SPACE_CLEANUP_CONFIG") or HERE / "config.json").read_text())


def state_dir(cfg):
    path = Path(os.path.expanduser(cfg["state_dir"]))
    path.mkdir(parents=True, exist_ok=True)
    return path


def snapshot():
    ps = orca("worktree", "ps", "--limit", "100000", "--agent-wait")
    terms = orca("terminal", "list", "--limit", "100000")
    if ps.get("truncated") is not False or terms.get("truncated") is not False:
        raise Wait("Orca cut the list, so a working agent can hide")
    local = [w for w in ps["worktrees"] if w.get("hostId", "local") == "local"]
    return {"worktrees": local, "terminals": terms["terminals"]}


def any_match(test, snap, cfg):
    """True at the first workspace that passes test."""
    pool = ThreadPoolExecutor(cfg["jobs"])
    try:
        return any(f.result() for f in as_completed([pool.submit(test, w, snap, cfg) for w in snap["worktrees"]]))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def select(test, snap, cfg):
    with ThreadPoolExecutor(cfg["jobs"]) as pool:
        return [w for w, ok in zip(snap["worktrees"], pool.map(lambda w: test(w, snap, cfg), snap["worktrees"])) if ok]


def nudged(cfg):
    try:
        return set((state_dir(cfg) / "nudged.txt").read_text().splitlines())
    except FileNotFoundError:
        return set()


def failed_removes(cfg):
    """path -> time of each failed removal that still waits for its next try."""
    try:
        rows = json.loads((state_dir(cfg) / "failed_removes.json").read_text())
    except (FileNotFoundError, ValueError):
        return {}
    return {path: at for path, at in rows.items() if time.time() - at < cfg["failed_retry_hours"] * 3600}


def not_failed(snap, cfg):
    skip = failed_removes(cfg)
    return {**snap, "worktrees": [w for w in snap["worktrees"] if w.get("path") not in skip]}


def log(cfg, action, target, result, detail=""):
    path = state_dir(cfg) / "ledger.tsv"
    if path.exists() and path.stat().st_size >= cfg["ledger_max_bytes"]:
        path.replace(path.with_suffix(".1.tsv"))  # one old file is kept
    with path.open("a") as f:
        f.write("\t".join([time.strftime("%Y-%m-%dT%H:%M:%S%z"), action, target, result,
                           " ".join(detail.split())]) + "\n")


def memory_pressure(cfg):
    swap = re.search(r"total = ([\d.]+)M\s+used = ([\d.]+)M", ws.run(["sysctl", "-n", "vm.swapusage"]) or "")
    if swap and float(swap.group(1)) and 100 * float(swap.group(2)) / float(swap.group(1)) > cfg["swap_used_percent"]:
        return True
    stat, size = ws.run(["vm_stat"]) or "", ws.run(["sysctl", "-n", "hw.memsize"])
    page = re.search(r"page size of (\d+)", stat)
    held = re.search(r"occupied by compressor:\s+(\d+)", stat)
    if not (page and held and size):
        return False
    return 100 * int(page.group(1)) * int(held.group(1)) / int(size) > cfg["compressor_percent"]


def agent_ports(cfg):
    """Listening TCP sockets of agent processes."""
    out = ws.run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fpn"])
    if out is None:
        raise Wait("lsof failed, so the agent ports are not known")
    # ps gives the name: on macOS lsof names claude by its version number.
    procs, found, pid = processes.table(), set(), None
    for line in out.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n") and procs.get(pid, {}).get("name") in cfg["port_process_names"]:
            found.add((pid, line))
    return len(found)


def placement(cfg):
    ps = orca("worktree", "ps", "--limit", "100000")
    if ps.get("truncated") is not False:
        raise Wait("Orca cut the list, so the terminal count is not known")
    terminals = sum(w.get("liveTerminalCount") or 0 for w in ps["worktrees"] if w.get("hostId", "local") == "local")
    ports, short = agent_ports(cfg), memory_pressure(cfg)
    terminal_text = f"terminals {terminals}/{cfg['live_terminals_max']}"
    port_text = f"agent ports {ports}/{cfg['agent_ports_max']}"
    reasons = [text for hit, text in ((short, "memory pressure is high"),
                                      (terminals >= cfg["live_terminals_max"], terminal_text),
                                      (ports >= cfg["agent_ports_max"], port_text)) if hit]
    counts = f"memory pressure {'high' if short else 'normal'}, {terminal_text}, {port_text}"
    print(f"EG377: {', '.join(reasons)} ({counts})" if reasons else f"MAC: room ({counts})")
    return 1 if reasons else 0


def precheck(cfg):
    try:
        last = float((state_dir(cfg) / "last_apply").read_text())
    except (FileNotFoundError, ValueError):
        last = 0
    if time.time() - last < cfg["min_gap_minutes"] * 60 and not memory_pressure(cfg):
        return 1
    snap = snapshot()
    # Cheapest rules first. The removal scan stops at its first hit.
    if ws.stuck(snap, cfg, nudged(cfg)):
        return 0
    if any(ws.closable(w, snap, cfg) for w in snap["worktrees"]):
        return 0
    try:
        if processes.orphans(snap, cfg):
            return 0
    except Exception as why:  # unreadable leases must not hide rule 5
        print(f"orphan check failed: {why}", file=sys.stderr)
    return 0 if any_match(ws.removable, not_failed(snap, cfg), cfg) else 1


class Run:
    def __init__(self, cfg, apply):
        self.cfg, self.apply, self.counts, self.failed = cfg, apply, {}, 0

    def act(self, action, target, detail, do):
        """Print the plan. With --apply, call do() and write the ledger. do() returns (ok, note)."""
        self.counts[action] = self.counts.get(action, 0) + 1
        if not self.apply:
            print(f"{action.upper()} {target} {detail}".rstrip())
            return False
        try:
            ok, note = do()
        except (Wait, OSError) as why:
            ok, note = False, str(why)
        self.failed += not ok
        log(self.cfg, action, target, "ok" if ok else "failed", f"{detail} {note}")
        print(f"{action.upper()} {target} {'ok' if ok else 'FAILED'} {note}".rstrip())
        return ok

    def fail(self, action, why):
        self.failed += 1
        print(f"{action.upper()} FAILED {why}")
        if self.apply:
            log(self.cfg, action, "-", "failed", str(why))

    def close(self):
        snap = snapshot()  # rules 1 and 2
        for w in select(ws.closable, snap, self.cfg):
            self.act("close", w["path"], f"{w['liveTerminalCount']} terminals", lambda w=w: (
                orca("terminal", "close", "--worktree", f"id:{w['worktreeId']}", "--all") is not None, ""))

    def nudge(self):
        for key, address, path, hours in ws.stuck(snapshot(), self.cfg, nudged(self.cfg)):
            def send(key=key, address=address, hours=hours):
                # The sender is this session, so keep its Orca variables.
                orca("orchestration", "send", "--to", address, "--type", "question",
                     "--subject", self.cfg["nudge_subject"],
                     "--body", self.cfg["nudge_body"].format(hours=hours), env=None)
                with (state_dir(self.cfg) / "nudged.txt").open("a") as f:
                    f.write(key + "\n")
                return True, ""
            self.act("nudge", path, f"{address} quiet {hours}h", send)

    def stop(self):
        try:
            found = processes.orphans(snapshot(), self.cfg)
        except Exception as why:  # unreadable leases or ps: stop nothing, and say so
            return self.fail("stop", why)
        for pid, tree, path in found:
            def end(tree=tree):
                how, left = processes.stop(tree, self.cfg)
                return how != "failed", f"{how} still running: {left}" if left else how
            self.act("stop", path, f"pid {pid}", end)

    def remove(self):
        snap = not_failed(snapshot(), self.cfg)
        found = select(ws.removable, snap, self.cfg)
        limit = self.cfg["max_removes_per_apply"]
        if len(found) > limit:
            print(f"NOTE {len(found)} worktrees can be removed. One apply removes {limit}.")
        if not self.apply:
            for w in found:
                self.act("remove", w["path"], "", None)
            return
        fresh = snapshot()  # the scan takes minutes: look again for new terminals and agents
        now = {w["worktreeId"]: w for w in fresh["worktrees"]}
        for w in found[:limit]:
            w = now.get(w["worktreeId"])
            if w and ws.removable(w, fresh, self.cfg):
                # No --force, and no time limit: a cut removal leaves half a folder.
                if not self.act("remove", w["path"], "", lambda w=w: (
                        orca("worktree", "rm", "--worktree", f"id:{w['worktreeId']}", timeout=None) is not None, "")):
                    rows = {**failed_removes(self.cfg), w["path"]: time.time()}
                    (state_dir(self.cfg) / "failed_removes.json").write_text(json.dumps(rows))

    def report(self):
        try:
            names = ws.noisy_automations(orca("automations", "list")["automations"])
        except (Wait, KeyError) as why:
            return self.fail("report", why)
        self.counts["report"] = len(names)
        for name in names:
            print(f"REPORT automation '{name}' starts a new chat each run and has no precheck")


def main(argv):
    if argv not in ([], ["--apply"], ["--precheck"], ["--placement"]):
        print(__doc__, file=sys.stderr)
        return 2
    cfg = config()
    check = {"--precheck": precheck, "--placement": placement}.get(argv[0]) if argv else None
    if check:
        try:
            return check(cfg)
        except Exception as why:  # non-zero: no paid run, and no new worker on a machine not measured
            print(f"{argv[0][2:]} failed: {why}", file=sys.stderr)
            return 2
    work = Run(cfg, argv == ["--apply"])
    with (state_dir(cfg) / "lock").open("w") as lock:
        if work.apply:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                print("BUSY another apply runs")
                return 3
            (state_dir(cfg) / "last_apply").write_text(str(time.time()))
        for step in (work.close, work.nudge, work.stop, work.remove, work.report):
            try:
                step()
            except Wait as why:
                work.fail(step.__name__, why)
    counts = " ".join(f"{k}={work.counts.get(k, 0)}" for k in ("close", "nudge", "stop", "remove", "report"))
    print(f"SUMMARY {'apply' if work.apply else 'dry-run'} {counts} failed={work.failed}")
    return 1 if work.failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
