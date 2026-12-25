#!/usr/bin/env python3
"""Resolve target repo root and load PR templates locally or via bounded GraphQL."""
import json
import os
from pathlib import Path
import subprocess

from issue_template_lookup import (
    read_cache,
    resolve_local_repo_root,
    valid_owner_repo,
    write_cache,
)

_SINGLE_PATHS = (
    ("f0", ".github/pull_request_template.md"),
    ("f1", ".github/PULL_REQUEST_TEMPLATE.md"),
    ("f2", "pull_request_template.md"),
    ("f3", "PULL_REQUEST_TEMPLATE.md"),
    ("f4", "docs/pull_request_template.md"),
    ("f5", "docs/PULL_REQUEST_TEMPLATE.md"),
)
_DIR_PATHS = (
    ("d0", ".github/pull_request_template"),
    ("d1", ".github/PULL_REQUEST_TEMPLATE"),
    ("d2", "pull_request_template"),
    ("d3", "PULL_REQUEST_TEMPLATE"),
    ("d4", "docs/pull_request_template"),
    ("d5", "docs/PULL_REQUEST_TEMPLATE"),
)


def _build_graphql_query():
    parts = [
        f'{alias}: object(expression: "HEAD:{path}") {{ ... on Blob {{ text }} }}'
        for alias, path in _SINGLE_PATHS
    ] + [
        f'{alias}: object(expression: "HEAD:{path}") '
        "{ ... on Tree { entries { name type object { ... on Blob { text } } } } }"
        for alias, path in _DIR_PATHS
    ]
    return (
        "query($owner: String!, $name: String!) { "
        "repository(owner: $owner, name: $name) { " + " ".join(parts) + " } }"
    )


_GRAPHQL_QUERY = _build_graphql_query()


def _cache_dir():
    override = os.environ.get("YW_PR_TEMPLATE_CACHE_DIR")
    if override:
        return Path(os.path.expanduser(override))
    return Path(os.path.expanduser("~/.cache/yw-workflow/pr-templates"))


def _read_text(path):
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def load_pr_templates_local(repo_root):
    """Read local PR templates across `.github/`, root, and `docs/`, keyed by relpath."""
    if not repo_root:
        return {}
    root = Path(repo_root)
    if not root.is_dir():
        return {}
    out = {}
    for base in (root / ".github", root, root / "docs"):
        if not base.is_dir():
            continue
        try:
            entries = sorted(base.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for entry in entries:
            low = entry.name.lower()
            if entry.is_file() and low == "pull_request_template.md":
                if (txt := _read_text(entry)) is not None:
                    out[entry.relative_to(root).as_posix()] = txt
            elif entry.is_dir() and low == "pull_request_template":
                try:
                    subs = sorted(entry.iterdir(), key=lambda p: p.name.lower())
                except OSError:
                    continue
                for sub in subs:
                    if sub.is_file() and sub.suffix.lower() == ".md":
                        if (txt := _read_text(sub)) is not None:
                            out[sub.relative_to(root).as_posix()] = txt
    return out


def _extract_remote_templates(repo_obj):
    out, seen_low = {}, set()
    for alias, path in _SINGLE_PATHS:
        node = repo_obj.get(alias)
        text = node.get("text") if isinstance(node, dict) else None
        if isinstance(text, str) and path.lower() not in seen_low:
            out[path] = text
            seen_low.add(path.lower())
    for alias, dpath in _DIR_PATHS:
        node = repo_obj.get(alias)
        entries = node.get("entries") if isinstance(node, dict) else None
        if not isinstance(entries, list):
            continue
        for ent in entries:
            if not isinstance(ent, dict):
                continue
            name = ent.get("name")
            obj = ent.get("object")
            text = obj.get("text") if isinstance(obj, dict) else None
            if (
                isinstance(name, str)
                and name.lower().endswith(".md")
                and isinstance(text, str)
            ):
                rel = f"{dpath}/{name}"
                if rel.lower() not in seen_low:
                    out[rel] = text
                    seen_low.add(rel.lower())
    return out


def load_pr_templates_remote(target_repo):
    """Fetch PR templates via one bounded GraphQL call with 1h cache."""
    if os.environ.get("YW_PR_TEMPLATE_NO_REMOTE"):
        return {}
    parsed = valid_owner_repo(target_repo)
    if not parsed:
        return {}
    owner, repo = parsed
    cfile = _cache_dir() / f"{owner}__{repo}.json"
    cached = read_cache(cfile)
    if cached is not None:
        return cached
    try:
        done = subprocess.run(
            [
                "gh", "api", "graphql",
                "-f", f"query={_GRAPHQL_QUERY}",
                "-f", f"owner={owner}",
                "-f", f"name={repo}",
            ],
            capture_output=True, encoding="utf-8", errors="replace", timeout=4,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if done.returncode != 0 or not done.stdout.strip():
        return {}
    try:
        resp = json.loads(done.stdout)
        repo_obj = (resp.get("data") or {}).get("repository")
    except (ValueError, AttributeError):
        return {}
    if not isinstance(repo_obj, dict) or not repo_obj:
        return {}
    templates = _extract_remote_templates(repo_obj)
    write_cache(cfile, templates)
    return templates


__all__ = [
    "resolve_local_repo_root",
    "load_pr_templates_local",
    "load_pr_templates_remote",
]
