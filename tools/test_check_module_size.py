#!/usr/bin/env python3
"""Offline tests for tools/check_module_size.py against real temp git repos."""
import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
CHECK_SCRIPT = str(ROOT / "tools" / "check_module_size.py")
sys.path.insert(0, str(ROOT / "tools"))
import check_module_size  # noqa: E402
import review_verdict  # noqa: E402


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
# For a file that had more lines than the limit on the base commit.
EXEMPTION_END = (
    "If your task changes the structure of this code, split the file by responsibility. "
    "If it does not, add this line to the pull request text: `size-exemption: <path> | <reason>`. "
    "Only the reviewer can accept it. Do not join lines. Do not remove comments or blank lines. "
    "Do not write the file in another form."
)
EVENT_HEAD = "a" * 40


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
        self._each_refusal_ends_with(res_new.stderr, 1, REFUSAL_END)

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
        self._each_refusal_ends_with(res_grow.stderr, 2, EXEMPTION_END)

    def _each_refusal_ends_with(self, stderr, count, end):
        refusals = [line for line in stderr.splitlines() if line.startswith("BLOCKED:")]
        self.assertEqual(len(refusals), count, stderr)
        for line in refusals:
            self.assertTrue(line.endswith(end), line)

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


def _line(path, reason="one-line repair"):
    return f"size-exemption: {path} | {reason}"


def _review(body, commit=EVENT_HEAD, login=review_verdict.REVIEWER_LOGIN, ident=1):
    return {
        "id": ident, "state": "COMMENTED", "commit_id": commit, "user": {"login": login},
        "body": body, "submitted_at": f"2026-01-01T00:00:{ident:02d}Z",
    }


class SizeExemptionTests(unittest.TestCase):
    """The check runs in this process, so review_verdict.api is a fake and no test calls GitHub."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        _git(self.repo, "init", "-q", "-b", "main")
        for name in ("long.py", "other.py", "legacy.py", "big[1].py", "big1.py"):
            (self.repo / name).write_text(_lines(450), encoding="utf-8")
        (self.repo / "near.py").write_text(_lines(399), encoding="utf-8")
        (self.repo / ".handrail.toml").write_text(
            '[module_size]\nlegacy_exempt = ["legacy.py"]\n', encoding="utf-8"
        )
        self.base_sha = self._commit("base")
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def _commit(self, message):
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-qm", message)
        return _git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def _change(self, **files):
        for name, count in files.items():
            (self.repo / f"{name}.py").write_text(_lines(count), encoding="utf-8")
        self._commit("change")

    def _check(self, body="", reviews=(), head=EVENT_HEAD, fails=False):
        def api(path, paginate=False):
            self.calls.append(path)
            if fails:
                raise review_verdict.CallFailed(f"gh api {path} failed: HTTP 502")
            if path == "repos/o/r/pulls/7":
                return {"head": {"sha": head}, "body": body}
            self.assertEqual((path, paginate), ("repos/o/r/pulls/7/reviews", True))
            return [list(reviews)]

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(review_verdict, "api", api), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check_module_size.main([
                "--repo-root", str(self.repo), "--base", self.base_sha,
                "--pr", "7", "--repo", "o/r", "--reviewed-head", EVENT_HEAD,
            ])
        return code, out.getvalue(), err.getvalue()

    def _accepted(self, line):
        return {"body": line, "reviews": [_review(f"PASS\n\n{line}")]}

    def _refused(self, **kwargs):
        code, _, err = self._check(**kwargs)
        self.assertEqual(code, 1, err)
        return err

    def test_body_line_and_matching_pass_at_head(self):
        self._change(long=451)
        code, out, err = self._check(**self._accepted(_line("long.py")))
        self.assertEqual(code, 0, err)
        self.assertIn("size exemption accepted: long.py | one-line repair", out.splitlines())

    def test_one_line_alone_is_not_enough(self):
        self._change(long=451)
        line = _line("long.py")
        err = self._refused(body=line, reviews=[_review("PASS")])
        self.assertIn(EXEMPTION_END, err)
        self._refused(body="", reviews=[_review(f"PASS\n\n{line}")])

    def test_pass_from_another_login(self):
        self._change(long=451)
        line = _line("long.py")
        self._refused(body=line, reviews=[_review(f"PASS\n\n{line}", login="someone")])

    def test_pass_at_an_older_commit(self):
        self._change(long=451)
        line = _line("long.py")
        self._refused(body=line, reviews=[_review(f"PASS\n\n{line}", commit="b" * 40)])

    def test_newer_block_or_review(self):
        self._change(long=451)
        line = _line("long.py")
        for word in ("BLOCK 1", "REVIEW 1"):
            with self.subTest(word=word):
                self._refused(body=line, reviews=[
                    _review(f"PASS\n\n{line}"), _review(f"{word}\n\n{line}", ident=2),
                ])

    def test_different_path_or_reason_in_the_review(self):
        self._change(long=451)
        for other in (_line("other.py"), _line("long.py", "another reason")):
            with self.subTest(other=other):
                self._refused(body=_line("long.py"), reviews=[_review(f"PASS\n\n{other}")])

    def test_new_file(self):
        self._change(fresh=401)
        err = self._refused(**self._accepted(_line("fresh.py")))
        self.assertIn(REFUSAL_END, err)

    def test_file_that_crosses_the_limit(self):
        self._change(near=402)
        err = self._refused(**self._accepted(_line("near.py")))
        self.assertIn(REFUSAL_END, err)

    def test_legacy_exempt_file_that_grows(self):
        self._change(legacy=451)
        code, _, err = self._check(**self._accepted(_line("legacy.py")))
        self.assertEqual(code, 0, err)

    def test_two_refused_files_and_one_exemption(self):
        self._change(long=451, other=451)
        err = self._refused(**self._accepted(_line("long.py")))
        self.assertIn("`other.py`", err)
        self.assertNotIn("`long.py`", err)

    def test_line_in_a_fence_or_comment(self):
        self._change(long=451)
        line = _line("long.py")
        for hidden in (f"```\n{line}\n```", f"~~~text\n{line}\n~~~", f"<!--\n{line}\n-->"):
            with self.subTest(hidden=hidden):
                self._refused(body=hidden, reviews=[_review(f"PASS\n\n{line}")])
                self._refused(body=line, reviews=[_review(f"PASS\n\n{hidden}")])

    def test_crlf_body_and_lf_review(self):
        self._change(long=451)
        line = _line("long.py")
        code, _, err = self._check(body=f"Text\r\n\r\n{line}\r\n", reviews=[_review(f"PASS\n{line}\n")])
        self.assertEqual(code, 0, err)

    def test_path_with_a_pattern_character(self):
        self._change(**{"big[1]": 451})
        code, _, err = self._check(**self._accepted(_line("big[1].py")))
        self.assertEqual(code, 0, err)
        self._change(big1=451)
        err = self._refused(**self._accepted(_line("big[1].py")))
        self.assertIn("`big1.py`", err)
        self.assertNotIn("`big[1].py`", err)

    def test_failed_github_call(self):
        self._change(long=451)
        err = self._refused(fails=True, **self._accepted(_line("long.py")))
        self.assertIn("HTTP 502", err)

    def test_head_that_differs_from_the_event_head(self):
        self._change(long=451)
        err = self._refused(head="b" * 40, **self._accepted(_line("long.py")))
        self.assertIn("b" * 40, err)

    def test_no_github_call_when_no_exemption_is_needed(self):
        for files in ({"long": 440}, {"fresh": 401}, {"near": 402}):
            with self.subTest(files=files):
                _git(self.repo, "reset", "-q", "--hard", self.base_sha)
                self._change(**files)
                self._check(**self._accepted(_line("long.py")))
                self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
