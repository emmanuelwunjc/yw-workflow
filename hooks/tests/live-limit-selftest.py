#!/usr/bin/env python3
"""Self-test of skills/space-cleanup/live_limit.py and its use in start_worker.py. Fake orca and memory_pressure."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SKILL = Path(__file__).resolve().parents[2] / "skills" / "space-cleanup"
# The modules run in this process: a new Python for each run puts a case above 1 second on a loaded computer.
sys.path.insert(0, str(SKILL))
import live_limit  # noqa: E402
import start_worker  # noqa: E402


def agents(n, state="working"):
    return [{"state": state} for _ in range(n)]


def row(n=0, state="working", host="local", **extra):
    return {"agents": agents(n, state), **({"hostId": host} if host else {}), **extra}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "bin").mkdir()
        (self.root / "state").mkdir()
        self.fake("orca", 'cat "$FIX/ps.json"')
        self.fake("memory_pressure", "echo 'The system has 1 pages.'; echo 'System-wide memory free percentage: 5%'")
        self.cfg = json.loads((SKILL / "config.json").read_text())
        self.cfg.update(state_dir=str(self.root / "state"), live_agents_max=20, exempt_projects=[])
        self.env = {k: v for k, v in os.environ.items() if k != "GH_REPO"}
        self.env.update(PATH=f"{self.root / 'bin'}:{os.environ['PATH']}", FIX=str(self.root), HOME=str(self.root), USERPROFILE=str(self.root),
                        SPACE_CLEANUP_CONFIG=str(self.root / "config.json"))
        self.rows(row(20))

    def fake(self, name, body):
        path = self.root / "bin" / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def rows(self, *rows, truncated=False):
        payload = {"ok": True, "result": {"worktrees": list(rows), "truncated": truncated}}
        (self.root / "ps.json").write_text(json.dumps(payload))

    def run_module(self, args=(), module=live_limit, env=None):
        (self.root / "config.json").write_text(json.dumps(self.cfg))
        out = io.StringIO()
        with mock.patch.dict(os.environ, {**self.env, **(env or {})}, clear=True), redirect_stdout(out), redirect_stderr(out), \
                mock.patch("os.getloadavg", lambda: (90.0, 65.0, 68.0)), mock.patch("os.cpu_count", lambda: 10):
            code = module.main(list(args))
        return code, out.getvalue()


class Limit(Base):
    def test_at_and_below_the_limit(self):
        code, out = self.run_module()
        self.assertEqual(code, 12, out)
        self.assertIn("AT LIMIT: 20 agents in work, limit 20. No worker started. Start again when one is done.", out)
        self.rows(row(19))
        self.assertEqual(self.run_module()[0], 0)

    def test_finished_agents_do_not_count_and_children_do(self):
        self.rows(row(19), row(30, "done"), row(5, "idle"))
        code, out = self.run_module()
        self.assertEqual(code, 0, out)
        self.assertIn("agents in work 19/20", out)
        self.rows(row(18), {"agents": [{"state": "done", "children": [{"state": "waiting"}, {"state": "blocked"}]}]})
        self.assertEqual(self.run_module()[0], 12)

    def test_load_and_memory_only_report(self):
        self.rows(row(1))
        code, out = self.run_module()
        self.assertEqual(code, 0, out)
        self.assertIn("LOAD per core 9.0 / 6.5 / 6.8 (1, 5, 15 min), free memory 5%, agents in work 1/20", out)
        self.fake("memory_pressure", "exit 1")
        self.assertIn("free memory unknown", self.run_module()[1])

    def assert_not_checked(self, result):
        code, out = result
        self.assertEqual(code, 0, out)
        self.assertIn("WARNING: ", out)
        self.assertIn("The limit of 20 is NOT checked. The start continues.", out)

    def test_failed_or_truncated_orca(self):
        self.rows(row(20), truncated=True)
        self.assert_not_checked(self.run_module())
        self.fake("orca", "exit 1")
        self.assert_not_checked(self.run_module())

    def test_hanging_orca(self):
        self.cfg["agent_count_timeout_seconds"] = 0.2
        self.fake("orca", "exec sleep 5")
        self.assert_not_checked(self.run_module())

    def test_no_timeout_key_uses_the_default(self):
        del self.cfg["agent_count_timeout_seconds"]
        self.assertEqual(self.run_module()[0], 12)

    def assert_bad_local(self, *texts):
        for text in texts:
            with self.subTest(text=text):
                (self.root / "state" / "config.local.json").write_text(text)
                self.assert_not_checked(self.run_module())

    def test_local_config_not_an_object(self):
        self.assert_bad_local("not json", "[]")

    def test_local_config_wrong_type(self):
        self.assert_bad_local('{"live_agents_max": "5"}', '{"exempt_projects": "o/a"}')

    def test_local_config_bad_time_limit(self):
        self.assert_bad_local('{"agent_count_timeout_seconds": 0}')

    def test_bad_config(self):
        self.cfg["live_agents_max"] = True
        code, out = self.run_module()
        self.assertEqual(code, 0, out)
        self.assertIn("The limit is NOT checked. The start continues.", out)

    def test_other_hosts_do_not_count(self):
        self.rows(row(19), row(30, host="runtime:remote-a"))
        self.assertEqual(self.run_module()[0], 0)
        self.rows(row(19), row(1, host=None))
        self.assertEqual(self.run_module()[0], 12)

    def test_limit_comes_from_config_and_can_be_off(self):
        self.rows(row(5))
        self.cfg["live_agents_max"] = 5
        self.assertEqual(self.run_module()[0], 12)

    def test_limit_zero_or_missing_is_off(self):
        self.rows(row(5))
        for value in (0, None):
            self.cfg.pop("live_agents_max", None) if value is None else self.cfg.update(live_agents_max=value)
            code, out = self.run_module()
            self.assertEqual(code, 0, out)
            self.assertIn("agents in work 5, limit off", out)


class Exempt(Base):
    def setUp(self):
        super().setUp()
        self.cfg["exempt_projects"] = ["Own/First"]

    def test_exempt_project_runs_and_another_does_not(self):
        code, out = self.run_module(["--repo", "own/first"])
        self.assertEqual(code, 0, out)
        self.assertIn("AT LIMIT: 20 agents in work, limit 20. own/first is exempt, so the start continues.", out)
        self.assertEqual(self.run_module(["--repo", "own/other"])[0], 12)
        self.assertEqual(self.run_module(env={"GH_REPO": "OWN/FIRST"})[0], 0)

    def test_agents_of_an_exempt_project_count(self):
        self.rows(row(19, repo="own/first"), row(1, repo="own/other"))
        self.assertEqual(self.run_module(["--repo", "own/other"])[0], 12)

    def test_no_known_repo(self):
        code, out = self.run_module()
        self.assertEqual(code, 0, out)
        self.assertIn("WARNING: ", out)
        self.assertIn("--repo", out)

    def test_local_list_wins(self):
        (self.root / "state" / "config.local.json").write_text('{"exempt_projects": ["own/second"]}')
        self.assertEqual(self.run_module(["--repo", "own/second"])[0], 0)
        self.assertEqual(self.run_module(["--repo", "own/first"])[0], 12)


class StartWorker(Base):
    def start(self, room=True, extra=(), remote_exit=0):
        mark = self.root / "started"
        mark.unlink(missing_ok=True)

        def command(where, code=0):
            return ["sh", "-c", f"echo {where} >> '{mark}'; exit {code}"]

        args = [*extra, "--remote", *command("remote", remote_exit), "--on", "remote-a", "--local", *command("mac")]
        # The command hooks have their own tests in test_cleanup.py.
        with mock.patch.object(start_worker, "local_has_room", lambda cfg: room), \
                mock.patch.object(start_worker, "refused", lambda *a: None):
            code, out = self.run_module(args, start_worker)
        return code, mark.read_text().split() if mark.exists() else [], out

    def test_limit_stops_the_mac_start(self):
        code, started, out = self.start()
        self.assertEqual((code, started), (12, []), out)
        code, started, out = self.start(room=False, remote_exit=1)
        self.assertEqual((code, started), (12, ["remote"]), out)

    def test_remote_start_has_no_check(self):
        self.assertEqual(self.start(room=False)[:2], (0, ["remote"]))

    def test_exempt_repo_starts_on_the_mac(self):
        self.cfg["exempt_projects"] = ["own/first"]
        self.assertEqual(self.start(extra=["--repo", "Own/First"])[:2], (0, ["mac"]))
        self.assertEqual(self.start(extra=["--repo", "own/other"])[:2], (12, []))

    def test_heavy_tries_remote_first(self):
        self.rows(row(1))
        self.assertEqual(self.start(extra=["--heavy"])[:2], (0, ["remote"]))
        self.assertEqual(self.start(extra=["--heavy"], remote_exit=1)[:2], (0, ["remote", "mac"]))


if __name__ == "__main__":
    unittest.main()
