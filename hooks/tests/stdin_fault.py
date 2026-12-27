#!/usr/bin/env python3
"""Run a hook with a standard input that cannot be read, inside a fork of `fork_run.py`.

A fork starts with a good stdin. This script gives it the stdin that a real start
with a closed or write-only file descriptor 0 has, then runs the hook as `__main__`.

Usage: stdin_fault.py closed|write-only <hook.py> [argument ...]
"""
import os
import runpy
import sys

kind, sys.argv = sys.argv[1], sys.argv[2:]
os.close(0)
if kind == "closed":
    sys.stdin = None  # what Python sets when it starts with no file descriptor 0
elif kind == "write-only":
    assert os.open(os.devnull, os.O_WRONLY) == 0
else:
    raise AssertionError("unknown stdin fault: %r" % kind)
sys.path[0] = os.path.dirname(sys.argv[0])
runpy.run_path(sys.argv[0], run_name="__main__")
