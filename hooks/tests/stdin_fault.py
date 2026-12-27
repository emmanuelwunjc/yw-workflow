#!/usr/bin/env python3
"""Forks of `fork_run.py` for hooks: which rows need a real start, and a stdin that cannot be read.

A fork starts with a good stdin. As a script, this file gives it the stdin that a real
start with a closed or write-only file descriptor 0 has, then runs the hook as `__main__`.
`hook-input-unreadable-selftest.py` imports the functions.

Usage: stdin_fault.py closed|write-only <hook.py> [argument ...]
"""
import os
import runpy
import sys

FAULTS = ("closed", "write-only")


def fault_command(argv, kind):
    """The command that runs `argv`, a Python and its script, with the stdin fault `kind`."""
    return [argv[0], os.path.abspath(__file__), kind, *argv[1:]]


def needs_real_start(argv, event, stdin, begun):
    """True for empty input, and for the first Python hook of each event with each stdin fault.

    A real start runs the command as it is written, so its first line and its execute bit
    count. `begun` maps (event, stdin) to the first Python command that had it.
    """
    if stdin == b"":
        return True
    if stdin not in FAULTS or not argv[0].endswith(".py"):
        return False
    return begun.setdefault((event, stdin), argv) is argv


def warm(scripts, pycache):
    """Import each Python hook once, so each fork inherits its standard modules and patterns.

    `fork_run.py` removes the modules of this repo in each fork, so a hook still loads its own.
    """
    # Imported here, so that a hook that runs through this file does not get this module too.
    from inprocess_hook_testkit import load

    sys.pycache_prefix = pycache
    path = list(sys.path)  # each hook adds folders to it
    for script in sorted(set(scripts)):
        if script.endswith(".py"):
            load("warm_" + os.path.splitext(os.path.basename(script))[0], script)
    sys.path[:] = path


def main():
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


if __name__ == "__main__":
    main()
