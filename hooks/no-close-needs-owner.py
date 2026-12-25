#!/usr/bin/env python3
"""Block PR bodies that use GitHub auto-closing keywords on blocked tickets.

A merge must not auto-close a ticket carrying `needs-owner`,
`wayfinder:grilling` or `needs-plan-review`. Contributors should reference those
tickets with `Refs #n` instead. This check runs in CI on PR bodies (outside fenced code
blocks and inline code) and fails closed if an issue lookup fails.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hook_io  # noqa: E402

BLOCKING_LABELS = ("needs-owner", "wayfinder:grilling", "needs-plan-review")

# GitHub auto-closing keywords: close/closes/closed, fix/fixes/fixed,
# resolve/resolves/resolved, case-insensitive, optional colon.
CLOSE_PATTERN = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)"
    r"(?:[ \t]*:[ \t]*|[ \t]+)"
    r"(?:"
    r"#(?P<local_num>\d+)"
    r"|(?P<slug>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(?P<slug_num>\d+)"
    r"|https?://github\.com/(?P<url_slug>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/issues/(?P<url_num>\d+)"
    r")(?![A-Za-z0-9_])",
    re.IGNORECASE,
)

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
INLINE_CODE = re.compile(r"(?<!`)(`+)(?!`)[^\n]*?(?<!`)\1(?!`)")


class IssueLookupError(Exception):
    """Raised when issue labels cannot be fetched or parsed."""


def strip_fences(text: str) -> str:
    """Remove fenced code blocks, including quote-prefixed fences.

    Unclosed fences are restored at EOF so a single unclosed fence cannot
    disable scanning for the rest of the PR body.
    """
    out, held, fence, fence_char, fence_quoted = [], [], 0, "", False
    for line in text.splitlines():
        stripped = line.lstrip()
        quoted = stripped.startswith(">")
        if not fence or fence_quoted:
            while stripped.startswith(">"):
                stripped = stripped[1:].lstrip()
        marker = "`" if stripped.startswith("`") else "~"
        ticks = len(stripped) - len(stripped.lstrip(marker))
        if ticks >= 3:
            if not fence:
                fence, fence_char, held, fence_quoted = ticks, marker, [], quoted
                continue
            if marker == fence_char and ticks >= fence and not stripped.lstrip(marker).strip():
                fence, held = 0, []
                continue
        if fence:
            held.append(line)
        else:
            out.append(line)
    return "\n".join(out + held)


def strip_code(text: str) -> str:
    """Strip fenced code blocks and inline code spans before scanning."""
    return INLINE_CODE.sub(" ", strip_fences(text))


def find_close_refs(text: str, default_repo: str) -> list:
    """Return unique (repo, issue_number) pairs in order of first mention."""
    cleaned = strip_code(text)
    seen = set()
    refs = []
    for match in CLOSE_PATTERN.finditer(cleaned):
        if match.group("local_num"):
            repo, num = default_repo, match.group("local_num")
        elif match.group("slug_num"):
            repo, num = match.group("slug"), match.group("slug_num")
        else:
            repo, num = match.group("url_slug"), match.group("url_num")
        key = (repo, num)
        if key not in seen:
            seen.add(key)
            refs.append(key)
    return refs


def fetch_labels(repo: str, number: str) -> list:
    """Look up labels for repo#number via gh api. Raises IssueLookupError on failure."""
    if not REPO_RE.match(repo):
        raise IssueLookupError("GH_REPO is missing or invalid (%r)" % repo)
    cmd = ["gh", "api", "repos/%s/issues/%s" % (repo, number), "--jq", "[.labels[].name]"]
    try:
        proc = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=25)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise IssueLookupError(type(exc).__name__)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        msg = detail[-1] if detail else ("gh exited %d" % proc.returncode)
        raise IssueLookupError(msg)
    try:
        labels = json.loads(proc.stdout)
    except ValueError as exc:
        raise IssueLookupError("invalid JSON from gh (%s)" % type(exc).__name__)
    if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
        raise IssueLookupError("unexpected label payload from gh")
    return labels


def check_body(body: str, default_repo: str) -> list:
    """Check PR body for auto-closing keywords on blocked tickets."""
    refs = find_close_refs(body, default_repo)
    if not refs:
        return []
    problems = []
    for repo, number in refs:
        try:
            labels = fetch_labels(repo, number)
        except IssueLookupError as exc:
            problems.append(
                "BLOCKED: could not read labels for #%s (%s) from the GitHub API "
                "(%s). Check token permissions (issues: read)."
                % (number, "%s#%s" % (repo, number) if repo else "repo unknown", exc)
            )
            continue
        blocked = [lbl for lbl in BLOCKING_LABELS if lbl in labels]
        if blocked:
            problems.append(
                "BLOCKED: PR body uses a close keyword on #%s (%s#%s), which carries "
                "%s. Write Refs #%s instead."
                % (number, repo, number, ", ".join(blocked), number)
            )
    return problems


def _read_body(args) -> str:
    path = args.body_file or args.file
    if path:
        if path == "-":
            return hook_io.read_input()
        return Path(path).read_text(encoding="utf-8", errors="replace")
    if "PR_BODY" in os.environ:
        return os.environ["PR_BODY"]
    raise ValueError("pass a body file path or set PR_BODY")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Check PR body for blocked auto-close keywords.")
    parser.add_argument("file", nargs="?", help="Optional file containing the PR body")
    parser.add_argument("--body-file", dest="body_file", help="File containing the PR body")
    args = parser.parse_args(argv)
    if args.file and args.body_file:
        print("usage error: pass either positional file or --body-file, not both", file=sys.stderr)
        return 1
    try:
        body = _read_body(args)
    except (OSError, ValueError) as exc:
        print("BLOCKED: could not read PR body (%s)." % exc, file=sys.stderr)
        return 1
    default_repo = os.environ.get("GH_REPO", "").strip()
    problems = check_body(body, default_repo)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
