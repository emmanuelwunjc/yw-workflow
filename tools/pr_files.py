"""The changed code lines of a pull request, for hooks/require-code-review.py.

The hook gives `run`, its own way to start gh for the merge.
Test: python3 hooks/tests/require-code-review-answer-selftest.py.
"""
import json

# Files whose change is behaviour, not prose. Matched on the lowercased path.
CODE_SUFFIXES = (".py", ".pyi", ".yml", ".yaml", ".toml", ".cfg", ".sh", ".bash", ".zsh",
                 ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".css", ".scss", ".html",
                 ".svelte", ".vue", ".go", ".rs", ".sql")
# GitHub's files API lists at most this many files, so a list that long can be cut short.
MAX_PR_FILES = 3000
# In place of a line count, when the file list is not complete.
INCOMPLETE = "incomplete"


def code_lines_changed(repo: str, pr: str, target: dict, run):
    """Changed lines in code files, read page by page from the files API (the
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
        return sum(f["additions"] + f["deletions"] for f in rows
                   if f["filename"].lower().endswith(CODE_SUFFIXES)) if rows else None
    except (ValueError, KeyError, TypeError):
        return None
