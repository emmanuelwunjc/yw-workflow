#!/usr/bin/env python3
"""Offline self-tests for space-cleanup process and worktree guards."""
import json
import os
import signal
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SC_DIR = ROOT / "skills" / "space-cleanup"
sys.path.insert(0, str(SC_DIR))

import processes  # noqa: E402
import workspaces  # noqa: E402

OLD_MS = int((time.time() - 100 * 3600) * 1000)
RECENT_MS = int((time.time() - 300) * 1000)
LSTART = "Mon Jan  1 00:00:00 2024"
LSTART_NORM = "Mon Jan 1 00:00:00 2024"


def _cfg():
    return json.loads((SC_DIR / "config.json").read_text(encoding="utf-8"))


def _snap(ws_path="/ws/proj", state="done", sid="s1"):
    agents = [{"orcaSessionId": sid, "state": state}] if state is not None else []
    return {
        "worktrees": [{"worktreeId": "r::1", "path": ws_path, "agents": agents}],
        "terminals": [],
    }


def _fake_ps(rows):
    def _run(args, cwd=None):
        if args[:2] == ["ps", "-axo"]:
            if "comm=" in args[2]:
                fmt = args[2]
                return "\n".join(
                    f"{pid} {r['ppid']} {r.get('tty', '??')} {r.get('etime', '10:00:00')} "
                    + (f"{r.get('lstart', LSTART)} " if "lstart=" in fmt else "")
                    + r["comm"]
                    for pid, r in rows.items()
                )
            return "\n".join(f"{pid} {r.get('cmd', r['comm'])}" for pid, r in rows.items())
        if args[:2] == ["ps", "eww"]:
            return rows.get(int(args[-1]), {}).get("env", "")
        if args[:2] == ["lsof", "-a"]:
            return f"p{args[3]}\nn{rows.get(int(args[3]), {}).get('cwd', '/ws/proj')}"
        return None
    return _run


class ProcessGuardTests(unittest.TestCase):
    def test_orphan_idle_hours_floor(self):
        cfg = _cfg()
        young_proc = {101: {"ppid": 1, "etime": "05:00", "comm": "claude", "env": "ORCA_AGENT_SESSION_ID=s1"}}
        old_proc = {101: {"ppid": 1, "etime": "10:00:00", "comm": "claude", "env": "ORCA_AGENT_SESSION_ID=s1"}}
        with mock.patch.object(processes.os, "getpid", return_value=99999):
            with mock.patch.object(processes, "run", side_effect=_fake_ps(young_proc)), \
                 mock.patch.object(processes, "leases", return_value={"s1": ("released", None, OLD_MS)}):
                self.assertEqual(processes.orphans(_snap(), cfg), [])
            with mock.patch.object(processes, "run", side_effect=_fake_ps(old_proc)), \
                 mock.patch.object(processes, "leases", return_value={"s1": ("released", None, RECENT_MS)}):
                self.assertEqual(processes.orphans(_snap(), cfg), [])
            with mock.patch.object(processes, "run", side_effect=_fake_ps(old_proc)), \
                 mock.patch.object(processes, "leases", return_value={"s1": ("released", None, OLD_MS)}):
                self.assertEqual(len(processes.orphans(_snap(), cfg)), 1)

    def test_agent_not_done_skips_orphan(self):
        cfg = _cfg()
        rows = {101: {"ppid": 1, "etime": "10:00:00", "comm": "claude", "env": "ORCA_AGENT_SESSION_ID=s1"}}
        with mock.patch.object(processes.os, "getpid", return_value=99999), \
             mock.patch.object(processes, "run", side_effect=_fake_ps(rows)), \
             mock.patch.object(processes, "leases", return_value={"s1": ("released", None, OLD_MS)}):
            self.assertEqual(processes.orphans(_snap(state="working"), cfg), [])
            self.assertEqual(len(processes.orphans(_snap(state="done"), cfg)), 1)

    def test_ancestor_lease_holds_orphan(self):
        cfg = _cfg()
        rows = {
            100: {"ppid": 1, "etime": "10:00:00", "comm": "zsh"},
            101: {"ppid": 100, "etime": "10:00:00", "comm": "orca-provider-exec"},
            102: {"ppid": 101, "etime": "10:00:00", "comm": "claude", "env": "ORCA_AGENT_SESSION_ID=s1"},
        }
        held = {"s1": ("released", None, OLD_MS), "s-anc": ("live", 100, OLD_MS)}
        with mock.patch.object(processes.os, "getpid", return_value=99999), \
             mock.patch.object(processes, "run", side_effect=_fake_ps(rows)), \
             mock.patch.object(processes, "leases", return_value=held):
            self.assertEqual(processes.orphans(_snap(), cfg), [])

    def test_pid_reuse_identity_mismatch_skips_and_match_stops(self):
        cfg = {**_cfg(), "kill_grace_seconds": 0}
        captured = [(42, (LSTART_NORM, "claude"))]
        for ps_out in (f"Ss Tue Jan  2 00:00:00 2024 claude", f"Ss {LSTART} python"):
            kills = []
            with mock.patch.object(processes, "run", return_value=ps_out), \
                 mock.patch.object(processes.os, "kill", side_effect=lambda p, s: kills.append((p, s))):
                self.assertEqual(processes.stop(captured, cfg), ("TERM", []))
                self.assertEqual(kills, [])
        alive, kills = [True], []

        def _ps_match(args, cwd=None):
            return f"Ss {LSTART} claude" if alive[0] else ""

        def _kill(pid, sig):
            kills.append((pid, sig))
            alive[0] = False

        with mock.patch.object(processes, "run", side_effect=_ps_match), \
             mock.patch.object(processes.os, "kill", side_effect=_kill):
            self.assertEqual(processes.stop(captured, cfg), ("TERM", []))
            self.assertEqual(kills, [(42, signal.SIGTERM)])

    def test_agy_orphan_detection(self):
        cfg = _cfg()
        rows = {201: {"ppid": 1, "etime": "10:00:00", "comm": "/usr/local/bin/agy", "env": "ORCA_AGENT_SESSION_ID=s1"}}
        with mock.patch.object(processes.os, "getpid", return_value=99999), \
             mock.patch.object(processes, "run", side_effect=_fake_ps(rows)), \
             mock.patch.object(processes, "leases", return_value={"s1": ("released", None, OLD_MS)}):
            found = processes.orphans(_snap(), cfg)
        self.assertEqual(len(found), 1)
        pid, tree, path = found[0]
        self.assertEqual((pid, path), (201, "/ws/proj"))
        self.assertEqual(dict(tree)[201], (LSTART_NORM, "/usr/local/bin/agy"))

    def test_backwards_compatible_stop_plain_pids(self):
        cfg = {**_cfg(), "kill_grace_seconds": 0}
        alive, kills = [True], []

        def _ps(args, cwd=None):
            return f"Ss {LSTART} claude" if alive[0] else ""

        def _kill(pid, sig):
            kills.append((pid, sig))
            alive[0] = False

        with mock.patch.object(processes, "run", side_effect=_ps), \
             mock.patch.object(processes.os, "kill", side_effect=_kill):
            self.assertEqual(processes.stop([5], cfg), ("TERM", []))
        self.assertEqual(kills, [(5, signal.SIGTERM)])

    def test_macos_ps_comm_with_spaces(self):
        comm = "/Applications/Antigravity.app/Contents/MacOS/Antigravity Helper (Renderer)"
        axo_out = f"  412     1 ??         02:00:00 Mon Dec  5 10:00:00 2026 {comm}"
        id_out = f"Ss   Mon Dec  5 10:00:00 2026 {comm}"

        def _ps(args, cwd=None):
            if args[:2] == ["ps", "-axo"]:
                return axo_out if "comm=" in args[2] else f"412 {comm}"
            if args[:2] == ["ps", "-o"]:
                return id_out
            return None

        with mock.patch.object(processes, "run", side_effect=_ps):
            procs = processes.table()
            ident = processes.identity(412)
        self.assertEqual(procs[412]["lstart"], "Mon Dec 5 10:00:00 2026")
        self.assertEqual(procs[412]["comm"], comm)
        self.assertEqual(procs[412]["name"], "Antigravity Helper (Renderer)")
        self.assertEqual(ident, (procs[412]["lstart"], procs[412]["comm"]))


class WorkspaceGuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws_dir = self.root / "wt"
        self.ws_dir.mkdir()
        self.cfg = {**_cfg(), "bots_dir": str(self.root / "bots")}

    def _removable(self, branch, upstream, pr_rows, linked=None):
        def _git(path, *args):
            if args == ("symbolic-ref", "-q", "--short", "HEAD"):
                return branch
            if args == ("rev-parse", "--abbrev-ref", "@{u}"):
                return upstream
            if args == ("symbolic-ref", "-q", "refs/remotes/origin/HEAD"):
                return "refs/remotes/origin/main"
            if args == ("rev-parse", "--verify", "-q", "refs/remotes/origin/main"):
                return "abc123"
            return None

        w = {
            "worktreeId": "r::wt",
            "path": str(self.ws_dir),
            "workspaceKind": "git",
            "isMainWorktree": False,
            "liveTerminalCount": 0,
            "lastActivityAt": OLD_MS,
            "agents": [{"state": "done", "updatedAt": OLD_MS, "stateStartedAt": OLD_MS}],
        }
        if linked is not None:
            w["linkedPR"] = {"number": linked}
        with mock.patch.object(workspaces, "git", side_effect=_git), \
             mock.patch.object(workspaces, "clean", return_value=True), \
             mock.patch.object(workspaces, "unpushed", return_value=0), \
             mock.patch.object(workspaces, "prs", return_value=pr_rows):
            return workspaces.removable(w, {"worktrees": [w], "terminals": []}, self.cfg)

    def test_default_branch_discard(self):
        prs = [{"number": 10, "state": "OPEN", "headRefName": "main", "headRefOid": "x"}]
        self.assertTrue(self._removable("main", "origin/main", prs))

    def test_open_pr_blocks_when_merged_in_same_states_list(self):
        prs = [
            {"number": 1, "state": "MERGED", "headRefName": "feat/reopened", "headRefOid": "x"},
            {"number": 2, "state": "OPEN", "headRefName": "feat/reopened", "headRefOid": "y"},
        ]
        self.assertFalse(self._removable("feat/reopened", "origin/feat/reopened", prs))

    def test_linked_pr_number_match(self):
        prs = [{"number": 77, "state": "OPEN", "headRefName": "different-name", "headRefOid": "x"}]
        self.assertFalse(self._removable("local-branch", None, prs, linked=77))

    def test_fork_pr_carrying_default_branch_name(self):
        prs = [{"number": 42, "state": "OPEN", "headRefName": "main", "headRefOid": "z"}]
        self.assertTrue(self._removable("feat/clean", "origin/main", prs))


if __name__ == "__main__":
    unittest.main()
