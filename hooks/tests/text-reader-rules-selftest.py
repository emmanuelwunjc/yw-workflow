#!/usr/bin/env python3
"""Self-test for Markdown spec rules in hooks/text_reader.py and its three callers."""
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
EXEMPT_A = "size-exemption: long.py | one-line repair"
OVER_LIMIT = "## Files\n- a.py\n- b.py\n- c.py\n- d.py\n- e.py\n- f.py"
ESCAPE = "Split exemption: shared contract change across five files."

LITERAL_PREFIXES = (
    "Note <!-- literal",
    "Use `<!--` in prose",
    "Use ``<!--`` in prose",
    "```<!--```",
    "`<!--`",
    r"\<!-- literal",
    r"   \<!-- literal",
    r"Note \<!-- literal",
    "    <!-- literal",
    "     <!-- literal",
    "\t<!-- literal",
)

BLOCK_PREFIXES = ("<!--", " <!--", "  <!--", "   <!--", "- <!--", "1. <!--", "> <!--", ">> <!--", "><!--")

MULTILINE_FORMS = (
    "<!--\n\n{directive}\n-->",
    "- <!--\n{directive}\n-->",
)


def _size_exempt_paths(pr_body: str) -> list[str]:
    review = {
        "id": 1,
        "state": "COMMENTED",
        "commit_id": HEAD,
        "user": {"login": review_verdict.REVIEWER_LOGIN},
        "body": f"PASS\n\n{EXEMPT_A}",
        "submitted_at": "2026-01-01T00:00:01Z",
    }

    def fake_api(path, paginate=False):
        if path == "repos/o/r/pulls/7":
            return {"head": {"sha": HEAD}, "body": pr_body}
        return [[review]]

    with mock.patch.object(review_verdict, "api", fake_api):
        return sorted(size_exemption.exempt_paths("o/r", "7", HEAD))


def _extract_doc_limit(doc_text: str, filename: str = "CLAUDE.md"):
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        (repo / filename).write_text(doc_text, encoding="utf-8")
        return module_size_lib._extract_doc_limit(repo)


def _atomicity_blocked(body: str) -> bool:
    call = SimpleNamespace(title="Feat", labels=[], body=body)
    err = issue_atomicity.validate_atomicity(call)
    return err is not None and err.startswith("Atomicity:")


class ReaderSpecPositionTests(unittest.TestCase):
    def test_literal_cases_and_reread(self):
        cases = (
            ("Note <!-- literal\nkeep", "Note <!-- literal\nkeep"),
            ("Note <!-- closed --> tail\nkeep", "Note  tail\nkeep"),
            ("a <!-- x --> b <!-- literal\nkeep", "a  b <!-- literal\nkeep"),
            ("keep <!-- literal\n```\nhide\n```\nafter", "keep <!-- literal\nafter"),
            ("p <!--> <!-- literal\nkeep", "p  <!-- literal\nkeep"),
            ("`<!--`\nkeep", "`<!--`\nkeep"),
            ("``<!--``\nkeep", "``<!--``\nkeep"),
            ("`` `<!--` ``\nkeep", "`` `<!--` ``\nkeep"),
            ("```<!--```\nkeep", "```<!--```\nkeep"),
            ("`<!-- x -->`\nkeep", "`<!-- x -->`\nkeep"),
            ("`<!--` hello -->\nkeep", "`<!--` hello -->\nkeep"),
            ("`<!--` <!-- x -->\nkeep", "`<!--` \nkeep"),
            ("` <!-- x -->\nkeep", "` \nkeep"),
            ("` <!-- literal\nkeep", "` <!-- literal\nkeep"),
            ("`` `<!--`\nkeep", "`` `<!--`\nkeep"),
            ("``<!-- x -->`\nhide\n```\nkeep", "keep"),
            (r"\<!--" + "\nkeep", r"\<!--" + "\nkeep"),
            (r"   \<!--" + "\nkeep", r"   \<!--" + "\nkeep"),
            (r"\<!-- x -->" + "\nkeep", r"\<!-- x -->" + "\nkeep"),
            (r"\\<!-- x -->" + "\nkeep", r"\\" + "\nkeep"),
            (r"\\<!-- literal" + "\nkeep", r"\\<!-- literal" + "\nkeep"),
            (r"\\\<!-- x -->" + "\nkeep", r"\\\<!-- x -->" + "\nkeep"),
            (r"\`<!-- x -->`" + "\nkeep", r"\``" + "\nkeep"),
            (r"`a\`<!-- x -->" + "\nkeep", r"`a\`" + "\nkeep"),
            (r"`a\`<!-- literal" + "\nkeep", r"`a\`<!-- literal" + "\nkeep"),
            (r"<!-- \-->keep", "keep"),
            ("<!--\nhide\nkeep", ""),
            (" <!--\nhide\nkeep", " "),
            ("  <!--\nhide\nkeep", "  "),
            ("   <!--\nhide\nkeep", "   "),
            ("- <!--\nhide\nkeep", "- "),
            ("1. <!--\nhide\nkeep", "1. "),
            ("> <!--\nhide\nkeep", "> "),
            ("><!--\nhide\nkeep", ">"),
            (">> <!--\nhide\nkeep", ">> "),
            (">><!--\nhide\nkeep", ">>"),
            ("> - <!--\nhide\nkeep", "> - "),
            ("    - <!--\nkeep", "    - <!--\nkeep"),
            ("    <!--\nkeep", "    <!--\nkeep"),
            ("     <!--\nkeep", "     <!--\nkeep"),
            ("\t<!--\nkeep", "\t<!--\nkeep"),
            ("    <!-- x -->\nkeep", "    \nkeep"),
            ("<!-- x -->   <!-- u\nhide", "   "),
            ("<!-- x -->    <!-- u\nkeep", "    <!-- u\nkeep"),
            ("<!-- ` -->\nkeep", "keep"),
            ("a<!<!-- x -->--\nhide\n-->b", "ab"),
            ("  <!--\n-->  <!-- u\nkeep", "    <!-- u\nkeep"),
            (" <!--\n--> <!-- u\nhide", "  "),
            ("<!--\n\nhidden\n-->\nkeep", "keep"),
            ("Note <!--\nhidden\n-->\nkeep", "Note \nkeep"),
            ("- <!--\nhidden\n  -->\nkeep", "- \nkeep"),
            ("- [ ] item <!--\nhidden\n-->\nkeep", "- [ ] item \nkeep"),
            ("- item\n\n    <!--\n\n    hidden\n    -->\nkeep", "- item\n\n    \nkeep"),
            ("a 1 <!-- was:\na 2\n-->", "a 1 "),
            ("Note <!-- literal\n\n## Files\n<!-- real -->\nkeep", "Note <!-- literal\n\n## Files\nkeep"),
            ("Note <!-- literal\n## Files\nA --> B", "Note <!-- literal\n## Files\nA --> B"),
        )
        for raw, want in cases:
            with self.subTest(raw=repr(raw)):
                got = strip(raw)
                self.assertEqual(got, want)
                self.assertEqual(strip(got), got)
                self.assertEqual(strip(raw, mark="\0").replace("\0", ""), want)
        self.assertEqual(strip.__module__, "text_reader")


class CallerSpecPositionTests(unittest.TestCase):
    def test_size_exemption_caller(self):
        for prefix in LITERAL_PREFIXES:
            body = f"{prefix}\n{EXEMPT_A}"
            with self.subTest(prefix=repr(prefix)):
                self.assertEqual(_size_exempt_paths(body), ["long.py"])
                self.assertEqual(_size_exempt_paths(strip(body)), ["long.py"])
        for prefix in BLOCK_PREFIXES:
            body = f"{prefix}\n{EXEMPT_A}"
            with self.subTest(block_prefix=repr(prefix)):
                self.assertEqual(_size_exempt_paths(body), [])
        for form in MULTILINE_FORMS:
            body = form.format(directive=EXEMPT_A)
            with self.subTest(form=repr(form)):
                self.assertEqual(_size_exempt_paths(body), [])

    def test_doc_limit_caller(self):
        for fname in ("CLAUDE.md", "AGENTS.md"):
            for prefix in LITERAL_PREFIXES:
                doc = f"{prefix}\nModule size limit: 120 lines"
                with self.subTest(fname=fname, prefix=repr(prefix)):
                    self.assertEqual(_extract_doc_limit(doc, fname), 120)
                    self.assertEqual(_extract_doc_limit(strip(doc), fname), 120)
            for prefix in BLOCK_PREFIXES:
                doc = f"{prefix}\nModule size limit: 120 lines"
                with self.subTest(fname=fname, block_prefix=repr(prefix)):
                    self.assertIsNone(_extract_doc_limit(doc, fname))
            for form in MULTILINE_FORMS:
                doc = form.format(directive="Module size limit: 5000 lines")
                with self.subTest(fname=fname, form=repr(form)):
                    self.assertIsNone(_extract_doc_limit(doc, fname))
            after_val = "Module size limit: 120 lines <!-- was:\nModule size limit: 300 lines\n-->"
            with self.subTest(fname=fname, case="after_value"):
                self.assertEqual(_extract_doc_limit(after_val, fname), 120)

    def test_atomicity_caller(self):
        for prefix in LITERAL_PREFIXES:
            body = f"{prefix}\n{OVER_LIMIT}"
            with self.subTest(prefix=repr(prefix)):
                self.assertTrue(_atomicity_blocked(body))
                self.assertTrue(_atomicity_blocked(strip(body)))
        for prefix in BLOCK_PREFIXES:
            body = f"{prefix}\n{OVER_LIMIT}"
            with self.subTest(block_prefix=repr(prefix)):
                self.assertFalse(_atomicity_blocked(body))
        for form in MULTILINE_FORMS:
            wrapped = form.format(directive=ESCAPE)
            for body in (f"{OVER_LIMIT}\n{wrapped}", f"{wrapped}\n{OVER_LIMIT}"):
                with self.subTest(body=repr(body)):
                    self.assertTrue(_atomicity_blocked(body))


if __name__ == "__main__":
    unittest.main()
