#!/usr/bin/env python3
"""A stand-in for the worker of agy/pre_dispatch.py: each guard runs in its own process, a fork of a warm Python.

It reads and writes the same JSON lines. agy_batch_cases.py starts it (POSIX only) to get the answers of
one process for each guard without an interpreter start for each. It has one thread, so the fork is safe.

Usage: agy_fork_worker.py <folder for bytecode>
"""
import json
import os
import sys

import fork_run


def main():
    run = fork_run.forker(sys.argv[1])
    with os.fdopen(os.dup(0), "rb") as requests, os.fdopen(os.dup(1), "wb") as answers:
        null = os.open(os.devnull, os.O_RDWR)
        os.dup2(null, 0)  # only `requests` reads a request
        os.dup2(null, 1)  # and only `answers` writes an answer
        os.close(null)
        sys.path.pop(0)  # hooks/tests: its modules are not for guards
        for line in requests:
            call = json.loads(line)
            done = run([sys.executable, *call["argv"]], input=call["stdin"].encode("latin-1"), capture_output=True,
                       cwd=call["cwd"], env=call["env"])
            answers.write(json.dumps({"status": done.returncode, "stdout": done.stdout.decode("latin-1"),
                                      "stderr": done.stderr.decode("latin-1")}).encode("ascii") + b"\n")
            answers.flush()


if __name__ == "__main__":
    main()
