#!/usr/bin/env python3
"""Self-test for session-only workspace trust (--settings) in agy/no_gh_launch.py."""
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parents[1]
sys.path.insert(0, str(ROOT / "agy"))
sys.path.insert(0, str(TESTS_DIR))
import agy_no_gh_testkit as kit  # noqa: E402
import no_gh_launch  # noqa: E402


def _extract_settings(argv: list) -> dict:
    idx = argv.index("--settings")
    return json.loads(argv[idx + 1])


class TrustSettingsUnitTests(unittest.TestCase):
    def test_workspace_path_emits_deduplicated_norm_and_resolved_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            gh_dir = tmp_p / "gh"
            real_wt = tmp_p / "real-wt"
            real_wt.mkdir()
            # Resolved physical directory with trailing slash deduplicates to one path.
            real_resolved = str(real_wt.resolve())
            cmd_real = no_gh_launch.agy_terminal_command(
                "gemini-4-hydrogen", "medium", gh_dir, workspace_path=f"{real_resolved}/",
            )
            parts_real = shlex.split(cmd_real)
            self.assertEqual(_extract_settings(parts_real), {"trustedWorkspaces": [real_resolved]})

            # Symlinked directory emits both normalized symlink path and resolved realpath.
            link_wt = tmp_p / "link-wt"
            link_wt.symlink_to(real_wt)
            raw_norm = os.path.normpath(f"{link_wt}/")
            expected = list(dict.fromkeys([raw_norm, real_resolved]))
            self.assertEqual(len(expected), 2)
            cmd_link = no_gh_launch.agy_terminal_command(
                "gemini-4-hydrogen", "medium", gh_dir, workspace_path=f"{link_wt}/",
            )
            self.assertEqual(_extract_settings(shlex.split(cmd_link)), {"trustedWorkspaces": expected})

            # Spaces, apostrophes, and trailing slash quote cleanly through shlex.
            special = tmp_p / "it's a workspace dir"
            special.mkdir()
            sp_raw = f"{special}/"
            sp_expected = list(dict.fromkeys([os.path.normpath(sp_raw), str(special.resolve())]))
            cmd_sp = no_gh_launch.agy_terminal_command(
                "gemini-4-hydrogen", "", gh_dir, workspace_path=sp_raw,
            )
            self.assertEqual(_extract_settings(shlex.split(cmd_sp)), {"trustedWorkspaces": sp_expected})
            gh_dir.chmod(0o700)

    def test_empty_workspace_path_omits_settings_and_validates_args(self):
        with tempfile.TemporaryDirectory() as tmp:
            gh_dir = Path(tmp) / "gh"
            parts = shlex.split(no_gh_launch.agy_terminal_command("gemini-4-hydrogen", "medium", gh_dir))
            self.assertNotIn("--settings", parts)
            gh_dir.chmod(0o700)
        for bad_model in ("", "-"):
            with self.assertRaises(no_gh_launch.LaunchError) as ctx:
                no_gh_launch.agy_terminal_command(bad_model, "medium")
            self.assertEqual(ctx.exception.code, 2)
        with mock.patch.object(no_gh_launch.os, "name", "nt"):
            with self.assertRaises(no_gh_launch.LaunchError) as ctx:
                no_gh_launch.agy_terminal_command("gemini-4-hydrogen", "medium")
            self.assertEqual(ctx.exception.code, 2)

    def test_run_via_terminal_command_preserves_settings_and_scrubbed_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            gh_dir = tmp_p / "gh"
            target = tmp_p / "real's target dir"
            target.mkdir()
            link = tmp_p / "link's workspace"
            link.symlink_to(target)
            cmd = no_gh_launch.agy_terminal_command(
                "gemini-4-hydrogen", "medium", gh_dir, workspace_path=f"{link}/",
            )
            caller = {
                "PATH": os.environ["PATH"], "HOME": "/example/home", "USERPROFILE": "/example/home",
                "GIT_CONFIG_GLOBAL": "/example/gitconfig", "ORCA_TERMINAL_HANDLE": "term_keep",
            }
            proc, argv, child = kit.run_via_terminal_command(tmp_p, cmd, caller)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            expected = list(dict.fromkeys([os.path.normpath(str(link)), str(target.resolve())]))
            self.assertEqual(_extract_settings(argv), {"trustedWorkspaces": expected})
            self.assertEqual(
                argv[:6],
                ["--dangerously-skip-permissions", "--model", "gemini-4-hydrogen", "--effort", "medium", "--settings"],
            )
            for removed in ("GITHUB_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "SSH_AUTH_SOCK"):
                self.assertNotIn(removed, child)
            self.assertEqual(child["GH_CONFIG_DIR"], str(gh_dir))
            self.assertEqual(child["GH_TOKEN"], no_gh_launch.PLACEHOLDER_TOKEN)
            self.assertEqual(child["GH_ENTERPRISE_TOKEN"], no_gh_launch.PLACEHOLDER_TOKEN)
            self.assertEqual(child["GIT_CONFIG_COUNT"], "4")
            self.assertEqual(child["GIT_SSH_COMMAND"], no_gh_launch.SSH_NO_AUTH)
            gh_dir.chmod(0o700)


class TrustWorktreeLaunchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.origin, self.main_wt, self.fix = self.root / "origin.git", self.root / "main", self.root / "fix"
        self.fix.mkdir()
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.main_wt)], check=True, capture_output=True)
        (self.main_wt / "README.md").write_text("base\n", encoding="utf-8")
        kit.git(self.main_wt, "add", "README.md")
        kit.git(self.main_wt, "commit", "-qm", "base")
        kit.git(self.main_wt, "push", "-q", "-u", "origin", "main")
        kit.git(self.main_wt, "checkout", "-q", "-b", "feat/42-demo")
        (self.main_wt / "feat.txt").write_text("v1\n", encoding="utf-8")
        kit.git(self.main_wt, "add", "feat.txt")
        kit.git(self.main_wt, "commit", "-qm", "feat v1")
        kit.git(self.main_wt, "push", "-q", "-u", "origin", "feat/42-demo")
        kit.git(self.main_wt, "checkout", "-q", "main")
        kit.git(self.main_wt, "branch", "-D", "feat/42-demo")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        kit.write_fake_orca(self.bin)
        self.orig_env = dict(os.environ)
        os.environ.update(PATH=f"{self.bin}:{os.environ['PATH']}", FIX=str(self.fix), MAIN_WT=str(self.main_wt))
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self.orig_env)

    def _branches(self):
        return set(kit.git(self.main_wt, "branch", "--format=%(refname:short)").stdout.splitlines())

    def test_launch_passes_settings_for_created_worktree(self):
        gh_dir = self.root / "gh"
        term, wpath, branch = no_gh_launch.launch_worktree_terminal(
            repo="id:r1", name="trust-ok", branch="chore/unused", model="gemini-4-hydrogen",
            effort="medium", checkout_branch="feat/42-demo", base_branch="main", empty_gh_dir=gh_dir,
        )
        self.assertEqual((term, branch), ("term_agy_1", "feat/42-demo"))
        tc_args = json.loads((self.fix / "term_create.json").read_text(encoding="utf-8"))
        cmd_str = tc_args[tc_args.index("--command") + 1]
        expected = list(dict.fromkeys([os.path.normpath(wpath), str(Path(wpath).resolve())]))
        self.assertEqual(_extract_settings(shlex.split(cmd_str)), {"trustedWorkspaces": expected})
        log = (self.fix / "orca.log").read_text(encoding="utf-8")
        self.assertNotIn("terminal send", log)
        gh_dir.chmod(0o700)

    def test_invalid_args_fail_before_worktree_create(self):
        for bad_model in ("", "-"):
            with self.assertRaises(no_gh_launch.LaunchError) as ctx:
                no_gh_launch.launch_worktree_terminal(
                    repo="id:r1", name="bad-model", branch="b", model=bad_model,
                )
            self.assertEqual(ctx.exception.code, 2)
        with mock.patch.object(no_gh_launch.os, "name", "nt"):
            with self.assertRaises(no_gh_launch.LaunchError) as ctx:
                no_gh_launch.launch_worktree_terminal(
                    repo="id:r1", name="win-fail", branch="b", model="gemini-4-hydrogen",
                )
            self.assertEqual(ctx.exception.code, 2)
        self.assertFalse((self.fix / "orca.log").exists())

    def test_command_build_error_cleans_up_worktree_and_scratch_branch(self):
        with mock.patch.object(no_gh_launch, "agy_terminal_command", side_effect=OSError("gh dir failed")):
            with self.assertRaises(OSError):
                no_gh_launch.launch_worktree_terminal(
                    repo="id:r1", name="cmd-err", branch="chore/unused", model="gemini-4-hydrogen",
                    checkout_branch="feat/42-demo", base_branch="main",
                )
        self.assertFalse((self.root / "wts" / "cmd-err").exists())
        self.assertFalse(any(b.startswith("chore/no-gh-scratch-") for b in self._branches()))
        log = (self.fix / "orca.log").read_text(encoding="utf-8")
        self.assertIn("worktree create", log)
        self.assertIn("worktree rm", log)
        self.assertNotIn("terminal create", log)

    def test_trust_block_fails_closed_with_cleanup_and_distinct_error(self):
        (self.fix / "wait_trust.json").write_text("true", encoding="utf-8")
        gh_dir = self.root / "gh-trust"
        with self.assertRaises(no_gh_launch.LaunchError) as trust_ctx:
            no_gh_launch.launch_worktree_terminal(
                repo="id:r1", name="trust-blocked", branch="chore/unused", model="gemini-4-hydrogen",
                checkout_branch="feat/42-demo", base_branch="main", empty_gh_dir=gh_dir,
            )
        trust_msg = str(trust_ctx.exception)
        self.assertIn("workspace trust prompt blocked launch (agent-trust-workspace)", trust_msg)
        log = (self.fix / "orca.log").read_text(encoding="utf-8")
        self.assertEqual(log.count("terminal wait"), 1)
        self.assertNotIn("terminal send", log)
        self.assertIn("terminal close --terminal term_agy_1", log)
        self.assertFalse((self.root / "wts" / "trust-blocked").exists())
        self.assertFalse(any(b.startswith("chore/no-gh-scratch-") for b in self._branches()))

        # Contrast with generic wait failure: must NOT carry the trust-specific phrase.
        (self.fix / "wait_trust.json").unlink()
        (self.fix / "wait_fail.json").write_text("true", encoding="utf-8")
        with self.assertRaises(no_gh_launch.LaunchError) as gen_ctx:
            no_gh_launch.launch_worktree_terminal(
                repo="id:r1", name="wait-failed", branch="chore/unused", model="gemini-4-hydrogen",
                checkout_branch="feat/42-demo", base_branch="main", empty_gh_dir=gh_dir,
            )
        self.assertNotIn("workspace trust prompt blocked launch", str(gen_ctx.exception))
        self.assertFalse((self.root / "wts" / "wait-failed").exists())
        self.assertFalse(any(b.startswith("chore/no-gh-scratch-") for b in self._branches()))

        # Fake orca logs and fails loudly if terminal send is ever invoked.
        send_res = subprocess.run(
            ["orca", "terminal", "send", "--terminal", "term_agy_1", "--text", "\r"],
            capture_output=True, encoding="utf-8", errors="replace",
        )
        self.assertNotEqual(send_res.returncode, 0)
        self.assertIn("unexpected fake orca command", send_res.stderr)
        gh_dir.chmod(0o700)


if __name__ == "__main__":
    unittest.main()
