#!/usr/bin/env python3
"""Shared helper that runs a hook's entry point inside the test process.

A self-test used to start a fresh Python process for every case. `call` runs the
entry point in memory instead and gives back the same exit code, stdout and
stderr a process would. Each self-test keeps a few real command-line checks so
the shebang, argv and stdin wiring stay covered.

    mod = load("my_hook", path_to_hook)
    res = call(mod.main, stdin=payload_json, env={"HOME": tmp, "USERPROFILE": tmp}, cwd=tmp)
    res.returncode, res.stdout, res.stderr

`call` saves and restores sys.stdin, sys.stdout, sys.stderr, sys.argv,
os.environ and the working directory, even when the entry point raises.
`patch_run` swaps subprocess.run for a fake and restores it afterwards.
`chdir` and `temp_dir` stand in for stdlib forms that need a newer Python.
"""
import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile


@contextlib.contextmanager
def chdir(path):
    """contextlib.chdir needs Python 3.11."""
    old = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


@contextlib.contextmanager
def temp_dir(prefix=None):
    """TemporaryDirectory(ignore_cleanup_errors=True) needs Python 3.10."""
    path = tempfile.mkdtemp(prefix=prefix)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def load(name, path):
    """Import a hook file by path (hook file names contain dashes)."""
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _exit_code(exc, err):
    code = exc.code
    if code is None:
        return 0
    if isinstance(code, int):
        return code
    err.write(str(code) + "\n")
    return 1


def call(fn, argv=(), stdin="", env=None, cwd=None, unset=()):
    """Run fn() like a process: os.environ loses `unset`, then gets `env` on top."""
    saved = (sys.stdin, sys.stdout, sys.stderr, sys.argv, dict(os.environ), os.getcwd())
    out, err = io.StringIO(), io.StringIO()
    code = 0
    try:
        sys.stdin, sys.stdout, sys.stderr = io.StringIO(stdin or ""), out, err
        sys.argv = ["hook"] + list(argv)
        for key in unset:
            os.environ.pop(key, None)
        os.environ.update({k: str(v) for k, v in (env or {}).items()})
        if cwd is not None:
            os.chdir(str(cwd))
        try:
            ret = fn()
            code = ret if isinstance(ret, int) else 0
        except SystemExit as exc:
            code = _exit_code(exc, err)
    finally:
        sys.stdin, sys.stdout, sys.stderr, sys.argv = saved[:4]
        os.environ.clear()
        os.environ.update(saved[4])
        os.chdir(saved[5])
    return subprocess.CompletedProcess(list(argv), code, out.getvalue(), err.getvalue())


@contextlib.contextmanager
def patch_run(fake):
    """Replace subprocess.run. fake(cmd, **kw) returns a result, or None to run the real command."""
    real = subprocess.run

    def run(cmd, *args, **kw):
        res = fake(cmd, **kw)
        return real(cmd, *args, **kw) if res is None else res

    subprocess.run = run
    try:
        yield
    finally:
        subprocess.run = real


def smoke(script, stdin="", argv=(), env=None, cwd=None):
    """One real process, for the few checks that must cover the command line itself."""
    full = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    full.update({k: str(v) for k, v in (env or {}).items()})
    return subprocess.run([sys.executable, str(script)] + list(argv), input=stdin, capture_output=True,
                          text=True, env=full, cwd=str(cwd) if cwd else None)
