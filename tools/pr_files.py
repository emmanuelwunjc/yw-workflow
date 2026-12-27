"""The size of a pull request: the one rule for the merge check and the plan check.

Each changed file counts, except prose. hooks/require-code-review.py reads the
file list from GitHub here, and gives `run`, its own way to start gh for the
merge. hooks/loop1-plan-guard.py passes GitHub file rows to api_review_lines()
and local diff rows to review_lines().
Tests: python3 hooks/tests/pr-size-rule-selftest.py, pr-files-prose-selftest.py,
and pr-size-ci-counter-selftest.py.
"""
from collections.abc import Sequence
import json

# A name with one of these endings is prose, unless the lists below name it as an
# agent instruction file (is_prose). Each entry is lower case.
PROSE_SUFFIXES = (".md",)
# Instruction files by name, in any folder.
INSTRUCTION_FILES = ("skill.md", "claude.md", "agents.md")
# Instruction folders at the root of the repo only.
INSTRUCTION_ROOT_DIRS = ("agents",)
# Instruction folders at any depth.
INSTRUCTION_DOT_DIRS = (".claude", ".agents")
# In place of a line count, when a counted file has no changed line number, e.g.
# a binary file or a rename with no edit.
UNCOUNTED = "uncounted"
# GitHub's files API lists at most this many files, so a list that long can be cut short.
MAX_PR_FILES = 3000
# In place of a line count, when the file list is not complete.
INCOMPLETE = "incomplete"


def is_prose(name):
    """Whether this file name is left out of the size. Letter case does not matter."""
    path = name.replace("\\", "/")
    segments = [s.lower() for s in path.split("/") if s not in ("", ".")]
    if not segments or path.endswith("/"):
        return False
    *dirs, filename = segments
    if not filename.endswith(PROSE_SUFFIXES) or filename in PROSE_SUFFIXES + INSTRUCTION_FILES:
        return False
    if set(dirs[:1]) & set(INSTRUCTION_ROOT_DIRS):
        return False
    return not set(dirs) & set(INSTRUCTION_DOT_DIRS)


def review_lines(rows):
    """The size of the changed files: rows of (names, changed lines). A renamed
    or copied file has two names."""
    counted = [n for names, n in rows if not all(map(is_prose, names))]
    return UNCOUNTED if 0 in counted else sum(counted)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def size_phrase(code_lines):
    """Plain phrase for the size in a refusal message."""
    if code_lines == INCOMPLETE:
        return "has a file list that is not complete"
    if code_lines == UNCOUNTED:
        return "changes a file with no line number"
    return "changes %d lines outside prose" % code_lines


def api_names(f):
    """The names of one row of GitHub's file list."""
    return [f["filename"]] + ([f["previous_filename"]] if f.get("previous_filename") else [])


def api_review_lines(files, changed_files=None):
    """Count changed lines outside prose from GitHub PR file rows."""
    if not isinstance(files, Sequence) or isinstance(files, (str, bytes, bytearray)):
        raise ValueError("PR files must be a sequence")
    if len(files) >= MAX_PR_FILES:
        return INCOMPLETE
    if changed_files is not None:
        if not _is_int(changed_files):
            raise ValueError("changed_files must be an int")
        if len(files) != changed_files:
            return INCOMPLETE
    counts = []
    for row in files:
        if not isinstance(row, dict):
            raise ValueError("PR file row must be a dict")
        name = row.get("filename")
        if not isinstance(name, str) or not name:
            raise ValueError("PR file row has invalid filename")
        if "previous_filename" in row and row["previous_filename"] is not None:
            prev = row["previous_filename"]
            if not isinstance(prev, str) or not prev:
                raise ValueError("PR file row has invalid previous_filename")
        additions = row.get("additions")
        deletions = row.get("deletions")
        if not (_is_int(additions) and additions >= 0 and _is_int(deletions) and deletions >= 0):
            raise ValueError("PR file row has invalid additions or deletions")
        counts.append((api_names(row), additions + deletions))
    return review_lines(counts)


def code_lines_changed(repo: str, pr: str, target: dict, run):
    """review_lines() of the PR, read page by page from the files API (the
    GraphQL view stops at 100 files), then checked against the changed_files of
    the pull request. None when the list or that number cannot be read.
    INCOMPLETE for a list at the API's maximum or of another length than that
    number, and for a call with no exit code (time limit, or gh cannot run)."""
    # 100 rows each request, so a long list can end inside the time limit.
    code, out = run(["gh", "api", "repos/%s/pulls/%s/files" % (repo, pr),
                      "-X", "GET", "-F", "per_page=100", "--paginate", "--slurp"], target)
    if code is None:
        return INCOMPLETE
    try:
        rows = [f for page in json.loads(out) for f in page] if code == 0 else []
        if not rows:
            return None
        if len(rows) >= MAX_PR_FILES:  # incomplete whatever the number says
            return INCOMPLETE
        code, out = run(["gh", "api", "repos/%s/pulls/%s" % (repo, pr)], target)
        if code is None:
            return INCOMPLETE
        count = json.loads(out)["changed_files"] if code == 0 else None
        # None would switch the comparison off in api_review_lines.
        return api_review_lines(rows, changed_files=count) if _is_int(count) else None
    except (ValueError, KeyError, TypeError):
        return None
