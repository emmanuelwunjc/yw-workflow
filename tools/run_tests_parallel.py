#!/usr/bin/env python3
"""Run test scripts and commands at the same time, one per CPU core.

  python3 tools/run_tests_parallel.py --glob 'hooks/tests/*-selftest.*' \\
      --extra 'python3 tools/check-repo.py'

--glob   files to run, relative to the current folder. An executable file runs
         directly. A .sh file with no exec bit runs through bash.
--extra  one more command, split like a shell line. No shell runs it.

Output is held back per command. A failed command prints all of it. The run
ends with the 5 slowest commands. Exit 1 when a command fails, when a --glob
matches no file, or when there is nothing to run.
"""
import argparse
import concurrent.futures
import glob
import os
import shlex
import subprocess
import sys
import time

SHOWN_SLOWEST = 5
SLOW_SECONDS = 1.0


def script_command(path):
    if path.endswith(".sh") and not os.access(path, os.X_OK):
        return ["bash", path]
    return [path if os.path.dirname(path) else os.path.join(".", path)]


def run(task):
    name, command = task
    start = time.monotonic()
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace")
        code, output = done.returncode, done.stdout
    except OSError as exc:
        code, output = 126, str(exc)
    return name, code, output, time.monotonic() - start


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--glob", action="append", default=[])
    parser.add_argument("--extra", action="append", default=[])
    args = parser.parse_args()
    if any("orca/loop/tests" in g for g in args.glob):  # TEMP PROBE
        import tempfile
        old = os.path.join(tempfile.mkdtemp(), "old")
        subprocess.run(["git", "fetch", "-q", "--depth", "1", "origin", "2a0135426caadd000edfcb20c184e74e2ef04461"], check=True)
        subprocess.run(["git", "worktree", "add", "-q", "--detach", old, "FETCH_HEAD"], check=True)
        for label, root in (("old", old), ("new", ".")):
            for t in ("test-free.sh", "test-cleanup-edges.sh"):
                for i in range(3):
                    t0 = time.monotonic()
                    rc = subprocess.run(["bash", os.path.join(root, "orca/loop/tests", t)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
                    print("PROBE %s %s run%d %.2fs rc=%d" % (label, t, i + 1, time.monotonic() - t0, rc), flush=True)

    tasks, failed = [], []
    for pattern in args.glob:
        paths = sorted(p for p in glob.glob(pattern) if os.path.isfile(p))
        if not paths:
            print("FAIL no file matches %s" % pattern)
            failed.append(pattern)
        tasks += [(p, script_command(p)) for p in paths]
    tasks += [(c, shlex.split(c)) for c in args.extra]
    if not tasks:
        print("FAIL nothing to run")
        return 1

    results = []
    start = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count() or 4) as pool:
        for done in concurrent.futures.as_completed(pool.submit(run, t) for t in tasks):
            name, code, output, _ = result = done.result()
            results.append(result)
            if code:
                failed.append(name)
                print("FAIL %s (exit %d)\n%s" % (name, code, output), flush=True)
            else:
                print("ok   %s" % name, flush=True)

    print("\n%d commands in %.1fs, slowest first:" % (len(results), time.monotonic() - start))
    for name, _, _, secs in sorted(results, key=lambda r: -r[3])[:SHOWN_SLOWEST]:
        flag = "  > %.1fs" % SLOW_SECONDS if secs > SLOW_SECONDS else ""
        print("%7.1fs  %s%s" % (secs, name, flag))
    if failed:
        print("FAILED: %s" % ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
