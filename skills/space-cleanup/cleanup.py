#!/usr/bin/env python3
"""Space cleanup for every Orca project and bot on this machine.

usage: cleanup.py             dry run: print what would happen
       cleanup.py --apply     do it, and write the ledger
       cleanup.py --precheck  exit 0 when a run is worth starting (no tokens)
       cleanup.py --placement exit 0 when the next worker fits on this machine, else it goes to a remote host
Thresholds: config.json beside this file (SPACE_CLEANUP_CONFIG names another).
macOS and Linux only. Test: python3 test_cleanup.py
"""
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

fcntl = None if os.name == "nt" else __import__("fcntl")

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "orca" / "loop")]
import processes  # noqa: E402
import start_queue  # noqa: E402
import state_io  # noqa: E402
import storm  # noqa: E402
import workspaces as ws  # noqa: E402
from close_done import Wait, orca  # noqa: E402

state_dir = state_io.state_dir
nudged, log, not_failed, failed_removes = state_io.nudged, state_io.log, state_io.not_failed, state_io.failed_removes


def config():
    return json.loads(Path(os.environ.get("SPACE_CLEANUP_CONFIG") or HERE / "config.json").read_text(encoding="utf-8"))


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
    load, max_load = os.getloadavg()[0], cfg.get("placement_max_load", 0)  # the 1-minute load. 0 means no limit
    load_text = f"load {load:.1f}" + (f"/{max_load}" if max_load else "")
    reasons = [text for hit, text in ((short, "memory pressure is high"),
                                      (terminals >= cfg["live_terminals_max"], terminal_text),
                                      (ports >= cfg["agent_ports_max"], port_text),
                                      (max_load and load > max_load, load_text)) if hit]
    counts = f"memory pressure {'high' if short else 'normal'}, {terminal_text}, {port_text}, {load_text}"
    print(f"REMOTE: {', '.join(reasons)} ({counts})" if reasons else f"LOCAL: room ({counts})")
    return 1 if reasons else 0


def _closable_no_gh(w, snap, cfg):
    if not ws.finished_and_quiet(w, snap, cfg):
        return False
    if w.get("workspaceKind") != "git":
        return True
    path = w.get("path") or ""
    if not ws.git(path, "rev-parse", "HEAD"):
        return False
    branch = ws.git(path, "symbolic-ref", "-q", "--short", "HEAD")
    has_u = branch and ws.git(path, "rev-parse", "--verify", "-q", "@{u}") is not None
    ref = "@{u}" if has_u else ws.default_ref(path)
    args = [f"{ref}..HEAD"] if has_u else ["HEAD", "--not", ref, *([] if branch else ["--remotes"])]
    count = ws.git(path, "rev-list", "--count", *args) if ref else None
    return count is not None and count.strip().isdigit() and int(count) == 0


def precheck(cfg):
    (state_dir(cfg) / "last_precheck").write_text(str(time.time()))  # start_queue.py: Space cleanup is alive
    try:
        if start_queue.ready(cfg):  # a start waits and there is room, also inside min_gap_minutes
            return 0
    except Exception as why:
        print(f"queue check failed: {why}", file=sys.stderr)
    if storm.find(cfg, storm.recorded(cfg)):  # also inside min_gap_minutes. Only --apply records it
        return 0
    if time.time() - state_io.last_apply(cfg) < cfg["min_gap_minutes"] * 60 and not memory_pressure(cfg):
        return 1
    snap = snapshot()
    # Zero-gh targets first: stuck agents, non-git or locally-pushed closables, and orphans.
    if ws.stuck(snap, cfg, nudged(cfg)) or any(_closable_no_gh(w, snap, cfg) for w in snap["worktrees"]):
        return 0
    try:
        if processes.orphans(snap, cfg):
            return 0
    except Exception as why:  # unreadable leases must not hide rule 5
        print(f"orphan check failed: {why}", file=sys.stderr)
    if any(ws.closable(w, snap, cfg) for w in snap["worktrees"]):
        return 0
    return 0 if any_match(ws.removable, not_failed(snap, cfg), cfg) else 1


class Run:
    def __init__(self, cfg, apply):
        self.cfg, self.apply, self.counts, self.failed, self.storms = cfg, apply, {}, 0, []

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
        state_io.safe_log(self.cfg, action, target, "ok" if ok else "failed", f"{detail} {note}")
        print(f"{action.upper()} {target} {'ok' if ok else 'FAILED'} {note}".rstrip())
        return ok

    def fail(self, action, why):
        self.failed += 1
        print(f"{action.upper()} FAILED {why}")
        if self.apply:
            state_io.safe_log(self.cfg, action, "-", "failed", str(why))

    def alarm(self):
        """Report each new alarm once. A dry run reports each alarm of this moment and records nothing."""
        self.storms = storm.find(self.cfg, storm.recorded(self.cfg) if self.apply else ())
        for key, text in self.storms:
            print(f"STORM {text}")
            if self.apply:
                state_io.safe_log(self.cfg, "storm", key, "alarm", text)
        if self.apply and self.storms:
            try:
                storm.record(self.cfg, [key for key, _ in self.storms])
            except OSError as why:
                self.fail("storm", f"{storm.FILENAME}: {why}")

    def close(self, snap=None):
        snap = snap or snapshot()  # rules 1 and 2
        return any([self.act("close", w["path"], f"{w['liveTerminalCount']} terminals", lambda w=w: (
            orca("terminal", "close", "--worktree", f"id:{w['worktreeId']}", "--all") is not None, ""))
            for w in select(ws.closable, snap, self.cfg)])

    def nudge(self, snap=None):
        for key, address, path, hours in ws.stuck(snap or snapshot(), self.cfg, nudged(self.cfg)):
            def send(key=key, address=address, hours=hours):
                # The sender is this session, so keep its Orca variables.
                orca("orchestration", "send", "--to", address, "--type", "question",
                     "--subject", self.cfg["nudge_subject"],
                     "--body", self.cfg["nudge_body"].format(hours=hours), env=None)
                with (state_dir(self.cfg) / "nudged.txt").open("a", encoding="utf-8") as f:
                    f.write(key + "\n")
                return True, ""
            self.act("nudge", path, f"{address} quiet {hours}h", send)

    def stop(self, snap=None):
        try:
            found = processes.orphans(snap or snapshot(), self.cfg)
        except Exception as why:  # unreadable leases or ps: stop nothing, and say so
            return self.fail("stop", why)
        for pid, tree, path in found:
            def end(tree=tree):
                how, left = processes.stop(tree, self.cfg)
                return how != "failed", f"{how} still running: {left}" if left else how
            self.act("stop", path, f"pid {pid}", end)

    def remove(self, snap=None):
        snap = not_failed(snap or snapshot(), self.cfg, prune=self.apply,
                          on_error=lambda err: self.fail("remove", f"failed_removes.json: {err}"))
        found = select(ws.removable, snap, self.cfg)
        limit = self.cfg["max_removes_per_apply"]
        if len(found) > limit:
            print(f"NOTE {len(found)} worktrees can be removed. One apply removes {limit}.")
        if not self.apply:
            for w in found:
                self.act("remove", w["path"], "", None)
        if not self.apply or not found:
            return
        fresh = snapshot()  # the scan takes minutes: look again for new terminals and agents
        now = {w["worktreeId"]: w for w in fresh["worktrees"]}
        for w in (now.get(x["worktreeId"]) for x in found[:limit]):
            if w and ws.removable(w, fresh, self.cfg):
                def drop(w=w):
                    ws.maybe_unlock_stale_lock(w["path"])
                    ws.purge_disposable(w["path"], self.cfg)
                    return orca("worktree", "rm", "--worktree", f"id:{w['worktreeId']}", timeout=None) is not None, ""
                if not self.act("remove", w["path"], "", drop):
                    ok, err = state_io.record_failed_remove(state_dir(self.cfg), w["path"], self.cfg["failed_retry_hours"])
                    if not ok:
                        self.fail("remove", f"failed_removes.json: {err}")

    def report(self):
        try:
            res = orca("automations", "list")
            if not isinstance(res, dict) or not isinstance(res.get("automations"), list):
                raise Wait("unexpected automations list payload")
            if res.get("truncated"):
                raise Wait("Orca cut the automations list")
            names = ws.noisy_automations(res["automations"])
        except (Wait, KeyError, TypeError) as why:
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
                if fcntl:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                print("BUSY another apply runs")
                return 3
            (state_dir(cfg) / "last_apply").write_text(str(time.time()))
            try:  # before the cleanup steps, so a slow or failed one does not stop the notice
                start_queue.notice(cfg)
            except Exception as why:
                work.fail("queue", why)
        work.alarm()  # before the cleanup steps, because they add load
        try:
            snap = snapshot()
            if work.close(snap) and work.apply:
                snap = snapshot()
        except Wait as why:
            work.fail("close", why)
            snap = None
        for step in ((work.nudge, work.stop, work.remove) if snap is not None else ()):
            try:
                step(snap)
            except Wait as why:
                work.fail(step.__name__, why)
        work.report()
    if not work.apply and start_queue.waiting(cfg):
        print(start_queue.waiting(cfg))
    counts = " ".join(f"{k}={work.counts.get(k, 0)}" for k in ("close", "nudge", "stop", "remove", "report"))
    print(f"SUMMARY {'apply' if work.apply else 'dry-run'} {counts} failed={work.failed}")
    return 1 if work.failed else 4 if work.apply and work.storms else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    sys.exit(main(sys.argv[1:]))
