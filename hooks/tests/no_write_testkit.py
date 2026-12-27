#!/usr/bin/env python3
"""Shared world for the no-write guard self-tests (#922). All repo and bot names are invented.

HOME holds the list and two bot homes. Each clone differs only in its remotes.
A test never starts `gh`, and no command in it reaches a server: the guard only
reads the command text and the git config.

On POSIX most rows run in a fork of this process, one row at a time. Each row
still has its own process, environment and folder. The first row of each guard
folder and tool name is a real start. On Windows each row is a real start.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import guard_harness
from fork_run import forker
from guard_harness import FAILED, ROOT, check, drain, git, repo  # noqa: F401  (the tests import these from here)
from inprocess_hook_testkit import load

HOOKS = ROOT / "hooks"
L, O = "example-org/public-tool", "example-org/other"
URL, OTHER_URL = f"https://github.com/{L}.git", f"https://github.com/{O}.git"
SETTING = f'[no_write]\nrepos = ["{L}"]\n\n[no_write.owning_bot]\n"{L}" = "sample-bot"\n'
MARK = "BLOCKED: no-write"
_TMP = tempfile.TemporaryDirectory()
TOP = Path(_TMP.name).resolve()
PYCACHE = str(TOP / "pycache")
FORK = forker(PYCACHE) if hasattr(os, "fork") else None  # None on Windows
BEGUN = set()  # the kinds of row that had their real start


def home_with(setting, name):
    """A new HOME with this text as .handrail.toml (None: no file) and two bot homes."""
    home = TOP / name
    for bot in ("sample-bot", "other-bot"):
        (home / ".orca" / "bots" / bot).mkdir(parents=True)
    if setting is not None:
        (home / ".handrail.toml").write_text(setting, encoding="utf-8")
    return home


def clone(name, origin, **config):
    path = TOP / name
    repo(path, "main")
    git("-C", str(path), "remote", "add", "origin", origin)
    for key, value in config.items():
        git("-C", str(path), "config", key.replace("_", ".").replace("ghresolved", "gh-resolved"), value)
    return path


HOME = home_with(SETTING, "home")
OWNER, ANOTHER = HOME / ".orca" / "bots" / "sample-bot", HOME / ".orca" / "bots" / "other-bot"
LISTED = clone("listed", URL)
UNLISTED = clone("unlisted", OTHER_URL)
PLAIN = TOP / "plain"
PLAIN.mkdir()


def warm():
    """Import the guard once, so each fork inherits its standard modules and patterns.

    `fork_run.py` removes the modules of this repo in each fork, so each row loads the guard fresh.
    """
    path, prefix = list(sys.path), sys.pycache_prefix  # the guard adds folders to sys.path
    sys.pycache_prefix = PYCACHE  # the checkout gets no __pycache__ of the guard
    load("warm_no_write_guard", HOOKS / "no-write-guard.py")
    sys.path[:], sys.pycache_prefix = path, prefix


if FORK:
    warm()


def starter(*kind):
    """A real start for the first row of each kind and on Windows, else a fork."""
    first = kind not in BEGUN
    BEGUN.add(kind)
    return subprocess.run if first or FORK is None else FORK


def later(judge, call, *args, **kw):
    """Run a row and report it at once. On Windows, `guard_harness.later` gives it to a thread pool.

    A fork beside a second thread can hang, so the rows that fork use no pool.
    """
    if FORK is None:
        guard_harness.later(judge, call, *args, **kw)
    else:
        check(*judge(call(*args, **kw)))


def run(command, cwd, tool="Bash", extra=None, hooks=HOOKS, home=HOME, **env):
    """One guard process for one shell call. An env value None removes the variable."""
    base = {k: v for k, v in os.environ.items()
            if not k.startswith(("GIT_", "GH_", "YW_HOOK", "NO_WRITE", "CLAUDE_PROJECT"))}
    base.update(HOME=str(home), USERPROFILE=str(home), ORCA_TERMINAL_HANDLE="term_test",
                PYTHONDONTWRITEBYTECODE="1")
    base.update(env)
    event = {"tool_name": tool, "session_id": "t", "cwd": str(cwd), "tool_input": {"command": command},
             **(extra or {})}
    start = starter(hooks, tool)
    return start([sys.executable, str(hooks / "no-write-guard.py")], input=json.dumps(event),
                 env={k: v for k, v in base.items() if v is not None}, cwd=str(cwd),
                 capture_output=True, encoding="utf-8", timeout=60)


def verdict(done):
    """"blocks" only with the guard's own message: a missing file also exits 2."""
    if done.returncode == 2 and MARK in done.stderr:
        return "blocks"
    return "passes" if done.returncode == 0 else f"exit {done.returncode}: {done.stderr[-300:]}"


def expect(want, command, cwd, label="", **kw):
    later(lambda done: (verdict(done) == want, f"{label} {command!r} in {Path(cwd).name}: {want} "
                                               f"(got {verdict(done)})"), run, command, cwd, **kw)


def blocks(commands, cwd, **kw):
    for command in commands:
        expect("blocks", command, cwd, **kw)


def passes(commands, cwd, **kw):
    for command in commands:
        expect("passes", command, cwd, **kw)


def finish(name):
    drain()
    print(f"{name}: {len(FAILED)} failed")
    raise SystemExit(1 if FAILED else 0)
