#!/usr/bin/env python3
"""Runs one Python script again and again, each time in a fork of this warm Python (POSIX only).

test-live-clash.sh starts it. For each line on stdin it runs the script with the arguments in
`<folder>/args` (each one ends with a NUL), writes stdout and then stderr to `<folder>/out`, and
prints the exit code. It ends when stdin closes. It has one thread, so the fork is safe.

Usage: fork_script.py <script.py> <folder>
"""
import sys
from pathlib import Path


def main():
    script, folder = sys.argv[1], Path(sys.argv[2])
    sys.pycache_prefix = str(folder / "bytecode")  # the imports below write nothing in the repo
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "tests"))
    from fork_run import forker
    from inprocess_hook_testkit import load

    run = forker(sys.pycache_prefix)
    load("warm", script)  # each fork inherits its standard library modules
    for _ in sys.stdin:
        args = (folder / "args").read_text(encoding="utf-8").split("\0")[:-1]
        done = run([sys.executable, script, *args], capture_output=True, text=True)
        (folder / "out").write_text(done.stdout + done.stderr, encoding="utf-8")
        print(done.returncode, flush=True)


if __name__ == "__main__":
    main()
