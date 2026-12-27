#!/usr/bin/env python3
"""Self-test: hooks/loop1-plan-guard.py refuses a call when its check gives no answer.

A copy of hooks/ and tools/ gets a fault in the plan check, or a short time limit for
gh. The repo files do not change. A stand-in gh answers, so no network is used.
Run: python3 hooks/tests/loop1-plan-guard-noanswer-selftest.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from guard_harness import FAILED, ROOT, check, repo, stand_in  # noqa: E402

DEVELOP = "gh issue develop 99"
CRASHED = "Blocked: loop1-plan-guard.py crashed, so this call is not checked."
FAULT = 'raise RuntimeError("injected fault")'
SLOW_SECONDS = 20  # longer than the short limit, shorter than the limit of a case


def copy_of(folder, name, old, new):
    """A copy of the plugin code in which `old` in the file `name` is `new`."""
    for part in ("hooks", "tools"):
        shutil.copytree(ROOT / part, folder / part, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    path = folder / name
    source = path.read_text(encoding="utf-8")
    if source.count(old) != 1:
        check(False, f"{name} holds {old!r} one time")
    path.write_text(source.replace(old, new), encoding="utf-8")
    return folder / "hooks" / "loop1-plan-guard.py"


def run(guard, cwd, command="", argv=(), path_dir=None, **event):
    env = {k: v for k, v in os.environ.items() if k not in ("GH_REPO", "SKIP_LOOP1_GATE", "HUMAN_BYPASS_OWNER")}
    env.update(HOME=str(cwd), USERPROFILE=str(cwd))
    if path_dir:
        env["PATH"] = f"{path_dir}{os.pathsep}{env['PATH']}"
    payload = {"tool_name": "Bash", "session_id": "t", "cwd": str(cwd), "tool_input": {"command": command}, **event}
    return subprocess.run([sys.executable, str(guard), *argv], input=json.dumps(payload), env=env, cwd=cwd,
                          capture_output=True, encoding="utf-8", timeout=60)


def expect(name, done, code, text=""):
    last = (done.stderr.strip().splitlines() or [""])[-1]
    check(done.returncode == code and text in done.stderr, f"{name} (exit {done.returncode}: {last})")


with tempfile.TemporaryDirectory() as tmp:
    top = Path(tmp).resolve()
    work = top / "work"
    repo(work, "main")
    subprocess.run(["git", "-C", str(work), "remote", "add", "origin", "https://github.com/o/r.git"], check=True)

    # A fault that no rule expects, in the read of the ticket.
    in_check = copy_of(top / "check", "tools/loop1_verdict.py", "    meta = api(", f"    {FAULT}\n    meta = api(")
    expect("a crash in the check refuses the call", run(in_check, work, DEVELOP), 2, CRASHED)
    expect("a call with no ticket passes", run(in_check, work, "git status"), 0)

    # The same, in the code that reads the command.
    in_read = copy_of(top / "read", "hooks/loop1-plan-guard.py", "    jobs = []\n", f"    {FAULT}\n")
    expect("a crash while the command is read refuses the call", run(in_read, work, "git status"), 2, CRASHED)
    expect("a call that the guard does not check passes", run(in_read, work, "ls"), 0)

    # CI mode does not go through the runner: an unexpected fault keeps its exit code.
    in_ci = copy_of(top / "ci", "hooks/loop1-plan-guard.py", '        pull = lv.api("repos', f'        {FAULT}\n        pull = lv.api("repos')
    done = run(in_ci, work, argv=("check-pr", "7", "-R", "o/r"))
    expect("check-pr keeps exit 1 for a crash", done, 1, "injected fault")
    check(CRASHED not in done.stderr, "check-pr does not print the line of the runner")

    if os.name != "nt":  # Windows cannot run a `#!` stand-in for gh
        limit = copy_of(top / "limit", "tools/review_verdict.py", "API_SECONDS = 60\n", "API_SECONDS = 1\n")
        slow = stand_in(top / "slow", "gh", f"exec sleep {SLOW_SECONDS}")
        expect("a gh that does not answer refuses the call", run(limit, work, DEVELOP, path_dir=slow), 2,
               "gh api repos/o/r/issues/99 failed: no answer in 1 seconds")

print(f"RESULT: {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
