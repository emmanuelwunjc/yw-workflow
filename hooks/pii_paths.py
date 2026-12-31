#!/usr/bin/env python3
"""Which written paths hooks/pii-env-guard.py skips: scratch and local env files."""
import os
import re
import subprocess
from pathlib import Path

import hook_io

SCRATCH_DIRS = (Path("/tmp"), Path("/private/tmp"), *hook_io.scratch_dirs())
LOCAL_ENV_RE = re.compile(r"^\.env(?:\.local|\.[A-Za-z0-9_-]+\.local)?$")


def _is_scratch_path(path):
    if not path:
        return False
    try:
        resolved = Path(path).expanduser().resolve()
    except (OSError, ValueError):
        return False
    return any(resolved.is_relative_to(d.resolve()) for d in SCRATCH_DIRS)


def is_local_env_path(path):
    """True for .env, .env.local, and .env.<name>.local; False for .env.example."""
    if not path:
        return False
    return bool(LOCAL_ENV_RE.match(Path(path).name))


def _resolve_path(path, cwd):
    p = Path(hook_io.native_path(path)).expanduser()
    if not p.is_absolute():
        p = Path(cwd or os.getcwd()) / p
    return p


def _is_git_tracked(path, cwd):
    full = _resolve_path(path, cwd)
    parent = full.parent
    if not parent.exists():
        return False
    try:
        done = subprocess.run(
            ["git", "-C", str(parent), "ls-files", "--error-unmatch", "--", full.name],
            capture_output=True, encoding="utf-8", errors="replace", timeout=5,
        )
        return done.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _is_untracked_env_file(path, cwd):
    """True when the path and the file it leads to are untracked local env files."""
    if not is_local_env_path(path) or _is_git_tracked(path, cwd):
        return False
    try:
        real = _resolve_path(path, cwd).resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    # A link loop stays a link after resolve() on Python 3.13+.
    return not real.is_symlink() and is_local_env_path(str(real)) and not _is_git_tracked(str(real), cwd)
