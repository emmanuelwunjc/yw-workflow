#!/usr/bin/env python3
"""Shared helpers for the blocking hook self-tests."""
import json
import os
import shlex
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "hooks" / "git-safety-guard.sh"
# From PowerShell, a bare `bash` is the WSL one. Claude Code runs hooks with Git Bash.
_GIT_BASH = Path(shutil.which("git")).parents[1] / "bin" / "bash.exe"
BASH = str(_GIT_BASH) if os.name == "nt" and _GIT_BASH.exists() else "bash"
FAILED = []
# Each case is its own process, so the cases run at the same time.
POOL = ThreadPoolExecutor(os.cpu_count() or 4)
PENDING = []


def check(ok, name):
    print(f"  {'PASS' if ok else 'FAIL'}: {name}")
    if not ok:
        FAILED.append(name)


def later(judge, call, *args, **kw):
    PENDING.append((POOL.submit(call, *args, **kw), judge))


def drain():
    """Report the pending cases, in the order they were added. Call it before a folder they use goes away."""
    for future, judge in PENDING:
        check(*judge(future.result()))
    PENDING.clear()


def blocked(want, name, *args, **kw):
    later(lambda got: (got is want, name), denied, *args, **kw)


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
    base.update(env, TMPDIR=str(cwd))
    if path_dir:
        base["PATH"] = f"{path_dir}{os.pathsep}{base['PATH']}"
    event = {"tool_name": "Bash", "session_id": "t", "cwd": str(cwd), "tool_input": {"command": command}, **(extra or {})}
    # Claude Code sends raw UTF-8, so the text is not escaped here.
    run = subprocess.run([BASH, str(GUARD)], input=json.dumps(event, ensure_ascii=False, indent=indent), env=base,
                         capture_output=True, encoding="utf-8", timeout=30)
    return run.returncode == 2 or '"deny"' in run.stdout


def hook(name, command, cwd, tool="Bash", hooks=ROOT / "hooks", argv=(), event=None, path_dir=None, encoding="utf-8", **env):
    """"blocks", "passes" or "exit N" for one call of a Python guard. HOME is `cwd`."""
    base = {k: v for k, v in os.environ.items() if k not in ("YW_HOOK_WINDOWS", "OSTYPE", "TEMP")}
    base.update({"HOME": str(cwd), "USERPROFILE": str(cwd), **env})
    if path_dir:
        base["PATH"] = f"{path_dir}{os.pathsep}{base['PATH']}"
    tool_input = command if isinstance(command, dict) else {"command": command}
    event = event or {"tool_name": tool, "session_id": "t", "cwd": str(cwd), "tool_input": tool_input}
    run = subprocess.run([sys.executable, str(hooks / f"{name}.py"), *argv], env=base, cwd=cwd, timeout=60,
                         input=json.dumps(event, ensure_ascii=False).encode(encoding), capture_output=True)
    if run.returncode == 2 or b'"deny"' in run.stdout:
        return "blocks"
    return "passes" if run.returncode == 0 else f"exit {run.returncode}"


def expect(want, label, *args, **kw):
    later(lambda got: (got == want, f"{label}: {want} (got {got})"), hook, *args, **kw)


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
