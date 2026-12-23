#!/usr/bin/env python3
"""Which copy of the repo may be applied to agy, shared by sync.py and hooks/agy-repo-bridge.py.

agy runs the guards from the folder that installed it, so that folder must last.
Stdlib only and no side effects on import: a SessionStart hook loads it.
"""
import json
import shlex
from pathlib import Path

CACHE_PARTS = (".claude", "plugins", "cache")  # where Claude Code unpacks plugins


def disposable_copy(root):
    """Why `root` must not be applied, or None for a primary clone."""
    root = Path(root).resolve()
    if CACHE_PARTS in zip(root.parts, root.parts[1:], root.parts[2:]):
        return "a plugin cache copy"
    try:
        link = (root / ".git").read_text(encoding="utf-8").strip()
    except OSError:  # a directory (primary clone) or absent
        return None
    if link.startswith("gitdir:") and Path(link[len("gitdir:"):].strip()).parent.name == "worktrees":
        return "a linked git worktree"
    return None


def clone_command(plugin_dir, args):
    """The command that runs `sync_script` of the installed paths.json with `args`.

    None when paths.json names no script, a missing one or a disposable copy.
    """
    try:
        paths = json.loads((Path(plugin_dir) / "paths.json").read_text(encoding="utf-8"))
        script = Path(paths["sync_script"]).resolve()
        if script.is_file() and not disposable_copy(script.parent.parent):
            return f"`python3 {shlex.quote(str(script))} {args}`"
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None
