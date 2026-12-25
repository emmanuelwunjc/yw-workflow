"""The size of a pull request: the one rule for the merge check and the plan check.

Each changed file counts, except prose. hooks/require-code-review.py reads the
file list from GitHub here, and gives `run`, its own way to start gh for the
merge. hooks/loop1-plan-guard.py brings its own list to review_lines().
Tests: python3 hooks/tests/pr-size-rule-selftest.py and pr-files-prose-selftest.py.
"""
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
