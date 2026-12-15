#!/usr/bin/env python3
"""Temporary probe: wall time of each guard selftest before and after. Always fails so CI prints it."""
import subprocess, sys, time
from pathlib import Path

T = Path(__file__).resolve().parent
for name in ("branch-name", "pr-template", "issue-template", "loop1-plan"):
    old = T / ("zzbefore-%s.py" % name)
    old.write_text(subprocess.run(["git", "show", "origin/main:hooks/tests/%s-guard-selftest.py" % name],
                                  capture_output=True, text=True, check=True).stdout, encoding="utf-8")
    for k in range(3):
        for tag, path in (("before", old), ("after", T / ("%s-guard-selftest.py" % name))):
            t = time.monotonic()
            subprocess.run([sys.executable, str(path)], capture_output=True)
            print("PROBE %s %s run%d %.2fs" % (name, tag, k + 1, time.monotonic() - t))
    old.unlink()
sys.exit(1)
