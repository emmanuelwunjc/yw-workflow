#!/usr/bin/env python3
"""Resolve target repo root and load .github/ISSUE_TEMPLATE files."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

_ORIGIN_RE = re.compile(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", re.I)
_SAFE_SLUG = re.compile(r"^[A-Za-z0-9_.-]+$")
_CACHE_TTL_SECONDS = 3600
_GRAPHQL_QUERY = (
    "query($owner: String!, $name: String!) {"
    '  repository(owner: $owner, name: $name) {'
    '    object(expression: "HEAD:.github/ISSUE_TEMPLATE") {'
    "      ... on Tree { entries { name type object { ... on Blob { text } } } }"
    "    }"
    "  }"
    "}"
)


def _git_toplevel(cwd):
    if not cwd or not os.path.isdir(cwd):
        return None
    try:
        done = subprocess.run(
            ["git", "-C", str(cwd), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=3,
        )
        if done.returncode == 0 and done.stdout.strip():
            return Path(done.stdout.strip()).resolve()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _origin_repo(cwd):
    if not cwd or not os.path.isdir(cwd):
        return None
    try:
        done = subprocess.run(
            ["git", "-C", str(cwd), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=3,
        )
        m = _ORIGIN_RE.search(done.stdout.strip()) if done.returncode == 0 else None
        return m.group(1).lower() if m else None
    except (OSError, subprocess.SubprocessError):
        return None


def _projects_files():
    repo_proj = Path(__file__).resolve().parent.parent / "orca" / "loop" / "projects.json"
    files = [repo_proj]
    bots_dir = Path(os.path.expanduser("~/.orca/bots"))
    if bots_dir.is_dir():
        files.extend(sorted(bots_dir.glob("*/projects.json")))
    return files


def resolve_local_repo_root(target_repo, effective_cwd):
    """Return local Path for target_repo (or cwd repo when target_repo is None)."""
    if not target_repo:
        return _git_toplevel(effective_cwd)
    want = target_repo.strip().lower()
    cwd_origin = _origin_repo(effective_cwd)
    if cwd_origin == want:
        top = _git_toplevel(effective_cwd)
        if top is not None:
            return top
    for pfile in _projects_files():
        try:
            data = json.loads(pfile.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        projects = data.get("projects") if isinstance(data, dict) else None
        if not isinstance(projects, dict):
            continue
        for entry in projects.values():
            if not isinstance(entry, dict):
                continue
            repo = str(entry.get("repo") or "").strip().lower()
            git_dir = entry.get("git_dir")
            if repo == want and isinstance(git_dir, str) and git_dir.strip():
                cand = Path(os.path.expanduser(git_dir.strip()))
                if cand.is_dir():
                    return cand.resolve()
    return None


def load_templates_local(repo_root):
    """Read .github/ISSUE_TEMPLATE/* from a local checkout."""
    if not repo_root:
        return {}
    tdir = Path(repo_root) / ".github" / "ISSUE_TEMPLATE"
    if not tdir.is_dir():
        return {}
    out = {}
    for entry in sorted(tdir.iterdir()):
        if entry.is_file() and entry.suffix.lower() in (".md", ".yml", ".yaml"):
            try:
                out[entry.name] = entry.read_text(encoding="utf-8")
            except OSError:
                continue
    return out


def valid_owner_repo(target_repo):
    if not target_repo or "/" not in target_repo:
        return None
    parts = target_repo.split("/")
    if len(parts) != 2:
        return None
    owner, repo = parts
    for part in (owner, repo):
        if part in (".", "..") or not _SAFE_SLUG.fullmatch(part): return None
    return owner, repo
_valid_owner_repo = valid_owner_repo


def _cache_dir():
    override = os.environ.get("YW_ISSUE_TEMPLATE_CACHE_DIR")
    if override:
        return Path(os.path.expanduser(override))
    return Path(os.path.expanduser("~/.cache/yw-workflow/issue-templates"))


def read_cache(cache_file):
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    ts = data.get("ts")
    templates = data.get("templates")
    if not isinstance(ts, (int, float)) or not isinstance(templates, dict):
        return None
    if time.time() - ts > _CACHE_TTL_SECONDS: return None
    return {str(k): str(v) for k, v in templates.items() if isinstance(v, str)}
_read_cache = read_cache


def write_cache(cache_file, templates):
    cdir = cache_file.parent
    cdir.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"ts": time.time(), "templates": templates})
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=str(cdir), delete=False
        ) as fh:
            tmp_path = fh.name
            fh.write(payload)
        os.replace(tmp_path, str(cache_file))
    except OSError:
        if tmp_path and os.path.exists(tmp_path):
            try: os.unlink(tmp_path)
            except OSError: pass
_write_cache = write_cache


def load_templates_remote(target_repo):
    """Fetch .github/ISSUE_TEMPLATE/* via one bounded GraphQL call with 1h cache."""
    if os.environ.get("YW_ISSUE_TEMPLATE_NO_REMOTE"):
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
            capture_output=True, text=True, timeout=4,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if done.returncode != 0 or not done.stdout.strip():
        return {}
    try:
        resp = json.loads(done.stdout)
        repo_obj = ((resp.get("data") or {}).get("repository")) or {}
        tree = repo_obj.get("object")
        entries = (tree or {}).get("entries") if isinstance(tree, dict) else None
    except (ValueError, AttributeError):
        return {}
    templates = {}
    if isinstance(entries, list):
        for ent in entries:
            if not isinstance(ent, dict):
                continue
            name = ent.get("name")
            obj = ent.get("object") or {}
            text = obj.get("text") if isinstance(obj, dict) else None
            if (
                isinstance(name, str)
                and name.lower().endswith((".md", ".yml", ".yaml"))
                and isinstance(text, str)
            ):
                templates[name] = text
    write_cache(cfile, templates)
    return templates
