"""Git cleanliness, PR merge verification, setup-symlink checks, and worktree purge helpers."""
import fnmatch
import json
import os
import re
import shutil
import subprocess
import threading
import time

HOUR = 3600
_PRS, _PR_LOCK = {}, threading.Lock()
_COMMIT_PRS, _COMMIT_PR_LOCK = {}, threading.Lock()
_GH_SLUG_RE = re.compile(
    r"^(?:https?://(?:[^@/]+@)?github\.com/|ssh://(?:[^@/]+@)?github\.com/|git@github\.com:)([^/]+/[^/]+?)(?:\.git)?/?$"
)

def run(args, cwd=None):
    """stdout of a command, or None when it fails."""
    try:
        out = subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout if out.returncode == 0 else None

def git(path, *args):
    out = run(["git", "-C", path, *args])
    return None if out is None else out.rstrip("\n")

def _json_run(args, cwd=None):
    out = run(args, cwd=cwd)
    try:
        return json.loads(out) if out is not None else None
    except ValueError:
        return None

def _strict_child(parent, child):
    try:
        return os.path.commonpath([parent, child]) == parent and child != parent
    except ValueError:
        return False

def github_slug(path):
    """Return 'owner/repo' when origin or first remote points to GitHub, else None."""
    url = git(path, "remote", "get-url", "origin") or (
        (git(path, "config", "--get-regexp", r"^remote\..*\.url$") or "").splitlines() or [""]
    )[0].partition(" ")[2]
    match = _GH_SLUG_RE.match(url.strip())
    return match.group(1) if match else None

def prs(path, cfg):
    """Every PR of the repo of `path`. [] when it has no remote. None when gh cannot say."""
    remotes = git(path, "remote")
    if remotes is None or not remotes:
        return None if remotes is None else []
    key = git(path, "config", "--get-regexp", r"^remote\..*\.url$")
    with _PR_LOCK:
        if key not in _PRS:
            rows = _json_run(["gh", "pr", "list", "--state", "all", "--limit", str(cfg["pr_list_limit"]),
                              "--json", "number,state,headRefName,headRefOid"], cwd=path)
            _PRS[key] = None if not isinstance(rows, list) or len(rows) >= cfg["pr_list_limit"] else rows
        return _PRS[key]

def default_ref(path, git_fn=None):
    g = git_fn or git
    head = g(path, "symbolic-ref", "-q", "refs/remotes/origin/HEAD")
    for ref in ([head] if head else []) + ["origin/main", "origin/master", "main", "master"]:
        if g(path, "rev-parse", "--verify", "-q", ref) is not None:
            return ref
    return None

def _commit_in_merged_pr(path, sha, cfg):
    """True when sha matches a merged PR head or a merged PR on GitHub REST."""
    if any(p.get("state") == "MERGED" and p.get("headRefOid") == sha for p in (prs(path, cfg) or [])):
        return True
    slug = github_slug(path)
    if not slug:
        return False
    with _COMMIT_PR_LOCK:
        if (slug, sha) not in _COMMIT_PRS:
            rows = _json_run(["gh", "api", f"repos/{slug}/commits/{sha}/pulls"], cwd=path)
            _COMMIT_PRS[(slug, sha)] = isinstance(rows, list) and any(
                isinstance(p, dict) and bool(p.get("merged_at")) for p in rows
            )
        return _COMMIT_PRS[(slug, sha)]

def _merged_merge_commit(path, base, cfg):
    """True for a 2-parent merge where HEAD^1 is in base, HEAD^2 is merged, and trees match."""
    parents = (git(path, "rev-list", "--parents", "-n", "1", "HEAD") or "").split()[1:]
    if len(parents) != 2 or not base:
        return False
    p1, p2 = parents
    if run(["git", "-C", path, "merge-base", "--is-ancestor", p1, base]) is None:
        return False
    return _commit_in_merged_pr(path, p2, cfg) and run(["git", "-C", path, "diff", "--quiet", f"{p2}..HEAD"]) is not None

def unpushed(path, cfg):
    """Count of commits that exist only here. None when git cannot say."""
    head = git(path, "rev-parse", "HEAD")
    if not head:
        return None
    branch, base = git(path, "symbolic-ref", "-q", "--short", "HEAD"), default_ref(path)
    if branch and git(path, "rev-parse", "--verify", "-q", "@{u}") is not None:
        count = git(path, "rev-list", "--count", "@{u}..HEAD")
    elif not base:
        return None
    else:
        count = git(path, "rev-list", "--count", "HEAD", "--not", base, *([] if branch else ["--remotes"]))
    if count is None:
        return None
    n = int(count)
    return 0 if n and (_commit_in_merged_pr(path, head, cfg) or _merged_merge_commit(path, base, cfg)) else n

def _status_entries(path):
    """Return [(code, rel_path)] from git status --porcelain -z, or None on git failure."""
    raw = run(["git", "-C", path, "status", "--porcelain", "-z", "--untracked-files=all", "--ignored=matching"])
    if raw is None:
        return None
    entries, parts, i = [], raw.split("\x00"), 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if entry:
            code = entry[:2]
            entries.append((code, entry[3:].rstrip("/")))
            i += 1 if ("R" in code or "C" in code) else 0
    return entries

def main_worktree(path):
    """Main worktree path for the repo containing path, or None."""
    out = git(path, "worktree", "list", "--porcelain")
    return next((ln[9:] for ln in out.splitlines() if ln.startswith("worktree ")), None) if out else None

def is_setup_symlink(path, rel_path):
    """True only when rel_path is a symlink to an existing ignored entry inside main worktree."""
    full = os.path.join(path, rel_path.rstrip("/"))
    main_wt = main_worktree(path) if os.path.islink(full) else None
    if not main_wt:
        return False
    main_real, target_real = os.path.realpath(main_wt), os.path.realpath(full)
    if not os.path.exists(target_real) or not _strict_child(main_real, target_real):
        return False
    target_rel = os.path.relpath(target_real, main_real).replace(os.sep, "/")
    return run(["git", "-C", main_real, "check-ignore", "-q", "--", target_rel]) is not None

def is_disposable_ignored(rel_path, patterns):
    """True when rel_path matches a single-segment name or multi-segment prefix in patterns."""
    norm = rel_path.replace("\\", "/").strip("/")
    if not norm:
        return False
    parts = norm.split("/")
    prefixes = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
    return any(
        fnmatch.fnmatch(t, p)
        for p in (pat.replace("\\", "/").strip("/") for pat in patterns)
        for t in (prefixes if "/" in p else parts)
    )

def clean(path, cfg):
    """No tracked change, no untracked file, no ignored file that is not disposable."""
    nested = os.path.join(path, ".claude", "worktrees")
    if os.path.isdir(nested) and os.listdir(nested):
        return False
    entries = _status_entries(path)
    if entries is None:
        return False
    for code, name in entries:
        if code == "!!":
            if not os.path.islink(os.path.join(path, name)) and not is_disposable_ignored(name, cfg["disposable_ignored"]):
                return False
        elif code != "??" or not is_setup_symlink(path, name):
            return False
    return True

def purge_disposable(path, cfg):
    """Remove verified disposable ignored entries and setup symlinks inside path."""
    entries = _status_entries(path)
    if not entries:
        return []
    root_abs, removed = os.path.abspath(path), []
    for code, name in entries:
        full = os.path.join(path, name)
        if not _strict_child(root_abs, os.path.abspath(full)):
            continue
        if (code == "!!" and os.path.islink(full)) or (code == "??" and is_setup_symlink(path, name)):
            os.unlink(full)
            removed.append(name)
        elif code == "!!" and is_disposable_ignored(name, cfg["disposable_ignored"]):
            if os.path.isdir(full):
                shutil.rmtree(full)
            elif os.path.lexists(full):
                os.unlink(full)
            removed.append(name)
    return removed

def maybe_unlock_stale_lock(path):
    """Unlock a linked git worktree lock file if present. Returns True when unlocked."""
    git_dir, common_dir = git(path, "rev-parse", "--git-dir"), git(path, "rev-parse", "--git-common-dir")
    if not git_dir or not common_dir or os.path.realpath(os.path.join(path, git_dir)) == os.path.realpath(os.path.join(path, common_dir)):
        return False
    return os.path.exists(os.path.join(path, git_dir, "locked")) and run(["git", "-C", path, "worktree", "unlock", "."]) is not None

def fs_mtime_hours(path, now=None):
    """Hours since max(latest git commit time, directory mtime), or None when unreadable."""
    try:
        dir_mtime = os.stat(path).st_mtime
    except OSError:
        return None
    raw_ct = git(path, "log", "-1", "--format=%ct")
    try:
        commit_ts = float(raw_ct.strip()) if raw_ct and raw_ct.strip() else None
    except ValueError:
        commit_ts = None
    newest = max((t for t in (commit_ts, dir_mtime) if t is not None), default=None)
    return None if newest is None else ((time.time() if now is None else now) - newest) / HOUR
