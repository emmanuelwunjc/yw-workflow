"""The size of a pull request: the one rule for the merge check and the plan check.

Each changed file counts, except prose. hooks/require-code-review.py reads the
file list from GitHub here, and gives `run`, its own way to start gh for the
merge. hooks/loop1-plan-guard.py brings its own list to review_lines().
Test: python3 hooks/tests/pr-size-rule-selftest.py.
"""
import json

# A file is prose when each of its names ends so, in any letter case. Each other file counts.
PROSE_SUFFIXES = (".md",)
# In place of a line count, when a counted file has no changed line number, e.g.
# a binary file or a rename with no edit.
UNCOUNTED = "uncounted"
# GitHub's files API lists at most this many files, so a list that long can be cut short.
MAX_PR_FILES = 3000
# In place of a line count, when the file list is not complete.
INCOMPLETE = "incomplete"


def review_lines(rows):
    """The size of the changed files: rows of (names, changed lines). A renamed
    or copied file has two names."""
    counted = [n for names, n in rows if not all(x.lower().endswith(PROSE_SUFFIXES) for x in names)]
    return UNCOUNTED if 0 in counted else sum(counted)


def api_names(f):
    """The names of one row of GitHub's file list."""
    return [f["filename"]] + ([f["previous_filename"]] if f.get("previous_filename") else [])


def code_lines_changed(repo: str, pr: str, target: dict, run):
    """review_lines() of the PR, read page by page from the files API (the
    GraphQL view stops at 100 files). None when the list cannot be read.
    INCOMPLETE for a list at the API's maximum, and for a call with no exit code
    (time limit, or gh cannot run)."""
    # 100 rows each request, so a long list can end inside the time limit.
    code, out = run(["gh", "api", "repos/%s/pulls/%s/files" % (repo, pr),
                      "-X", "GET", "-F", "per_page=100", "--paginate", "--slurp"], target)
    if code is None:
        return INCOMPLETE
    try:
        rows = [f for page in json.loads(out) for f in page] if code == 0 else []
        if len(rows) >= MAX_PR_FILES:
            return INCOMPLETE
        counts = [(api_names(f), f["additions"] + f["deletions"]) for f in rows]
    except (ValueError, KeyError, TypeError):
        return None
    return review_lines(counts) if counts else None
