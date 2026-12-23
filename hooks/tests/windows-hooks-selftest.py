#!/usr/bin/env python3
"""Self-test for git-safety-guard.sh under Git Bash on Windows (#591).

A `jq` stand-in gives the CRLF and failure cases on any OS. The CR check
clones HEAD, so commit a change to .gitattributes before you run it.
"""
import json
import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "hooks" / "git-safety-guard.sh"
FAILED = []


def check(ok, name):
    print(f"  {'PASS' if ok else 'FAIL'}: {name}")
    if not ok:
        FAILED.append(name)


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


def denied(command, cwd, path_dir=None, **env):
    base = {k: v for k, v in os.environ.items() if k not in ("YW_HOOK_WINDOWS", "OSTYPE")}
    base.update(env, TMPDIR=str(cwd))
    if path_dir:
        base["PATH"] = f"{path_dir}{os.pathsep}{base['PATH']}"
    event = {"tool_name": "Bash", "session_id": "t", "cwd": str(cwd), "tool_input": {"command": command}}
    run = subprocess.run(["bash", str(GUARD)], input=json.dumps(event), env=base,
                         capture_output=True, text=True, timeout=30)
    return run.returncode == 2 or '"deny"' in run.stdout


with tempfile.TemporaryDirectory() as tmp:
    top = Path(tmp)
    repo(top / "main", "main")
    repo(top / "feat", "feat/x")
    real_jq = shlex.quote(shutil.which("jq"))
    crlf = stand_in(top / "crlf", "jq", f"{real_jq} \"$@\" | awk '{{printf \"%s\\r\\n\",$0}}'")
    broken = stand_in(top / "broken", "jq", "exit 3")

    for label, path_dir in (("jq", None), ("CRLF jq", crlf)):
        for command in ("git commit -m x", "git.exe commit -m x", '"/c/Git/cmd/git.exe" commit -m x'):
            check(denied(command, top / "main", path_dir), f"{label}: {command} on main is denied")
    # Stays true: passes without the change too.
    check(not denied("git.exe commit -m x", top / "feat"), "git.exe commit on a feature branch is allowed")

    for command in ("git commit -m x", "git push", f"git -C {top / 'main'} commit -m x", "git.exe commit -m x"):
        check(denied(command, top / "main", broken), f"failing jq: {command} is blocked")
    check(not denied("git status", top / "main", broken), "failing jq: git status is allowed")

    # `/c/repo` names the folder `c:/repo`, here relative to the event cwd.
    # Windows cannot hold that folder name, and there /c/ is the real drive.
    if os.name != "nt":
        for branch, want in (("feat/x", False), ("main", True)):
            for how, env in (("flag", {"YW_HOOK_WINDOWS": "1"}), ("OSTYPE=msys", {"OSTYPE": "msys"})):
                cwd = top / f"c-{branch[:4]}-{how}"
                repo(cwd / "c:" / "repo", branch)
                got = denied("git -C /c/repo commit -m x", cwd, **env)
                check(got is want, f"{how}: /c/ commit on {branch} is {'blocked' if want else 'allowed'}")

    # Git Bash /tmp is %TEMP%. A TMPDIR set by the user must not move it.
    repo(top / "temp" / "feat", "feat/x")
    (top / "other").mkdir()
    check(not denied("git -C /tmp/feat commit -m x", top / "other",
                     YW_HOOK_WINDOWS="1", TEMP=str(top / "temp")), "/tmp/ commit follows TEMP, not TMPDIR")

    git("clone", "-q", "-c", "core.autocrlf=true", str(ROOT), str(top / "clone"))
    scripts = list((top / "clone").rglob("*.sh"))
    with_cr = [str(p.relative_to(top / "clone")) for p in scripts if b"\r" in p.read_bytes()]
    check(scripts and not with_cr, f"core.autocrlf=true clone: no CR in {len(scripts)} .sh files {with_cr[:3]}")

handlers = [h for group in json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]["PreToolUse"]
            for h in group["hooks"] if "git-safety-guard.sh" in h["command"]]
for rule in ("Bash(git *)", "Bash(git.exe *)"):
    check(any(h.get("if") == rule for h in handlers), f"hooks.json runs the guard if {rule}")

print(f"RESULT: {len(FAILED)} failed")
raise SystemExit(1 if FAILED else 0)
