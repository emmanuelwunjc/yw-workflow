#!/usr/bin/env python3
"""Say which long files a reviewer let through the size check of one pull request.

The writer puts `size-exemption: <path> | <reason>` in the pull request text. A
path counts only when the head of the pull request is the head of the event, and
the newest verdict (tools/review_verdict.py) is a PASS at that head that holds
the identical line directly below its verdict row. Blank rows are permitted
there, and the first other row ends the list. Lines of the pull request text in
code fences or HTML comments do not count. A GitHub answer that fails or cannot
be read gives no path.
Tests: python3 tools/test_check_module_size.py
       python3 hooks/tests/size-exemption-reject-selftest.py
"""
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
import module_size_lib  # noqa: E402
import review_verdict  # noqa: E402

LINE = re.compile(r"^size-exemption: (?P<path>.+?) \| (?P<reason>.*\S.*)$")
_EMPTY_SEPARATORS = " \t\u00a0\u200b\u200c\u200d\ufeff"


def _lines(text):
    """Return the exemption lines of a text as {whole line: (path, reason)}."""
    # The strip also changes CRLF and lone CR to LF: text from the web page can use either.
    shown = module_size_lib.strip_html_comments_and_fences(text).split("\n")
    matches = (LINE.match(row.rstrip(" \t")) for row in shown)
    return {m.group(0): (m.group("path"), m.group("reason")) for m in matches if m}


def _accepted(body):
    """Return the exemption rows directly below the verdict row.

    Empty separator rows and HTML comment rows are skipped; code fences stay
    intact so a fence below the verdict stops the scan.
    """
    rows = set()
    in_comment = False
    for raw in (body or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")[1:]:
        row, in_comment, had = module_size_lib.strip_html_comments_on_row(raw, in_comment)
        if had:
            while not in_comment:
                row, in_comment, changed = module_size_lib.strip_html_comments_on_row(row, False)
                if not changed:
                    break
        row = row.rstrip(" \t")
        if LINE.match(row):
            rows.add(row)
        elif row.strip(_EMPTY_SEPARATORS):
            break
    return rows


def exempt_paths(repo, pr, head):
    """Return {path: reason} for the accepted lines; the keys are the exempt paths."""
    try:
        pull = review_verdict.api("repos/%s/pulls/%s" % (repo, pr))
        if pull["head"]["sha"] != head:
            print("size exemption: the head of PR %s is %s, and this run checks %s"
                  % (pr, pull["head"]["sha"], head), file=sys.stderr)
            return {}
        asked = _lines(pull["body"])
        if not asked:
            return {}
        pages = review_verdict.api("repos/%s/pulls/%s/reviews" % (repo, pr), paginate=True)
        verdict = review_verdict.newest_verdict([r for page in pages for r in page])
        if (verdict is None or review_verdict.first_line(verdict) != "PASS"
                or verdict["commit_id"] != head):
            return {}
        accepted = _accepted(verdict["body"])
        return dict(asked[line] for line in asked if line in accepted)
    except (review_verdict.Refuse, AttributeError, KeyError, TypeError, ValueError) as exc:
        print("size exemption: cannot read GitHub: %s" % exc, file=sys.stderr)
        return {}
