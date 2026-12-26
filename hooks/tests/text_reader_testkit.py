#!/usr/bin/env python3
"""Shared fixtures and caller runners for hooks/tests/text-reader-selftest.py."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
HOOKS_DIR = TESTS_DIR.parent
REPO_ROOT = HOOKS_DIR.parent
if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))
if str(REPO_ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "tools"))

import issue_atomicity  # noqa: E402
import module_size_lib  # noqa: E402
import review_verdict  # noqa: E402
import size_exemption  # noqa: E402
import text_reader  # noqa: E402

strip = module_size_lib.strip_html_comments_and_fences

HEAD = "a" * 40
NON_ROW_BREAKS = ("\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")
EXEMPT_A = "size-exemption: long.py | one-line repair"
EXEMPT_B = "size-exemption: other.py | one-line repair"
FIVE_FILES = "### Files\n- a.py\n- b.py\n- c.py\n- d.py\n- e.py"
SIX_FILES = "## Files\n- a.py\n- b.py\n- c.py\n- d.py\n- e.py\n- f.py"
SPEC_MARKERS = ("<!-->", "<!--->")
ESCAPE = "Split exemption: shared contract change across five files."

CALLER_NON_OPENERS = (
    ("    ```", "    ```"),
    ("\t```", "\t```"),
    ("``", "``"),
    ("~~", "~~"),
    ("```code```", ""),
    ("``` `", ""),
)
CALLER_NON_CLOSERS = (
    ("````", "```"),
    ("````", "~~~"),
    ("```", "~~~"),
    ("~~~", "```"),
    ("```", "``"),
    ("~~~", "~~"),
    ("````", "    ````"),
    ("````", "\t````"),
    ("````", "```` end"),
    ("````", "````\f"),
    ("````", "````\u00a0"),
)


def size_exempt_paths(pr_body: str) -> list[str]:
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


def doc_limit(doc_text: str, filename: str = "CLAUDE.md") -> int:
    """Run hooks/module_size_lib.load_module_size_config on a temp repo doc."""
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        (repo / filename).write_text(doc_text, encoding="utf-8")
        return module_size_lib.load_module_size_config(repo).hard_ceiling


def atomicity_blocked(body: str) -> bool:
    """Return True when hooks/issue_atomicity.validate_atomicity blocks body."""
    call = SimpleNamespace(title="Feat", labels=[], body=body)
    err = issue_atomicity.validate_atomicity(call)
    return err is not None and err.startswith("Atomicity:")
