#!/usr/bin/env python3
"""Test-only shim: gives Windows Python the POSIX behavior the self-tests assume.

run.sh puts this folder on PYTHONPATH, so every Python process a
self-test starts loads it. Nothing in the plugin imports it.

- `~` and Path.home() follow HOME, as on POSIX. Without this a test that sets
  HOME to a temp folder reads and writes your real user profile.
- subprocess can start a `#!` script, e.g. a hook or a fake `gh`. Without this
  a fake `gh` is skipped and the real one runs.
- `bash` is Git Bash, not the WSL launcher in System32.
- A read-only file can be deleted, and a symlink that git checked out as a text
  file is followed when run.
- os.geteuid() says root: file modes do not restrict anyone here, and the tests
  already skip their permission cases for root.
"""
import os
import shutil
import stat
import subprocess
import sys

if sys.platform == "win32":
    _expanduser = os.path.expanduser

    def expanduser(path):
        text, home = os.fspath(path), os.environ.get("HOME")
        if home and isinstance(text, str) and (text == "~" or text[:2] in ("~/", "~\\")):
            return home + text[1:]
        return _expanduser(path)

    os.path.expanduser = expanduser
    os.geteuid = lambda: 0

    _unlink = os.unlink

    def unlink(path, *, dir_fd=None):
        """POSIX deletes a read-only file, e.g. a git object in a temp repo."""
        try:
            _unlink(path, dir_fd=dir_fd)
        except PermissionError:
            os.chmod(path, stat.S_IWRITE)
            _unlink(path, dir_fd=dir_fd)

    os.unlink = os.remove = unlink

    _git = shutil.which("git") or ""
    _folder = os.path.dirname(_git)
    while _folder != os.path.dirname(_folder) and not os.path.isfile(
            os.path.join(_folder, "bin", "bash.exe")):
        _folder = os.path.dirname(_folder)
    _BASH = os.path.join(_folder, "bin", "bash.exe")
    _SUFFIXES = (".exe", ".cmd", ".bat", ".com")

    def _link_target(path):
        """git writes a symlink as a one-line file naming its target when
        core.symlinks is false, e.g. tools/yw-models."""
        try:
            with open(path, "rb") as handle:
                text = handle.read(200)
        except OSError:
            return path
        if text.startswith(b"#!") or not text or len(text.splitlines(True)[0]) < len(text):
            return path
        target = os.path.join(os.path.dirname(path), text.decode("utf-8", "replace"))
        return target if os.path.isfile(target) else path

    def _interpreter(path):
        """The argv that runs the `#!` script at path, or None for other files."""
        try:
            with open(path, "rb") as handle:
                first = handle.readline(200)
        except OSError:
            return None
        if not first.startswith(b"#!"):
            return None
        return [sys.executable] if b"python" in first else [_BASH]

    def _posix_argv(argv, env, cwd):
        name = os.fspath(argv[0])
        if os.path.dirname(name):
            name = _link_target(os.path.join(cwd or "", name))
            runner = _interpreter(name)
            return runner + [name] + argv[1:] if runner else argv
        path = (env if env is not None else os.environ).get("PATH", "")
        for folder in path.split(os.pathsep):
            plain = os.path.join(folder, name)
            if os.path.isfile(plain):
                runner = _interpreter(plain)
                if runner:
                    return runner + [plain] + argv[1:]
            if any(os.path.isfile(plain + suffix) for suffix in _SUFFIXES):
                break
        return [_BASH] + argv[1:] if name == "bash" else argv

    class _Popen(subprocess.Popen):
        def __init__(self, args, *rest, **kwargs):
            if not kwargs.get("shell"):
                argv = [args] if isinstance(args, (str, os.PathLike)) else list(args)
                args = _posix_argv(argv, kwargs.get("env"), kwargs.get("cwd"))
            super().__init__(args, *rest, **kwargs)

    subprocess.Popen = _Popen
