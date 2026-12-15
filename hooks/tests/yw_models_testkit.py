#!/usr/bin/env python3
"""Helper for the yw-models self-tests. It is not a test.

`call(main, argv, env, ...)` runs one CLI or hook `main(argv)` inside the current
process instead of starting a new Python. It returns (returncode, stdout, stderr),
like a finished subprocess. Everything it changes is put back in `finally:`:
os.environ, sys.argv, sys.stdin, the working directory and `subprocess.run`.

`handlers` fakes outside tools. Map a program name to a function that takes the
argument list and returns (returncode, stdout, stderr). Any other command runs
for real, e.g. {"gh": fake_gh} fakes `gh` and leaves `git` alone.
"""
import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import traceback
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
for _dir in ("tools", "hooks"):
    if str(ROOT / _dir) not in sys.path:
        sys.path.insert(0, str(ROOT / _dir))


def load_script(path, name):
    """Import a script whose file name is not a valid module name, e.g. hooks/model-rule.py."""
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_run(handlers, real_run):
    def run(cmd, *args, **kwargs):
        handler = handlers.get(Path(str(cmd[0])).name) if isinstance(cmd, (list, tuple)) and cmd else None
        if handler is None:
            return real_run(cmd, *args, **kwargs)
        code, out, err = handler(list(cmd[1:]))
        return subprocess.CompletedProcess(cmd, code, out, err)
    return run


def _exit_code(code, err):
    """Map SystemExit.code the way Python does: None is 0, an int is itself, text goes to stderr and is 1."""
    if code is None:
        return 0
    if isinstance(code, int):
        return code
    err.write(str(code) + "\n")
    return 1


def call(main, argv, env, handlers=None, cwd=None, stdin=""):
    saved = SimpleNamespace(env=dict(os.environ), argv=sys.argv, stdin=sys.stdin,
                            cwd=os.getcwd(), run=subprocess.run)
    out, err = io.StringIO(), io.StringIO()
    code = 0
    try:
        os.environ.clear()
        os.environ.update(env)
        sys.argv = [sys.argv[0]] + list(argv)
        sys.stdin = io.StringIO(stdin)
        if cwd is not None:
            os.chdir(str(cwd))
        if handlers:
            subprocess.run = _fake_run(handlers, saved.run)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = _exit_code(main(list(argv)), err)
            except SystemExit as exc:
                code = _exit_code(exc.code, err)
            except Exception:
                err.write(traceback.format_exc())
                code = 1
    finally:
        subprocess.run = saved.run
        os.chdir(saved.cwd)
        sys.stdin, sys.argv = saved.stdin, saved.argv
        os.environ.clear()
        os.environ.update(saved.env)
    return SimpleNamespace(returncode=code, stdout=out.getvalue(), stderr=err.getvalue())
