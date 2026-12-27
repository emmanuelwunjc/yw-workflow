#!/usr/bin/env python3
"""Say whether a PR may merge: its newest verdict is PASS, for the change at the head.

Usage: python3 tools/review_verdict.py <pr> -R <owner/repo> [--head <sha> [--passed <sha>]]
Exit 0 and print the reviewed commit when the PR may merge. Exit 1 and print
the reason when it may not. Exit 2 on bad arguments. Issue #344.
With --head, the check also refuses when the PR head is not <sha>. The merge
step passes the head it will merge, so the check and the merge see one commit.
With --passed, a head whose change equals the change at that commit also passes,
with no verdict read. Else the verdict rules below apply (#628). A PR whose base
branch ever changed gets no such pass: the verdict rules apply to it (#1084).

A verdict is a COMMENTED review whose body's first line is `PASS`, `BLOCK <n>`
or `REVIEW <n>`. Only an exact `PASS` posted by REVIEWER_LOGIN (the owner's
Reviewer app) lets a merge through. A PASS from any other login is no verdict.
A first line whose first word is `BLOCK` or `REVIEW` counts as a stop in any
form and from any login, e.g. a bare `REVIEW`, so a loose verdict can never
leave an older PASS as the newest. A CHANGES_REQUESTED review is also a verdict
that stops the merge, from any login and with any body (#1084). A newer PASS
clears it here, and GitHub itself keeps the request open. The Reviewer app posts
a verdict pinned to the commit it read:

    GH_TOKEN=$(<token helper> <owner>) gh api repos/<owner>/<repo>/pulls/<n>/reviews \
      -f commit_id=<sha> -f event=COMMENT -F body=@<file>

The check passes when all hold:
  1. The newest verdict is PASS. A newer BLOCK, REVIEW or CHANGES_REQUESTED wins
     over an older PASS.
  2. The PR's change at the reviewed commit equals its change at the head. Each
     side is the file patches of compare/<base>...<commit>. Files, hunk lines and
     hunk header text must match. When a file's blob or the merge base differs,
     each hunk must also sit where the edits from the one merge base to the other
     put it, so an update-branch merge of the base still matches and an edit that
     moved does not (#1084).
  3. The base branch did not change at or after the PASS (the issue events of
     the PR). Known limit: a change after the reviewer reads the diff and before
     the PASS is posted is not seen, as a review names no base branch.
  4. With --head, the PR head is that commit.
Any API error, or a file whose patch or blob sha GitHub left out, fails the check.
With a PASS at an older commit, a comparison that fails or is not complete is a
"no PASS" refusal that says what to do.
The output is UTF-8. A character that UTF-8 cannot write shows as an escape.
Test: python3 tools/test_review_verdict.py (a fake gh, no network).
"""
import json
import re
import subprocess
import sys
from datetime import datetime

VERDICT = re.compile(r"^(PASS$|BLOCK\b|REVIEW\b)")
# The GitHub App login of the owner's Reviewer bot, the one login whose PASS counts (#344).
REVIEWER_LOGIN = "yiming-reviewer[bot]"
# GitHub's compare lists at most 300 files, so a list that long can be cut short.
MAX_FILES = 300
# The issue events that give a PR another base branch: by hand, and by GitHub
# when the branch under a stacked PR is deleted.
BASE_CHANGE_EVENTS = frozenset({"base_ref_changed", "automatic_base_change_succeeded"})
# A list of issue events this long is read as cut short.
MAX_EVENTS = 3000
# The seconds that one gh call gets, with all its pages.
API_SECONDS = 60
# The line that opens a hunk: old start and count, new start and count, header text.
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@([^\n]*)$", re.MULTILINE)


class Refuse(Exception):
    pass


class CallFailed(Refuse):
    """A call that did not answer, so the same call can work later."""


def api(path, paginate=False):
    cmd = ["gh", "api", path] + (["--paginate", "--slurp"] if paginate else [])
    # gh writes UTF-8. A bad byte raises on Linux and macOS; on Windows the stream is None (#931).
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=API_SECONDS)
    except subprocess.TimeoutExpired:
        raise CallFailed("gh api %s failed: no answer in %s seconds" % (path, API_SECONDS))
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


def is_pass(review):
    """True for the one kind of verdict that lets a merge through (see newest_verdict)."""
    return review.get("state") == "COMMENTED" and first_line(review) == "PASS"


def newest_verdict(reviews):
    found = [r for r in reviews if r.get("state") == "CHANGES_REQUESTED"
             or (r.get("state") == "COMMENTED" and VERDICT.match(first_line(r))
                 and (first_line(r) != "PASS" or (r.get("user") or {}).get("login") == REVIEWER_LOGIN))]
    if not found:
        return None
    return max(found, key=lambda r: (r.get("submitted_at") or "", r["id"]))


def compare(repo, base, head):
    """GitHub's compare of two commits, only when its file list is complete."""
    answer = api("repos/%s/compare/%s...%s" % (repo, base, head))
    if "files" not in answer:
        raise Refuse("compare %s...%s has no file list" % (base, head))
    if len(answer["files"]) >= MAX_FILES:
        raise Refuse("compare %s...%s lists %d files, so it may be cut short"
                     % (base, head, len(answer["files"])))
    return answer


def hunks(patch):
    """A patch as (old start, old count, new start, new count, header text, lines) rows."""
    parts = HUNK.split(patch)
    if parts[0] or len(parts) == 1:
        raise Refuse("GitHub gives a patch that the check cannot read")
    return [(int(a), int(b or 1), int(c), int(d or 1), header, body.rstrip("\n").split("\n")[1:])
            for a, b, c, d, header, body in zip(*[iter(parts[1:])] * 6)]


def change(repo, base, sha):
    """The PR's change at `sha`: (merge base, {file name: its diff})."""
    answer = compare(repo, base, sha)
    merge_base = (answer.get("merge_base_commit") or {}).get("sha")
    if not merge_base:
        raise Refuse("compare %s...%s names no merge base" % (base, sha))
    out = {}
    for f in answer["files"]:
        for key, what in (("patch", "patch"), ("sha", "blob sha")):
            if not f.get(key):
                raise Refuse("GitHub gives no %s for %s at %s, so the check cannot compare it."
                             % (what, f["filename"], sha))
        out[f["filename"]] = {"status": f.get("status"), "previous": f.get("previous_filename"),
                              "blob": f["sha"], "hunks": hunks(f["patch"])}
    return merge_base, out


def shape(files):
    """A change without its line numbers."""
    return {name: (f["status"], f["previous"], [(h[1], h[3], h[4], h[5]) for h in f["hunks"]])
            for name, f in files.items()}


def base_edits(patch):
    """The edits of a patch as [old line, lines deleted, lines added], with no context."""
    edits = []
    for start, count, _, _, _, lines in hunks(patch):
        line, run = start + (count == 0), None  # with no old lines, `start` is the line before
        for text in lines:
            if text.startswith("\\"):  # "No newline at end of file"
                continue
            if not text.startswith(("-", "+")):
                line, run = line + 1, None
                continue
            if run is None:
                run = [line, 0, 0]
                edits.append(run)
            if text.startswith("-"):
                run[1] += 1
                line += 1
            else:
                run[2] += 1
    return edits


def in_place(old_hunks, new_hunks, edits):
    """True when each new hunk sits where the base edits move the old hunk."""
    for (old, count, new, *_), (moved_old, _, moved_new, *_) in zip(old_hunks, new_hunks):
        first = old + (count == 0)
        shift = 0
        for line, deleted, added in edits:
            if line + deleted <= first:  # the whole edit is above the hunk
                shift += added - deleted
            elif line < first + count:  # the edit is inside the hunk
                return False
        if (moved_old, moved_new) != (old + shift, new + shift):
            return False
    return True


def base_files(repo, old_base, new_base):
    """The files that the base branch changed from one merge base to the other."""
    answer = compare(repo, old_base, new_base)
    if answer.get("behind_by") != 0 or answer.get("status") not in ("ahead", "identical"):
        raise Refuse("merge base %s is not ahead of merge base %s" % (new_base, old_base))
    return {f["filename"]: f for f in answer["files"]}


def unchanged(repo, base, reviewed, head):
    """True when the PR's change at `head` is its change at `reviewed`."""
    old_base, old = change(repo, base, reviewed)
    new_base, new = change(repo, base, head)
    if shape(old) != shape(new):
        return False
    moved = None  # read once, and only when a file needs it
    for name, was in old.items():
        now = new[name]
        same_blob = was["blob"] == now["blob"]
        if same_blob and old_base == new_base:
            continue
        if was["status"] == "added":  # it has no base side, so no base edit explains a difference
            if same_blob and was["hunks"] == now["hunks"]:
                continue
            return False
        if old_base == new_base:  # the base did not move, so the PR changed the file
            return False
        if moved is None:
            moved = base_files(repo, old_base, new_base)
        entry = moved.get(was["previous"] or name)
        if entry is None and not same_blob:
            return False
        if entry is not None and (entry.get("status") != "modified" or "patch" not in entry):
            raise Refuse("GitHub gives no patch for the base change of %s" % name)
        edits = base_edits(entry["patch"]) if entry else []
        if not in_place(was["hunks"], now["hunks"], edits):
            return False
    return True


def when(text):
    """The time that an ISO-8601 text with a zone names."""
    try:
        time = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        time = None
    if time is None or time.tzinfo is None:
        raise Refuse("no PASS: the check cannot read the time %r" % (text,))
    return time


def retargets(repo, pr):
    """The times at which the base branch of the PR changed."""
    path = "repos/%s/issues/%s/events" % (repo, pr)
    pages = api(path, paginate=True)
    if not (isinstance(pages, list) and all(isinstance(page, list) for page in pages)
            and all(isinstance(e, dict) and isinstance(e.get("event"), str)
                    for page in pages for e in page)):
        raise Refuse("no PASS: %s gave no list of events" % path)
    events = [e for page in pages for e in page]
    if len(events) >= MAX_EVENTS:
        raise Refuse("no PASS: %s lists %d events, so it may be cut short" % (path, len(events)))
    return [when(e.get("created_at")) for e in events if e["event"] in BASE_CHANGE_EVENTS]


def same_change(repo, pr, head, passed):
    pull = api("repos/%s/pulls/%s" % (repo, pr))
    base = pull["base"]["ref"]
    try:
        # The events come last, so a failed read of them never hides a moved change.
        return (pull["head"]["sha"] == head and unchanged(repo, base, passed, head)
                and not retargets(repo, pr))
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
    if not is_pass(v):
        word = first_line(v) if v.get("state") == "COMMENTED" else v.get("state")
        raise Refuse("no PASS: the newest verdict on PR %s is %s (%s)" % (pr, word, v.get("html_url", v["id"])))
    pull = api("repos/%s/pulls/%s" % (repo, pr))
    head, base, reviewed = pull["head"]["sha"], pull["base"]["ref"], v["commit_id"]
    if want_head is not None and head != want_head:
        raise Refuse("the head of PR %s is %s, and the merge step expects %s" % (pr, head, want_head))
    if reviewed != head:
        try:
            changed = not unchanged(repo, base, reviewed, head)
        except Refuse as e:
            advice = "Try again, or post" if isinstance(e, CallFailed) else "Post"
            raise Refuse("no PASS: the check cannot compare the PASS at %s with head %s. "
                         "%s a new PASS review at the head. Cause: %s" % (reviewed, head, advice, e))
        if changed:
            raise Refuse("the change of PR %s has changed since the PASS at %s (head %s)"
                         % (pr, reviewed, head))
    # After the comparison: the local hook lets a failed events read through with a
    # warning, and that must never hide a changed diff.
    times = retargets(repo, pr)
    if times and max(times) >= when(v.get("submitted_at")):  # the same second also stops
        raise Refuse("no PASS: the base branch of PR %s changed at or after the PASS. "
                     "Post a new PASS review at the head." % pr)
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
