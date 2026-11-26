#!/usr/bin/env python3
"""Say whether a PR may merge: its newest verdict is PASS, for the change at the head.

Usage: python3 tools/review_verdict.py <pr> -R <owner/repo>
Exit 0 and print the reviewed commit when the PR may merge. Exit 1 and print
the reason when it may not. Exit 2 on bad arguments. Issue #344.

A verdict is a COMMENTED review whose body's first line is `PASS`, `BLOCK <n>`
or `REVIEW <n>`. Only an exact `PASS` lets a merge through. A first line whose
first word is `BLOCK` or `REVIEW` counts as a stop in any form, e.g. a bare
`REVIEW`, so a loose verdict can never leave an older PASS as the newest.
Post one pinned to the commit you read:

    gh api repos/<owner>/<repo>/pulls/<n>/reviews -f commit_id=<sha> \
      -f event=COMMENT -F body=@<file>

The check passes when both hold:
  1. The newest verdict is PASS. A newer BLOCK or REVIEW wins over an older PASS.
  2. The PR's change at the reviewed commit equals its change at the head. Each
     side is the file patches of compare/<base>...<commit>, with the hunk
     headers removed, so an update-branch merge of the base still matches.
Any API error, or a file whose patch GitHub left out, fails the check.
Test: python3 tools/test_review_verdict.py (a fake gh, no network).
"""
import json
import re
import subprocess
import sys

VERDICT = re.compile(r"^(PASS$|BLOCK\b|REVIEW\b)")
# GitHub's compare lists at most 300 files, so a list that long can be cut short.
MAX_FILES = 300


class Refuse(Exception):
    pass


def api(path, paginate=False):
    cmd = ["gh", "api", path] + (["--paginate", "--slurp"] if paginate else [])
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise Refuse("gh api %s failed: %s" % (path, p.stderr.strip()))
    return json.loads(p.stdout)


def newest_verdict(reviews):
    found = [r for r in reviews if r.get("state") == "COMMENTED"
             and VERDICT.match((r.get("body") or "").split("\n", 1)[0].rstrip("\r"))]
    if not found:
        return None
    return max(found, key=lambda r: (r.get("submitted_at") or "", r["id"]))


def change(repo, base, sha):
    files = api("repos/%s/compare/%s...%s" % (repo, base, sha)).get("files", [])
    if len(files) >= MAX_FILES:
        raise Refuse("compare %s...%s lists %d files, so it may be cut short" % (base, sha, len(files)))
    out = {}
    for f in files:
        if "patch" not in f:
            raise Refuse("GitHub gives no patch for %s at %s, so the check cannot compare it"
                         % (f["filename"], sha))
        body = re.sub(r"^@@ [^\n]*", "@@", f["patch"], flags=re.MULTILINE)
        out[f["filename"]] = (f.get("status"), f.get("previous_filename"), body)
    return out


def check(repo, pr):
    reviews = [r for page in api("repos/%s/pulls/%s/reviews" % (repo, pr), paginate=True)
               for r in page]
    v = newest_verdict(reviews)
    if v is None:
        raise Refuse("no PASS: PR %s has no verdict review" % pr)
    word = v["body"].split("\n", 1)[0].rstrip("\r")
    if word != "PASS":
        raise Refuse("no PASS: the newest verdict on PR %s is %s (%s)" % (pr, word, v.get("html_url", v["id"])))
    pull = api("repos/%s/pulls/%s" % (repo, pr))
    head, base, reviewed = pull["head"]["sha"], pull["base"]["ref"], v["commit_id"]
    if reviewed != head and change(repo, base, reviewed) != change(repo, base, head):
        raise Refuse("the change of PR %s has changed since the PASS at %s (head %s)" % (pr, reviewed, head))
    return reviewed


def main(argv):
    if len(argv) != 3 or argv[1] != "-R":
        sys.stderr.write("usage: review_verdict.py <pr> -R <owner/repo>\n")
        return 2
    try:
        print(check(argv[2], argv[0]))
    except Refuse as e:
        print("not mergeable: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
