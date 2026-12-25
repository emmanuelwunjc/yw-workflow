#!/usr/bin/env python3
"""Self-test: which rows of a PASS review accept a size exemption (tools/size_exemption.py).

No test calls GitHub: review_verdict.api is a fake.
"""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import check_module_size  # noqa: E402
import review_verdict  # noqa: E402
import size_exemption  # noqa: E402
from test_check_module_size import EVENT_HEAD, _git, _line, _lines, _review  # noqa: E402

RULE_FILES = (
    "skills/fresh-eye/SKILL.md",
    "skills/ship-loop/SKILL.md",
    "skills/pm/SKILL.md",
    "orca/loop/reviewer-adversarial.txt",
)
SENTENCES = (
    "To accept, copy the line exactly into your `PASS` review, directly below the verdict row. "
    "Put all accepted lines there, before other text.",
    "To reject, use `BLOCK`, or do not copy the line. Do not put the line on a row of its own, "
    "also not below a quote or a list. Say why in the report.",
)
ONE = _line("long.py")
TWO = _line("other.py")


def _fake_api(asked, review):
    """Return a review_verdict.api for PR 7: its text and one PASS review."""
    def api(path, paginate=False):
        if path == "repos/o/r/pulls/7":
            return {"head": {"sha": EVENT_HEAD}, "body": asked}
        return [[_review(review)]]
    return api


class AcceptedRowTests(unittest.TestCase):
    def _paths(self, below, asked=f"{ONE}\n{TWO}"):
        """Return the exempt paths for a review that has `below` under its PASS row."""
        with mock.patch.object(review_verdict, "api", _fake_api(asked, f"PASS\n{below}")):
            return sorted(size_exemption.exempt_paths("o/r", "7", EVENT_HEAD))

    def test_rows_that_accept(self):
        cases = {
            "the next row": (ONE, ["long.py"]),
            "after a blank row": (f"\n{ONE}", ["long.py"]),
            "after a row of spaces and tabs": (f" \t\n{ONE}", ["long.py"]),
            "two lines with a blank row between them": (f"{ONE}\n\n{TWO}", ["long.py", "other.py"]),
            "other text after the lines": (f"{ONE}\n\n## Executive TL;DR\nFine.", ["long.py"]),
        }
        for name, (below, paths) in cases.items():
            with self.subTest(name):
                self.assertEqual(self._paths(below), paths)

    def test_rows_that_do_not_accept(self):
        cases = {
            "a quote mark in the same row": f"> {ONE}",
            "after a quoted row": f"> Rejected:\n{ONE}",
            "after a list item": f"- I do not accept this:\n{ONE}",
            "after other text": f"Rejected:\n{ONE}",
            "after a heading": f"## Executive TL;DR\n{ONE}",
            "in a fence": f"```\n{ONE}\n```",
            "in a comment": f"<!--\n{ONE}\n-->",
            "in one row with other text": f"text\f{ONE}",
            "with a space before it": f" {ONE}",
        }
        for name, below in cases.items():
            with self.subTest(name):
                self.assertEqual(self._paths(below), [])

    def test_crlf_row_ends(self):
        with mock.patch.object(review_verdict, "api",
                               _fake_api(f"Text\r\n\r\n{ONE}\r\n", f"PASS\r\n\r\n{ONE}\r\n")):
            self.assertEqual(list(size_exemption.exempt_paths("o/r", "7", EVENT_HEAD)), ["long.py"])

    def test_second_line_after_other_text(self):
        self.assertEqual(self._paths(f"{ONE}\ntext\n{TWO}"), ["long.py"])


class RuleFormExitTests(unittest.TestCase):
    """The size check accepts a review that has the form of the rule files."""

    def _exit_code(self, *names):
        lines = "\n".join(_line(f"{name}.py") for name in names)
        review = f"PASS\n\n{lines}\n\n## Executive TL;DR\nThe repair is small."
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _git(repo, "init", "-q", "-b", "main")
            for name in names:
                (repo / f"{name}.py").write_text(_lines(450), encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-qm", "base")
            base = _git(repo, "rev-parse", "HEAD").stdout.strip()
            for name in names:
                (repo / f"{name}.py").write_text(_lines(451), encoding="utf-8")
            _git(repo, "commit", "-qam", "change")
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(review_verdict, "api", _fake_api(lines, review)), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                return check_module_size.main([
                    "--repo-root", str(repo), "--base", base,
                    "--pr", "7", "--repo", "o/r", "--reviewed-head", EVENT_HEAD,
                ])

    def test_one_file(self):
        self.assertEqual(self._exit_code("long"), 0)

    def test_two_files(self):
        self.assertEqual(self._exit_code("long", "other"), 0)


class RuleFileTests(unittest.TestCase):
    def test_each_rule_file_holds_both_sentences(self):
        for name in RULE_FILES:
            text = (ROOT / name).read_text(encoding="utf-8")
            for sentence in SENTENCES:
                with self.subTest(file=name, sentence=sentence[:9]):
                    self.assertIn(sentence, text)


if __name__ == "__main__":
    unittest.main()
