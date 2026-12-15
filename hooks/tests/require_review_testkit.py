#!/usr/bin/env python3
"""Run require-code-review.py inside the test's own process.

A helper for require-code-review-selftest.py, which holds the cases. Starting
Python for the hook, for every fake `gh` call and for the verdict script is
almost all of that test's run time.

`in_process(hook, fake_gh_source)` returns `run(event, cwd, env, argv=())`. Its result
reads like the subprocess.run of the hook: `returncode` and `stderr`.
`argv` holds extra command-line arguments, e.g. `("check-pr", "7")`.
The hook's own code runs unchanged, gate._run included. The stand-in sits under it, at
subprocess.run, so it also catches the `gh` calls the verdict script makes.
Every process-wide thing it changes is put back before it returns.
"""

import contextlib
import importlib.util
import io
import os
import pathlib
import subprocess
import sys
from unittest import mock


def load(name: str, path: pathlib.Path):
    """Import a file whose name is not a module name."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _exit_code(call, *args):
    """The exit code of call, returned or raised as SystemExit."""
    try:
        return call(*args) or 0
    except SystemExit as stop:
        return stop.code


@contextlib.contextmanager
def _as_child(argv, cwd, env):
    """Take a child process's argv, directory and environment, then undo."""
    home, child_env = os.getcwd(), dict(os.environ if env is None else env)
    with mock.patch.object(sys, "argv", argv), \
            mock.patch.dict(os.environ, child_env, clear=True):
        try:
            os.chdir(cwd or home)
            yield
        finally:
            os.chdir(home)


def in_process(hook: pathlib.Path, fake_gh_source: str):
    gate = load("gate", hook)
    # getattr: the cases are also run against older copies of the hook.
    tool = getattr(gate, "VERDICT_TOOL", hook.parent.parent / "tools" / "review_verdict.py")
    verdict = load("verdict", tool)
    verdict_argv = [sys.executable, str(tool)]
    fake_gh = compile(fake_gh_source, "gh", "exec")
    real_run = subprocess.run

    def fake_run(argv, cwd=None, env=None, **kwargs):
        is_gh = argv[0] == "gh"
        if not is_gh and argv[:2] != verdict_argv:
            return real_run(argv, cwd=cwd, env=env, **kwargs)
        out, err = io.StringIO(), io.StringIO()
        with _as_child(argv, cwd, env), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = (_exit_code(exec, fake_gh, {}) if is_gh
                    else _exit_code(verdict.main, argv[2:]))
        return subprocess.CompletedProcess(argv, code, out.getvalue(), err.getvalue())

    def run(event: str, cwd, env, argv=()):
        err = io.StringIO()
        with mock.patch.object(subprocess, "run", fake_run), \
                mock.patch.object(sys, "stdin", io.StringIO(event)), \
                contextlib.redirect_stderr(err), _as_child([str(hook), *argv], cwd, env):
            code = _exit_code(gate.main)
        return subprocess.CompletedProcess([str(hook)], code, "", err.getvalue())

    return run
