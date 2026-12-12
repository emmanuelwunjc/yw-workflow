#!/usr/bin/env python3
"""Self-test of rules 1 to 6. Fake orca, gh, lsof, sysctl and vm_stat, real git repos, real processes.

Run: python3 skills/space-cleanup/test_cleanup.py
"""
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
import json, os, sys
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
    ws_file = f"ws-{env}.json" if (fix / f"ws-{env}.json").exists() else "ws.json"
    result = {"worktree ps": {"worktrees": load(ws_file, []), "truncated": load("truncated.json", False),
                              "hostScope": {"hostIds": [env], "omittedHostIds": []}},
              "terminal list": {"terminals": load("terms.json", []), "truncated": False},
              "automations list": {"automations": load("auto.json", [])}}.get(key, {})
    print(json.dumps({"ok": True, "result": result}))
elif name == "gh":
    print(json.dumps(load("prs.json", [])))
elif name == "ps":
    procs = load("procs.json", {})
    if args[:1] == ["-axo"]:
        for pid, p in procs.items():
            if "comm=" in args[1]:
                print(pid, p["ppid"], p.get("tty", "??"), p.get("etime", "10:00:00"), p["name"])
            else:
                print(pid, p.get("command", p["name"]))
    elif args[:1] == ["eww"]:
        print(procs.get(args[-1], {}).get("env", ""))
    else:
        os.execv("/bin/ps", ["ps", *args])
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
    subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True)


class Base(unittest.TestCase):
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
        self.cfg.update(state_dir=str(self.root / "state"), bots_dir=str(self.root / "bots"),
                        orca_data_dir=str(self.root / "data"), kill_grace_seconds=1)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("ORCA_")}
        self.env.update(PATH=f"{bin_}:{os.environ['PATH']}", FIX=str(self.fix),
                        SPACE_CLEANUP_CONFIG=str(self.root / "config.json"))
        self.leases({})
        self.origin = self.root / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        self.main = self.root / "main"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.main)], check=True, capture_output=True)
        sh(self.main, "checkout", "-q", "-b", "main")
        (self.main / ".gitignore").write_text("*.env\nnode_modules/\n")
        sh(self.main, "add", ".")
        sh(self.main, "commit", "-qm", "base")
        sh(self.main, "push", "-q", "-u", "origin", "main")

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
        db.commit()
        db.close()

    def tree(self, name, commits=0, push=False):
        path = self.root / "ws" / name
        sh(self.main, "worktree", "add", "-q", "--no-track", "-b", name, str(path), "origin/main")
        for i in range(commits):
            (path / f"f{i}").write_text("x")
            sh(path, "add", ".")
            sh(path, "commit", "-qm", f"c{i}")
        if push:
            sh(path, "push", "-q", "-u", "origin", name)
        return path

    def ws(self, path, live=1, state="done", kind="git", **extra):
        path = Path(path)
        row = {"worktreeId": f"r::{path}", "path": str(path), "hostId": "local", "workspaceKind": kind,
               "liveTerminalCount": live, "lastActivityAt": OLD, "createdAt": OLD,
               "agents": [{"state": state, "address": f"term_{path.name}", "updatedAt": OLD,
                           "stateStartedAt": OLD}] if state else []}
        row.update(extra)
        return row

    def run_it(self, *args):
        (self.root / "config.json").write_text(json.dumps(self.cfg))
        (self.fix / "calls").unlink(missing_ok=True)
        out = subprocess.run([sys.executable, str(HERE / "cleanup.py"), *args], env=self.env,
                             capture_output=True, text=True, timeout=120)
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
        (self.root / "ws" / "dirty" / "untracked").write_text("x")
        (self.root / "ws" / "dirty" / "a.env").write_text("x")
        (self.root / "ws" / "dirty" / ".gitignore").write_text("changed")
        ahead = self.root / "ws" / "ahead"
        sh(ahead, "commit", "-qm", "local", "--allow-empty")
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
        rows = []
        for name, minutes in (("done45m", 45), ("done15m", 15)):
            at = int((time.time() - minutes * 60) * 1000)
            row = self.ws(self.tree(name), lastOutputAt=NOW)
            row["agents"][0].update(updatedAt=at, stateStartedAt=at)
            rows.append(row)
        self.put("ws.json", rows)
        self.put("terms.json", [{"worktreeId": r["worktreeId"], "handle": r["agents"][0]["address"],
                                 "lastOutputAt": NOW} for r in rows])
        out = self.run_it()[1]
        self.assertEqual(self.planned(out, "CLOSE"), ["done45m"], out)

    def test_done_agent_30_minute_boundary(self):
        """A done agent quiet for 31 minutes closes and one quiet for 29 minutes stays."""
        rows = []
        for name, minutes in (("quiet31m", 31), ("quiet29m", 29)):
            at = int((time.time() - minutes * 60) * 1000)
            row = self.ws(self.tree(name), lastActivityAt=at, createdAt=at)
            row["agents"][0].update(updatedAt=at, stateStartedAt=at)
            rows.append(row)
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
        self.put("ws.json", [self.ws(self.tree("stuck"), state="working"),
                             self.ws(self.tree("waits"), state="waiting"),
                             self.ws(self.tree("young"), state="working", lastActivityAt=NOW)])
        young = json.loads((self.fix / "ws.json").read_text())
        young[2]["agents"][0]["updatedAt"] = NOW
        self.put("ws.json", young)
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
        out = subprocess.run(["sh", "-c", f"({trap}exec sleep 60) >/dev/null 2>&1 & echo $!"],
                             capture_output=True, text=True, check=True)
        pid = int(out.stdout)
        self.addCleanup(lambda: subprocess.run(["kill", "-9", str(pid)], capture_output=True))
        time.sleep(0.2)
        return pid

    def alive(self, pid):
        return subprocess.run(["/bin/ps", "-p", str(pid)], capture_output=True).returncode == 0

    def proc(self, sid="", term="", ppid=1, name="claude", **extra):
        env = (f"ORCA_AGENT_SESSION_ID={sid} " if sid else "") + (f"ORCA_TERMINAL_HANDLE={term}" if term else "")
        return {"ppid": ppid, "name": name, "env": env, "cwd": str(self.root / "ws" / "o"), **extra}

    def setup_procs(self):
        names = ["released", "stubborn", "chat", "chatparent", "tty", "liveterm", "gone", "outside", "managed", "young"]
        pid = {n: self.spawn(ignore_term=n == "stubborn") for n in names}
        procs = {pid["released"]: self.proc("s-released"), pid["stubborn"]: self.proc("s-stubborn"),
                 pid["chat"]: self.proc("s-chat"), pid["chatparent"]: self.proc("s-old"),
                 pid["tty"]: self.proc("s-tty", tty="ttys001"), pid["liveterm"]: self.proc(term="term_live"),
                 pid["gone"]: self.proc(term="term_gone"), pid["outside"]: self.proc("s-outside", cwd="/elsewhere"),
                 pid["managed"]: self.proc("s-managed", ppid=999999), pid["young"]: self.proc("s-young", etime="05:00")}
        # A live chat lives under a parent whose own session is released.
        procs[999998] = self.proc("s-chat2", ppid=pid["chatparent"])
        self.put("procs.json", {str(k): v for k, v in procs.items()})
        released = {s: ("released", None) for s in
                    ("s-released", "s-stubborn", "s-old", "s-tty", "s-outside", "s-managed", "s-young")}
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
        (paths["untracked"] / "notes").write_text("x")
        (paths["changed"] / ".gitignore").write_text("x")
        (paths["ignored"] / "secret.env").write_text("x")
        (paths["nested"] / ".claude" / "worktrees" / "agent").mkdir(parents=True)
        (paths["cache"] / "node_modules").mkdir()
        (paths["cache"] / "node_modules" / "x").write_text("x")
        sh(paths["unpushed"], "commit", "-qm", "local", "--allow-empty")
        extra = {"recent": {"lastActivityAt": NOW}, "livews": {"live": 1, "state": "working"},
                 "busy": {"state": "working"}, "mainwt": {"isMainWorktree": True}, "home": {"botHome": True}}
        self.put("ws.json", [self.ws(p, **{"live": 0, **extra.get(n, {})}) for n, p in paths.items()])
        self.put("prs.json", [{"number": i, "state": s, "headRefName": n, "headRefOid": "x"}
                              for i, (n, s) in enumerate([("merged", "MERGED"), ("open", "OPEN"), ("closed", "CLOSED")])])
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
        rows = [self.ws(self.tree(n), live=0) for n in ("a", "b")]
        self.put("ws.json", rows)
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

    def place(self, terminals=39, ports=39, swap=1, load_hosts=(), run=None):
        rows = [self.ws(self.root / "a", live=terminals - 1), self.ws(self.root / "b", live=1)]
        rows += [self.ws(self.root / h, live=100, hostId=h) for h in load_hosts]
        self.put("ws.json", rows)
        self.put("swap.json", f"total = 100.00M  used = {swap}.00M")
        self.put("procs.json", {"11": {"ppid": 1, "name": "claude"}, "12": {"ppid": 1, "name": "agy"},
                                "13": {"ppid": 1, "name": "Google Drive"}})
        # lsof repeats a socket per file descriptor, and other programs do not count.
        ours = [f"*:{5000 + i}" for i in range(ports - 1)]
        self.put("ports.json", {"11": ours + ours[:1], "12": ["*:9000"], "13": ["*:9001", "*:9002"]})
        return (run or self.run_it)("--placement")

    def test_room(self):
        code, out = self.place(swap=90, load_hosts=("runtime:eg377",))
        self.assertEqual(code, 0, out)
        self.assertIn("terminals 39/40, agent ports 39/40", out)

    def test_each_trigger_alone(self):
        for kwargs, reason in (({"swap": 91}, "memory pressure"), ({"terminals": 40}, "terminals 40/40"),
                               ({"ports": 40}, "agent ports 40/40")):
            code, out = self.place(**kwargs)
            self.assertEqual(code, 1, out)
            self.assertTrue(out.startswith("EG377: ") and reason in out.split(" (")[0], out)
            self.assertEqual(out.split(" (")[0].count(","), 0, out)

    def test_limits_come_from_config(self):
        self.cfg.update(live_terminals_max=41, agent_ports_max=41)
        self.assertEqual(self.place(terminals=40, ports=40)[0], 0)

    def test_failed_count_is_not_room(self):
        (self.fix / "lsof_fail").write_text("")
        code, out = self.place()
        self.assertEqual(code, 2, out)
        (self.fix / "lsof_fail").unlink()
        self.put("fail.json", ["worktree ps"])
        self.assertEqual(self.place()[0], 2)
        self.put("fail.json", [])
        self.put("truncated.json", True)
        self.assertEqual(self.place()[0], 2)


class Start(Placement):
    """start_worker.py: EG377 when the Mac is full, and the Mac when EG377 does not work."""

    test_room = test_each_trigger_alone = test_limits_come_from_config = test_failed_count_is_not_room = None

    def command(self, where, then=""):
        mark = str(self.root / "started")
        code = f"import sys; open({mark!r}, 'a').write({where!r} + ' '); {then}"
        return [sys.executable, "-c", code] + (["--on", "EG377"] if where == "eg377" else [])

    def start(self, eg377=None, extra=(), setup=None, **mac):
        (self.root / "started").unlink(missing_ok=True)
        (self.fix / "calls").unlink(missing_ok=True)

        def run(*_):
            if setup:
                setup()
            (self.root / "config.json").write_text(json.dumps(self.cfg))
            argv = [*extra, "--eg377", *(eg377 or self.command("eg377")), "--mac", *self.command("mac")]
            out = subprocess.run([sys.executable, str(HERE / "start_worker.py"), *argv],
                                 env={**self.env, "HOME": str(self.root)}, capture_output=True, text=True, timeout=60)
            return out.returncode, out.stdout + out.stderr

        code, out = self.place(run=run, **mac)
        started = self.root / "started"
        return code, started.read_text().split() if started.exists() else [], out

    def test_room_starts_on_the_mac(self):
        self.assertEqual(self.start()[:2], (0, ["mac"]))
        self.assertEqual(self.ledger(), "")

    def test_full_mac_starts_on_eg377(self):
        self.assertEqual(self.start(terminals=40)[:2], (0, ["eg377"]))

    def test_any_eg377_failure_starts_on_the_mac(self):
        self.cfg["eg377_start_timeout_seconds"] = 2
        for eg377 in (self.command("eg377", "sys.exit(1)"), self.command("eg377", "import time; time.sleep(30)"),
                      [str(self.root / "no-such-command"), "--on", "EG377"]):
            code, started, out = self.start(eg377, terminals=40)
            self.assertEqual((code, started[-1:]), (0, ["mac"]), out)
            self.assertIn("EG377 start failed", out)
        self.assertEqual(self.ledger().count("\tstart\tEG377\tfailed\t"), 3)

    def test_slow_eg377_start_gets_term_on_its_group(self):
        self.cfg["eg377_start_timeout_seconds"] = 2
        marker = Path(tempfile.mkdtemp()) / "term"
        self.addCleanup(shutil.rmtree, marker.parent)
        # A shell waits for its child before the trap, so the child must get TERM too.
        script = f"trap 'echo x > {marker}; exit 143' TERM; sleep 30"
        code, started, out = self.start(["bash", "-c", script, "--on", "EG377"], terminals=40)
        self.assertEqual((code, started, marker.exists()), (0, ["mac"], True), out)

    def test_unmeasured_mac_tries_eg377_then_the_mac(self):
        (self.fix / "lsof_fail").write_text("")
        self.assertEqual(self.start()[1], ["eg377"])
        self.assertEqual(self.start(self.command("eg377", "sys.exit(1)"))[1], ["eg377", "mac"])

    def test_model_rule_still_applies(self):
        bad = ["orca", "orchestration", "worker-start", "--on", "EG377", "--agent", "nobody", "--spec", "x"]
        code, started, out = self.start(bad, terminals=40)
        self.assertEqual((code, started, self.calls("orchestration")), (2, [], []), out)
        self.assertIn("model rule", out)

    def test_eg377_command_must_name_a_server(self):
        self.assertEqual(self.start(["true"])[:2], (2, []))

    def test_keyless_passthrough_skips_live_clash_and_starts(self):
        # Even with a live worker on #42 in ws.json, a keyless call runs no live_clash check.
        def add_live():
            rows = json.loads((self.fix / "ws.json").read_text())
            rows.append(self.ws(self.root / "ws-42", live=0, state="working", linkedIssue={"number": 42}))
            self.put("ws.json", rows)

        code, started, out = self.start(setup=add_live)
        self.assertEqual((code, started), (0, ["mac"]), out)
        self.assertEqual(len(self.calls("worktree ps")), 1, "placement only, no live_clash ps")

    def test_ticket_clash_blocks_before_placement_no_fallback(self):
        def add_live():
            rows = json.loads((self.fix / "ws.json").read_text())
            rows.append(self.ws(self.root / "ws-42", repo="o/alpha", state="working", linkedIssue={"number": 42}))
            self.put("ws.json", rows)

        code, started, out = self.start(extra=["--ticket", "42", "--repo", "o/alpha"], setup=add_live)
        self.assertEqual((code, started), (10, []), out)
        self.assertIn("LIVE_CLASH:", out)
        self.assertEqual(self.ledger(), "")

    def test_lock_key_clash_on_remote_blocks_exit_10(self):
        def add_remote_lock():
            self.put("ws-EG377.json", [self.ws(self.root / "ops", hostId="EG377", state="running",
                                               agents=[{"state": "running", "address": "term_ops", "prompt": "Run [lock:sync-job]"}])])

        code, started, out = self.start(extra=["--lock-key", "sync-job"], setup=add_remote_lock, terminals=40)
        self.assertEqual((code, started), (10, []), out)
        self.assertIn("--environment EG377", "\n".join(self.calls("worktree ps")))

    def test_verification_failure_exits_11_without_fallback(self):
        code, started, out = self.start(extra=["--ticket", "42"], setup=lambda: self.put("truncated.json", True))
        self.assertEqual((code, started), (11, []), out)
        self.assertEqual(self.ledger(), "")

    def test_clean_ticket_proceeds_with_placement(self):
        code, started, out = self.start(extra=["--ticket", "42", "--repo", "o/alpha"])
        self.assertEqual((code, started), (0, ["mac"]), out)

    def test_child_exit_10_and_11_do_not_fallback_to_mac(self):
        for rc in (10, 11):
            code, started, out = self.start(self.command("eg377", f"sys.exit({rc})"), terminals=40)
            self.assertEqual((code, started), (rc, ["eg377"]), out)
            self.assertEqual(self.ledger(), "")


if __name__ == "__main__":
    unittest.main()
