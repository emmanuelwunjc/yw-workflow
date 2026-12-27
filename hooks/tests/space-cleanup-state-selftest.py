#!/usr/bin/env python3
"""Offline TDD self-test for space-cleanup state_io, single-snapshot, report, and precheck."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SC_DIR = ROOT / "skills" / "space-cleanup"
sys.path[:0] = [str(SC_DIR), str(ROOT / "orca" / "loop")]

OLD_MS = int((time.time() - 100 * 3600) * 1000)


def _git(cwd, *args):
    subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
    )


def _ws(path, live=1, state="done", kind="git"):
    row = {
        "worktreeId": f"r::{path}",
        "path": str(path),
        "hostId": "local",
        "workspaceKind": kind,
        "liveTerminalCount": live,
        "lastActivityAt": OLD_MS,
        "createdAt": OLD_MS,
        "agents": [],
    }
    if state:
        row["agents"] = [{
            "state": state,
            "address": f"term_{Path(path).name}",
            "updatedAt": OLD_MS,
            "stateStartedAt": OLD_MS,
        }]
    return row


class SpaceCleanupStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.state = self.root / "state"
        self.state.mkdir()
        self.cfg = json.loads((SC_DIR / "config.json").read_text(encoding="utf-8"))
        self.cfg.update(
            state_dir=str(self.state),
            bots_dir=str(self.root / "bots"),
            orca_data_dir=str(self.root / "data"),
            storm_load_per_core=0,  # a busy test computer must not change the exit codes
            storm_tree_processes=0,
        )

    def test_state_io_corrupt_json_and_bad_timestamps(self):
        import state_io

        record = self.state / "failed_removes.json"
        for raw in ("[]", '"bad"', "null", "42", "{broken"):
            record.write_text(raw, encoding="utf-8")
            self.assertEqual(state_io.load_failed_removes(self.state, 24), {})

        dirs = [self.root / f"d_{i}" for i in range(3)]
        for d in dirs:
            d.mkdir()
        now = time.time()
        record.write_text(
            json.dumps({str(dirs[0]): "bad", str(dirs[1]): True, str(dirs[2]): now}),
            encoding="utf-8",
        )
        self.assertEqual(state_io.load_failed_removes(self.state, 24, now=now), {str(dirs[2]): now})

    def test_state_io_dead_path_and_expiry_pruning(self):
        import state_io

        live, expired, dead = self.root / "live", self.root / "expired", self.root / "dead"
        live.mkdir()
        expired.mkdir()
        now = time.time()
        record = self.state / "failed_removes.json"
        record.write_text(
            json.dumps({str(dead): now, str(expired): now - 30 * 3600, str(live): now - 60}),
            encoding="utf-8",
        )
        self.assertEqual(state_io.load_failed_removes(self.state, 24, now=now), {str(live): now - 60})
        ok, err = state_io.prune_failed_removes_file(self.state, 24, now=now)
        self.assertTrue(ok, err)
        self.assertEqual(json.loads(record.read_text(encoding="utf-8")), {str(live): now - 60})

    def test_state_io_atomic_write_and_oserror_resilience(self):
        import cleanup
        import state_io

        target = self.state / "failed_removes.json"
        live = self.root / "ws_fail"
        live.mkdir()
        replaces = []
        real_replace = os.replace

        def spy_replace(src, dst):
            replaces.append((Path(src).parent, Path(dst)))
            return real_replace(src, dst)

        with patch("state_io.os.replace", side_effect=spy_replace):
            ok, err = state_io.save_failed_removes(self.state, {str(live): 123.0})
        self.assertEqual((ok, err), (True, ""))
        self.assertEqual(replaces, [(self.state, target)])
        self.assertEqual([p.name for p in self.state.iterdir()], ["failed_removes.json"])

        with patch("state_io.os.replace", side_effect=OSError("disk full")):
            ok, err = state_io.save_failed_removes(self.state, {str(live): 999.0})
        self.assertFalse(ok)
        self.assertIn("disk full", err)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {str(live): 123.0})
        self.assertEqual([p.name for p in self.state.iterdir()], ["failed_removes.json"])

        work = cleanup.Run(self.cfg, apply=True)
        snap = {"worktrees": [_ws(live, live=0)], "terminals": []}
        with patch("cleanup.ws.removable", return_value=True), \
             patch("cleanup.snapshot", return_value=snap), \
             patch("cleanup.orca", return_value=None), \
             patch("state_io.os.replace", side_effect=OSError("read-only")):
            work.remove(snap)
        self.assertGreaterEqual(work.failed, 1)
        self.assertIn("\tfailed\t", (self.state / "ledger.tsv").read_text(encoding="utf-8"))

    def test_single_snapshot_in_dry_run_and_precheck(self):
        import cleanup

        calls = []

        def fake_orca(*args, **_kw):
            calls.append(args)
            if args[:2] == ("worktree", "ps"):
                return {"worktrees": [], "truncated": False}
            if args[:2] == ("terminal", "list"):
                return {"terminals": [], "truncated": False}
            if args[:2] == ("automations", "list"):
                return {"automations": [], "orphanCount": 0}
            return {}

        with patch("cleanup.config", return_value=self.cfg), \
             patch("cleanup.orca", side_effect=fake_orca), \
             patch("cleanup.memory_pressure", return_value=False), \
             patch("cleanup.processes.orphans", return_value=[]):
            self.assertEqual(cleanup.main([]), 0)
            self.assertEqual(len([c for c in calls if c[:2] == ("worktree", "ps")]), 1, calls)
            self.assertEqual(len([c for c in calls if c[:2] == ("terminal", "list")]), 1, calls)

            calls.clear()
            self.assertEqual(cleanup.main(["--precheck"]), 1)
            self.assertEqual(len([c for c in calls if c[:2] == ("worktree", "ps")]), 1, calls)
            self.assertEqual(len([c for c in calls if c[:2] == ("terminal", "list")]), 1, calls)

    def test_report_automations_list_without_limit_and_truncated_flag(self):
        import cleanup

        noisy = {"enabled": True, "rrule": "* * * * *", "name": "nightly", "bot": {"runsIn": "new"}}
        seen_args = []

        def run_report(payload):
            seen_args.clear()
            work = cleanup.Run(self.cfg, apply=False)
            with patch("cleanup.orca", side_effect=lambda *a, **_k: seen_args.append(a) or payload):
                work.report()
            return work

        w1 = run_report({"automations": [noisy], "orphanCount": 2})
        self.assertEqual(seen_args, [("automations", "list")])
        self.assertEqual((w1.failed, w1.counts.get("report")), (0, 1))
        w2 = run_report({"automations": [noisy], "orphanCount": 0, "truncated": False})
        self.assertEqual((w2.failed, w2.counts.get("report")), (0, 1))
        w3 = run_report({"automations": [noisy], "truncated": True})
        self.assertEqual(w3.failed, 1)

    def test_precheck_zero_gh_fast_path_and_report_gauge_invariant(self):
        import cleanup

        origin, main_wt = self.root / "origin.git", self.root / "main"
        unpushed_wt, pushed_wt = self.root / "unpushed", self.root / "pushed"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(origin), str(main_wt)], check=True, capture_output=True)
        _git(main_wt, "checkout", "-q", "-B", "main")
        (main_wt / "README").write_text("hi\n", encoding="utf-8")
        _git(main_wt, "add", ".")
        _git(main_wt, "commit", "-qm", "init")
        _git(main_wt, "push", "-q", "-u", "origin", "main")

        for name, wt, push in (("unpushed", unpushed_wt, False), ("pushed", pushed_wt, True)):
            _git(main_wt, "worktree", "add", "-q", "-b", name, str(wt), "origin/main")
            (wt / "f").write_text("x\n", encoding="utf-8")
            _git(wt, "add", ".")
            _git(wt, "commit", "-qm", name)
            if push:
                _git(wt, "push", "-q", "-u", "origin", name)

        gh_calls, real_run = [], cleanup.ws.run

        def spy_run(args, cwd=None):
            if args and args[0] == "gh":
                gh_calls.append(args)
            return real_run(args, cwd=cwd)

        cases = [
            [_ws(unpushed_wt), _ws(self.root / "stuck", state="working")],
            [_ws(unpushed_wt), _ws(self.root / "folder", kind="folder-workspace")],
            [_ws(unpushed_wt), _ws(pushed_wt)],
        ]
        for worktrees in cases:
            gh_calls.clear()
            snap = {"worktrees": worktrees, "terminals": []}
            with patch("cleanup.snapshot", return_value=snap), \
                 patch("cleanup.memory_pressure", return_value=False), \
                 patch("cleanup.processes.orphans", return_value=[]), \
                 patch("cleanup.ws.run", side_effect=spy_run):
                self.assertEqual(cleanup.precheck(self.cfg), 0)
                self.assertEqual(gh_calls, [])

        gh_calls.clear()
        with patch("cleanup.snapshot", return_value={"worktrees": [_ws(unpushed_wt)], "terminals": []}), \
             patch("cleanup.memory_pressure", return_value=False), \
             patch("cleanup.processes.orphans", return_value=[(101, [101], str(unpushed_wt))]), \
             patch("cleanup.ws.run", side_effect=spy_run):
            self.assertEqual(cleanup.precheck(self.cfg), 0)
            self.assertEqual(gh_calls, [])

        with patch("cleanup.snapshot", return_value={"worktrees": [], "terminals": []}), \
             patch("cleanup.memory_pressure", return_value=True), \
             patch("cleanup.processes.orphans", return_value=[]):
            self.assertEqual(cleanup.precheck(self.cfg), 1)


if __name__ == "__main__":
    unittest.main()
