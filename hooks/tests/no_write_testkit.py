#!/usr/bin/env python3
"""Shared world for the no-write guard self-tests (#922). All repo and bot names are invented.

HOME holds the list and two bot homes. Each clone differs only in its remotes.
A test never starts `gh`, and no command in it reaches a server: the guard only
reads the command text and the git config.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from guard_harness import FAILED, ROOT, drain, git, later, repo  # noqa: F401  (the tests import these from here)

HOOKS = ROOT / "hooks"
L, O = "example-org/public-tool", "example-org/other"
URL, OTHER_URL = f"https://github.com/{L}.git", f"https://github.com/{O}.git"
SETTING = f'[no_write]\nrepos = ["{L}"]\n\n[no_write.owning_bot]\n"{L}" = "sample-bot"\n'
MARK = "BLOCKED: no-write"
_TMP = tempfile.TemporaryDirectory()
TOP = Path(_TMP.name).resolve()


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


def run(command, cwd, tool="Bash", extra=None, hooks=HOOKS, home=HOME, **env):
    """One guard process for one shell call. An env value None removes the variable."""
    base = {k: v for k, v in os.environ.items()
            if not k.startswith(("GIT_", "GH_", "YW_HOOK", "NO_WRITE", "CLAUDE_PROJECT"))}
    base.update(HOME=str(home), USERPROFILE=str(home), ORCA_TERMINAL_HANDLE="term_test",
                PYTHONDONTWRITEBYTECODE="1")
    base.update(env)
    event = {"tool_name": tool, "session_id": "t", "cwd": str(cwd), "tool_input": {"command": command},
             **(extra or {})}
    return subprocess.run([sys.executable, str(hooks / "no-write-guard.py")], input=json.dumps(event),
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
