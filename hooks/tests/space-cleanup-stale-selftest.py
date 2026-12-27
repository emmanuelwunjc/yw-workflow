#!/usr/bin/env python3
"""Offline self-test of what a finished agent leaves behind: open shells, worktrees and child processes."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SC_DIR = ROOT / "skills" / "space-cleanup"
sys.path[:0] = [str(SC_DIR), str(ROOT / "orca" / "loop")]

import cleanup  # noqa: E402
import git_pr  # noqa: E402
import processes  # noqa: E402
import workspaces as ws  # noqa: E402

HOUR = 3600
# config.json wins over these. They let the tests fail with an assertion on code that has no such setting.
FALLBACK = {"finished_workspace_patterns": ["review-*", "loop-*"], "finished_remove_minutes": 30,
            "orphan_child_hours": 3, "orphan_child_names": ["node"], "scratch_folder_name": "scratchpad"}


def _config(**extra):
    return {**FALLBACK, **json.loads((SC_DIR / "config.json").read_text(encoding="utf-8")), **extra}


def _ms(minutes):
    return int((time.time() - minutes * 60) * 1000)


def _git(cwd, *args, **env):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                          capture_output=True, text=True, encoding="utf-8", env={**os.environ, **env}).stdout.strip()


class Trees(unittest.TestCase):
    """Real worktrees. Only the PR list is fake."""
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        cls.main, cls.count = cls.root / "main", 0
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(cls.root / "origin.git")], check=True)
        subprocess.run(["git", "clone", "-q", str(cls.root / "origin.git"), str(cls.main)], check=True,
                       capture_output=True)
        _git(cls.main, "checkout", "-q", "-B", "main")
        (cls.main / "tracked").write_text("x", encoding="utf-8")
        _git(cls.main, "add", ".")
        old = f"{int(time.time()) - 100 * HOUR} +0000"  # the file time rule reads the commit time too
        _git(cls.main, "commit", "-qm", "base", GIT_AUTHOR_DATE=old, GIT_COMMITTER_DATE=old)
        _git(cls.main, "push", "-q", "-u", "origin", "main")
        cls.cfg = _config(bots_dir=str(cls.root / "bots"))

    def tree(self, name="review-12", detached=False, commit=False, parent=""):
        type(self).count += 1
        path = self.root / (parent or f"t{self.count}") / name
        _git(self.main, "worktree", "add", "-q", *(["--detach"] if detached else ["-b", f"b{self.count}"]),
             str(path), "origin/main")
        if commit:
            _git(path, "commit", "-q", "--allow-empty", "-m", f"only here {self.count}")
        return path

    def row(self, path, minutes=31, live=1, state="done", **extra):
        at = _ms(minutes)
        agents = [{"state": state, "updatedAt": at, "stateStartedAt": at}] if state else []
        return {"worktreeId": f"r::{path}", "path": str(path), "workspaceKind": "git", "liveTerminalCount": live,
                "lastActivityAt": at, "createdAt": at, "agents": agents, **extra}

    def ask(self, rule, row, prs=(), terminals=()):
        rows = None if prs is None else list(prs)
        with mock.patch.object(ws, "prs", return_value=rows), mock.patch.object(git_pr, "prs", return_value=rows):
            return rule(row, {"worktrees": [row], "terminals": list(terminals)}, self.cfg)

    def pr(self, path, state, branch="other"):
        return {"number": 7, "state": state, "headRefName": branch, "headRefOid": _git(path, "rev-parse", "HEAD")}


class Close(Trees):
    def test_bare_shell(self):
        for detached in (False, True):
            row = self.row(self.tree(detached=detached), state=None)
            self.assertTrue(self.ask(ws.closable, row))
            self.assertTrue(self.ask(cleanup._closable_no_gh, row), "the precheck needs no gh call for this")

    def test_bare_shell_stays(self):
        path = self.tree()
        output = {"worktreeId": f"r::{path}", "lastOutputAt": _ms(0)}
        cases = {
            "quiet for 29 minutes": (self.row(path, 29, state=None), ()),
            "terminal output now": (self.row(path, state=None), [output]),
            "a commit only here": (self.row(self.tree(commit=True), state=None), ()),
            "main worktree": (self.row(path, state=None, isMainWorktree=True), ()),
            "bot home": (self.row(self.tree(parent="bots"), state=None), ()),
            "folder workspace": (self.row(path, state=None, workspaceKind="folder-workspace"), ()),
            "agent in work": (self.row(path, state="working"), ()),
            "another name": (self.row(self.tree("my-notes"), state=None), ()),
        }
        for name, (row, terminals) in cases.items():
            with self.subTest(name):
                self.assertFalse(self.ask(ws.closable, row, terminals=terminals))
                self.assertFalse(self.ask(cleanup._closable_no_gh, row, terminals=terminals))

    def test_detached_head_of_a_pr(self):
        path = self.tree(detached=True, commit=True)
        for state in ("OPEN", "CLOSED", "MERGED"):
            self.assertTrue(self.ask(ws.closable, self.row(path), [self.pr(path, state)]), state)

    def test_commit_only_here_stays(self):
        path, branch = self.tree(detached=True, commit=True), self.tree(commit=True)
        other = {**self.pr(path, "OPEN"), "headRefOid": "f" * 40}
        for name, where, prs in (("no PR has it", path, [other]), ("a PR with no head", path, [{"state": "OPEN"}]),
                                 ("gh failed", path, None), ("a branch", branch, [self.pr(branch, "OPEN")])):
            with self.subTest(name):
                self.assertFalse(self.ask(ws.closable, self.row(where), prs))
        with mock.patch.object(ws, "unpushed", return_value=None):
            for rule, live in ((ws.closable, 1), (ws.removable, 0)):
                self.assertFalse(self.ask(rule, self.row(path, live=live), [self.pr(path, "OPEN")]), "git failed")


class Finished(Trees):
    def removable(self, path, minutes, prs=(), **extra):
        return self.ask(ws.removable, self.row(path, minutes, **{"live": 0, **extra}), prs)

    def test_ages(self):
        review, notes = self.tree(), self.tree("my-notes")
        merged = [self.pr(notes, "MERGED", _git(notes, "symbolic-ref", "--short", "HEAD"))]
        for name, path, minutes, state, prs, want in (
            ("done agent", notes, 31, "done", (), True), ("done agent", notes, 29, "done", (), False),
            ("review folder", review, 31, None, (), True), ("review folder", review, 29, None, (), False),
            ("merged PR", notes, 31, None, merged, True), ("merged PR", notes, 29, None, merged, False),
            ("no agent and no PR", notes, 31, None, (), False), ("no agent and no PR", notes, 49 * 60, None, (), True),
        ):
            with self.subTest(name, minutes=minutes):
                self.assertEqual(self.removable(path, minutes, prs, state=state), want)
        for path, minutes, want in ((review, 31, True), (review, 29, False), (notes, 31, False), (notes, 49 * 60, True)):
            with self.subTest("file time", path=path.name, minutes=minutes):
                os.utime(path, (time.time() - minutes * 60,) * 2)
                self.assertEqual(self.removable(path, 0, state=None, lastActivityAt=None, createdAt=None), want)

    def test_a_shorter_remove_after_days_still_counts(self):
        with mock.patch.dict(self.cfg, remove_after_days=20 / 60 / 24):
            self.assertTrue(self.removable(self.tree("my-notes"), 21, state=None))
            self.assertFalse(self.removable(self.tree("my-notes"), 19, state=None))

    def test_finished_stays(self):
        path, changed, untracked = self.tree(), self.tree(), self.tree()
        (changed / "tracked").write_text("changed", encoding="utf-8")
        (untracked / "new").write_text("x", encoding="utf-8")
        branch = _git(path, "symbolic-ref", "--short", "HEAD")
        for name, where, prs, extra in (
            ("changed file", changed, (), {}), ("untracked file", untracked, (), {}),
            ("a commit only here", self.tree(commit=True), (), {}),
            ("a detached commit only here", self.tree(detached=True, commit=True), (), {}),
            ("open PR", path, [self.pr(path, "OPEN", branch)], {}), ("gh failed", path, None, {}),
            ("closed PR", path, [self.pr(path, "CLOSED", branch)], {}),
            ("live terminal", path, (), {"live": 1}), ("agent in work", path, (), {"state": "working"}),
            ("main worktree", path, (), {"isMainWorktree": True}), ("bot home", self.tree(parent="bots"), (), {}),
        ):
            with self.subTest(name):
                self.assertFalse(self.removable(where, 31, prs, **extra))


class Children(unittest.TestCase):
    """A fake process table. Process 50 is the child that the agent left behind."""
    def stops(self, cwd="/ws/a", ids=(None, "term_gone"), leases=None, more=None, workspace=None, cfg=None, **row):
        base = {"ppid": 1, "tty": "", "age": int(3.1 * HOUR), "lstart": "x", "comm": "node", "name": "node", "command": "node x"}
        procs = {50: {**base, **row}, **{pid: {**base, "name": "sh", **r} for pid, r in (more or {}).items()}}
        old = _ms(9 * 60)
        space = {"path": "/ws/a", "lastActivityAt": old, "agents": [{"state": "done", "updatedAt": old}], **(workspace or {})}
        with mock.patch.multiple(processes, table=lambda: procs, leases=lambda c: leases or {},
                                 orca_ids=lambda pid: ids, cwd_of=lambda pid: cwd):
            found = processes.orphans({"worktrees": [space], "terminals": [{"handle": "term_live"}]},
                                      _config(bots_dir="/bots", **(cfg or {})))
        return [(pid, path) for pid, _, path in found]

    def test_stops(self):
        for name in ("node", "bun", "esbuild", "vite", "python", "python3.12", "Python"):
            for cwd in ("/ws/a", "/tmp-x/scratchpad", "/tmp-x/scratchpad/site"):
                self.assertEqual(self.stops(cwd, name=name), [(50, cwd)], name)
        released = {"s1": ("released", None, _ms(9 * 60))}
        self.assertEqual(self.stops(ids=("s1", None), leases=released), [(50, "/ws/a")])
        self.assertEqual(self.stops(ppid=60, more={60: {"name": "orca-provider-exec"}}), [(50, "/ws/a")])

    def test_stays(self):
        old, working = _ms(9 * 60), {"agents": [{"state": "working"}]}
        released = {"ids": ("s1", None), "leases": {"s1": ("released", None, old)}}
        for name, case in {
            "2.9 hours old": {"age": int(2.9 * HOUR)}, "another name": {"name": "ruby"},
            "another parent": {"ppid": 60, "more": {60: {}}}, "a tty": {"tty": "ttys001"},
            "a tty on a child": {"more": {51: {"ppid": 50, "tty": "ttys001"}}}, "no Orca id": {"ids": (None, None)},
            "live terminal": {"ids": (None, "term_live")},
            "live chat": {"ids": ("s1", None), "leases": {"s1": ("live", 9, old)}},
            "unknown chat in a scratch folder": {"ids": ("s1", None), "cwd": "/tmp-x/scratchpad"},
            "no workspace": {"cwd": "/elsewhere"}, "unknown folder": {"cwd": None},
            "a part of the scratch name": {"cwd": "/tmp-x/my-scratchpad-2"},
            "scratch folder in a bot home": {"cwd": "/bots/b/scratchpad"},
            "bot home": {"workspace": {"botHome": True}}, "agent in work": {"workspace": working},
            "agent in work beside a released chat": {"workspace": working, **released},
            "turned off": {"cfg": {"orphan_child_hours": 0}},
        }.items():
            with self.subTest(name):
                self.assertEqual(self.stops(**case), [])

    def test_plugin_server_keeps_its_own_age(self):
        server = {"command": "node /x/.claude/plugins/y/server.js", "age": HOUR}
        self.assertEqual(self.stops(**server), [(50, "/ws/a")])
        self.assertEqual(self.stops(**server, cfg={"orphan_child_hours": 0}), [(50, "/ws/a")])


if __name__ == "__main__":
    unittest.main()
