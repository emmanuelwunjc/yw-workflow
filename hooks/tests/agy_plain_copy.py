#!/usr/bin/env python3
"""A repo root that `agy/sync.py --apply` accepts, for self-tests that apply.

sync.py refuses a linked worktree and a plugin cache copy. A self-test run from
one of those gets a throwaway plain copy of the same files instead.
"""
import atexit
import shutil
import sys
import tempfile
from pathlib import Path


def plain_root(root):
    sys.path.insert(0, str(root / "agy"))
    from installed import disposable_copy

    if not disposable_copy(root):
        return root
    tmp = Path(tempfile.mkdtemp()).resolve()
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    shutil.copytree(root, tmp / "repo", ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules"))
    return tmp / "repo"
