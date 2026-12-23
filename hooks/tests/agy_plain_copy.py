#!/usr/bin/env python3
"""`ROOT` for self-tests that run `agy/sync.py --apply` on the checkout.

sync.py refuses a linked worktree and a plugin cache copy. A self-test run from
one of those gets a throwaway plain copy of the same files instead.
"""
import atexit
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agy"))
from installed import disposable_copy  # noqa: E402

if disposable_copy(ROOT):
    _tmp = Path(tempfile.mkdtemp()).resolve()
    atexit.register(shutil.rmtree, _tmp, ignore_errors=True)
    ROOT = Path(shutil.copytree(ROOT, _tmp / "repo",
                                ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules")))
sys.path.pop(0)
