#!/usr/bin/env python3
"""Temporary timing probe. Removed before merge."""
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
for name in ("yw-models-selftest.py", "model-rule-escalation-selftest.py"):
    runs = []
    for _ in range(3):
        start = time.perf_counter()
        done = subprocess.run([sys.executable, str(HERE / name)], capture_output=True, text=True)
        runs.append(time.perf_counter() - start)
        assert done.returncode == 0, done.stdout[-500:] + done.stderr[-500:]
    print("TIMING %s runs=%s median=%.2fs" % (name, ["%.2f" % r for r in runs], statistics.median(runs)))
sys.exit(1)  # fail on purpose so the runner shows the output
