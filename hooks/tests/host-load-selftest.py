#!/usr/bin/env python3
"""Self-test of the load and memory checks before a worker is placed (#1122): the remote limits in
skills/space-cleanup/host_pool.py, and the local limit in cleanup.py --placement and start_worker.py.
Fake orca (host_pool_testkit.py). Offline. A remote host has 8 cores, and a test sets the local load.
Test: python3 hooks/tests/host-load-selftest.py"""
import sys
import time
import unittest
from pathlib import Path

from host_pool_testkit import PYCACHE, SKILL, Base, command, run_forked

sys.path.insert(0, str(SKILL))
import host_pool  # noqa: E402

BAD = (-1, "2", True, float("nan"), float("inf"))
# Runs a script of the skill with a local load of argv[1].
LOADED = """import os, runpy, sys
load, script = float(sys.argv[1]), sys.argv[2]
os.getloadavg = lambda: (load, load, load)
sys.path.insert(0, os.path.dirname(script))
sys.argv = sys.argv[2:]
runpy.run_path(script, run_name="__main__")
"""


class Remote(Base):
    def host(self, name, **values):
        self.fix_file(f"host-{name}.json", values)

    def warnings(self, out):
        return [line for line in out.splitlines() if line.startswith("WARNING:") and "remote-a" in line]


class Load(Remote):
    def test_the_shipped_limit_is_two_for_each_core(self):
        for load, where in ((17, "mac"), (16, "remote-a")):
            with self.subTest(load=load):
                self.host("remote-a", loadAverage1m=load)
                code, started, out = self.single("remote-a")
                self.assertEqual((code, started), (0, [where]), out)

    def test_the_next_host_gets_the_start(self):
        self.pool("remote-a", "remote-b")
        self.host("remote-a", loadAverage1m=17)
        for label, run in (("repeated", lambda: self.repeated("remote-a", "remote-b")), ("template", self.template)):
            with self.subTest(label):
                code, started, out = run()
                self.assertEqual((code, started), (0, ["remote-b"]), out)

    def test_a_single_busy_host_starts_here_as_failed(self):
        self.host("remote-a", loadAverage1m=17, memoryUsagePercent=97)
        code, started, out = self.single("remote-a", "--ticket", "42")
        self.assertEqual((code, started), (0, ["mac"]), out)
        self.assertEqual(self.yw_remote_failed(), "1")
        line = "remote-a is busy (load 17 on 8 cores, limit 2 for each core, memory 97%, limit 85%). No start there."
        self.assertIn(line, out.splitlines())
        self.assertRegex(self.ledger(), r"\tstart\tremote-a\tskipped\tremote-a is busy")
        self.assertEqual(self.calls("diagnostics"), ["diagnostics memory --environment remote-a --json"])
        self.assertEqual(len(self.calls("worktree ps --json --limit 100000 --environment remote-a")), 1,
                         "nothing started there, so no late worker check")


class Memory(Remote):
    def test_the_shipped_limit_is_85_percent(self):
        for memory, where in ((86, "mac"), (85, "remote-a")):
            with self.subTest(memory=memory):
                self.host("remote-a", memoryUsagePercent=memory)
                code, started, out = self.single("remote-a")
                self.assertEqual((code, started), (0, [where]), out)

    def test_a_host_below_its_agent_limit_is_still_busy(self):
        self.pool({"name": "remote-a", "max_live_agents": 10}, "remote-b")
        self.host("remote-a", memoryUsagePercent=86)
        for label, run in (("repeated", lambda: self.repeated("remote-a", "remote-b")), ("template", self.template)):
            with self.subTest(label):
                code, started, out = run()
                self.assertEqual((code, started), (0, ["remote-b"]), out)


class Limits(Remote):
    def test_a_limit_of_the_entry_wins(self):
        self.host("remote-a", loadAverage1m=17, memoryUsagePercent=86)
        for entry, where in (({"max_load_per_core": 3, "max_memory_percent": 90}, "remote-a"),
                             ({"max_load_per_core": 0, "max_memory_percent": 0}, "remote-a"),
                             ({"max_load_per_core": 3}, "mac")):
            with self.subTest(entry=entry):
                self.pool({"name": "remote-a", **entry})
                code, started, out = self.single("remote-a")
                self.assertEqual((code, started), (0, [where]), out)

    def test_no_call_with_both_limits_off(self):
        self.pool("remote-a", remote_max_load_per_core=0, remote_max_memory_percent=0)
        self.host("remote-a", loadAverage1m=99, memoryUsagePercent=99)
        code, started, out = self.single("remote-a")
        self.assertEqual((code, started, self.calls("diagnostics")), (0, ["remote-a"], []), out)

    def test_each_bad_value_is_refused(self):
        for value in BAD:
            for key in ("remote_max_load_per_core", "remote_max_memory_percent"):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, key):
                    host_pool.entries({key: value})
            for key in ("max_load_per_core", "max_memory_percent"):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, key):
                    host_pool.entries({"remote_hosts": [{"name": "remote-a", key: value}]})

    def test_a_bad_value_starts_nothing(self):
        start = ("--remote", *command("remote-a"), "--local", *command("mac"))
        for hosts, values in ((("remote-a",), {"remote_max_load_per_core": float("nan")}),
                              (({"name": "remote-a", "max_memory_percent": True},), {})):
            with self.subTest(hosts=hosts, values=values):
                self.pool(*hosts, **values)
                code, started, out = self.run_worker(*start)
                self.assertEqual((code, started), (2, []), out)


class Unreadable(Remote):
    def test_a_host_with_no_reading_gets_the_start(self):
        for label, name, value in (("failed call", "no-reading-remote-a", ""), ("no block", "host-remote-a.json", "null"),
                                   ("0 cores", "host-remote-a.json", {"cpuCoreCount": 0, "loadAverage1m": 99}),
                                   ("text", "host-remote-a.json", {"loadAverage1m": "99", "memoryUsagePercent": None})):
            with self.subTest(label):
                self.fix_file(name, value)
                code, started, out = self.single("remote-a")
                self.assertEqual((code, started), (0, ["remote-a"]), out)
                self.assertEqual(len(self.warnings(out)), 1, out)
                (self.fix / name).unlink()

    def test_the_other_value_still_counts(self):
        self.host("remote-a", loadAverage1m=17, memoryUsagePercent=None)
        code, started, out = self.single("remote-a")
        self.assertEqual((code, started, len(self.warnings(out))), (0, ["mac"], 1), out)


class Antigravity(Remote):
    def test_a_writing_command_is_skipped_before_the_reading(self):
        self.host("remote-a", loadAverage1m=99)
        code, started, out = self.run_worker("--heavy", "--remote", *command("remote-a", "--agent", "antigravity"),
                                             "--local", *command("mac"))
        self.assertEqual((code, started, self.yw_remote_failed()), (0, ["mac"], "unset"), out)
        self.assertEqual(self.calls("diagnostics"), [])


class Local(Remote):
    def setUp(self):
        super().setUp()
        self.env.pop("GH_REPO", None)
        for tool in ("lsof", "sysctl", "vm_stat"):  # no ports, and normal memory pressure
            path = self.root / "bin" / tool
            path.write_text("#!/bin/sh\n")
            path.chmod(0o755)

    def loaded(self, load, script, *args):
        (self.fix / "started").unlink(missing_ok=True)
        wrapper = Path(PYCACHE) / f"load-{script}"  # one for each script and run, so its first start is a real one
        if not wrapper.exists():
            wrapper.write_text(LOADED)
        out = run_forked([sys.executable, str(wrapper), str(load), str(SKILL / script), *args], env=self.env,
                         capture_output=True, text=True, timeout=120, cwd=self.root)
        started = self.fix / "started"
        return out.returncode, started.read_text().split() if started.exists() else [], out.stdout + out.stderr

    def place(self, load, *flags):
        return self.loaded(load, "start_worker.py", *flags, "--remote", *command("remote-a"), "--local", *command("mac"))


class LocalLoad(Local):
    def test_placement_above_the_limit_is_remote(self):
        code, _, out = self.loaded(20.1, "cleanup.py", "--placement")
        self.assertEqual(code, 1, out)
        self.assertTrue(out.startswith("REMOTE: load 20.1/20 ("), out)
        self.assertEqual(self.loaded(20, "cleanup.py", "--placement")[0], 0)

    def test_the_helper_goes_to_the_remote_host(self):
        self.assertEqual(self.place(20.1)[:2], (0, ["remote-a"]))
        self.assertEqual(self.place(20)[:2], (0, ["mac"]))
        self.host("remote-a", loadAverage1m=17)
        self.assertEqual(self.place(20.1)[:2], (0, ["mac"]), "no remote host can take it")

    def test_zero_turns_the_limit_off(self):
        self.pool(placement_max_load=0)
        self.assertEqual(self.place(99)[:2], (0, ["mac"]), "config.local.json")
        self.pool()
        self.settings(placement_max_load=0)
        self.assertEqual(self.place(99)[:2], (0, ["mac"]), "config.json")

    def test_an_exempt_project_stays_here(self):
        self.pool(exempt_projects=["O/Alpha"])
        for flags, where in ((("--repo", "o/ALPHA"), "mac"), ((), "mac"), (("--repo", "o/beta"), "remote-a")):
            with self.subTest(flags=flags):
                code, started, out = self.place(99, *flags)
                self.assertEqual((code, started), (0, [where]), out)
        self.env["GH_REPO"] = "o/beta"
        self.assertEqual(self.place(99)[1], ["remote-a"], "GH_REPO names the repo")
        self.fix_file("ws-local.json", [{"path": "/w", "liveTerminalCount": self.cfg["live_terminals_max"]}])
        self.assertEqual(self.place(99, "--repo", "o/alpha")[1], ["remote-a"], "the other limits still count")


class WaitQueue(Local):
    def test_a_start_waits_when_each_host_is_busy(self):
        self.settings(queue_load_per_core=1)
        (self.root / "state" / "last_precheck").write_text(str(time.time()))
        self.pool("remote-a", "remote-b", {"name": "remote-c", "enabled": False})
        self.host("remote-a", loadAverage1m=17)
        self.host("remote-b", memoryUsagePercent=86)
        check = ("start_queue.py", "check", "--repo", "o/alpha", "--ticket", "42")
        code, _, out = self.loaded(9999, *check)
        self.assertEqual(code, 13, out)
        self.assertIn("remote-a is busy, remote-b is busy", out)
        self.host("remote-b", memoryUsagePercent=85)
        code, _, out = self.loaded(9999, *check)
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
