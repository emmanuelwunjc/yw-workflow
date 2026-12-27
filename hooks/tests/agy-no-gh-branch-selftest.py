#!/usr/bin/env python3
"""Self-test for branch name checks: safe_ref in orca/loop/branch_name.py and its use in agy/no_gh_launch.py."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parents[1]
LAUNCHER = ROOT / "agy" / "no_gh_launch.py"
sys.path.insert(0, str(ROOT / "agy"))
sys.path.insert(0, str(TESTS_DIR))
import agy_no_gh_testkit as kit  # noqa: E402
import no_gh_launch  # noqa: E402

spec = importlib.util.spec_from_file_location("branch_name", ROOT / "orca" / "loop" / "branch_name.py")
branch_name = importlib.util.module_from_spec(spec)
spec.loader.exec_module(branch_name)

BRANCH = "feat/42-demo"


class SafeRefTests(unittest.TestCase):
    def test_accepts_normal_and_old_names(self):
        for name in ("feat/7-add-new-thing", "ticket-7", "dependabot/npm_and_yarn/x-1.2.3"):
            with self.subTest(name=name):
                self.assertEqual(branch_name.safe_ref(name), name)

    def test_refuses_one_name_per_rule(self):
        for rule, name in (
            ("empty", ""), ("first character", "-x"), ("first character", "/x"),
            ("space", "feat/a b"), ("shell character", "feat/a;id"), ("shell character", "feat/$(id)"),
            ("refspec", "a:b"), ("last newline", "feat/a\n"), ("non-ASCII", "feat/\u00e9"),
            ("git check-ref-format", "feat/a..b"), ("git check-ref-format", "feat/a.lock"),
        ):
            with self.subTest(rule=rule, name=name), self.assertRaises(RuntimeError):
                branch_name.safe_ref(name)

    def test_ticket_option_takes_a_positive_whole_number_only(self):
        for ticket, code in (("7", 0), ("#7", 0), ("0", 2), ("07", 2), ("##7", 2), ("7/../x", 2), ("x", 2)):
            with self.subTest(ticket=ticket):
                proc = subprocess.run(
                    [sys.executable, "-I", branch_name.__file__, "--title", "Add new thing", f"--ticket={ticket}"],
                    capture_output=True, encoding="utf-8", errors="replace",
                )
                self.assertEqual(proc.returncode, code, proc.stderr)


class LaunchRefTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        origin, self.main_wt, self.fix = self.root / "origin.git", self.root / "main", self.root / "fix"
        self.fix.mkdir()
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(origin), str(self.main_wt)], check=True, capture_output=True)
        kit.git(self.main_wt, "commit", "--allow-empty", "-qm", "base")
        kit.git(self.main_wt, "push", "-q", "-u", "origin", "HEAD:main", f"HEAD:{BRANCH}")
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        kit.write_fake_orca(bin_dir)
        env = mock.patch.dict(os.environ, {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "FIX": str(self.fix), "MAIN_WT": str(self.main_wt),
        })
        env.start()
        self.addCleanup(env.stop)
        self.marker = self.root / "marker"
        self.bad = f"--upload-pack=touch {self.marker};"

    def _launch(self, **kw):
        args = {"repo": "id:r1", "name": "wt", "branch": "chore/unused", "model": "m",
                "checkout_branch": BRANCH, "base_branch": "main", **kw}
        return no_gh_launch.launch_worktree_terminal(**args)

    def _orca_log(self):
        log = self.fix / "orca.log"
        return log.read_text(encoding="utf-8") if log.exists() else ""

    def test_refused_names_make_no_worktree_and_run_nothing(self):
        for kw in ({"checkout_branch": self.bad}, {"base_branch": self.bad},
                   {"checkout_branch": "", "branch": self.bad}, {"checkout_branch": "", "branch": ""}):
            with self.subTest(**kw):
                with self.assertRaises(no_gh_launch.LaunchError):
                    self._launch(**kw)
                self.assertFalse(self.marker.exists(), "the branch name ran a command")
                self.assertNotIn("worktree create", self._orca_log())

    def test_isolated_run_from_another_folder_refuses_the_name(self):
        proc = subprocess.run(
            [sys.executable, "-I", str(LAUNCHER), "--repo", "id:r1", "--name", "wt", "--branch", "chore/unused",
             "--model", "m", f"--checkout-branch={self.bad}", "--base-branch", "main"],
            cwd=self.root, capture_output=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("branch name", proc.stderr)
        self.assertNotIn("worktree create", self._orca_log())

    def test_refused_scratch_name_removes_the_worktree(self):
        real = no_gh_launch._orca_json

        def bad_scratch(cmd, what, **kw):
            res = real(cmd, what, **kw)
            if what == "orca worktree create":
                res["worktree"]["branch"] = "refs/heads/--bad"
            return res

        with mock.patch.object(no_gh_launch, "_orca_json", side_effect=bad_scratch):
            with self.assertRaisesRegex(no_gh_launch.LaunchError, "branch name"):
                self._launch()
        self.assertFalse((self.root / "wts" / "wt").exists())

    def test_git_commands_end_their_options_before_a_name(self):
        holder = self.root / "wts" / "holder"
        holder.parent.mkdir()
        kit.git(self.main_wt, "fetch", "-q", "origin")
        kit.git(self.main_wt, "worktree", "add", "-q", "--track", "-b", BRANCH, str(holder), f"origin/{BRANCH}")
        (self.fix / "ps.json").write_text(json.dumps([
            {"path": str(holder), "isMainWorktree": False, "liveTerminalCount": 0, "agents": []},
        ]), encoding="utf-8")
        real, calls, fail_switch = no_gh_launch._run, [], [True]

        def record(cmd, *args, **kw):
            if cmd[0] == "git":
                calls.append(cmd[3:])
                if cmd[3:5] == ["switch", "-C"] and fail_switch[0]:
                    return subprocess.CompletedProcess(cmd, 1, "", "simulated failure")
            return real(cmd, *args, **kw)

        with mock.patch.object(no_gh_launch, "_run", side_effect=record):
            with self.assertRaises(no_gh_launch.LaunchError):
                self._launch()
            self.assertIn(["switch", "--", BRANCH], calls)
            fail_switch[0] = False
            self._launch(name="wt2")
        self.assertEqual(kit.git(holder, "status", "--porcelain").stdout, "")
        self.assertIn(["fetch", "--", "origin", BRANCH], calls)
        self.assertIn(["fetch", "--", "origin", "main"], calls)
        deletes = [c for c in calls if c[:2] == ["branch", "-D"]]
        self.assertEqual([c[2] for c in deletes], ["--", "--"], deletes)
        left = kit.git(self.main_wt, "branch", "--format=%(refname:short)").stdout
        self.assertNotIn("no-gh-scratch", left)


if __name__ == "__main__":
    unittest.main()
