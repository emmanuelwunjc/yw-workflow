#!/usr/bin/env python3
"""Count non-PASS PR review rounds from trusted reviewer logins."""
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


class RoundLookupError(Exception):
    """Raised when GitHub review metadata cannot be read or parsed."""


def first_line(review):
    """Return the first line of a review body without trailing carriage return."""
    return (review.get("body") or "").split("\n", 1)[0].rstrip("\r")


def count_non_pass_rounds(reviews, trusted_logins=TRUSTED_REVIEWER_LOGINS):
    """Count submitted PR reviews from trusted logins starting with BLOCK or REVIEW."""
    trusted = set(trusted_logins)
    count = 0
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
        if NON_PASS_VERDICT.match(first_line(rev)):
            count += 1
    return count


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


def resolve_round_count(repo, pr, timeout=30):
    """Return {'pr': int, 'rounds': int} for a PR."""
    if not repo or "/" not in repo:
        raise RoundLookupError("invalid repo: %r" % (repo,))
    pr_num = int(pr)
    rounds = count_non_pass_rounds(fetch_pr_reviews(repo, pr_num, timeout=timeout))
    return {"pr": pr_num, "rounds": rounds}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", required=True, help="GitHub owner/repo")
    ap.add_argument("--pr", type=int, required=True, help="PR number to count non-PASS rounds on")
    ap.add_argument("--json", action="store_true", help="Emit JSON result")
    args = ap.parse_args(argv)
    try:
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
