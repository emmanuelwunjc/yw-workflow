#!/usr/bin/env python3
"""Say whether a ticket passed Loop 1 plan review, so a builder may start on it.

Usage: python3 tools/loop1_verdict.py <issue> -R <owner/repo>
Exit 0 and print the passing comment's URL (or its id) when the ticket may be built.
Exit 1 and print the reason when it may not. Exit 2 on bad arguments. Issue #706.

A verdict is an issue comment whose first line is `PASS`, `BLOCK <n>` or `REVIEW <n>`,
the same grammar as tools/review_verdict.py (Loop 2 for pull requests). The check
passes when all hold:
  1. The target is an issue, not a pull request.
  2. It is open. An answer with no `state` counts as not open.
  3. It does not carry the `needs-plan-review` label.
  4. Its newest verdict is a PASS posted by REVIEWER_LOGIN.
A PASS from any other login is dropped before the newest is picked, so it never
counts and never masks a valid PASS. A BLOCK or REVIEW from any login stays, so a
newer stop always wins over an older PASS. Any API error or odd JSON fails closed.
Test: python3 hooks/tests/loop1-plan-guard-selftest.py (a fake gh, no network).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from review_verdict import REVIEWER_LOGIN, VERDICT, Refuse, api, first_line  # noqa: E402

HOLD_LABEL = "needs-plan-review"


def newest_verdict(comments):
    found = [c for c in comments if VERDICT.match(first_line(c))
             and (first_line(c) != "PASS" or (c.get("user") or {}).get("login") == REVIEWER_LOGIN)]
    return max(found, key=lambda c: (c.get("created_at") or "", c["id"])) if found else None


def check(repo, issue):
    meta = api("repos/%s/issues/%s" % (repo, issue))
    if "pull_request" in meta:
        raise Refuse("#%s is a pull request, and Loop 1 reviews tickets" % issue)
    state = meta.get("state")
    if not isinstance(state, str) or state != "open":
        raise Refuse("#%s is not open (state: %r). Reopen it or file a new ticket" % (issue, state))
    if HOLD_LABEL in [l["name"] for l in meta.get("labels") or []]:
        raise Refuse("#%s carries %s" % (issue, HOLD_LABEL))
    comments = [c for page in api("repos/%s/issues/%s/comments" % (repo, issue), paginate=True)
                for c in page]
    v = newest_verdict(comments)
    if v is None:
        raise Refuse("no PASS: #%s has no plan verdict (a PASS counts only from %s)" % (issue, REVIEWER_LOGIN))
    if first_line(v) != "PASS":
        raise Refuse("no PASS: the newest verdict on #%s is %s (%s)"
                     % (issue, first_line(v), v.get("html_url", v["id"])))
    return v.get("html_url") or str(v["id"])


def main(argv):
    if len(argv) != 3 or argv[1] != "-R" or not argv[0].isdigit() or "/" not in argv[2]:
        sys.stderr.write("usage: loop1_verdict.py <issue> -R <owner/repo>\n")
        return 2
    try:
        print(check(argv[2], argv[0]))
    except Refuse as e:
        print("not buildable: %s" % e)
        return 1
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        print("not buildable: GitHub sent data the check cannot read: %r" % e)
        return 1
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # the messages hold text that this program read
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main(sys.argv[1:]))
