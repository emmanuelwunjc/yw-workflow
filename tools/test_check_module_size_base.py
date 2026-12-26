#!/usr/bin/env python3
"""Fail-first tests for --base policy loading and strict HEAD validation."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK_SCRIPT = str(ROOT / "tools" / "check_module_size.py")


def _lines(n, prefix="x"):
    return "\n".join(f"{prefix}_{i} = {i}" for i in range(n)) + "\n"


def _git(repo, *args):
    return subprocess.run(
        [
            "git", "-C", str(repo),
            "-c", "user.name=Test", "-c", "user.email=test@example.com",
            *args,
        ],
        capture_output=True, text=True, check=True,
    )


def _run_check(repo, *args):
    return subprocess.run(
        [sys.executable, CHECK_SCRIPT, "--repo-root", str(repo), *args],
        capture_output=True, text=True,
    )


def _commit(repo, msg="commit"):
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", msg)
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _init_repo(repo):
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("# Repo\n", encoding="utf-8")
    (repo / "small.py").write_text(_lines(20), encoding="utf-8")


def _remove_git_object(repo, sha):
    obj = repo / ".git" / "objects" / sha[:2] / sha[2:]
    obj.chmod(0o644)
    obj.unlink()


class BasePolicyEnforcementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        _init_repo(self.repo)
        (self.repo / "legacy.py").write_text(_lines(500), encoding="utf-8")
        self.base_sha = _commit(self.repo, "base")
        _git(self.repo, "checkout", "-qb", "feat/work")

    def tearDown(self):
        self.tmp.cleanup()

    def test_pr_cannot_raise_hard_ceiling_in_handrail_toml(self):
        (self.repo / ".handrail.toml").write_text(
            "[module_size]\nhard_ceiling = 900\n", encoding="utf-8"
        )
        (self.repo / "big.py").write_text(_lines(500), encoding="utf-8")
        _commit(self.repo, "raise ceiling and add big")
        res = _run_check(self.repo, "--base", self.base_sha)
        self.assertNotEqual(res.returncode, 0, res.stdout)
        self.assertIn("big.py", res.stderr)

    def test_pr_cannot_raise_limit_in_claude_or_agents_md(self):
        for fname in ("CLAUDE.md", "AGENTS.md"):
            with self.subTest(fname=fname):
                _git(self.repo, "reset", "-q", "--hard", self.base_sha)
                (self.repo / fname).write_text(
                    "Module size limit: 900 lines\n", encoding="utf-8"
                )
                (self.repo / "big.py").write_text(_lines(500), encoding="utf-8")
                _commit(self.repo, f"raise limit via {fname}")
                res = _run_check(self.repo, "--base", self.base_sha)
                self.assertNotEqual(res.returncode, 0, res.stdout)
                self.assertIn("big.py", res.stderr)

    def test_base_claude_and_agents_md_limits_enforced(self):
        for fname in ("CLAUDE.md", "AGENTS.md"):
            for head_action in ("raise", "remove"):
                with self.subTest(fname=fname, head_action=head_action):
                    sub = Path(self.tmp.name) / f"doc_{fname}_{head_action}"
                    _init_repo(sub)
                    (sub / fname).write_text("Module size limit: 150 lines\n", encoding="utf-8")
                    base = _commit(sub, f"base {fname} 150")
                    if head_action == "raise":
                        (sub / fname).write_text("Module size limit: 900 lines\n", encoding="utf-8")
                    else:
                        (sub / fname).unlink()
                    (sub / "mid.py").write_text(_lines(200), encoding="utf-8")
                    _commit(sub, f"{head_action} {fname} and add 200-line file")
                    res = _run_check(sub, "--base", base)
                    self.assertNotEqual(res.returncode, 0, res.stdout)
                    self.assertIn("mid.py", res.stderr)
                    self.assertIn("150", res.stderr)

    def test_pr_cannot_self_exempt_legacy_same_size_edit(self):
        (self.repo / "legacy.py").write_text(_lines(500, "y"), encoding="utf-8")
        (self.repo / ".handrail.toml").write_text(
            '[module_size]\nlegacy_exempt = ["legacy.py"]\n', encoding="utf-8"
        )
        _commit(self.repo, "self exempt legacy")
        res = _run_check(self.repo, "--base", self.base_sha)
        self.assertNotEqual(res.returncode, 0, res.stdout)
        self.assertIn("legacy.py", res.stderr)

    def test_policy_only_pr_passes_and_applies_once_base(self):
        (self.repo / ".handrail.toml").write_text(
            "[module_size]\nhard_ceiling = 600\n", encoding="utf-8"
        )
        new_base = _commit(self.repo, "policy only")
        res_policy = _run_check(self.repo, "--base", self.base_sha)
        self.assertEqual(res_policy.returncode, 0, res_policy.stderr)

        (self.repo / "big.py").write_text(_lines(500), encoding="utf-8")
        _commit(self.repo, "code under new base")
        res_code = _run_check(self.repo, "--base", new_base)
        self.assertEqual(res_code.returncode, 0, res_code.stderr)

    def test_executable_regular_policy_file_100755_loads_at_head_and_base(self):
        cfg = self.repo / ".handrail.toml"
        cfg.write_text("[module_size]\nhard_ceiling = 600\n", encoding="utf-8")
        cfg.chmod(0o755)
        new_base = _commit(self.repo, "exec policy")
        res_head = _run_check(self.repo, "--base", self.base_sha)
        self.assertEqual(res_head.returncode, 0, res_head.stderr)

        (self.repo / "big.py").write_text(_lines(500), encoding="utf-8")
        _commit(self.repo, "uses 100755 base policy")
        res_base = _run_check(self.repo, "--base", new_base)
        self.assertEqual(res_base.returncode, 0, res_base.stderr)


class HeadPolicyValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        _init_repo(self.repo)
        self.base_sha = _commit(self.repo, "base")
        _git(self.repo, "checkout", "-qb", "feat/head-checks")

    def tearDown(self):
        self.tmp.cleanup()

    def test_invalid_head_policy_files_fail(self):
        cases = {
            "malformed_toml": {".handrail.toml": "[module_size\nbad = \n"},
            "ambiguous_handrail": {
                ".handrail.toml": "[module_size]\nhard_ceiling = 400\n",
                ".handrail.json": '{"module_size": {"hard_ceiling": 400}}\n',
            },
            "conflicting_docs": {
                "CLAUDE.md": "Module size limit: 300 lines\n",
                "AGENTS.md": "Module size limit: 450 lines\n",
            },
            "non_table_json": {".handrail.json": "[1, 2, 3]\n"},
        }
        for name, files in cases.items():
            with self.subTest(name=name):
                _git(self.repo, "reset", "-q", "--hard", self.base_sha)
                _git(self.repo, "clean", "-qfd")
                for fname, content in files.items():
                    (self.repo / fname).write_text(content, encoding="utf-8")
                _commit(self.repo, name)
                res = _run_check(self.repo, "--base", self.base_sha)
                self.assertNotEqual(res.returncode, 0, res.stdout)

    def test_head_symlinks_rejected_including_dangling(self):
        (self.repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
        os.symlink("AGENTS.md", self.repo / "CLAUDE.md")
        _commit(self.repo, "symlink claude to agents")
        res = _run_check(self.repo, "--base", self.base_sha)
        self.assertNotEqual(res.returncode, 0, res.stdout)
        self.assertIn("symlink", res.stderr.lower())
        self.assertIn("regular file", res.stderr.lower())

        _git(self.repo, "reset", "-q", "--hard", self.base_sha)
        _git(self.repo, "clean", "-qfd")
        os.symlink("does-not-exist.md", self.repo / "AGENTS.md")
        _commit(self.repo, "dangling symlink")
        res_dangling = _run_check(self.repo, "--base", self.base_sha)
        self.assertNotEqual(res_dangling.returncode, 0, res_dangling.stdout)
        self.assertIn("symlink", res_dangling.stderr.lower())

    def test_head_directory_at_policy_path_rejected(self):
        pdir = self.repo / ".handrail.toml"
        pdir.mkdir()
        (pdir / "nested.txt").write_text("hi\n", encoding="utf-8")
        _commit(self.repo, "dir at policy path")
        res = _run_check(self.repo, "--base", self.base_sha)
        self.assertNotEqual(res.returncode, 0, res.stdout)
        self.assertIn(".handrail.toml", res.stderr)

    def test_head_submodule_160000_rejected(self):
        fake_sha = "1234567890123456789012345678901234567890"
        _git(
            self.repo, "update-index", "--add", "--cacheinfo",
            f"160000,{fake_sha},CLAUDE.md",
        )
        _git(self.repo, "commit", "-qm", "add 160000 claude")
        res = _run_check(self.repo, "--base", self.base_sha)
        self.assertNotEqual(res.returncode, 0, res.stdout)
        self.assertIn("CLAUDE.md", res.stderr)


class BaseRepairFallbackAndGitErrorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        _init_repo(self.repo)

    def tearDown(self):
        self.tmp.cleanup()

    def _assert_repair_warns_and_uses_defaults(self, base_sha, expect_token):
        res = _run_check(self.repo, "--base", base_sha)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Module size warning", res.stdout)
        self.assertIn(expect_token, res.stdout.lower())

        # Built-in default ceiling (400) still blocks oversized new file even when HEAD raises ceiling
        (self.repo / "too_big.py").write_text(_lines(500), encoding="utf-8")
        _commit(self.repo, "too big during repair")
        res_big = _run_check(self.repo, "--base", base_sha)
        self.assertNotEqual(res_big.returncode, 0, res_big.stdout)
        self.assertIn("too_big.py", res_big.stderr)
        self.assertIn("400", res_big.stderr)
        self.assertIn("Module size warning", res_big.stdout)
        self.assertIn(expect_token, res_big.stdout.lower())

    def test_repair_broken_base_toml(self):
        (self.repo / ".handrail.toml").write_text("[module_size\nbad\n", encoding="utf-8")
        base_sha = _commit(self.repo, "broken base toml")
        (self.repo / ".handrail.toml").write_text(
            "[module_size]\nhard_ceiling = 900\n", encoding="utf-8"
        )
        _commit(self.repo, "repair toml with higher head ceiling")
        self._assert_repair_warns_and_uses_defaults(base_sha, "invalid base policy")

    def test_repair_symlinked_base_policy(self):
        (self.repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
        os.symlink("AGENTS.md", self.repo / "CLAUDE.md")
        base_sha = _commit(self.repo, "symlink base")
        (self.repo / "CLAUDE.md").unlink()
        (self.repo / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        _commit(self.repo, "replace symlink with regular file")
        self._assert_repair_warns_and_uses_defaults(base_sha, "120000")

    def test_repair_directory_base_policy(self):
        pdir = self.repo / ".handrail.toml"
        pdir.mkdir()
        (pdir / "a.txt").write_text("x\n", encoding="utf-8")
        base_sha = _commit(self.repo, "dir base")
        (pdir / "a.txt").unlink()
        pdir.rmdir()
        (self.repo / ".handrail.toml").write_text(
            "[module_size]\nhard_ceiling = 900\n", encoding="utf-8"
        )
        _commit(self.repo, "replace dir with file")
        self._assert_repair_warns_and_uses_defaults(base_sha, "040000")

    def test_repair_submodule_160000_base_policy(self):
        _commit(self.repo, "init")
        fake_sha = "1234567890123456789012345678901234567890"
        _git(
            self.repo, "update-index", "--add", "--cacheinfo",
            f"160000,{fake_sha},CLAUDE.md",
        )
        _git(self.repo, "commit", "-qm", "base 160000")
        base_sha = _git(self.repo, "rev-parse", "HEAD").stdout.strip()
        _git(self.repo, "rm", "--cached", "CLAUDE.md")
        (self.repo / "CLAUDE.md").write_text("# Regular\n", encoding="utf-8")
        _commit(self.repo, "replace 160000 with regular file")
        self._assert_repair_warns_and_uses_defaults(base_sha, "160000")

    def test_broken_base_with_invalid_head_fails_on_head_error(self):
        (self.repo / ".handrail.toml").write_text("[module_size\nbad\n", encoding="utf-8")
        base_sha = _commit(self.repo, "broken base")
        (self.repo / "CLAUDE.md").write_text("Module size limit: 200 lines\n", encoding="utf-8")
        (self.repo / "AGENTS.md").write_text("Module size limit: 300 lines\n", encoding="utf-8")
        (self.repo / ".handrail.toml").write_text(
            "[module_size]\nhard_ceiling = 400\n", encoding="utf-8"
        )
        _commit(self.repo, "still invalid head")
        res = _run_check(self.repo, "--base", base_sha)
        self.assertNotEqual(res.returncode, 0, res.stdout)
        self.assertIn("conflicting", res.stderr.lower())
        self.assertNotIn("falling back", res.stdout.lower())

    def test_git_show_failure_stops_loudly_without_fallback(self):
        (self.repo / ".handrail.toml").write_text(
            "[module_size]\nhard_ceiling = 400\n", encoding="utf-8"
        )
        base_sha = _commit(self.repo, "base with toml")
        blob_sha = _git(self.repo, "rev-parse", f"{base_sha}:.handrail.toml").stdout.strip()
        (self.repo / ".handrail.toml").write_text(
            "[module_size]\nhard_ceiling = 450\n", encoding="utf-8"
        )
        _commit(self.repo, "head valid toml")
        _remove_git_object(self.repo, blob_sha)
        res = _run_check(self.repo, "--base", base_sha)
        self.assertNotEqual(res.returncode, 0, res.stdout)
        self.assertIn("git show", res.stderr)
        self.assertNotIn("falling back", res.stdout.lower())

    def test_git_ls_tree_failure_stops_loudly_without_fallback(self):
        base_sha = _commit(self.repo, "base")
        tree_sha = _git(self.repo, "rev-parse", f"{base_sha}^{{tree}}").stdout.strip()
        (self.repo / "small.py").write_text(_lines(25), encoding="utf-8")
        _commit(self.repo, "head valid")
        _remove_git_object(self.repo, tree_sha)
        res = _run_check(self.repo, "--base", base_sha)
        self.assertNotEqual(res.returncode, 0, res.stdout)
        self.assertIn("git ls-tree", res.stderr)
        self.assertNotIn("falling back", res.stdout.lower())


if __name__ == "__main__":
    unittest.main()
