#!/usr/bin/env python3
"""Offline tests for tools/check_module_size.py against real temp git repos."""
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
        ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        capture_output=True, text=True, check=True,
    )


def _run_check(repo, *args):
    return subprocess.run(
        [sys.executable, CHECK_SCRIPT, "--repo-root", str(repo), *args],
        capture_output=True, text=True,
    )

REFUSAL_END = (
    "If your task creates this file or changes the structure of this code, split the file by responsibility. "
    "If it does not, stop: name the file and its line counts in your report. Do not join lines. "
    "Do not remove comments or blank lines. Do not write the file in another form."
)


class CheckModuleSizeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        _git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "README.md").write_text("# Repo\n", encoding="utf-8")
        (self.repo / "small.py").write_text(_lines(20), encoding="utf-8")
        (self.repo / "legacy.py").write_text(_lines(450), encoding="utf-8")
        (self.repo / "oversized.py").write_text(_lines(450), encoding="utf-8")
        (self.repo / ".handrail.toml").write_text(
            '[module_size]\nlegacy_exempt = ["legacy.py", "dir with spaces/old name.py"]\n',
            encoding="utf-8",
        )
        spaced_dir = self.repo / "dir with spaces"
        spaced_dir.mkdir()
        (spaced_dir / "old name.py").write_text(_lines(420), encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-qm", "base")
        self.base_sha = _git(self.repo, "rev-parse", "HEAD").stdout.strip()
        _git(self.repo, "checkout", "-qb", "feat/test")

    def tearDown(self):
        self.tmp.cleanup()

    def test_empty_and_missing_files_from(self):
        empty_list = self.root / "empty.txt"
        empty_list.write_text("\n\n", encoding="utf-8")
        res = _run_check(self.repo, "--base", "deadbeefdeadbeef", "--files-from", str(empty_list))
        self.assertEqual(res.returncode, 0, res.stderr)

        missing_list = self.root / "missing.txt"
        res_missing = _run_check(self.repo, "--base", self.base_sha, "--files-from", str(missing_list))
        self.assertNotEqual(res_missing.returncode, 0)

    def test_shallow_missing_base_fails_closed(self):
        res = _run_check(self.repo, "--base", "0" * 40)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("base commit", res.stderr)

    def test_pass_cases(self):
        (self.repo / "new_ok.py").write_text(_lines(380), encoding="utf-8")
        (self.repo / "legacy.py").write_text(_lines(450, "y"), encoding="utf-8")  # neutral
        (self.repo / "oversized.py").write_text(_lines(440), encoding="utf-8")  # shrinking
        (self.repo / "big_doc.md").write_text(_lines(900), encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-qm", "valid changes")

        res = _run_check(self.repo, "--base", self.base_sha)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Module size warning", res.stdout)

    def test_fail_cases(self):
        # New oversized file
        (self.repo / "too_big.py").write_text(_lines(401), encoding="utf-8")
        _git(self.repo, "add", "too_big.py")
        _git(self.repo, "commit", "-qm", "add big")
        res_new = _run_check(self.repo, "--base", self.base_sha)
        self.assertNotEqual(res_new.returncode, 0)
        self.assertIn("too_big.py", res_new.stderr)
        self._each_refusal_ends_with_the_fixed_text(res_new.stderr, 1)

        # Reset and test legacy_exempt growth + non-exempt neutral
        _git(self.repo, "reset", "--hard", self.base_sha)
        (self.repo / "legacy.py").write_text(_lines(451), encoding="utf-8")
        (self.repo / "oversized.py").write_text(_lines(450, "z"), encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-qm", "grow legacy and neutral oversized")
        res_grow = _run_check(self.repo, "--base", self.base_sha)
        self.assertNotEqual(res_grow.returncode, 0)
        self.assertIn("legacy.py", res_grow.stderr)
        self.assertIn("oversized.py", res_grow.stderr)
        self._each_refusal_ends_with_the_fixed_text(res_grow.stderr, 2)

    def _each_refusal_ends_with_the_fixed_text(self, stderr, count):
        refusals = [line for line in stderr.splitlines() if line.startswith("BLOCKED:")]
        self.assertEqual(len(refusals), count, stderr)
        for line in refusals:
            self.assertTrue(line.endswith(REFUSAL_END), line)

    def test_nul_delimited_rename_with_spaces(self):
        old_p = self.repo / "dir with spaces" / "old name.py"
        new_p = self.repo / "dir with spaces" / "new name.py"
        _git(self.repo, "mv", str(old_p.relative_to(self.repo)), str(new_p.relative_to(self.repo)))
        _git(self.repo, "commit", "-qm", "rename spaced file")

        changed_file = self.root / "changed.txt"
        changed_file.write_text("dir with spaces/new name.py\n", encoding="utf-8")
        res_ok = _run_check(self.repo, "--base", self.base_sha, "--files-from", str(changed_file))
        self.assertEqual(res_ok.returncode, 0, res_ok.stderr)

        # Growing the renamed legacy file must fail
        new_p.write_text(_lines(425), encoding="utf-8")
        _git(self.repo, "add", str(new_p.relative_to(self.repo)))
        _git(self.repo, "commit", "-qm", "grow renamed file")
        res_bad = _run_check(self.repo, "--base", self.base_sha, "--files-from", str(changed_file))
        self.assertNotEqual(res_bad.returncode, 0)
        self.assertIn("dir with spaces/new name.py", res_bad.stderr)


if __name__ == "__main__":
    unittest.main()
