#!/usr/bin/env python3
"""Offline TDD self-test for space-cleanup PR 2: git_pr, symlinks, caches, locks, and mtime fallback."""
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

OLD_SEC = int(time.time()) - 100 * 3600
OLD_MS = OLD_SEC * 1000


def _git(cwd, *args, env=None):
    subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True, capture_output=True, env={**os.environ, **(env or {})},
    )


def _sha(cwd, ref="HEAD"):
    return subprocess.check_output(["git", "-C", str(cwd), "rev-parse", ref], text=True).strip()


def _exec(args, cwd=None):
    out = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return out.stdout if out.returncode == 0 else None


class SpaceCleanupWorktreeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.origin, self.main = self.root / "origin.git", self.root / "main"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.main)], check=True, capture_output=True)
        _git(self.main, "checkout", "-q", "-B", "main")
        (self.main / ".gitignore").write_text(
            ".venv/\nsite/.next/\nsite/tsconfig.tsbuildinfo\nsite/next-env.d.ts\n"
            ".quarto/\n_output/\n.vale/\nweb/dist/\n.wrangler/\n*.pyc\nsecret.env\n",
            encoding="utf-8",
        )
        (self.main / "tracked.txt").write_text("base\n", encoding="utf-8")
        _git(self.main, "add", ".")
        old_env = {"GIT_AUTHOR_DATE": f"{OLD_SEC} +0000", "GIT_COMMITTER_DATE": f"{OLD_SEC} +0000"}
        _git(self.main, "commit", "-qm", "init", env=old_env)
        _git(self.main, "push", "-q", "-u", "origin", "main")
        self.cfg = json.loads((SC_DIR / "config.json").read_text(encoding="utf-8"))
        self.cfg.update(state_dir=str(self.root / "state"), bots_dir=str(self.root / "bots"))

    def _wt(self, name, branch=None):
        wt = self.root / name
        _git(self.main, "worktree", "add", "-q", "-b", branch or name, str(wt), "origin/main")
        return wt

    def _ws(self, path, created=OLD_MS, activity=OLD_MS):
        return {
            "worktreeId": f"r::{path}", "path": str(path), "hostId": "local",
            "workspaceKind": "git", "liveTerminalCount": 0, "lastActivityAt": activity,
            "createdAt": created,
            "agents": [{"state": "done", "address": "term_x", "updatedAt": activity, "stateStartedAt": activity}],
        }

    def test_unpushed_rest_merged_at_and_two_parent_merge(self):
        import git_pr

        local_wt = self._wt("local_wt")
        (local_wt / "f.txt").write_text("x\n", encoding="utf-8")
        _git(local_wt, "add", ".")
        _git(local_wt, "commit", "-qm", "local")
        api_calls = []

        def no_rest(args, cwd=None):
            if args[:2] == ["gh", "api"]:
                api_calls.append(args)
            return "[]" if args[:2] in (["gh", "pr"], ["gh", "api"]) else _exec(args, cwd=cwd)

        with patch("git_pr.run", side_effect=no_rest):
            self.assertEqual(git_pr.unpushed(str(local_wt), self.cfg), 1)
            self.assertEqual(api_calls, [])

        gh_wt = self._wt("gh_wt")
        _git(gh_wt, "remote", "set-url", "origin", "https://github.com/octocat/demo-one.git")
        (gh_wt / "a.txt").write_text("a\n", encoding="utf-8")
        _git(gh_wt, "add", ".")
        _git(gh_wt, "commit", "-qm", "review-round-1")
        round1 = _sha(gh_wt)

        def fake_gh(args, cwd=None):
            if args[:2] == ["gh", "pr"]:
                return "[]"
            if args[:2] == ["gh", "api"]:
                if round1 in args[2]:
                    return json.dumps([{"number": 11, "state": "closed", "merged_at": "2026-12-01T00:00:00Z"}])
                return json.dumps([{"number": 12, "state": "MERGED", "merged_at": None}])
            return _exec(args, cwd=cwd)

        with patch("git_pr.run", side_effect=fake_gh):
            self.assertEqual(git_pr.unpushed(str(gh_wt), self.cfg), 0)

        unmerged_wt = self._wt("unmerged_wt")
        _git(unmerged_wt, "remote", "set-url", "origin", "https://github.com/octocat/demo-two.git")
        (unmerged_wt / "b.txt").write_text("b\n", encoding="utf-8")
        _git(unmerged_wt, "add", ".")
        _git(unmerged_wt, "commit", "-qm", "closed-only")
        with patch("git_pr.run", side_effect=fake_gh):
            self.assertEqual(git_pr.unpushed(str(unmerged_wt), self.cfg), 1)

        merge_ok = self._wt("merge_ok")
        _git(merge_ok, "remote", "set-url", "origin", "https://github.com/octocat/demo-three.git")
        _git(merge_ok, "merge", "--no-ff", "-qm", "merge round1", round1)
        with patch("git_pr.run", side_effect=fake_gh):
            self.assertEqual(git_pr.unpushed(str(merge_ok), self.cfg), 0)
            (merge_ok / "extra.txt").write_text("extra\n", encoding="utf-8")
            _git(merge_ok, "add", "extra.txt")
            _git(merge_ok, "commit", "--amend", "--no-edit")
            self.assertEqual(git_pr.unpushed(str(merge_ok), self.cfg), 2)

    def test_paths_with_spaces(self):
        import git_pr

        wt = self._wt("space_wt")
        (wt / "file with spaces.pyc").write_text("x", encoding="utf-8")
        self.assertTrue(git_pr.clean(str(wt), self.cfg))
        (wt / "notes with spaces.txt").write_text("keep", encoding="utf-8")
        self.assertFalse(git_pr.clean(str(wt), self.cfg))

    def test_setup_symlinks(self):
        import git_pr

        wt = self._wt("sym_wt")
        (self.main / ".venv").mkdir()
        sibling = self.root / "main-sibling"
        sibling.mkdir()
        (sibling / ".venv").mkdir()
        try:
            os.symlink(self.main / ".venv", wt / ".venv")
        except OSError as exc:
            if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
                self.skipTest("symlink privilege unavailable on Windows")
            raise
        self.assertTrue(git_pr.clean(str(wt), self.cfg))
        for name, target in (
            ("unignored_link", self.main / "tracked.txt"),
            ("sibling_link", sibling / ".venv"),
            ("broken_link", self.main / "missing-target"),
            ("root_link", self.main),
        ):
            link = wt / name
            os.symlink(target, link)
            self.assertFalse(git_pr.clean(str(wt), self.cfg), name)
            link.unlink()

    def test_disposable_caches_stale_lock_and_remove_without_force(self):
        import cleanup
        import git_pr

        wt = self._wt("purge_wt")
        for rel in (
            "site/.next/cache/chunk.js", "site/tsconfig.tsbuildinfo", "site/next-env.d.ts",
            ".quarto/idx", "_output/doc.html", ".vale/styles", "web/dist/app.js", ".wrangler/state",
        ):
            p = wt / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("cache", encoding="utf-8")
        self.assertTrue(git_pr.clean(str(wt), self.cfg))
        self.assertFalse(git_pr.is_disposable_ignored("other/site/.next", self.cfg["disposable_ignored"]))

        # Guard: purge_disposable never removes unverified untracked/non-disposable entries.
        safe_wt = self._wt("safe_wt")
        (safe_wt / "secret.env").write_text("keep", encoding="utf-8")
        (safe_wt / "site" / ".next").mkdir(parents=True)
        (safe_wt / "site" / ".next" / "c").write_text("drop", encoding="utf-8")
        git_pr.purge_disposable(str(safe_wt), self.cfg)
        self.assertTrue((safe_wt / "secret.env").exists())
        self.assertFalse((safe_wt / "site" / ".next").exists())

        _git(self.main, "worktree", "lock", str(wt))
        rm_calls = []

        def fake_orca(*args, **_kw):
            if args[:2] == ("worktree", "rm"):
                rm_calls.append(args)
                self.assertNotIn("--force", args)
                subprocess.run(["git", "-C", str(self.main), "worktree", "remove", str(wt)], check=True)
            return {}

        snap = {"worktrees": [self._ws(wt)], "terminals": []}
        work = cleanup.Run(self.cfg, apply=True)
        with patch("cleanup.snapshot", return_value=snap), \
             patch("cleanup.orca", side_effect=fake_orca), \
             patch("git_pr.run", side_effect=lambda a, cwd=None: "[]" if a[:2] == ["gh", "pr"] else _exec(a, cwd=cwd)):
            work.remove(snap)
        self.assertEqual((len(rm_calls), work.failed, wt.exists()), (1, 0, False))

    def test_fs_mtime_fallback_scoped_to_removable(self):
        import workspaces as ws

        wt = self._wt("nested_wt")
        os.utime(wt, (OLD_SEC, OLD_SEC))
        row = self._ws(wt, created=None, activity=None)
        snap = {"worktrees": [row], "terminals": []}
        self.assertIsNone(ws.quiet_hours(row, snap))

        with patch("workspaces.prs", return_value=[]), patch("git_pr.prs", return_value=[]):
            self.assertTrue(ws.removable(row, snap, self.cfg))
            (wt / "dirty.txt").write_text("x", encoding="utf-8")
            self.assertFalse(ws.removable(row, snap, self.cfg))
            (wt / "dirty.txt").unlink()
            os.utime(wt, (OLD_SEC, OLD_SEC))
            closed = [{"number": 9, "state": "CLOSED", "headRefName": "nested_wt", "headRefOid": "x"}]
            with patch("workspaces.prs", return_value=closed), patch("git_pr.prs", return_value=closed):
                self.assertFalse(ws.removable(row, snap, self.cfg))
            now = int(time.time())
            os.utime(wt, (now, now))
            self.assertFalse(ws.removable(row, snap, self.cfg))
            os.utime(wt, (OLD_SEC, OLD_SEC))
            _git(wt, "commit", "--allow-empty", "-qm", "recent")
            _git(wt, "push", "-q", "-u", "origin", "nested_wt")
            os.utime(wt, (OLD_SEC, OLD_SEC))
            self.assertFalse(ws.removable(row, snap, self.cfg))


if __name__ == "__main__":
    unittest.main()
