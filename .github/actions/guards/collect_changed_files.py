#!/usr/bin/env python3
"""Collect non-removed changed files for a pull request via gh api.

Distinguishes an empty GitHub API response (which fails closed) from a
deletion-only PR (which succeeds with an empty file list and an explicit log
message). Handles single-page arrays, concatenated multi-page JSON arrays from
`gh api --paginate`, and slurped page arrays.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def parse_pr_files(raw: str) -> list:
    """Parse one or more JSON arrays of PR file objects from gh api output."""
    text = raw.strip()
    if not text:
        return []
    decoder = json.JSONDecoder()
    idx = 0
    length = len(text)
    files = []
    while idx < length:
        while idx < length and text[idx].isspace():
            idx += 1
        if idx >= length:
            break
        chunk, idx = decoder.raw_decode(text, idx)
        if not isinstance(chunk, list):
            raise ValueError(
                "expected a JSON array from PR files API, got %s"
                % type(chunk).__name__
            )
        for item in chunk:
            if isinstance(item, list):
                # Support --slurp output: a top-level list of per-page lists.
                for sub in item:
                    if not isinstance(sub, dict):
                        raise ValueError(
                            "expected file object in slurped page, got %s"
                            % type(sub).__name__
                        )
                    files.append(sub)
            elif isinstance(item, dict):
                files.append(item)
            else:
                raise ValueError(
                    "expected file object in PR files array, got %s"
                    % type(item).__name__
                )
    return files


def filter_non_removed(files: list) -> list:
    """Return unique filenames whose status is not 'removed', preserving order."""
    kept = []
    seen = set()
    for entry in files:
        if entry.get("status") == "removed":
            continue
        name = entry.get("filename")
        if not isinstance(name, str) or not name:
            raise ValueError("PR file entry missing filename: %r" % (entry,))
        if name not in seen:
            seen.add(name)
            kept.append(name)
    return kept


def fetch_pr_files(repo: str, pr: str) -> str:
    """Fetch paginated PR file JSON from GitHub via gh api."""
    if not REPO_RE.match(repo):
        raise ValueError("invalid GitHub repository slug: %r" % (repo,))
    if not pr.isdigit() or int(pr) <= 0:
        raise ValueError("invalid pull request number: %r" % (pr,))
    cmd = ["gh", "api", "--paginate", "repos/%s/pulls/%s/files" % (repo, pr)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(
            "gh api failed for PR #%s (%s) with exit %d: %s"
            % (pr, repo, proc.returncode, detail or "unknown error")
        )
    return proc.stdout


def collect_changed_files(repo: str, pr: str, out_path: Path) -> int:
    """Fetch, validate, and write non-removed PR filenames to out_path."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        raw = fetch_pr_files(repo, pr)
        files = parse_pr_files(raw)
        kept = filter_non_removed(files)
    except (ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        out_path.write_text("")
        print("error: %s" % exc, file=sys.stderr)
        return 1

    total = len(files)
    if total == 0:
        out_path.write_text("")
        print(
            "error: the API returned no files for PR #%s (%s)." % (pr, repo),
            file=sys.stderr,
        )
        return 1

    if not kept:
        out_path.write_text("")
        print(
            "changed files: 0 non-removed (%d unfiltered; every changed file was a deletion)"
            % total
        )
        return 0

    out_path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    print("changed files: %d (%d unfiltered)" % (len(kept), total))
    return 0


def parse_args(argv: list) -> argparse.Namespace:
    """Parse CLI arguments with GitHub Actions environment fallbacks."""
    default_out = str(Path(os.environ.get("YW_TMP", "/tmp")) / "yw-changed.txt")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY", ""),
        help="GitHub repository slug (owner/repo)",
    )
    parser.add_argument(
        "--pr",
        default=os.environ.get("PR", ""),
        help="Pull request number",
    )
    parser.add_argument(
        "--out",
        default=default_out,
        help="Output file path for non-removed filenames",
    )
    return parser.parse_args(argv)


def main(argv: list = None) -> int:
    """CLI entry point."""
    args = parse_args(sys.argv[1:] if argv is None else argv)
    return collect_changed_files(args.repo, args.pr, Path(args.out))


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text that was read is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
