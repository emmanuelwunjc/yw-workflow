#!/usr/bin/env python3
"""Shared helpers for the blocking hook self-tests.

On POSIX most rows of `expect()` run in a fork of this process, one at a time. Each
row still has its own process, environment and folder. `starter()` names the rows
that are real starts. On Windows each row is a real start in the thread pool.
"""
import atexit
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from functools import partial
from pathlib import Path

from fork_run import forker
from stdin_fault import warm

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "hooks" / "git-safety-guard.sh"
# From PowerShell, a bare `bash` is the WSL one. Claude Code runs hooks with Git Bash.
_GIT_BASH = Path(shutil.which("git")).parents[1] / "bin" / "bash.exe"
BASH = str(_GIT_BASH) if os.name == "nt" and _GIT_BASH.exists() else "bash"
FAILED = []
# Each case is its own process, so the cases run at the same time.
POOL = ThreadPoolExecutor(os.cpu_count() or 4)
PENDING = []  # (a Future, or the call of a row that `hold` keeps; its judge)
PYCACHE = tempfile.mkdtemp()  # the bytecode of the guards, so hooks/ gets no __pycache__
atexit.register(shutil.rmtree, PYCACHE, ignore_errors=True)
FORK = forker(PYCACHE) if hasattr(os, "fork") else None  # None on Windows
BEGUN = set()  # the guard files that had their real start


def check(ok, name):
    print(f"  {'PASS' if ok else 'FAIL'}: {name}")
    if not ok:
        FAILED.append(name)


def later(judge, call, *args, **kw):
    PENDING.append((POOL.submit(call, *args, **kw), judge))


def hold(judge, call, *args, **kw):
    """`later` with a late start: `drain` starts the row, so no pool thread runs while `expect` forks."""
    PENDING.append((partial(call, *args, **kw), judge))


def drain():
    """Report the pending cases, in the order they were added. Call it before a folder they use goes away."""
    started = [(row if isinstance(row, Future) else POOL.submit(row), judge) for row, judge in PENDING]
    for future, judge in started:
        check(*judge(future.result()))
    PENDING.clear()


def blocked(want, name, *args, **kw):
    hold(lambda got: (got is want, name), denied, *args, **kw)


def git(*args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   check=True, capture_output=True)


def repo(path, branch):
    git("init", "-q", "-b", branch, str(path))
    git("-C", str(path), "commit", "-q", "--allow-empty", "-m", "i")


def stand_in(folder, name, body):
    folder.mkdir()
    (folder / name).write_text(f"#!/bin/sh\n{body}\n", newline="\n")
    (folder / name).chmod(0o755)
    return folder


def denied(command, cwd, path_dir=None, extra=None, indent=None, **env):
    base = {k: v for k, v in os.environ.items() if k not in ("YW_HOOK_WINDOWS", "OSTYPE")}
    base.update({"PYTHONPYCACHEPREFIX": PYCACHE, **env, "TMPDIR": str(cwd)})
    if path_dir:
        base["PATH"] = f"{path_dir}{os.pathsep}{base['PATH']}"
    event = {"tool_name": "Bash", "session_id": "t", "cwd": str(cwd), "tool_input": {"command": command}, **(extra or {})}
    # Claude Code sends raw UTF-8, so the text is not escaped here.
    run = subprocess.run([BASH, str(GUARD)], input=json.dumps(event, ensure_ascii=False, indent=indent), env=base,
                         capture_output=True, encoding="utf-8", timeout=30)
    return run.returncode == 2 or '"deny"' in run.stdout


def starter(script, env):
    """`subprocess.run` for a row that needs a real start, else a fork. `env` is what the row itself sets.

    A real start: the first row of each guard file, a row with a variable that only a
    Python start reads, and a row beside a second thread, where a fork can hang.
    """
    if FORK is None:
        return subprocess.run
    if script not in BEGUN:
        BEGUN.add(script)
        prefix = sys.pycache_prefix
        warm([script], PYCACHE)  # each fork inherits the standard modules, and loads the guard fresh
        sys.pycache_prefix = prefix
        return subprocess.run
    at_start = any(key.startswith(("PYTHON", "LC_")) for key in env)
    return subprocess.run if at_start or threading.active_count() > 1 else FORK


def hook(name, command, cwd, tool="Bash", hooks=ROOT / "hooks", argv=(), event=None, path_dir=None, encoding="utf-8", **env):
    """"blocks", "passes" or "exit N" for one call of a Python guard. HOME is `cwd`."""
    base = {k: v for k, v in os.environ.items() if k not in ("YW_HOOK_WINDOWS", "OSTYPE", "TEMP")}
    base.update({"HOME": str(cwd), "USERPROFILE": str(cwd), "PYTHONPYCACHEPREFIX": PYCACHE, **env})
    if path_dir:
        base["PATH"] = f"{path_dir}{os.pathsep}{base['PATH']}"
    tool_input = command if isinstance(command, dict) else {"command": command}
    event = event or {"tool_name": tool, "session_id": "t", "cwd": str(cwd), "tool_input": tool_input}
    script = str(hooks / f"{name}.py")
    start = starter(script, env)
    run = start([sys.executable, script, *argv], env=base, cwd=cwd, timeout=60,
                input=json.dumps(event, ensure_ascii=False).encode(encoding), capture_output=True)
    if run.returncode == 2 or b'"deny"' in run.stdout:
        return "blocks"
    return "passes" if run.returncode == 0 else f"exit {run.returncode}"


def expect(want, label, *args, **kw):
    """Run a row now and keep its report for `drain`. With no fork, the pool runs it."""
    def judge(got):
        return got == want, f"{label}: {want} (got {got})"

    if FORK is None:
        later(judge, hook, *args, **kw)
    else:
        done = Future()
        done.set_result(hook(*args, **kw))
        PENDING.append((done, judge))


# Built from parts, so that the repo scans do not match this file.
FOOTER = "Generated with " + "Claude" + " Code"
PRIVATE = "someone@" + "private-domain.org"
CJK = "\u4fee"
ORCH = "--agent claude --model opus --surface terminal"
WORKER = "--agent claude --model sonnet --effort medium --surface terminal"
MERGE = "gh pr me" + "rge 24"

# A `gh` for one PR, #24 of o/r. MERGE_DIR names the folder where its checks pass.
GH = """#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
def out(text):
    sys.stdout.buffer.write(text.encode("utf-8"))
if a[:2] == ["pr", "checks"]:
    if os.environ.get("MERGE_DIR") not in (None, os.getcwd()):
        out("FAILURE ci")
elif a[:2] == ["pr", "view"]:
    out("https://github.com/o/r/pull/24")
elif "files" in a[1]:
    out(json.dumps([[{"filename": "a.py", "additions": 100, "deletions": 0}]]))
elif "reviews" in a[1]:
    out(json.dumps([[{"id": 1, "state": "COMMENTED", "commit_id": "h", "submitted_at": "1",
                      "user": {"login": "yiming-reviewer[bot]"}, "body": os.environ["VERDICT"]}]],
                   ensure_ascii=False))
elif "events" in a[1]:
    out("[[]]")
else:
    out(json.dumps({"head": {"sha": "h"}, "base": {"ref": "main"}, "changed_files": 1}))
"""
