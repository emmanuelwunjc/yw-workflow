#!/usr/bin/env python3
"""Facts about the installed agy plugin, shared by sync.py and hooks/agy-repo-bridge.py.

agy runs the guards from the folder that installed it, so that folder must last.
Stdlib only and no side effects on import: a SessionStart hook loads it.
"""
import json
import os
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
    """The interpreter `spec` names (absolute or a bare name), when it starts and is a Python 3. Else None."""
    try:
        python = shlex.split(spec["Stop"][0]["command"])[0]
        if not (os.path.isabs(python) or os.path.basename(python) == python):
            return None  # a relative path would run a file of whatever folder is open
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


def clone_script(plugin_dir):
    """`sync_script` of the installed paths.json, when it is in a primary clone. Else None."""
    try:
        paths = json.loads((Path(plugin_dir) / "paths.json").read_text(encoding="utf-8"))
        script = Path(paths["sync_script"]).resolve()
        if script.is_file() and not disposable_copy(script.parent.parent):
            return script
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        pass
    return None


def clone_command(plugin_dir, args):
    """The command that runs the installed clone script with `args`, or None."""
    script = clone_script(plugin_dir)
    return f"`python3 {shlex.quote(str(script))} {args}`" if script else None


def differing_files(plugin_dir, root, spec_of=hook_spec):
    """Which of the installed hook.py and hooks.json are not what the repo at `root` installs."""
    differ = []
    try:
        if (plugin_dir / "hook.py").read_bytes() != (root / "agy" / "hook.py").read_bytes():
            differ.append("hook.py")
    except OSError:
        differ.append("hook.py")
    try:
        spec = json.loads((plugin_dir / "hooks.json").read_text(encoding="utf-8"))[HOOK_KEY]
        python = kept_python(spec)
        if not python or spec != spec_of(python):
            differ.append("hooks.json")
    except (OSError, ValueError, KeyError, TypeError):
        differ.append("hooks.json")
    return differ


def version_of(root):
    """The plugin version of the repo at `root` as numbers, or () when it cannot be read."""
    try:
        manifest = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        return tuple(int(part) for part in manifest["version"].split("."))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ()
