#!/usr/bin/env python3
"""Say whether a PR may merge: its newest verdict is PASS, for the change at the head.

Usage: python3 tools/review_verdict.py <pr> -R <owner/repo> [--head <sha> [--passed <sha>]]
Exit 0 and print the reviewed commit when the PR may merge. Exit 1 and print
the reason when it may not. Exit 2 on bad arguments. Issue #344.
With --head, the check also refuses when the PR head is not <sha>. The merge
step passes the head it will merge, so the check and the merge see one commit.
With --passed, a head whose change equals the change at that commit also passes,
with no verdict read. Else the verdict rules below apply (#628).

A verdict is a COMMENTED review whose body's first line is `PASS`, `BLOCK <n>`
or `REVIEW <n>`. Only an exact `PASS` posted by REVIEWER_LOGIN (the owner's
Reviewer app) lets a merge through. A PASS from any other login is no verdict.
A first line whose first word is `BLOCK` or `REVIEW` counts as a stop in any
form and from any login, e.g. a bare `REVIEW`, so a loose verdict can never
leave an older PASS as the newest. The Reviewer app posts one pinned to the
commit it read:

    GH_TOKEN=$(<token helper> <owner>) gh api repos/<owner>/<repo>/pulls/<n>/reviews \
      -f commit_id=<sha> -f event=COMMENT -F body=@<file>

The check passes when all hold:
  1. The newest verdict is PASS. A newer BLOCK or REVIEW wins over an older PASS.
  2. The PR's change at the reviewed commit equals its change at the head. Each
     side is the file patches of compare/<base>...<commit>, with the hunk
     headers removed, so an update-branch merge of the base still matches.
  3. With --head, the PR head is that commit.
Any API error, or a file whose patch GitHub left out, fails the check.
With a PASS at an older commit, a comparison that fails or is not complete is a
"no PASS" refusal that says what to do.
The output is UTF-8. A character that UTF-8 cannot write shows as an escape.
Test: python3 tools/test_review_verdict.py (a fake gh, no network).
"""
import json
import re
import subprocess
import sys

VERDICT = re.compile(r"^(PASS$|BLOCK\b|REVIEW\b)")
# The GitHub App login of the owner's Reviewer bot, the one login whose PASS counts (#344).
REVIEWER_LOGIN = "yiming-reviewer[bot]"
# GitHub's compare lists at most 300 files, so a list that long can be cut short.
MAX_FILES = 300


class Refuse(Exception):
    pass


class CallFailed(Refuse):
    """A call that did not answer, so the same call can work later."""


def api(path, paginate=False):
    cmd = ["gh", "api", path] + (["--paginate", "--slurp"] if paginate else [])
    # gh writes UTF-8. A bad byte raises on Linux and macOS; on Windows the stream is None (#931).
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    except UnicodeDecodeError as e:
        raise Refuse("gh api %s gave output that is not UTF-8: %s" % (path, e))
    except OSError as e:  # gh cannot start: the same kind as a failed call
        raise CallFailed("gh api %s failed: %s" % (path, e))
    if p.stdout is None or p.stderr is None:
        raise Refuse("gh api %s gave output that is not UTF-8" % path)
    if p.returncode != 0:
        raise CallFailed("gh api %s failed: %s" % (path, p.stderr.strip()))
    return json.loads(p.stdout)


def first_line(r):
    return (r.get("body") or "").split("\n", 1)[0].rstrip("\r")


def newest_verdict(reviews):
    found = [r for r in reviews if r.get("state") == "COMMENTED" and VERDICT.match(first_line(r))
             and (first_line(r) != "PASS" or (r.get("user") or {}).get("login") == REVIEWER_LOGIN)]
    if not found:
        return None
    return max(found, key=lambda r: (r.get("submitted_at") or "", r["id"]))


def change(repo, base, sha):
    answer = api("repos/%s/compare/%s...%s" % (repo, base, sha))
    if "files" not in answer:
        raise Refuse("compare %s...%s has no file list" % (base, sha))
    files = answer["files"]
    if len(files) >= MAX_FILES:
        raise Refuse("compare %s...%s lists %d files, so it may be cut short" % (base, sha, len(files)))
    out = {}
    for f in files:
        if "patch" not in f:
            raise Refuse("GitHub gives no patch for %s at %s, so the check cannot compare it."
                         % (f["filename"], sha))
        body = re.sub(r"^@@ [^\n]*", "@@", f["patch"], flags=re.MULTILINE)
        out[f["filename"]] = (f.get("status"), f.get("previous_filename"), body)
    return out


def same_change(repo, pr, head, passed):
    pull = api("repos/%s/pulls/%s" % (repo, pr))
    base = pull["base"]["ref"]
    try:
        return pull["head"]["sha"] == head and change(repo, base, passed) == change(repo, base, head)
    except Refuse as e:  # no comparison: only a PASS can let the head through
        print(e, file=sys.stderr)
        return False


def check(repo, pr, want_head=None, passed=None):
    if passed is not None and same_change(repo, pr, want_head, passed):
        return passed
    reviews = [r for page in api("repos/%s/pulls/%s/reviews" % (repo, pr), paginate=True)
               for r in page]
    v = newest_verdict(reviews)
    if v is None:
        raise Refuse("no PASS: PR %s has no verdict review (a PASS counts only from %s)"
                     % (pr, REVIEWER_LOGIN))
    word = first_line(v)
    if word != "PASS":
        raise Refuse("no PASS: the newest verdict on PR %s is %s (%s)" % (pr, word, v.get("html_url", v["id"])))
    pull = api("repos/%s/pulls/%s" % (repo, pr))
    head, base, reviewed = pull["head"]["sha"], pull["base"]["ref"], v["commit_id"]
    if want_head is not None and head != want_head:
        raise Refuse("the head of PR %s is %s, and the merge step expects %s" % (pr, head, want_head))
    if reviewed == head:
        return reviewed
    try:
        changed = change(repo, base, reviewed) != change(repo, base, head)
    except Refuse as e:
        advice = "Try again, or post" if isinstance(e, CallFailed) else "Post"
        raise Refuse("no PASS: the check cannot compare the PASS at %s with head %s. "
                     "%s a new PASS review at the head. Cause: %s" % (reviewed, head, advice, e))
    if changed:
        raise Refuse("the change of PR %s has changed since the PASS at %s (head %s)" % (pr, reviewed, head))
    return reviewed


def main(argv):
    flags = argv[3::2]
    if (len(argv) not in (3, 5, 7) or argv[1] != "-R" or flags != ["--head", "--passed"][:len(flags)]
            or not all(argv[4::2])):
        sys.stderr.write("usage: review_verdict.py <pr> -R <owner/repo> [--head <sha> [--passed <sha>]]\n")
        return 2
    try:
        print(check(argv[2], argv[0], *argv[4::2]))
    except Refuse as e:
        print("not mergeable: %s" % e)
        return 1
    except (KeyError, TypeError, ValueError) as e:
        print("not mergeable: GitHub sent data the check cannot read: %r" % e)
        return 1
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # only as a program: other modules import this one
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main(sys.argv[1:]))
