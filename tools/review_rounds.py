#!/usr/bin/env python3
"""Count non-PASS PR review rounds and resolve parent PRs on split follow-up tickets."""
import argparse
import json
import re
import subprocess
import sys

ESCALATE_THRESHOLD = 4
NON_PASS_VERDICT = re.compile(r"^(?:BLOCK|REVIEW)\b")
PARENT_PR_RE = re.compile(
    r"(?im)^[ \t]*Parent[ \t]+PR:[ \t]*(?:#|PR[ \t]*#?|https?://github\.com/([^/\s]+/[^/\s]+)/pull/)?(\d+)\b"
)


class RoundLookupError(Exception):
    """Raised when GitHub review or issue metadata cannot be read or parsed."""


def first_line(review):
    """Return the first line of a review body without trailing carriage return."""
    return (review.get("body") or "").split("\n", 1)[0].rstrip("\r")


def count_non_pass_rounds(reviews):
    """Count submitted PR reviews whose first line starts with BLOCK or REVIEW."""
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
        if NON_PASS_VERDICT.match(first_line(rev)):
            count += 1
    return count


def parse_parent_pr(body, repo=None):
    """Return parent PR number from a `Parent PR: #<n>` line, or None."""
    for match in PARENT_PR_RE.finditer(body or ""):
        link_repo, num = match.group(1), match.group(2)
        if link_repo and repo and link_repo.lower() != repo.lower():
            continue
        return int(num)
    return None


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


def fetch_issue_body(repo, ticket, timeout=30):
    """Fetch the body text of `ticket` in `repo` (`owner/name`)."""
    data = _run_gh_json(
        ["gh", "issue", "view", str(int(ticket)), "-R", repo, "--json", "body"],
        timeout=timeout,
    )
    if not isinstance(data, dict):
        raise RoundLookupError("unexpected issue payload for #%s" % ticket)
    body = data.get("body")
    return body if isinstance(body, str) else ""


def resolve_round_count(repo, pr=None, ticket=None, timeout=30):
    """Return {'pr': int|None, 'parent_pr': int|None, 'rounds': int} for a PR or split ticket."""
    if not repo or "/" not in repo:
        raise RoundLookupError("invalid repo: %r" % (repo,))
    if pr is not None:
        pr_num = int(pr)
        rounds = count_non_pass_rounds(fetch_pr_reviews(repo, pr_num, timeout=timeout))
        return {"pr": pr_num, "parent_pr": None, "rounds": rounds}
    if ticket is not None:
        parent_pr = parse_parent_pr(fetch_issue_body(repo, int(ticket), timeout=timeout), repo=repo)
        if parent_pr is None:
            return {"pr": None, "parent_pr": None, "rounds": 0}
        rounds = count_non_pass_rounds(fetch_pr_reviews(repo, parent_pr, timeout=timeout))
        return {"pr": parent_pr, "parent_pr": parent_pr, "rounds": rounds}
    return {"pr": None, "parent_pr": None, "rounds": 0}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", required=True, help="GitHub owner/repo")
    ap.add_argument("--pr", type=int, help="PR number to count non-PASS rounds on")
    ap.add_argument("--ticket", type=int, help="Follow-up ticket number that may name Parent PR")
    ap.add_argument("--json", action="store_true", help="Emit JSON result")
    args = ap.parse_args(argv)
    try:
        res = resolve_round_count(args.repo, pr=args.pr, ticket=args.ticket)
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
