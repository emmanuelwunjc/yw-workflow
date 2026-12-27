#!/usr/bin/env python3
"""Shared helpers for the self-tests of the push rule.

Each case sends one event to the guard, or asks its plan first. No case runs a push.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from guard_harness import BASH, GUARD, ROOT, git, later

sys.path.insert(0, str(ROOT / "hooks"))  # for `plan_first`
WINDOWS = os.name == "nt"
# There a file name has no letter case, so `GIT` starts git.
NOCASE = WINDOWS or sys.platform == "darwin"


def outside_temp():
    """A folder to work in that no temp folder of the computer holds."""
    temps = [os.path.realpath(tempfile.gettempdir()), os.path.realpath("/tmp")]
    for base in (Path.home(), ROOT):
        real = os.path.normcase(os.path.realpath(base))
        if not any(real.startswith(os.path.normcase(t) + os.sep) for t in temps):
            return str(base)
    sys.exit("RESULT: 1 failed (no folder outside temp)")


def posix(path):
    return str(path).replace("\\", "/")


def link(target, at):
    if WINDOWS:
        import _winapi
        _winapi.CreateJunction(str(target), str(at))
    else:
        os.symlink(target, at, target_is_directory=True)


NET = "https://example.invalid/o/r.git"  # a push address that is only text
FOLDERS = {}


def use_folders(home, temp):
    """The home folder and the temp folder of each guard and each plan. Call it before the first case."""
    FOLDERS.update(HOME=str(home), USERPROFILE=str(home), TMPDIR=str(temp), TEMP=str(temp), TMP=str(temp))
    # `plan_first` reads the environment of this process.
    os.environ.update(FOLDERS)
    for name in ("YW_HOOK_WINDOWS", "OSTYPE"):
        os.environ.pop(name, None)


def run(command, cwd, tool="Bash", event_cwd=None, **env):
    """(exit code, output) of the guard for one command."""
    base = {k: v for k, v in os.environ.items() if k not in ("YW_HOOK_WINDOWS", "OSTYPE")}
    base.update(FOLDERS)
    base.update(env)
    event = {"tool_name": tool, "session_id": "t", "cwd": str(event_cwd or cwd), "tool_input": {"command": command}}
    done = subprocess.run([BASH, str(GUARD)], input=json.dumps(event), env=base, cwd=cwd,
                          capture_output=True, encoding="utf-8", timeout=60)
    return done.returncode, done.stdout


def plan_first(command, cwd):
    """The answer of `run`. The guard refuses each `deny` plan, so it starts only for another plan."""
    # hook_io.py reads YW_HOOK_WINDOWS at its import, so the import comes after `use_folders`.
    import git_push_rule
    import git_safety_path
    if git_safety_path.analyze_command(command, str(cwd))["action"] == "deny" or git_push_rule.check(command, str(cwd)):
        return 0, '"deny"'
    return run(command, cwd)


def expect(want, command, cwd, label="", ask=run, **kw):
    def judge(got):
        code, out = got
        verdict = "refused" if code == 2 or '"deny"' in out else "permitted" if code == 0 else f"exit {code}"
        return verdict == want, f"{want} on {Path(cwd).name}: {command!r}{label} (got {verdict})"
    later(judge, ask, command, cwd, **kw)


def refused(cwd, *commands, **kw):
    """The first command always starts the guard, to prove that it obeys the plan."""
    for i, command in enumerate(commands):
        expect("refused", command, cwd, ask=run if i == 0 or kw or WINDOWS else plan_first, **kw)


def permitted(cwd, *commands, **kw):
    for command in commands:
        expect("permitted", command, cwd, **kw)


def repo(path, branch="main", url=None, **settings):
    git("init", "-q", "-b", branch, str(path))
    git("-C", str(path), "commit", "-q", "--allow-empty", "-m", "i")
    if url:
        git("-C", str(path), "config", "remote.origin.url", url)
        git("-C", str(path), "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
    for key, value in settings.items():
        git("-C", str(path), "config", key.replace("__", "."), value)
    return path


def bare(path):
    git("init", "-q", "--bare", "-b", "main", str(path))
    return path


def upstream(path, branch, merge="main"):
    git("-C", str(path), "config", f"branch.{branch}.remote", "origin")
    git("-C", str(path), "config", f"branch.{branch}.merge", f"refs/heads/{merge}")
