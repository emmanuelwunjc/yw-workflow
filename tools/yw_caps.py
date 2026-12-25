#!/usr/bin/env python3
"""Thin CLI wrapper for Orca loop cap tuning (show and set)."""
from pathlib import Path
import sys

LOOP_DIR = Path(__file__).resolve().parent.parent / "orca" / "loop"
if str(LOOP_DIR) not in sys.path:
    sys.path.insert(0, str(LOOP_DIR))

import caps  # noqa: E402


def main(argv=None):
    return caps.main(argv)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text that was read is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
