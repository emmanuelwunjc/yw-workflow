#!/usr/bin/env python3
"""Shared subprocess and in-process runner helpers for hooks/tests/agy-sync-selftest.py."""
import contextlib
import io
import json
import os
import subprocess
import sys
from unittest import mock

from agy_plain_copy import ROOT

SYNC_PY = ROOT / "agy" / "sync.py"
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "agy"))
import sync  # noqa: E402


@contextlib.contextmanager
def in_process(env):
    """Run agy code here under `env`, then put the process back as it was."""
    environ, cwd, path, modules = dict(os.environ), os.getcwd(), list(sys.path), set(sys.modules)
    out, err = io.StringIO(), io.StringIO()
    try:
        os.environ.clear()
        os.environ.update(env)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            yield out, err
    finally:
        os.environ.clear()
        os.environ.update(environ)
        os.chdir(cwd)
        sys.path[:] = path
        # Drop repo modules imported by this call, so the next call imports them fresh.
        for name in set(sys.modules) - modules:
            if str(getattr(sys.modules[name], "__file__", None)).startswith(str(ROOT)):
                del sys.modules[name]


def run_sync(args, env, check_code=None, cli=False):
    """Call sync.run() in this process, without its slow self-check; cli=True starts the real command line."""
    if cli:
        done = subprocess.run([sys.executable, str(SYNC_PY), *args], capture_output=True, text=True, env=env)
    else:
        with in_process(env) as (out, err), mock.patch.object(sync.probe, "failure", return_value=None):
            code = sync.run(list(args))
        done = subprocess.CompletedProcess(args, code, out.getvalue(), err.getvalue())
    if check_code is not None and done.returncode != check_code:
        raise AssertionError(
            f"sync {args} exited {done.returncode}, expected {check_code}\n"
            f"STDOUT:\n{done.stdout}\nSTDERR:\n{done.stderr}"
        )
    return done


def run_hook_raw(hook_py, mode, payload, env):
    done = subprocess.run(
        [sys.executable, str(hook_py), mode],
        input=json.dumps(payload), capture_output=True, text=True, check=True, env=env,
    )
    out = json.loads(done.stdout) if done.stdout.strip() else None
    return out, done.stderr


def run_hook(hook_py, mode, payload, env):
    out, _ = run_hook_raw(hook_py, mode, payload, env)
    return out
