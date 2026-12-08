"""Rules 1, 2, 3, 5 and 6: what to close, nudge, remove and report. Reads only.

A snapshot is {"worktrees": [...], "terminals": [...]} as `orca worktree ps --agent-wait --json` and
`orca terminal list --json` give them. Every "cannot tell" answer keeps the workspace.
"""
import fnmatch
import json
import os
import subprocess
import threading
import time

HOUR = 3600
_PRS, _PR_LOCK = {}, threading.Lock()


def run(args, cwd=None):
    """stdout of a command, or None when it fails."""
    try:
        out = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout if out.returncode == 0 else None


def git(path, *args):
    out = run(["git", "-C", path, *args])
    return None if out is None else out.rstrip("\n")


def agents(w):
    todo = list(w.get("agents") or [])
    while todo:
        a = todo.pop()
        todo += a.get("children") or []
        yield a


def all_done(w):
    return all(a.get("state") == "done" for a in agents(w))


def terminals_of(w, snap):
    return [t for t in snap["terminals"] if t.get("worktreeId") == w.get("worktreeId")]


def quiet_hours(w, snap, now=None):
    """Hours since the newest sign of life. None when Orca gives no time at all."""
    times = [w.get("lastActivityAt"), w.get("createdAt")]
    times += [a.get(k) for a in agents(w) for k in ("updatedAt", "stateStartedAt")]
    # A finished TUI keeps redrawing, so output is no sign of life once every agent is done.
    # With no agent row (a user shell, a dev server) output still counts.
    if not (any(agents(w)) and all_done(w)):
        times += [w.get("lastOutputAt")] + [t.get("lastOutputAt") for t in terminals_of(w, snap)]
    newest = max((t for t in times if t), default=None)
    return None if newest is None else ((now or time.time()) - newest / 1000) / HOUR


def bot_home(w, cfg):
    root = os.path.realpath(os.path.expanduser(cfg["bots_dir"])) + os.sep
    return bool(w.get("botHome")) or (os.path.realpath(w.get("path") or "") + os.sep).startswith(root)


def prs(path, cfg):
    """Every PR of the repo of `path`. [] when it has no remote. None when gh cannot say."""
    remotes = git(path, "remote")
    if remotes is None:
        return None
    if not remotes:
        return []
    key = git(path, "config", "--get-regexp", r"^remote\..*\.url$")
    with _PR_LOCK:
        if key not in _PRS:
            out = run(["gh", "pr", "list", "--state", "all", "--limit", str(cfg["pr_list_limit"]),
                       "--json", "number,state,headRefName,headRefOid"], cwd=path)
            try:
                rows = json.loads(out) if out is not None else None
            except ValueError:
                rows = None
            # A full page can hide an open PR.
            _PRS[key] = None if rows is None or len(rows) >= cfg["pr_list_limit"] else rows
        return _PRS[key]


def default_ref(path):
    head = git(path, "symbolic-ref", "-q", "refs/remotes/origin/HEAD")
    for ref in ([head] if head else []) + ["origin/main", "origin/master", "main", "master"]:
        if git(path, "rev-parse", "--verify", "-q", ref) is not None:
            return ref
    return None


def unpushed(path, cfg):
    """Count of commits that exist only here. None when git cannot say."""
    head = git(path, "rev-parse", "HEAD")
    if not head:
        return None
    branch = git(path, "symbolic-ref", "-q", "--short", "HEAD")
    if branch and git(path, "rev-parse", "--verify", "-q", "@{u}") is not None:
        count = git(path, "rev-list", "--count", "@{u}..HEAD")
    else:
        base = default_ref(path)
        if not base:
            return None
        # A detached HEAD is no branch: a commit on any remote ref is pushed.
        count = git(path, "rev-list", "--count", "HEAD", "--not", base, *([] if branch else ["--remotes"]))
    if count is None:
        return None
    # A squash merge deletes the remote branch. The merged PR still holds this exact commit.
    if int(count) and any(p["state"] == "MERGED" and p["headRefOid"] == head for p in prs(path, cfg) or []):
        return 0
    return int(count)


def closable(w, snap, cfg):
    """Rules 1 and 2."""
    # No agent row is a user shell or a dev server, so it is not a finished agent.
    if not w.get("liveTerminalCount") or bot_home(w, cfg) or not any(agents(w)) or not all_done(w):
        return False
    quiet = quiet_hours(w, snap)
    if quiet is None or quiet < cfg["idle_close_hours"]:
        return False
    return w.get("workspaceKind") != "git" or unpushed(w["path"], cfg) == 0


def stuck(snap, cfg, nudged):
    """Rule 3: [(key, address, path, hours)] of agents to nudge once."""
    out = []
    output = {t.get("handle"): t.get("lastOutputAt") for t in snap["terminals"]}
    for w in snap["worktrees"]:
        for a in agents(w):
            address, state = a.get("address"), a.get("state")
            if not address or state == "done" or state in cfg["waiting_states"] or a.get("agentWait"):
                continue
            times = [a.get("updatedAt"), a.get("stateStartedAt"), output.get(address)]
            newest = max((t for t in times if t), default=None)
            hours = (time.time() - newest / 1000) / HOUR if newest else 0
            key = f"{address} {a.get('stateStartedAt')}"
            if hours >= cfg["stuck_nudge_hours"] and key not in nudged:
                out.append((key, address, w["path"], int(hours)))
    return out


def clean(path, cfg):
    """No tracked change, no untracked file, no ignored file that is not disposable."""
    # A nested Claude Code worktree sits in an ignored folder and can hold unsaved work.
    nested = os.path.join(path, ".claude", "worktrees")
    if os.path.isdir(nested) and os.listdir(nested):
        return False
    status = git(path, "status", "--porcelain", "--untracked-files=all", "--ignored=matching")
    if status is None:
        return False
    for line in status.splitlines():
        if not line.startswith("!! "):
            return False
        name = line[3:].strip('"').rstrip("/")
        if os.path.islink(os.path.join(path, name)):
            continue
        if not any(fnmatch.fnmatch(part, pat) for part in name.split("/") for pat in cfg["disposable_ignored"]):
            return False
    return True


def removable(w, snap, cfg):
    """Rule 5."""
    if w.get("workspaceKind") != "git" or w.get("isMainWorktree") or bot_home(w, cfg):
        return False
    if w.get("liveTerminalCount") or terminals_of(w, snap) or not all_done(w):
        return False
    quiet, path = quiet_hours(w, snap), w.get("path") or ""
    if quiet is None or quiet < cfg["remove_after_days"] * 24 or not os.path.isdir(path):
        return False
    if not clean(path, cfg) or unpushed(path, cfg) != 0:
        return False
    rows = prs(path, cfg)
    if rows is None:
        return False
    branch = git(path, "symbolic-ref", "-q", "--short", "HEAD")
    upstream = git(path, "rev-parse", "--abbrev-ref", "@{u}") if branch else None
    names = {n for n in (branch, upstream and upstream.partition("/")[2]) if n}
    # The default branch name is the base of many PRs from forks, not the PR of this worktree.
    base = default_ref(path)
    names.discard(base and base.rpartition("/")[2])
    linked = (w.get("linkedPR") or {}).get("number")
    states = {p["state"] for p in rows if p["headRefName"] in names or p["number"] == linked}
    return not states or ("MERGED" in states and "OPEN" not in states)


def noisy_automations(rows):
    """Rule 6: names of recurring automations with a new chat per run and no precheck."""
    out = []
    for a in rows:
        bot = a.get("bot")
        new_chat = bot.get("runsIn") == "new" if bot else not a.get("reuseSession")
        if a.get("enabled") and a.get("rrule") and new_chat and not a.get("precheck"):
            out.append(a.get("name") or a.get("id"))
    return out
