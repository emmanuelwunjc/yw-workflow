#!/usr/bin/env python3
"""Self-test: fork_run gives the same result as a real `subprocess.run`."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fork_run import background, forker  # noqa: E402

PROBE = """import os, sys, tempfile, time
if __name__ == "__main__":
    text = sys.stdin.read()
    print(text, os.environ.get("PROBE"), os.path.basename(os.getcwd()), sys.argv[1:])
    print("warn", file=sys.stderr)
    if text == "temp":
        print(tempfile.gettempdir())
    if text == "hang":
        time.sleep(5)
    if text == "raise":
        raise ValueError("boom")
    sys.exit({"two": 2, "message": "stop now", "zero": None}.get(text, 0))
"""


def fail():
    sys.stderr = open(os.devnull, "w")  # its traceback would read as a real failure in the CI log
    raise AssertionError("expected failure")


with tempfile.TemporaryDirectory() as tmp:
    probe = Path(tmp) / "probe.py"
    probe.write_text(PROBE, encoding="utf-8")
    run = forker(os.path.join(tmp, "pyc"))
    scratch = os.path.join(tmp, "scratch")  # a TMPDIR other than the folder that this process already read
    os.mkdir(scratch)
    for text in ("ok", "zero", "two", "message", "raise", "temp"):
        kw = dict(input=text, capture_output=True, text=True, cwd=tmp, timeout=5,
                  env=dict(os.environ, PROBE="set", TMPDIR=scratch))
        real, fake = (f([sys.executable, str(probe), "a"], **kw) for f in (subprocess.run, run))
        assert (fake.returncode, fake.stdout) == (real.returncode, real.stdout), (text, real, fake)
        assert fake.stderr.splitlines()[-1] == real.stderr.splitlines()[-1], (text, real, fake)
    try:
        run([sys.executable, str(probe)], input="hang", capture_output=True, text=True, timeout=0.2)
        raise AssertionError("a hung script must time out")
    except subprocess.TimeoutExpired:
        pass
    try:
        background(fail)()
        raise RuntimeError("a failed background check must fail the caller")
    except AssertionError as exc:
        assert "background fail failed" in str(exc), exc

print("fork_run self-test passed")
