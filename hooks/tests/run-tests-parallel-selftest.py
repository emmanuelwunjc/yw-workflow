#!/usr/bin/env python3
"""Self-test for tools/run_tests_parallel.py, the runner CI uses.

Each case runs the real runner in a temp folder of small fake tests.

Run: ./hooks/tests/run-tests-parallel-selftest.py
"""
import importlib.util
import os
import pathlib
import shlex
import subprocess
import sys
import tempfile

RUNNER = pathlib.Path(__file__).resolve().parents[2] / "tools" / "run_tests_parallel.py"
failures = []


def check(name, ok, detail=""):
    if not ok:
        failures.append(name)
        print("FAIL %s\n%s" % (name, detail[-2000:]))


def py(code):
    return "%s -c %s" % (shlex.quote(sys.executable), shlex.quote(code))


def run(cwd, *args):
    r = subprocess.run([sys.executable, str(RUNNER), *args], cwd=cwd,
                       capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout + r.stderr


def script(folder, name, body, mode):
    f = folder / name
    f.write_text(body)
    f.chmod(mode)


with tempfile.TemporaryDirectory() as tmp:
    tmp = pathlib.Path(tmp)

    # Each command waits for the other one, so a serial runner fails both.
    meet = ("import pathlib,sys,time\n"
            "pathlib.Path(%r).touch()\n"
            "end=time.time()+10\n"
            "while not pathlib.Path(%r).exists():\n"
            "    time.sleep(0.01)\n"
            "    if time.time()>end: sys.exit(1)\n")
    code, out = run(tmp, "--extra", py(meet % ("a", "b")), "--extra", py(meet % ("b", "a")))
    check("two commands run at the same time", code == 0, out)

    script(tmp, "x-direct.sh", "#!/bin/sh\necho direct\n", 0o755)
    script(tmp, "x-plain.sh", "echo plain\n", 0o644)
    code, out = run(tmp, "--glob", "x-*.sh")
    check("executable and non-executable .sh both pass",
          code == 0 and "x-direct.sh" in out and "x-plain.sh" in out, out)

    script(tmp, "y-noexec.py", "#!/usr/bin/env python3\n", 0o644)
    code, out = run(tmp, "--glob", "y-*.py")
    check("a .py with no exec bit fails", code != 0 and "y-noexec.py" in out, out)

    bad = "import sys\nfor i in range(300): print('line', i)\nsys.exit('boom')\n"
    code, out = run(tmp, "--extra", py(bad), "--extra", py("print('quiet-pass')"))
    check("a failure gives a non-zero exit", code != 0, out)
    check("the full log of a failure is printed",
          all(s in out for s in ("line 0\n", "line 299\n", "boom")), out)
    check("the log of a pass is not printed", "\nquiet-pass\n" not in out, out)

    code, out = run(tmp, "--glob", "none-*.sh", "--extra", py("pass"))
    check("a glob that matches no file fails", code != 0 and "none-*.sh" in out, out)

    code, out = run(tmp)
    check("no command at all fails", code != 0, out)

    extras = []
    for i in range(6):
        extras += ["--extra", py("n=%d" % i)]
    extras += ["--extra", py("import time; time.sleep(1.2)")]
    code, out = run(tmp, *extras)
    tail = out.split("slowest", 1)[-1].strip().splitlines()[1:]
    check("the summary lists the 5 slowest", code == 0 and len(tail) == 5, out)
    check("the slowest is first and is flagged",
          bool(tail) and "time.sleep" in tail[0] and "> 1.0s" in tail[0], out)

    # Ordering is checked on the pure helper, not on thread-pool timing.
    spec = importlib.util.spec_from_file_location("run_tests_parallel", RUNNER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for name, size in (("o-big.sh", 300), ("o-small.sh", 10), ("o-b.sh", 50), ("o-a.sh", 50)):
        script(tmp, name, "#" * size, 0o755)
    here = os.getcwd()
    os.chdir(tmp)
    try:
        tasks, missing = mod.build_tasks(["o-*.sh", "none-*.sh"], ["echo one", "echo two"])
    finally:
        os.chdir(here)
    names = [t[0] for t in tasks]
    check("order: --extra first, then --glob by size, ties by name",
          names == ["echo one", "echo two", "o-big.sh", "o-a.sh", "o-b.sh", "o-small.sh"],
          str(names))
    check("order: a glob with no match is reported", missing == ["none-*.sh"], str(missing))

print("run-tests-parallel: all checks pass" if not failures
      else "run-tests-parallel: %d FAILED" % len(failures))
sys.exit(1 if failures else 0)
