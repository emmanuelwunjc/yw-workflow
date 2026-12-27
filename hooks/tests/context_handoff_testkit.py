#!/usr/bin/env python3
"""Shared fixtures for the context-handoff self-tests.

The self-tests are cut by topic into hooks/context-handoff-<topic>-selftest.py.
Each one imports this module, runs its cases through check(), and ends
with finish(). The name has no `-selftest.` in it, so the CI loop over
./hooks/*-selftest.* never runs this file on its own.

Each case writes a fake transcript, runs the hook on it the way Claude Code
does (JSON on stdin), and compares what reaches the model with what the owner
decided on 2026-09-30, with the line set on 2026-11-20 to 30% of the
session's window (#208): a wind-down notice at 300k tokens on a 1M window,
a deadline notice
when the grace for running subagents is over, and one Stop block while no
handoff has been written.

Each Env() makes its own temp directory and points HOME at it, so every
case starts with a fresh per-session state file and config, and never
touches the real ones.

Time is passed in, never slept through. A case that needs a clock calls the
hook's main(stdin_text, now) through DRIVER. A case without one runs the
script itself, which is what Claude Code runs.

The first call of each hook file with a clock, and the first without one, are
real Python starts. The later calls are forks of this process (fork_run.py),
which skip only the start-up. Windows has no fork, so there each call is a
real start.
"""
import atexit
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

import fork_run

HOOK = str(pathlib.Path(__file__).resolve().parent.parent / "context-handoff.py")
TOP = pathlib.Path(tempfile.mkdtemp())
atexit.register(shutil.rmtree, TOP, True)  # a fork ends with os._exit, so only this process removes it
PYCACHE = str(TOP / "pycache")  # the checkout gets no __pycache__ of the hook
DRIVER = TOP / "driver.py"  # a file, because fork_run.py forks files only
DRIVER.write_text("import importlib.util, sys\n"
                  "spec = importlib.util.spec_from_file_location('hook', sys.argv[1])\n"
                  "hook = importlib.util.module_from_spec(spec)\n"
                  "spec.loader.exec_module(hook)\n"
                  "sys.stdout.write(hook.main(sys.stdin.read(), float(sys.argv[2])))\n")
FORK = fork_run.forker(PYCACHE) if hasattr(os, "fork") else None
BEGUN = set()  # the kinds of call that had their real start
T0 = 1_790_000_000.0  # any fixed clock
MIN = 60

failures = []
cases = 0


# A 1M-window model, so 30% of its window is the 300k most cases test.
OPUS = "claude-opus-5-5"


def usage_line(tokens, sidechain=False, model=OPUS):
    """One assistant transcript line whose three input fields sum to tokens."""
    return json.dumps({
        "type": "assistant",
        "isSidechain": sidechain,
        "message": {"role": "assistant", "model": model, "usage": {
            "input_tokens": 4,
            "cache_creation_input_tokens": 1000,
            "cache_read_input_tokens": tokens - 1004,
            "output_tokens": 999999,  # never part of the context size
        }},
    })


def user_line():
    return json.dumps({"type": "user", "message": {"role": "user", "content": "x"}})


def bash_line(command, call_id="t1", sidechain=False):
    """One assistant transcript line invoking the Bash tool."""
    return json.dumps({
        "type": "assistant",
        "isSidechain": sidechain,
        "message": {"role": "assistant", "content": [{
            "type": "tool_use", "id": call_id, "name": "Bash",
            "input": {"command": command},
        }]},
    })


def tool_error_line(call_id="t1"):
    """One user tool_result line marking call_id as failed."""
    return json.dumps({
        "type": "user",
        "message": {"role": "user", "content": [{
            "type": "tool_result", "tool_use_id": call_id,
            "content": "failed", "is_error": True,
        }]},
    })


def planner_line(tokens, model="gemini-flash-worker-agy", sidechain=False, nested=False):
    """One Antigravity PLANNER_RESPONSE transcript line summing to tokens."""
    in_tok = 1000 if tokens >= 1000 else tokens
    read_tok = tokens - in_tok
    if nested:
        row = {"type": "PLANNER_RESPONSE", "isSidechain": sidechain, "usage": {
            "model": model, "input_tokens": in_tok,
            "cache_read_input_tokens": read_tok, "cache_creation_input_tokens": 0}}
    else:
        row = {"type": "PLANNER_RESPONSE", "isSidechain": sidechain,
               "input_tokens": in_tok, "cache_read_tokens": read_tok,
               "cache_creation_tokens": None}
        if model is not None:
            row["model"] = model
    return json.dumps(row)


def starter(*kind):
    """A real start for the first call of each kind and on Windows, else a fork."""
    if FORK and not BEGUN:
        load_hook()  # each fork inherits the standard modules of the hook, and loads the hook fresh
    first = kind not in BEGUN
    BEGUN.add(kind)
    return subprocess.run if first or FORK is None else FORK


class Env:
    def __init__(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.transcript = self.tmp / "t.jsonl"
        self.cwd = self.tmp

    def write(self, *lines):
        self.transcript.write_text("\n".join(lines) + "\n")

    def run(self, session="s1", event="PostToolBatch", extra=None, raw=None,
            now=None, hook=HOOK):
        payload = {"session_id": session, "transcript_path": str(self.transcript),
                   "hook_event_name": event, "cwd": str(self.cwd)}
        payload.update(extra or {})
        env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home), PYTHONPYCACHEPREFIX=PYCACHE)
        cmd = ([sys.executable, hook] if now is None
               else [sys.executable, str(DRIVER), hook, str(now)])
        start = starter(hook, now is not None)
        done = start(cmd, cwd=self.cwd, env=env,
                     input=raw if raw is not None else json.dumps(payload),
                     capture_output=True, text=True, timeout=30)
        return done.returncode, done.stdout, done.stderr

    def at(self, tokens, model=OPUS, **kw):
        self.write(user_line(), usage_line(tokens, model=model))
        return self.run(**kw)

    def stop(self, now, hook=HOOK, **extra):
        return self.run(event="Stop", now=now, extra=extra, hook=hook)

    def state(self, session="s1"):
        path = self.home / ".claude" / "state" / "context-handoff" / session
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            return {}

    def git(self, *args, when=None):
        env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home), GIT_CONFIG_GLOBAL="/dev/null",
                   GIT_CONFIG_SYSTEM="/dev/null")
        if when is not None:
            stamp = "@%d +0000" % when
            env.update(GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       cwd=self.cwd, env=env, check=True, capture_output=True)

    def repo(self):
        """Make the session's cwd a git repo on main with one old commit."""
        self.cwd = self.tmp / "repo"
        (self.cwd / "docs").mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        (self.cwd / "a.py").write_text("x\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "init", when=T0 - 9999)

    def commit_handoff(self, when):
        with (self.cwd / "docs" / "HANDOFF.md").open("a") as fh:
            fh.write("a line\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "docs: handoff", when=when)


def check(name, got, want):
    global cases
    cases += 1
    if got != want:
        failures.append("FAIL %s: want %r, got %r" % (name, want, got))


def context(stdout):
    """The text that reaches the model, or "" when the hook said nothing."""
    return output(stdout).get("additionalContext", "")


def output(stdout):
    """The hookSpecificOutput object, or {} when there is none or it is not JSON."""
    try:
        return json.loads(stdout)["hookSpecificOutput"]
    except (ValueError, KeyError, TypeError):
        return {}


def warned(result):
    code, out, _ = result
    return code == 0 and "Wind down now" in context(out)


def deadline(result):
    code, out, _ = result
    return code == 0 and "grace for running subagents is over" in context(out)


def blocked(result):
    """The reason a Stop was blocked with, or "" when it was allowed."""
    code, out, _ = result
    try:
        body = json.loads(out)
    except ValueError:
        return ""
    return body.get("reason", "") if code == 0 and body.get("decision") == "block" else ""


def silent(result):
    code, out, err = result
    return code == 0 and out == "" and err == ""


def load_hook():
    """Import hooks/context-handoff.py as a module for direct unit checks.

    The hook adds its folder to sys.path. A fork that kept it would find the
    real helper module in a case where that module is missing.
    """
    path, prefix = list(sys.path), sys.pycache_prefix
    sys.pycache_prefix = PYCACHE
    try:
        spec = importlib.util.spec_from_file_location("hook", HOOK)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path[:], sys.pycache_prefix = path, prefix


def finish(topic):
    for f in failures:
        print(f)
    print("context-handoff selftest (%s): %d cases, %d failed"
          % (topic, cases, len(failures)))
    sys.exit(1 if failures else 0)
