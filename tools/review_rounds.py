#!/usr/bin/env python3
"""Read PR review verdicts from trusted reviewer logins: non-PASS round count, and latest verdict."""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
from review_verdict import REVIEWER_LOGIN  # noqa: E402

ESCALATE_THRESHOLD = 4
NON_PASS_VERDICT = re.compile(r"^(?:BLOCK|REVIEW)\b")
TRUSTED_REVIEWER_LOGINS = (REVIEWER_LOGIN,)
# A follow-up ticket after a four-round split names its parent on its own line.
PARENT_PR_RE = re.compile(
    r"(?im)^[ \t]*Parent[ \t]+PR:[ \t]*(?:#|PR[ \t]*#?|https?://github\.com/([^/\s]+/[^/\s]+)/pull/)?(\d+)\b"
)

# Any line that starts like one, also as a list item or in bold.
PARENT_PR_LINE_RE = re.compile(r"(?im)^[ \t>*_-]*Parent[ \t]+PR[ \t*_]*:.*$")


class RoundLookupError(Exception):
    """Raised when GitHub review metadata cannot be read or parsed."""


def first_line(review):
    """Return the first line of a review body without trailing carriage return."""
    return (review.get("body") or "").split("\n", 1)[0].rstrip("\r")


def trusted_submitted(reviews, trusted_logins=TRUSTED_REVIEWER_LOGINS):
    """Yield the submitted PR reviews of trusted logins."""
    trusted = set(trusted_logins)
    for rev in reviews:
        if not isinstance(rev, dict):
            continue
        if (rev.get("state") or "").upper() == "PENDING":
            continue
        if "submitted_at" in rev and rev.get("submitted_at") is None:
            continue
        if "submittedAt" in rev and rev.get("submittedAt") is None:
            continue
        login = (rev.get("user") or {}).get("login")
        if login not in trusted:
            continue
        yield rev


def count_non_pass_rounds(reviews, trusted_logins=TRUSTED_REVIEWER_LOGINS):
    """Count submitted PR reviews from trusted logins starting with BLOCK or REVIEW."""
    return sum(bool(NON_PASS_VERDICT.match(first_line(r))) for r in trusted_submitted(reviews, trusted_logins))


def latest_verdict_is_pass(reviews, trusted_logins=TRUSTED_REVIEWER_LOGINS):
    """True when the newest trusted verdict (PASS, BLOCK or REVIEW) is a COMMENTED review that says PASS."""
    verdicts = [r for r in trusted_submitted(reviews, trusted_logins)
                if first_line(r) == "PASS" or NON_PASS_VERDICT.match(first_line(r))]
    if not verdicts:
        return False
    newest = max(verdicts, key=lambda r: (r.get("submitted_at") or "", r.get("id") or 0))
    return first_line(newest) == "PASS" and newest.get("state") == "COMMENTED"


def _run_gh_json(cmd, timeout=30):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RoundLookupError("%s failed: %s" % (" ".join(cmd[:4]), exc))
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[:200]
        raise RoundLookupError("%s failed: %s" % (" ".join(cmd[:4]), detail or "exit %d" % proc.returncode))
    try:
        return json.loads(proc.stdout)
    except ValueError as exc:
        raise RoundLookupError("%s returned invalid JSON: %s" % (" ".join(cmd[:4]), exc))


def fetch_pr_reviews(repo, pr, timeout=30):
    """Fetch all review objects for `pr` in `repo` (`owner/name`)."""
    data = _run_gh_json(
        ["gh", "api", "repos/%s/pulls/%d/reviews" % (repo, int(pr)), "--paginate", "--slurp"],
        timeout=timeout,
    )
    if not isinstance(data, list):
        raise RoundLookupError("unexpected PR reviews payload for PR #%s" % pr)
    if data and all(isinstance(page, list) for page in data):
        return [item for page in data for item in page]
    return data


def parse_parent_pr(body, repo=None):
    """Return the PR number of a `Parent PR: #<n>` line, or None when the body has no such line.

    A line that cannot be read, or names another repo, raises: 0 rounds would hide a stuck ticket.
    """
    for match in PARENT_PR_RE.finditer(body or ""):
        link_repo, num = match.groups()
        if not (link_repo and repo and link_repo.lower() != repo.lower()):
            return int(num)
    bad = PARENT_PR_LINE_RE.search(body or "")
    if bad:
        raise RoundLookupError("cannot read %r: write `Parent PR: #<n>` for a PR of %s"
                               % (bad.group(0).strip(), repo or "this repo"))
    return None


def fetch_issue_body(repo, ticket, timeout=30):
    """Fetch the body text of issue `ticket` in `repo`."""
    data = _run_gh_json(["gh", "issue", "view", str(int(ticket)), "-R", repo, "--json", "body"], timeout=timeout)
    if not isinstance(data, dict):
        raise RoundLookupError("unexpected issue payload for #%s" % ticket)
    return data.get("body") or ""


def resolve_round_count(repo, pr=None, timeout=30, ticket=None):
    """Return {'pr': int|None, 'rounds': int} for a PR, or for the parent PR of `ticket`."""
    if not repo or "/" not in repo:
        raise RoundLookupError("invalid repo: %r" % (repo,))
    if pr is None and ticket is not None:
        pr = parse_parent_pr(fetch_issue_body(repo, ticket, timeout=timeout), repo=repo)
    if pr is None:
        return {"pr": None, "rounds": 0}
    pr_num = int(pr)
    rounds = count_non_pass_rounds(fetch_pr_reviews(repo, pr_num, timeout=timeout))
    return {"pr": pr_num, "rounds": rounds}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", required=True, help="GitHub owner/repo")
    ap.add_argument("--pr", type=int, required=True, help="PR number to count non-PASS rounds on")
    ap.add_argument("--latest-pass", action="store_true",
                    help="Count nothing: exit 0 when the latest trusted verdict is PASS, else 1")
    ap.add_argument("--json", action="store_true", help="Emit JSON result")
    args = ap.parse_args(argv)
    try:
        if args.latest_pass:
            return 0 if latest_verdict_is_pass(fetch_pr_reviews(args.repo, args.pr)) else 1
        res = resolve_round_count(args.repo, args.pr)
    except (RoundLookupError, ValueError) as exc:
        sys.stderr.write("review_rounds: %s\n" % exc)
        return 1
    if args.json:
        print(json.dumps(res))
    else:
        print(res["rounds"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
