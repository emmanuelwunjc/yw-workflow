#!/usr/bin/env python3
"""Runs the offline self-checks of skills/goal-tracker/.

It lives in hooks/ so the loop that runs every self-test, in CI and by hand,
runs it too.

Run: ./hooks/tests/goal-tracker-selftest.py
"""
import pathlib
import subprocess
import sys

SKILL = pathlib.Path(__file__).resolve().parents[2] / "skills" / "goal-tracker"
codes = [subprocess.run([sys.executable, str(SKILL / test)]).returncode
         for test in ("test_tracker_sync.py", "test_tracker_p3.py")]
sys.exit(1 if any(codes) else 0)
