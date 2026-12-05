#!/usr/bin/env python3
"""Runs the offline self-check of skills/needs-you.

It lives in hooks/ so the loop that runs every self-test, in CI and by hand,
runs it too.

Run: ./hooks/tests/needs-you-selftest.py
"""
import pathlib
import subprocess
import sys

TEST = (pathlib.Path(__file__).resolve().parents[2]
        / "skills" / "needs-you" / "test_ask.py")
sys.exit(subprocess.run([sys.executable, str(TEST)]).returncode)
