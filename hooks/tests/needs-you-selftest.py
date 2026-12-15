#!/usr/bin/env python3
"""Runs the offline self-checks of skills/needs-you.

It lives in hooks/ so the loop that runs every self-test, in CI and by hand,
runs it too.

Run: ./hooks/tests/needs-you-selftest.py
"""
import pathlib
import subprocess
import sys

SKILL = pathlib.Path(__file__).resolve().parents[2] / "skills" / "needs-you"
codes = [subprocess.run([sys.executable, str(SKILL / name)]).returncode
         for name in ("test_ask.py", "test_dedup.py")]
sys.exit(1 if any(codes) else 0)
