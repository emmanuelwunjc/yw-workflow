#!/usr/bin/env python3
"""Facts about the installed agy plugin, shared by sync.py and hooks/agy-repo-bridge.py.

agy runs the guards from the folder that installed it, so that folder must last.
Stdlib only and no side effects on import: a SessionStart hook loads it.
"""
import json
import shlex
import subprocess
from pathlib import Path

CACHE_PARTS = (".claude", "plugins", "cache")  # where Claude Code unpacks plugins
HOOK_KEY = "yw-guards"


def hook_spec(python):
    """The yw-guards block of the plugin hooks.json, run by interpreter `python`."""
    def command(mode, timeout):
        return {"type": "command", "command": f"{shlex.quote(python)} ./hook.py {mode}", "timeout": timeout}

    return {
        "SessionStart": [command("session-start", 15)],
        "PreInvocation": [command("pre-invocation", 30)],
        "PostInvocation": [command("post-invocation", 30)],
        "PreToolUse": [{"matcher": "*", "hooks": [command("pre", 60)]}],
        "PostToolUse": [{"matcher": "*", "hooks": [command("post", 30)]}],
        "Stop": [command("stop", 30)],
    }


def kept_python(spec):
    """The interpreter `spec` names, when it still starts and is a Python 3. Else None."""
    try:
        python = shlex.split(spec["Stop"][0]["command"])[0]
        done = subprocess.run([python, "-c", "import sys; print(sys.version_info[0])"],
                              capture_output=True, text=True, timeout=5)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, OSError, subprocess.SubprocessError):
        return None
    return python if done.returncode == 0 and done.stdout.strip() == "3" else None


def disposable_copy(root):
    """Why `root` must not be applied, or None for a primary clone."""
    root = Path(root).resolve()
    parts = [part.lower() for part in root.parts]  # this disk may ignore case
    # The second test covers a ~/.claude that is a link: the resolved path then has no `.claude`.
    cache = [part.lower() for part in Path.home().joinpath(*CACHE_PARTS).resolve().parts]
    if CACHE_PARTS in zip(parts, parts[1:], parts[2:]) or parts[:len(cache)] == cache:
        return "a plugin cache copy"
    git = root / ".git"
    if git.is_dir():  # a primary clone
        return None
    try:
        link = git.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError):
        return "a copy whose .git file cannot be read"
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
