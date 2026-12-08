#!/usr/bin/env python3
"""Facts about the installed agy plugin, shared by sync.py and hooks/agy-repo-bridge.py.

Stdlib only and no side effects on import: a SessionStart hook loads it.
"""
import json
import shlex
import subprocess
from pathlib import Path

HOOK_KEY = "yw-guards"
CACHE_PARTS = (".claude", "plugins", "cache")  # where Claude Code unpacks plugins
_PROBE = "import sys; print(sys.version_info[0])"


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


def spec_python(spec):
    """The interpreter of `spec`, or None unless `spec` is hook_spec(that interpreter)."""
    try:
        python = shlex.split(spec["Stop"][0]["command"])[0]
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return None
    return python if spec == hook_spec(python) else None


def python_works(python):
    """True when `python` starts and is a Python 3."""
    try:
        done = subprocess.run([python, "-c", _PROBE], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0 and done.stdout.strip() == "3"


def disposable_copy(root):
    """Why `root` must not be installed into agy, or None for a primary clone.

    agy runs the guards from the folder that installed it, so that folder must last.
    """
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
    """The shell command that runs the installed (clone) sync.py with `args`.

    Reads `sync_script` from the installed paths.json. When there is none, or it
    names a missing or disposable copy, says where to run it from instead.
    """
    try:
        paths = json.loads((Path(plugin_dir) / "paths.json").read_text(encoding="utf-8"))
        script = Path(paths["sync_script"])
        if script.is_file() and not disposable_copy(script.resolve().parent.parent):
            return f"`python3 {shlex.quote(str(script))} {args}`"
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return f"`python3 agy/sync.py {args}` from your primary yw-workflow clone"
