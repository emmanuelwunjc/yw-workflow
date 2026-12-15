#!/usr/bin/env python3
"""Temporary timing probe. Fails on purpose so CI prints its output."""
import subprocess, sys, time
from pathlib import Path

here = Path(__file__).resolve().parent
for round_no in (1, 2, 3):
    for label, name in (("before", "zz_probe_before.py"), ("after", "pii-env-guard-selftest.py")):
        start = time.monotonic()
        done = subprocess.run([sys.executable, str(here / name)], capture_output=True, text=True)
        print(f"PROBE {round_no} {label} {time.monotonic() - start:.2f}s rc={done.returncode} "
              f"{done.stdout.strip().splitlines()[-1:]}")
sys.exit(1)
