"""Rules 1, 2, 3, 5 and 6: what to close, nudge, remove and report. Reads only.

A snapshot is {"worktrees": [...], "terminals": [...]} as `orca worktree ps --agent-wait --json` and
`orca terminal list --json` give them. Every "cannot tell" answer keeps the workspace.
"""
import os
import time

import git_pr
from git_pr import (  # noqa: F401 - re-exported for workspaces callers
    HOUR,
    clean,
    fs_mtime_hours,
    git,
    github_slug,
    is_disposable_ignored,
    is_setup_symlink,
    main_worktree,
    maybe_unlock_stale_lock,
    prs,
    purge_disposable,
    run,
    unpushed,
)


def default_ref(path):
    return git_pr.default_ref(path, git_fn=git)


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


def removable(w, snap, cfg):
    """Rule 5."""
    if w.get("workspaceKind") != "git" or w.get("isMainWorktree") or bot_home(w, cfg):
        return False
    if w.get("liveTerminalCount") or terminals_of(w, snap) or not all_done(w):
        return False
    quiet, path = quiet_hours(w, snap), w.get("path") or ""
    if not os.path.isdir(path):
        return False
    if quiet is not None and quiet < cfg["remove_after_days"] * 24:
        return False
    if not clean(path, cfg):
        return False
    if quiet is None:
        quiet = fs_mtime_hours(path)
        if quiet is None or quiet < cfg["remove_after_days"] * 24:
            return False
    if unpushed(path, cfg) != 0:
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
