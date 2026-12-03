#!/usr/bin/env python3
"""Compatibility wrapper: runs `agy/sync.py --apply --scope global`.

Every file that exists and would change is backed up once per day to
<file>.bak-YYYY-MM-DD. Billing keys (useG1Credits) are never written.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import sync  # noqa: E402


def main(config=HERE / "harness.json"):
    code = sync.run(["--apply", "--scope", "global", "--config", str(config)])
    if code != 0:
        raise SystemExit(code)


if __name__ == "__main__":
    cfg = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "harness.json"
    main(cfg)
