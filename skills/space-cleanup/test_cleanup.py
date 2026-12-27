#!/usr/bin/env python3
"""Self-test of rules 1 to 6. Fake orca, gh, lsof, sysctl and vm_stat, real git repos, real processes. Run: python3 skills/space-cleanup/test_cleanup.py (one subprocess per class, 4 at a time), or give a class name to run only it."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sqlite3
import subprocess
import sys
import shutil
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
NOW = int(time.time() * 1000)
OLD = NOW - 100 * 3600 * 1000  # 100 hours ago

FAKE = r'''#!/usr/bin/env python3
import json, os, subprocess, sys
from pathlib import Path
fix, name, args = Path(os.environ["FIX"]), Path(sys.argv[0]).name, sys.argv[1:]
def load(f, other):
    p = fix / f
    return json.loads(p.read_text()) if p.exists() else other
if name == "orca":
    args = [a for a in args if a != "--json"]
    key = " ".join(args[:2])
    with (fix / "calls").open("a") as f:
        f.write(" ".join(args) + "\n")
    if key in load("fail.json", []):
        sys.exit(1)
    env = next((args[i + 1] for i, a in enumerate(args) if a == "--environment" and i + 1 < len(args)), "local")
    result = {"worktree ps": {"worktrees": load(f"ws-{env}.json" if (fix / f"ws-{env}.json").exists() else "ws.json", []), "truncated": load("truncated.json", False), "hostScope": {"hostIds": [env], "omittedHostIds": []}},
              "terminal list": {"terminals": load("terms.json", []), "truncated": False},
              "automations list": {"automations": load("auto.json", [])}}.get(key, {})
    print(json.dumps({"ok": True, "result": result}))
elif name == "gh":  # `gh api` is Loop 1: a PASS from the Reviewer app, unless verdict.json says otherwise
    print(json.dumps(load("prs.json", []) if args[:1] != ["api"] else load("verdict.json", [[{"id": 1, "body": "PASS", "user": {"login": "yiming-reviewer[bot]"}, "created_at": "2026-01-01T00:00:00Z"}]]) if args[1].endswith("/comments") else {"labels": [], "state": "open"}))
elif name == "ps":
    procs = load("procs.json", {})
    ls = lambda p: p.get("lstart", "Mon Jan  1 00:00:00 2024")
    if args[:1] == ["-axo"]:
        for pid, p in procs.items():
            print(*((pid, p["ppid"], p.get("tty", "??"), p.get("etime", "10:00:00"), ls(p), p["name"]) if "comm=" in args[1] else (pid, p.get("command", p["name"]))))
    elif args[:1] == ["eww"]:
        print(procs.get(args[-1], {}).get("env", ""))
    elif args[:1] == ["-o"] and args[-1] in procs:
        r = subprocess.run(["/bin/ps", "-o", "stat=", "-p", args[-1]], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip(): print(r.stdout.split()[0], ls(procs[args[-1]]), procs[args[-1]]["name"])
    else: os.execv("/bin/ps", ["ps", *args])
elif name == "lsof" and "-iTCP" in args:
    if (fix / "lsof_fail").exists():
        sys.exit(1)
    for pid, addresses in load("ports.json", {}).items():
        print("\n".join(["p" + pid] + ["f1\nn" + a for a in addresses]))
elif name == "lsof":
    p = load("procs.json", {}).get(args[2], {})
    print("p" + args[2] + "\nn" + p.get("cwd", "/nowhere"))
elif name == "sysctl":
    print(load("swap.json", "total = 100.00M  used = 1.00M") if args[-1] == "vm.swapusage" else 1000000)
elif name == "vm_stat":
    print("(page size of 10 bytes)\nPages occupied by compressor: 1.")
'''


def sh(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True).stdout


class Base(unittest.TestCase):
    needs_git = True  # False skips the template repo for classes that never use self.tree(), self.origin or self.main

    @classmethod
    def setUpClass(cls):
        if not cls.needs_git: return
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.template = Path(tmp.name).resolve()
        origin, main = cls.template / "origin.git", cls.template / "main"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(origin), str(main)], check=True, capture_output=True)
        sh(main, "checkout", "-q", "-b", "main")
        (main / ".gitignore").write_text("*.env\nnode_modules/\n")
        for step in (("add", "."), ("commit", "-qm", "base"), ("push", "-q", "-u", "origin", "main")):
            sh(main, *step)
        cls.template_refs = sh(origin, "for-each-ref")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.fix, bin_ = self.root / "fix", self.root / "bin"
        self.fix.mkdir()
        bin_.mkdir()
        for tool in ("orca", "gh", "ps", "lsof", "sysctl", "vm_stat"):
            (bin_ / tool).write_text(FAKE)
            (bin_ / tool).chmod(0o755)
        self.cfg = json.loads((HERE / "config.json").read_text())
        self.cfg.update(state_dir=str(self.root / "state"), bots_dir=str(self.root / "bots"), orca_data_dir=str(self.root / "data"), kill_grace_seconds=0.1, placement_max_load=0, storm_load_per_core=0, storm_tree_processes=0)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("ORCA_")}
        self.env.update(PATH=f"{bin_}:{os.environ['PATH']}", FIX=str(self.fix), SPACE_CLEANUP_CONFIG=str(self.root / "config.json"))
        self.leases({})
        if not self.needs_git: return
        shutil.copytree(self.template, self.root, dirs_exist_ok=True)  # the bare origin and its clone
        self.origin, self.main = self.root / "origin.git", self.root / "main"
        sh(self.main, "remote", "set-url", "origin", str(self.origin))  # never push to the template

    def put(self, name, value):
        (self.fix / name).write_text(json.dumps(value))

    def leases(self, records):
        (self.root / "data").mkdir(exist_ok=True)
        db = sqlite3.connect(self.root / "data" / "agent-session-domain.db")
        db.execute("create table if not exists agent_session_records (session_id text, record_json text)")
        db.execute("delete from agent_session_records")
        for sid, (claim, pid) in records.items():
            record = {"updatedAt": OLD, "lease": {"claimStatus": claim, "ownerProcess": {"pid": pid}}}
            db.execute("insert into agent_session_records values (?, ?)", (sid, json.dumps(record)))
        db.commit(), db.close()

    def tree(self, name, commits=0, push=False):
        path = self.root / "ws" / name
        sh(self.main, "worktree", "add", "-q", "--no-track", "-b", name, str(path), "origin/main")
        for i in range(commits):
            (path / f"f{i}").write_text("x")
            sh(path, "add", ".")
            sh(path, "commit", "-qm", f"c{i}")
        if push:
            sh(path, "push", "-q", "-u", "origin", name)
            self.assertEqual(sh(self.template / "origin.git", "for-each-ref"), self.template_refs, "a push reached the template")
        return path

    def ws(self, path, live=1, state="done", kind="git", **extra):
        path = Path(path)
        row = {"worktreeId": f"r::{path}", "path": str(path), "hostId": "local", "workspaceKind": kind, "liveTerminalCount": live, "lastActivityAt": OLD, "createdAt": OLD,
               "agents": [{"state": state, "address": f"term_{path.name}", "updatedAt": OLD,
                           "stateStartedAt": OLD}] if state else []}
        row.update(extra)
        return row

    def run_it(self, *args):
        (self.root / "config.json").write_text(json.dumps(self.cfg))
        (self.fix / "calls").unlink(missing_ok=True)
        out = subprocess.run([sys.executable, str(HERE / "cleanup.py"), *args], env=self.env, capture_output=True, text=True, timeout=120)
        return out.returncode, out.stdout + out.stderr

    def calls(self, prefix):
        path = self.fix / "calls"
        return [c for c in path.read_text().splitlines() if c.startswith(prefix)] if path.exists() else []

    def ledger(self):
        path = self.root / "state" / "ledger.tsv"
        return path.read_text() if path.exists() else ""

    def planned(self, out, action):
        return sorted(Path(line.split()[1]).name for line in out.splitlines() if line.startswith(action + " "))


class Close(Base):
    """Rules 1 and 2."""
    def aged(self, name, minutes, *stamps, **extra):
        """A done agent quiet for this many minutes. The named fields get the same time."""
        at = int((time.time() - minutes * 60) * 1000)
        row = self.ws(self.tree(name), **extra, **dict.fromkeys(stamps, at))
        row["agents"][0].update(updatedAt=at, stateStartedAt=at)
        return row

    def test_close_and_keep(self):
        rows = [self.ws(self.tree("quiet", 1, push=True)), self.ws(self.tree("working"), state="working"),
                self.ws(self.tree("waiting"), state="waiting"), self.ws(self.tree("unpushed", 1)),
                self.ws(self.tree("recent"), lastActivityAt=NOW),
                self.ws(self.tree("output"), lastOutputAt=NOW),
                self.ws(self.tree("ahead", push=True)), self.ws(self.tree("dirty")),
                self.ws(self.root / "bots" / "b", kind="folder-workspace"),
                self.ws(self.root / "chat", kind="folder-workspace", botHome=True),
                self.ws(self.root / "folder", kind="folder-workspace"),
                self.ws(self.root / "shell", kind="folder-workspace", state=None)]
        child = self.ws(self.tree("child"))
        child["agents"][0]["children"] = [{"state": "working"}]
        term = self.ws(self.tree("termoutput"))
        for name, text in (("untracked", "x"), ("a.env", "x"), (".gitignore", "changed")):
            (self.root / "ws" / "dirty" / name).write_text(text)
        sh(self.root / "ws" / "ahead", "commit", "-qm", "local", "--allow-empty")
        self.put("ws.json", rows + [child, term])
        self.put("terms.json", [{"worktreeId": term["worktreeId"], "handle": "term_x", "lastOutputAt": NOW}])
        code, out = self.run_it()
        self.assertEqual(self.planned(out, "CLOSE"), ["dirty", "folder", "output", "quiet", "termoutput"], out)
        self.assertNotIn("shell", self.planned(out, "CLOSE"), "no agent row is not a finished agent")
        self.assertEqual((code, self.calls("terminal close"), self.ledger()), (0, [], ""), "a dry run acts")
        code, out = self.run_it("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.calls("terminal close --worktree id:r::")), 5, out)
        self.assertEqual(self.ledger().count("\tclose\t"), 5)
        self.assertNotIn("keep", self.ledger())

    def test_done_agent_ignores_terminal_output(self):
        """A finished TUI keeps redrawing, so only the other times count for a done agent."""
        rows = [self.aged(name, minutes, lastOutputAt=NOW) for name, minutes in (("done45m", 45), ("done15m", 15))]
        self.put("ws.json", rows)
        self.put("terms.json", [{"worktreeId": r["worktreeId"], "handle": r["agents"][0]["address"],
                                 "lastOutputAt": NOW} for r in rows])
        out = self.run_it()[1]
        self.assertEqual(self.planned(out, "CLOSE"), ["done45m"], out)

    def test_done_agent_30_minute_boundary(self):
        """A done agent quiet for 31 minutes closes and one quiet for 29 minutes stays."""
        rows = [self.aged(name, minutes, "lastActivityAt", "createdAt") for name, minutes in (("quiet31m", 31), ("quiet29m", 29))]
        self.put("ws.json", rows)
        out = self.run_it()[1]
        self.assertEqual(self.planned(out, "CLOSE"), ["quiet31m"], out)

    def test_squash_merged_head_is_pushed(self):
        path = self.tree("squashed", 1)
        head = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True).stdout
        self.put("ws.json", [self.ws(path)])
        self.put("prs.json", [{"number": 1, "state": "MERGED", "headRefName": "squashed", "headRefOid": head.strip()}])
        self.assertEqual(self.planned(self.run_it()[1], "CLOSE"), ["squashed"])

    def test_failure_is_logged_and_truncated_list_stops(self):
        self.put("ws.json", [self.ws(self.tree("quiet"))])
        self.put("fail.json", ["terminal close"])
        code, out = self.run_it("--apply")
        self.assertEqual(code, 1, out)
        self.assertIn("\tclose\t", self.ledger())
        self.assertIn("\tfailed\t", self.ledger())
        self.put("truncated.json", True)
        code, out = self.run_it("--apply")
        self.assertEqual((code, self.calls("terminal close")), (1, []), out)


class Nudge(Base):
    """Rule 3."""
    def test_one_nudge_never_a_close(self):
        young = self.ws(self.tree("young"), state="working", lastActivityAt=NOW)
        young["agents"][0]["updatedAt"] = NOW
        self.put("ws.json", [self.ws(self.tree("stuck"), state="working"), self.ws(self.tree("waits"), state="waiting"), young])
        self.run_it("--apply")
        sent = self.calls("orchestration send")
        self.assertEqual(len(sent), 1, sent)
        self.assertIn("--to term_stuck", sent[0])
        self.assertEqual(self.calls("terminal close"), [])
        self.run_it("--apply")
        self.assertEqual(self.calls("orchestration send"), [], "a second nudge")
        self.assertEqual(self.ledger().count("\tnudge\t"), 1)


class Orphans(Base):
    """Rule 4."""
    def spawn(self, ignore_term=False):
        """A real process that init reaps, so it leaves no zombie."""
        trap = "trap '' TERM; " if ignore_term else ""
        out = subprocess.run(["sh", "-c", f"({trap}exec sleep 60) >/dev/null 2>&1 & echo $!"], capture_output=True, text=True, check=True)
        pid = int(out.stdout)
        self.addCleanup(lambda: subprocess.run(["kill", "-9", str(pid)], capture_output=True))
        return pid

    def alive(self, pid):
        return subprocess.run(["/bin/ps", "-p", str(pid)], capture_output=True).returncode == 0

    def proc(self, sid="", term="", ppid=1, name="claude", **extra):
        env = (f"ORCA_AGENT_SESSION_ID={sid} " if sid else "") + (f"ORCA_TERMINAL_HANDLE={term}" if term else "")
        return {"ppid": ppid, "name": name, "env": env, "cwd": str(self.root / "ws" / "o"), **extra}

    def setup_procs(self):
        names = ["released", "stubborn", "chat", "chatparent", "tty", "liveterm", "gone", "outside", "managed", "young"]
        pid = {n: self.spawn(ignore_term=n == "stubborn") for n in names}
        time.sleep(0.2)  # one wait for all, so stubborn has set its trap
        procs = {pid["released"]: self.proc("s-released"), pid["stubborn"]: self.proc("s-stubborn"),
                 pid["chat"]: self.proc("s-chat"), pid["chatparent"]: self.proc("s-old"),
                 pid["tty"]: self.proc("s-tty", tty="ttys001"), pid["liveterm"]: self.proc(term="term_live"),
                 pid["gone"]: self.proc(term="term_gone"), pid["outside"]: self.proc("s-outside", cwd="/elsewhere"),
                 pid["managed"]: self.proc("s-managed", ppid=999999), pid["young"]: self.proc("s-young", etime="05:00")}
        # A live chat lives under a parent whose own session is released.
        procs[999998] = self.proc("s-chat2", ppid=pid["chatparent"])
        self.put("procs.json", {str(k): v for k, v in procs.items()})
        released = {s: ("released", None) for s in ("s-released", "s-stubborn", "s-old", "s-tty", "s-outside", "s-managed", "s-young")}
        self.leases({**released, "s-chat": ("live", pid["chat"]), "s-chat2": ("live", 999998)})
        self.put("ws.json", [self.ws(self.root / "ws" / "o", live=0, state=None, kind="folder-workspace")])
        self.put("terms.json", [{"worktreeId": "other", "handle": "term_live"}])
        return pid

    def test_stops_orphans_only(self):
        pid = self.setup_procs()
        code, out = self.run_it("--apply")
        self.assertEqual(code, 0, out)
        dead = sorted(n for n, p in pid.items() if not self.alive(p))
        self.assertEqual(dead, ["gone", "released", "stubborn"], out)
        self.assertIn(f"pid {pid['stubborn']} KILL", self.ledger())
        self.assertIn(f"pid {pid['released']} TERM", self.ledger())

    def test_unreadable_leases_stop_nothing(self):
        pid = self.setup_procs()
        (self.root / "data" / "agent-session-domain.db").unlink()
        code, out = self.run_it("--apply")
        self.assertEqual(code, 1, out)
        self.assertTrue(all(self.alive(p) for p in pid.values()))
        self.assertIn("\tstop\t-\tfailed", self.ledger())

    def test_a_process_that_survives_kill_is_a_failure(self):
        sys.path[:0] = [str(HERE)]
        import processes
        sent = []
        real = processes.identity, processes.os.kill
        processes.identity, processes.os.kill = lambda pid: "born", lambda pid, sig: sent.append(sig)
        try:
            self.assertEqual(processes.stop([5], {"kill_grace_seconds": 0}), ("failed", [5]))
        finally:
            processes.identity, processes.os.kill = real
        self.assertEqual(len(sent), 2)


class Remove(Base):
    """Rule 5."""
    def test_remove_and_keep(self):
        names = ["merged", "nopr", "untracked", "changed", "ignored", "cache", "unpushed", "open", "closed",
                 "recent", "livews", "busy", "mainwt", "home", "nested"]
        paths = {n: self.tree(n, 1 if n in ("merged", "open", "closed") else 0,
                              push=n in ("merged", "open", "closed")) for n in names}
        for name, file in (("untracked", "notes"), ("changed", ".gitignore"), ("ignored", "secret.env")):
            (paths[name] / file).write_text("x")
        (paths["nested"] / ".claude" / "worktrees" / "agent").mkdir(parents=True)
        (paths["cache"] / "node_modules").mkdir()
        (paths["cache"] / "node_modules" / "x").write_text("x")
        sh(paths["unpushed"], "commit", "-qm", "local", "--allow-empty")
        extra = {"recent": {"lastActivityAt": NOW}, "livews": {"live": 1, "state": "working"},
                 "busy": {"state": "working"}, "mainwt": {"isMainWorktree": True}, "home": {"botHome": True}}
        self.put("ws.json", [self.ws(p, **{"live": 0, **extra.get(n, {})}) for n, p in paths.items()])
        self.put("prs.json", [{"number": i, "state": s, "headRefName": n, "headRefOid": "x"} for i, (n, s) in enumerate([("merged", "MERGED"), ("open", "OPEN"), ("closed", "CLOSED")])])
        code, out = self.run_it()
        self.assertEqual(self.planned(out, "REMOVE"), ["cache", "merged", "nopr"], out)
        code, out = self.run_it("--apply")
        removed = self.calls("worktree rm")
        self.assertEqual(len(removed), 3, out)
        self.assertNotIn("--force", " ".join(removed))
        self.assertEqual(self.ledger().count("\tremove\t"), 3)
        self.cfg["max_removes_per_apply"] = 1
        self.run_it("--apply")
        self.assertEqual(len(self.calls("worktree rm")), 1)


class FailedRemove(Base):
    """A removal that fails waits, and the next targets get their turn."""
    def test_failed_target_is_skipped_for_a_time(self):
        self.cfg["max_removes_per_apply"] = 1
        self.put("ws.json", [self.ws(self.tree(n), live=0) for n in ("a", "b")])
        self.put("fail.json", ["worktree rm"])
        tried = []
        for _ in range(2):
            self.assertEqual(self.run_it("--apply")[0], 1)
            tried += self.calls("worktree rm")
        self.assertEqual(len(set(tried)), 2, tried)
        (self.root / "state" / "last_apply").unlink()
        self.assertEqual(self.run_it("--precheck"), (1, ""), "a skipped target is no work")
        self.run_it("--apply")
        self.assertEqual(self.calls("worktree rm"), [])
        self.cfg["failed_retry_hours"] = 0
        (self.root / "state" / "last_apply").unlink()
        self.assertEqual(self.run_it("--precheck")[0], 0, "the wait passed")


class ReportAndPrecheck(Base):
    """Rule 6, the trigger and the ledger."""
    def test_report(self):
        base = {"enabled": True, "rrule": "* * * * *", "precheck": None, "bot": {"runsIn": "new"}}
        self.put("auto.json", [dict(base, name="noisy"), dict(base, name="checked", precheck="x"),
                               dict(base, name="onechat", bot={"runsIn": "chat"}),
                               dict(base, name="off", enabled=False), dict(base, name="once", rrule=None),
                               dict(base, name="noisyproject", bot=None, reuseSession=False)])
        out = self.run_it()[1]
        self.assertEqual([line.split("'")[1] for line in out.splitlines() if line.startswith("REPORT")],
                         ["noisy", "noisyproject"])

    def test_precheck(self):
        self.put("ws.json", [])
        self.put("auto.json", [{"enabled": True, "rrule": "x", "bot": {"runsIn": "new"}}])
        self.assertEqual(self.run_it("--precheck"), (1, ""), "no target, and a report is none")
        for rows in ([self.ws(self.tree("quiet"))], [self.ws(self.tree("old"), live=0)],
                     [self.ws(self.tree("stuck"), state="working")]):
            self.put("ws.json", rows)
            self.assertEqual(self.run_it("--precheck")[0], 0, rows[0]["path"])
        (self.root / "state").mkdir(exist_ok=True)
        (self.root / "state" / "last_apply").write_text(str(time.time()))
        self.assertEqual(self.run_it("--precheck"), (1, ""), "inside the gap")
        self.put("swap.json", "total = 100.00M  used = 91.00M")
        self.assertEqual(self.run_it("--precheck")[0], 0, "memory pressure opens the gate")
        self.put("swap.json", "total = 100.00M  used = 1.00M")
        (self.root / "state" / "last_apply").write_text(str(time.time() - 3700))
        self.assertEqual(self.run_it("--precheck")[0], 0, "the gap passed")

    def test_ledger_rotates(self):
        self.cfg["ledger_max_bytes"] = 10
        self.put("ws.json", [self.ws(self.tree("a")), self.ws(self.tree("b"))])
        self.run_it("--apply")
        self.assertEqual(len(self.ledger().splitlines()), 1)
        self.assertEqual(len((self.root / "state" / "ledger.1.tsv").read_text().splitlines()), 1)


class Placement(Base):
    """Where the next worker starts."""
    needs_git = False

    def place(self, terminals=39, ports=39, swap=1, load_hosts=(), run=None):
        self.put("ws.json", [self.ws(self.root / "a", live=terminals - 1), self.ws(self.root / "b", live=1),
                             *[self.ws(self.root / h, live=100, hostId=h) for h in load_hosts]])
        self.put("swap.json", f"total = 100.00M  used = {swap}.00M")
        self.put("procs.json", {"11": {"ppid": 1, "name": "claude"}, "12": {"ppid": 1, "name": "agy"},
                                "13": {"ppid": 1, "name": "Google Drive"}})
        # lsof repeats a socket per file descriptor, and other programs do not count.
        ours = [f"*:{5000 + i}" for i in range(ports - 1)]
        self.put("ports.json", {"11": ours + ours[:1], "12": ["*:9000"], "13": ["*:9001", "*:9002"]})
        return (run or self.run_it)("--placement")

    def test_room(self):
        code, out = self.place(swap=90, load_hosts=("runtime:remote-a",))
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"^LOCAL: room \(.*terminals 39/40, agent ports 39/40")

    def test_each_trigger_alone(self):
        for kwargs, reason in (({"swap": 91}, "memory pressure"), ({"terminals": 40}, "terminals 40/40"),
                               ({"ports": 40}, "agent ports 40/40")):
            code, out = self.place(**kwargs)
            self.assertEqual(code, 1, out)
            self.assertTrue(out.startswith("REMOTE: ") and reason in out.split(" (")[0], out)
            self.assertEqual(out.split(" (")[0].count(","), 0, out)

    def test_limits_come_from_config(self):
        self.cfg.update(live_terminals_max=41, agent_ports_max=41)
        self.assertEqual(self.place(terminals=40, ports=40)[0], 0)

    def test_failed_count_is_not_room(self):
        (self.fix / "lsof_fail").write_text("")
        self.assertEqual(self.place()[0], 2)
        (self.fix / "lsof_fail").unlink()
        self.put("fail.json", ["worktree ps"])
        self.assertEqual(self.place()[0], 2)
        self.put("fail.json", [])
        self.put("truncated.json", True)
        self.assertEqual(self.place()[0], 2)


class _StartBase(Placement):
    """Shared by Start and StartLiveClash. It has no tests of its own."""
    test_room = test_each_trigger_alone = test_limits_come_from_config = test_failed_count_is_not_room = None

    def command(self, where, then=""):
        mark = str(self.root / "started")
        code = f"import sys; open({mark!r}, 'a').write({where!r} + ' '); {then}"
        return [sys.executable, "-c", code] + (["--on", "remote-a"] if where == "remote" else [])

    def start(self, remote=None, extra=(), setup=None, **mac):
        (self.root / "started").unlink(missing_ok=True); (self.fix / "calls").unlink(missing_ok=True)
        def run(*_):
            if setup: setup()
            (self.root / "config.json").write_text(json.dumps(self.cfg))
            out = subprocess.run([sys.executable, str(HERE / "start_worker.py"), *extra, "--remote", *(remote or self.command("remote")), "--local", *self.command("mac")], env={**self.env, "HOME": str(self.root), "USERPROFILE": str(self.root)}, capture_output=True, text=True, timeout=60)
            return out.returncode, out.stdout + out.stderr
        code, out = self.place(run=run, **mac)
        started = self.root / "started"
        return code, started.read_text().split() if started.exists() else [], out


class Start(_StartBase):
    """start_worker.py: the remote host when this machine is full, and this machine when the remote host does not work."""
    def test_room_starts_on_the_mac(self):
        self.assertEqual(self.start()[:2], (0, ["mac"]))
        self.assertEqual(self.ledger(), "")

    def test_full_mac_starts_on_remote(self):
        self.assertEqual(self.start(terminals=40)[:2], (0, ["remote"]))

    def test_any_remote_failure_starts_on_the_mac(self):
        self.cfg["remote_start_timeout_seconds"] = 0.5
        for remote in (self.command("remote", "sys.exit(1)"), self.command("remote", "import time; time.sleep(30)"), [str(self.root / "no-such-command"), "--on", "remote-a"]):
            code, started, out = self.start(remote, terminals=40)
            self.assertEqual((code, started[-1:]), (0, ["mac"]), out)
            self.assertIn("remote-a start failed", out)
        self.assertEqual(self.ledger().count("\tstart\tremote-a\tfailed\t"), 3)

    def test_slow_remote_start_gets_term_on_its_group(self):
        self.cfg.update(remote_start_timeout_seconds=0.5, kill_grace_seconds=1)  # grace: the trap needs room under load
        marker = Path(tempfile.mkdtemp()) / "term"
        self.addCleanup(shutil.rmtree, marker.parent)
        # A shell waits for its child before the trap, so the child must get TERM too.
        script = f"trap 'echo x > {marker}; exit 143' TERM; sleep 30"
        code, started, out = self.start(["bash", "-c", script, "--on", "remote-a"], terminals=40)
        self.assertEqual((code, started, marker.exists()), (0, ["mac"], True), out)

    def test_unmeasured_mac_tries_remote_then_the_mac(self):
        (self.fix / "lsof_fail").write_text("")
        self.assertEqual(self.start()[1], ["remote"])
        self.assertEqual(self.start(self.command("remote", "sys.exit(1)"))[1], ["remote", "mac"])

    def test_model_rule_still_applies(self):
        bad = ["orca", "orchestration", "worker-start", "--on", "remote-a", "--agent", "nobody", "--spec", "x"]
        code, started, out = self.start(bad, terminals=40)
        self.assertEqual((code, started, self.calls("orchestration")), (2, [], []), out)
        self.assertIn("model rule", out)

    def test_remote_command_must_name_a_server(self): self.assertEqual(self.start(["true"])[:2], (2, []))


class StartLiveClash(_StartBase):
    def test_live_clash(self): import test_start_worker; test_start_worker.run_live_clash_suite(self)


def run_all():
    """Slowest class first, so no long class starts late. Every TestCase with tests must be listed."""
    order = ["Start", "Close", "StartLiveClash", "Placement", "Remove", "ReportAndPrecheck", "FailedRemove", "Orphans", "Nudge"]
    found = {n for n, c in globals().items() if isinstance(c, type) and issubclass(c, unittest.TestCase) and unittest.defaultTestLoader.getTestCaseNames(c)}
    assert found == set(order), f"order and test classes differ: {sorted(found ^ set(order))}"
    with ThreadPoolExecutor(min(4, os.cpu_count() or 4)) as pool:
        runs = list(pool.map(lambda n: subprocess.run([sys.executable, __file__, n], capture_output=True, text=True), order))
    for name, r in zip(order, runs):
        print(f"{name}: {'FAILED' if r.returncode else 'ok'}", r.stdout + r.stderr if r.returncode else "")
    sys.exit(any(r.returncode for r in runs))


if __name__ == "__main__":
    run_all() if len(sys.argv) == 1 else unittest.main()
