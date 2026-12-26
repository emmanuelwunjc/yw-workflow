#!/usr/bin/env python3
"""Self-test for the shared text reader (hooks/module_size_lib.strip_html_comments_and_fences)
and its three callers: tools/size_exemption.py, module size limits in CLAUDE.md/AGENTS.md,
and hooks/issue_atomicity.py.
"""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
HOOKS_DIR = TESTS_DIR.parent
REPO_ROOT = HOOKS_DIR.parent
sys.path.insert(0, str(HOOKS_DIR))
sys.path.insert(0, str(REPO_ROOT / "tools"))

import issue_atomicity  # noqa: E402
import module_size_lib  # noqa: E402
import review_verdict  # noqa: E402
import size_exemption  # noqa: E402

strip = module_size_lib.strip_html_comments_and_fences

HEAD = "a" * 40
NON_ROW_BREAKS = ("\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")
EXEMPT_A = "size-exemption: long.py | one-line repair"
EXEMPT_B = "size-exemption: other.py | one-line repair"
FIVE_FILES = "### Files\n- a.py\n- b.py\n- c.py\n- d.py\n- e.py"
SIX_FILES = "## Files\n- a.py\n- b.py\n- c.py\n- d.py\n- e.py\n- f.py"
SPEC_MARKERS = ("<!-->", "<!--->")
ESCAPE = "Split exemption: shared contract change across five files."


def _size_exempt_paths(pr_body: str) -> list[str]:
    """Run tools/size_exemption.exempt_paths against pr_body with both lines accepted."""
    review = {
        "id": 1,
        "state": "COMMENTED",
        "commit_id": HEAD,
        "user": {"login": review_verdict.REVIEWER_LOGIN},
        "body": f"PASS\n\n{EXEMPT_A}\n{EXEMPT_B}",
        "submitted_at": "2026-01-01T00:00:01Z",
    }

    def fake_api(path, paginate=False):
        if path == "repos/o/r/pulls/7":
            return {"head": {"sha": HEAD}, "body": pr_body}
        return [[review]]

    with mock.patch.object(review_verdict, "api", fake_api):
        return sorted(size_exemption.exempt_paths("o/r", "7", HEAD))


def _doc_limit(doc_text: str, filename: str = "CLAUDE.md") -> int:
    """Run hooks/module_size_lib.load_module_size_config on a temp repo doc."""
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        (repo / filename).write_text(doc_text, encoding="utf-8")
        return module_size_lib.load_module_size_config(repo).hard_ceiling


def _atomicity_blocked(body: str) -> bool:
    """Return True when hooks/issue_atomicity.validate_atomicity blocks body."""
    call = SimpleNamespace(title="Feat", labels=[], body=body)
    err = issue_atomicity.validate_atomicity(call)
    return err is not None and err.startswith("Atomicity:")


class DirectReaderRuleTests(unittest.TestCase):
    def test_row_endings_only_lf_crlf_and_lone_cr(self):
        self.assertEqual(strip("a\nb\r\nc\rd"), "a\nb\nc\nd")
        self.assertEqual(strip(""), "")
        self.assertEqual(strip(None), "")
        for sep in NON_ROW_BREAKS:
            with self.subTest(sep=repr(sep)):
                self.assertEqual(strip(f"left{sep}right"), f"left{sep}right")
                self.assertEqual(strip(f"text{sep}```\nkeep\n```"), f"text{sep}```\nkeep")
                self.assertEqual(strip(f"```\nhide\n```{sep}\nstill\n```"), "")
                self.assertEqual(strip(f"```\nhide\n```{sep}after\nstill\n```"), "")

    def test_fence_open_indentation_marks_and_backtick_info(self):
        for indent in ("", " ", "  ", "   "):
            for mark in ("```", "````", "~~~", "~~~~"):
                with self.subTest(indent=len(indent), mark=mark):
                    self.assertEqual(strip(f"{indent}{mark}py\nhide\n{indent}{mark}\nkeep"), "keep")

        # 4 spaces, tab, or form feed do not open a fence.
        for bad_indent in ("    ", "\t", "\f", "\v"):
            with self.subTest(bad_indent=repr(bad_indent)):
                raw = f"{bad_indent}```\nkeep\n{bad_indent}```"
                self.assertEqual(strip(raw), raw)

        # Backtick row with another backtick in the info string starts no fence.
        for non_fence in ("```inline```", "``` `", "```` ```", "   ```python `x`"):
            with self.subTest(non_fence=non_fence):
                self.assertEqual(strip(f"{non_fence}\nkeep"), f"{non_fence}\nkeep")

        # Tilde fence allows backticks and tildes in its info string.
        for tilde_open in ("~~~`foo`", "~~~ ~", "   ~~~py `x`"):
            with self.subTest(tilde_open=tilde_open):
                self.assertEqual(strip(f"{tilde_open}\nhide\n~~~\nkeep"), "keep")

    def test_fence_close_mark_length_indent_and_trailing_whitespace(self):
        # Longer mark and 0..3 spaces + spaces/tabs close the fence.
        self.assertEqual(strip("```\nhide\n   ```` \t \nkeep"), "keep")
        self.assertEqual(strip("~~~\nhide\n  ~~~~\t\nkeep"), "keep")

        # Shorter mark, different mark, 4 spaces, tab, or non-space/tab suffix do not close.
        non_closers = (
            ("````", "```"),
            ("```", "~~~"),
            ("~~~", "```"),
            ("```", "    ```"),
            ("```", "\t```"),
            ("```", "``` text"),
            ("```", "``` `"),
            ("```", "```\f"),
            ("```", "```\v"),
            ("```", "```\u00a0"),
            ("```", "```\u2028"),
        )
        for opener, closer in non_closers:
            with self.subTest(opener=opener, closer=repr(closer)):
                self.assertEqual(strip(f"{opener}\nhide\n{closer}\nstill\n{opener}\nkeep"), "keep")

    def test_comment_and_fence_interaction(self):
        # Comment mark inside a fence is literal text.
        self.assertEqual(strip("```\n<!--\n```\nkeep"), "keep")
        self.assertEqual(strip("```\n<!--\n```\nkeep\n-->"), "keep\n-->")
        self.assertEqual(strip("``` <!--\nhide\n```\nkeep"), "keep")
        self.assertEqual(strip("~~~\n<!-- unclosed\n~~~\nkeep"), "keep")

        # Fence mark inside a comment is literal text.
        self.assertEqual(strip("<!--\n```\n-->\nkeep"), "keep")
        self.assertEqual(strip("<!--\n~~~\n-->\nkeep"), "keep")
        self.assertEqual(strip("<!-- ``` -->\nkeep"), "keep")
        self.assertEqual(strip("<!--\n```\nhide\n-->\nkeep"), "keep")

        # Unclosed comment consumes fence marks to EOF.
        self.assertEqual(strip("keep\n<!--\n```\nhide\n```\nstill"), "keep")

    def test_one_shared_reader_across_all_three_callers(self):
        self.assertIs(size_exemption.module_size_lib.strip_html_comments_and_fences, strip)
        self.assertIs(issue_atomicity.strip_html_comments_and_fences, strip)
        doc = strip.__doc__ or ""
        for phrase in ("LF", "CRLF", "CR", "0 to 3", "backticks", "tildes", "spaces or tabs"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, doc)

    def test_idempotent_on_tricky_inputs(self):
        samples = [
            "a\r\nb\rc\fd\ve\u2028f\u2029g",
            "```\n<!--\n```\nkeep\n-->",
            "<!--\n```\n-->\nkeep",
            "<!-- note -->```\nhide\n```\nkeep",
            "<!--\ncomment\n-->```\nhide\n```\nkeep",
            "```inline```\nkeep",
            "    ```\nkeep\n    ```",
            "```\nhide\n```\fmore\nstill\n```\nkeep",
            "keep <!-- unclosed\n```\nhide",
            "``<!-- c -->` <!-- unclosed",
            "<!<!-- x -->--\nhide\n-->\nkeep",
            "<!<!--\n-->--<!-- unclosed",
            "a<!<!-- x -->--\nhide\n-->b",
        ]
        for sample in samples:
            with self.subTest(sample=repr(sample)):
                once = strip(sample)
                self.assertIsInstance(once, str)
                self.assertEqual(strip(once), once)

    def test_spec_rule(self):
        cases = (
            ("<!-->x", "x"),
            ("<!--->x", "x"),
            ("p <!--> q", "p  q"),
            ("p <!---> q\nr", "p  q\nr"),
            ("<!-->\nkeep", "keep"),
            ("<!-->y<!-->x", "yx"),
            ("<!-->-->x", "-->x"),
            ("<!-->```\nhide\n```\nkeep", "keep"),
            ("<!--> <!-- u\nhide", " "),
            ("<<!--x-->!-->k", "k"),
            ("<!---->x", "x"),
            ("<!----->x", "x"),
            ("<!-- o\n<!--> tail\nkeep", " tail\nkeep"),
            ("```\n<!-->\n```\nkeep", "keep"),
        )
        for raw, want in cases:
            with self.subTest(raw=repr(raw)):
                got = strip(raw)
                self.assertEqual(got, want)
                self.assertEqual(strip(got), got)


class SizeExemptionCallerTests(unittest.TestCase):
    def test_row_endings(self):
        self.assertEqual(_size_exempt_paths(f"Note\n{EXEMPT_A}\n"), ["long.py"])
        self.assertEqual(_size_exempt_paths(f"Note\r\n{EXEMPT_A}\r\n"), ["long.py"])
        self.assertEqual(_size_exempt_paths(f"Note\r{EXEMPT_A}\r"), ["long.py"])
        self.assertEqual(_size_exempt_paths(f"```\r{EXEMPT_A}\r```\r{EXEMPT_B}\r"), ["other.py"])
        for sep in NON_ROW_BREAKS:
            with self.subTest(sep=repr(sep)):
                self.assertEqual(_size_exempt_paths(f"text{sep}{EXEMPT_A}"), [])
                self.assertEqual(_size_exempt_paths(f"text{sep}```\n{EXEMPT_A}\n```"), ["long.py"])
                self.assertEqual(_size_exempt_paths(f"```\n{EXEMPT_A}\n```{sep}\n{EXEMPT_B}\n```"), [])

    def test_fence_open_and_close(self):
        # 0..3 spaces open/close; backtick info string with backtick does not open.
        self.assertEqual(_size_exempt_paths(f"   ```\n{EXEMPT_A}\n  ```` \t\n{EXEMPT_B}"), ["other.py"])
        self.assertEqual(_size_exempt_paths(f"   ~~~`x`\n{EXEMPT_A}\n   ~~~~\t\n{EXEMPT_B}"), ["other.py"])
        self.assertEqual(_size_exempt_paths(f"    ```\n{EXEMPT_A}\n    ```"), ["long.py"])
        self.assertEqual(_size_exempt_paths(f"\t```\n{EXEMPT_A}\n\t```"), ["long.py"])
        self.assertEqual(_size_exempt_paths(f"```code```\n{EXEMPT_A}"), ["long.py"])
        self.assertEqual(_size_exempt_paths(f"``` `\n{EXEMPT_A}"), ["long.py"])
        # Non-closing fences keep EXEMPT_B hidden.
        for bad_close in ("```", "~~~", "    ````", "\t````", "```` text", "````\f", "````\u00a0"):
            with self.subTest(bad_close=repr(bad_close)):
                body = f"````\n{EXEMPT_A}\n{bad_close}\n{EXEMPT_B}\n````"
                self.assertEqual(_size_exempt_paths(body), [])

    def test_comments_and_fences_and_reread(self):
        cases = (
            (f"```\n<!--\n```\n{EXEMPT_A}\n-->", ["long.py"]),
            (f"``` <!--\n{EXEMPT_A}\n```\n{EXEMPT_B}", ["other.py"]),
            (f"<!--\n```\n-->\n{EXEMPT_A}", ["long.py"]),
            (f"<!--\n~~~\n{EXEMPT_A}\n-->\n{EXEMPT_B}", ["other.py"]),
            (f"<!-- note -->```\n{EXEMPT_A}\n```\n{EXEMPT_B}", ["other.py"]),
        )
        for body, want in cases:
            with self.subTest(body=repr(body)):
                self.assertEqual(_size_exempt_paths(body), want)
                self.assertEqual(_size_exempt_paths(strip(body)), want)

    def test_spec_rule(self):
        for marker in SPEC_MARKERS:
            with self.subTest(marker=marker):
                body = f"{marker}\n{EXEMPT_A}"
                self.assertEqual(_size_exempt_paths(body), ["long.py"])
                self.assertEqual(_size_exempt_paths(strip(body)), ["long.py"])


class DocLimitCallerTests(unittest.TestCase):
    def test_row_endings(self):
        self.assertEqual(_doc_limit("```\nModule size limit: 999 lines\n```\nModule size limit: 120 lines"), 120)
        self.assertEqual(_doc_limit("```\r\nModule size limit: 999 lines\r\n```\r\nModule size limit: 120 lines"), 120)
        self.assertEqual(_doc_limit("```\rModule size limit: 999 lines\r```\rModule size limit: 120 lines"), 120)
        for sep in NON_ROW_BREAKS:
            with self.subTest(sep=repr(sep)):
                # sep does not start a new row, so ``` after sep starts no fence.
                self.assertEqual(_doc_limit(f"text{sep}```\nModule size limit: 120 lines\n```"), 120)
                # sep after closing marks is not space/tab, so fence stays open.
                self.assertEqual(
                    _doc_limit(f"```\nModule size limit: 999 lines\n```{sep}\nModule size limit: 888 lines\n```"),
                    module_size_lib.DEFAULT_HARD_CEILING,
                )

    def test_fence_open_and_close(self):
        self.assertEqual(_doc_limit("   ```\nModule size limit: 999 lines\n  ```` \t\nModule size limit: 120 lines"), 120)
        self.assertEqual(_doc_limit("   ~~~`x`\nModule size limit: 999 lines\n   ~~~~\t\nModule size limit: 120 lines"), 120)
        self.assertEqual(_doc_limit("    ```\nModule size limit: 120 lines\n    ```"), 120)
        self.assertEqual(_doc_limit("\t```\nModule size limit: 120 lines\n\t```"), 120)
        self.assertEqual(_doc_limit("```code```\nModule size limit: 120 lines"), 120)
        self.assertEqual(_doc_limit("``` `\nModule size limit: 120 lines"), 120)
        for bad_close in ("```", "~~~", "    ````", "\t````", "```` end", "````\f", "````\u00a0"):
            with self.subTest(bad_close=repr(bad_close)):
                doc = f"````\nModule size limit: 999 lines\n{bad_close}\nModule size limit: 888 lines\n````"
                self.assertEqual(_doc_limit(doc), module_size_lib.DEFAULT_HARD_CEILING)

    def test_comments_and_fences_and_reread(self):
        cases = (
            ("```\n<!--\n```\nModule size limit: 120 lines\n-->", 120),
            ("``` <!--\nModule size limit: 999 lines\n```\nModule size limit: 120 lines", 120),
            ("<!--\n```\n-->\nModule size limit: 120 lines", 120),
            ("<!--\n~~~\nModule size limit: 999 lines\n-->\nModule size limit: 120 lines", 120),
            ("<!-- note -->```\nModule size limit: 999 lines\n```\nModule size limit: 120 lines", 120),
        )
        for doc, want in cases:
            for fname in ("CLAUDE.md", "AGENTS.md"):
                with self.subTest(fname=fname, doc=repr(doc)):
                    self.assertEqual(_doc_limit(doc, fname), want)
                    self.assertEqual(_doc_limit(strip(doc), fname), want)

    def test_spec_rule(self):
        for marker in SPEC_MARKERS:
            doc = f"{marker}\nModule size limit: 120 lines"
            for fname in ("CLAUDE.md", "AGENTS.md"):
                with self.subTest(marker=marker, fname=fname):
                    with tempfile.TemporaryDirectory() as tmp:
                        repo = Path(tmp)
                        (repo / fname).write_text(doc, encoding="utf-8")
                        self.assertEqual(module_size_lib._extract_doc_limit(repo), 120)
                    self.assertEqual(_doc_limit(strip(doc), fname), 120)


class IssueAtomicityCallerTests(unittest.TestCase):
    def test_row_endings(self):
        self.assertTrue(_atomicity_blocked(FIVE_FILES))
        self.assertTrue(_atomicity_blocked(FIVE_FILES.replace("\n", "\r\n")))
        self.assertTrue(_atomicity_blocked(FIVE_FILES.replace("\n", "\r")))
        self.assertFalse(_atomicity_blocked(f"```\r{FIVE_FILES.replace(chr(10), chr(13))}\r```"))
        self.assertFalse(_atomicity_blocked(f"{FIVE_FILES.replace(chr(10), chr(13))}\r{ESCAPE}"))

        # Non-CR/LF separators do not end a row in either the reader or issue_atomicity.py.
        for sep in NON_ROW_BREAKS:
            with self.subTest(sep=repr(sep)):
                # Heading after sep is not a new row, so no Files section starts.
                self.assertFalse(_atomicity_blocked(f"intro{sep}{FIVE_FILES}"))
                # Escape hatch after sep is not a new row, so five files still block.
                self.assertTrue(_atomicity_blocked(f"{FIVE_FILES}\nnote{sep}{ESCAPE}"))
                self.assertTrue(_atomicity_blocked(f"{FIVE_FILES}\n{sep}{ESCAPE}"))
                # Heading after sep inside Files does not close the section early.
                self.assertTrue(_atomicity_blocked(f"### Files\n- a.py\n- b.py\n- c.py\n- d.py{sep}## Next\n- e.py"))
                # Fence mark after sep does not open a fence, so five files still block.
                self.assertTrue(_atomicity_blocked(f"text{sep}```\n{FIVE_FILES}\n```"))
                # Non-space/tab after closing fence keeps the fence open.
                self.assertFalse(_atomicity_blocked(f"```\n{FIVE_FILES}\n```{sep}\n{FIVE_FILES}\n```"))

    def test_fence_open_and_close(self):
        self.assertFalse(_atomicity_blocked(f"   ```\n{FIVE_FILES}\n  ```` \t"))
        self.assertFalse(_atomicity_blocked(f"   ~~~`x`\n{FIVE_FILES}\n   ~~~~\t"))
        self.assertTrue(_atomicity_blocked(f"    ```\n{FIVE_FILES}\n    ```"))
        self.assertTrue(_atomicity_blocked(f"\t```\n{FIVE_FILES}\n\t```"))
        self.assertTrue(_atomicity_blocked(f"```code```\n{FIVE_FILES}"))
        self.assertTrue(_atomicity_blocked(f"``` `\n{FIVE_FILES}"))
        for bad_close in ("```", "~~~", "    ````", "\t````", "```` end", "````\f", "````\u00a0"):
            with self.subTest(bad_close=repr(bad_close)):
                # Bad closer does not end the fence, so a hidden escape hatch stays hidden.
                body = f"{FIVE_FILES}\n````\ncode\n{bad_close}\n{ESCAPE}\n````"
                self.assertTrue(_atomicity_blocked(body))

    def test_comments_and_fences_and_reread(self):
        cases = (
            (f"```\n<!--\n```\n{FIVE_FILES}\n-->", True),
            (f"``` <!--\n{FIVE_FILES}\n```\n{FIVE_FILES}\n{ESCAPE}", False),
            (f"<!--\n```\n-->\n{FIVE_FILES}", True),
            (f"{FIVE_FILES}\n<!--\n~~~\n{ESCAPE}\n-->", True),
            (f"<!-- note -->```\n{FIVE_FILES}\n```", False),
            (f"{FIVE_FILES}\n<!-- note -->```\n{ESCAPE}\n```", True),
        )
        for body, want in cases:
            with self.subTest(body=repr(body)):
                self.assertEqual(_atomicity_blocked(body), want)
                self.assertEqual(_atomicity_blocked(strip(body)), want)

    def test_spec_rule(self):
        for marker in SPEC_MARKERS:
            with self.subTest(marker=marker):
                body = f"{marker}\n{SIX_FILES}"
                self.assertTrue(_atomicity_blocked(body))
                self.assertTrue(_atomicity_blocked(strip(body)))


if __name__ == "__main__":
    unittest.main()
