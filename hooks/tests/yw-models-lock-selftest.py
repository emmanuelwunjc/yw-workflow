#!/usr/bin/env python3
"""Offline self-test for tools/yw_models_lock.py and yw_models.state_lock.

Windows is simulated with a stub msvcrt, so every case runs on any host.
"""
import errno
import importlib.util
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"

NO_FCNTL = """
import builtins, sys, types
from pathlib import Path
real_import = builtins.__import__
def block_fcntl(name, *a, **kw):
    if name == "fcntl":
        raise ModuleNotFoundError("No module named 'fcntl'")
    return real_import(name, *a, **kw)
builtins.__import__ = block_fcntl
calls = []
sys.modules["msvcrt"] = types.SimpleNamespace(
    LK_LOCK=1, LK_UNLCK=0, locking=lambda fd, mode, n: calls.append((mode, n)))
sys.path.insert(0, sys.argv[1])
import yw_models
base = Path(sys.argv[2])
effective = yw_models.resolve()
assert yw_models.format_flags(effective["roles"]["worker"]).startswith("--agent ")
yw_models.save_state({}, home=base / "saved")
home = base / "missing" / "home"
with yw_models.state_lock(home):
    assert (home / ".yw-models.json.lock").is_file()
assert calls == [(1, 1), (0, 1)], calls
"""


def load_lock(fcntl=None, msvcrt=None):
    spec = importlib.util.spec_from_file_location("lock_under_test", TOOLS / "yw_models_lock.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.fcntl, module.msvcrt = fcntl, msvcrt
    return module


class StubMsvcrt:
    LK_LOCK, LK_UNLCK = 1, 0

    def __init__(self, *acquire_errnos):
        self.pending = list(acquire_errnos)
        self.calls = []

    def locking(self, fd, mode, nbytes):
        self.calls.append((mode, nbytes, os.lseek(fd, 0, os.SEEK_CUR)))
        os.lseek(fd, 2, os.SEEK_SET)  # a call without seek(0) first now shows
        if mode == self.LK_LOCK and self.pending:
            code = self.pending.pop(0)
            raise OSError(code, os.strerror(code))


LOCK, UNLOCK = (1, 1, 0), (0, 1, 0)


def run_windows(tmp, stub, max_retries=3, body_error=None):
    """Return (entered, sleeps, raised) for one locked block."""
    lock_file = Path(tmp, "win.lock")
    lock_file.write_bytes(b"xyz")  # append mode opens at offset 3
    sleeps, entered, raised = [], False, None
    module = load_lock(msvcrt=stub)
    try:
        with module.file_lock(lock_file, max_retries=max_retries, sleep_fn=sleeps.append):
            entered = True
            if body_error:
                raise body_error
    except Exception as exc:
        raised = exc
    return entered, len(sleeps), raised


def test_import_without_fcntl(tmp):
    done = subprocess.run([sys.executable, "-c", NO_FCNTL, str(TOOLS), tmp], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_posix_serializes(tmp):
    try:
        import fcntl
    except ImportError:
        return
    module = load_lock(fcntl=fcntl)
    lock_file = Path(tmp, "new", "posix.lock")
    started, acquired = threading.Event(), threading.Event()

    def contend():
        started.set()
        with module.file_lock(lock_file):
            acquired.set()

    with module.file_lock(lock_file):
        other = threading.Thread(target=contend, daemon=True)
        other.start()
        assert started.wait(5)
        assert not acquired.wait(0.3), "second lock acquired while the first was held"
    assert acquired.wait(5), "lock not released"
    other.join(5)


def test_windows_lock_unlock(tmp):
    stub = StubMsvcrt()
    assert run_windows(tmp, stub) == (True, 0, None)
    assert stub.calls == [LOCK, UNLOCK], stub.calls


def test_windows_unlocks_on_body_error(tmp):
    stub, boom = StubMsvcrt(), ValueError("boom")
    assert run_windows(tmp, stub, body_error=boom) == (True, 0, boom)
    assert stub.calls == [LOCK, UNLOCK], stub.calls


def test_windows_retries_deadlock(tmp):
    stub = StubMsvcrt(errno.EDEADLK, errno.EDEADLK)
    assert run_windows(tmp, stub) == (True, 2, None)
    assert stub.calls == [LOCK, LOCK, LOCK, UNLOCK], stub.calls


def test_windows_retry_limit(tmp):
    stub = StubMsvcrt(*[errno.EDEADLK] * 10)
    entered, sleeps, raised = run_windows(tmp, stub, max_retries=2)
    assert (entered, sleeps) == (False, 2)
    assert isinstance(raised, OSError) and raised.errno == errno.EDEADLK, raised
    assert stub.calls == [LOCK] * 3, stub.calls


def test_windows_other_error(tmp):
    stub = StubMsvcrt(errno.EACCES)
    entered, sleeps, raised = run_windows(tmp, stub)
    assert (entered, sleeps) == (False, 0)
    assert isinstance(raised, OSError) and raised.errno == errno.EACCES, raised
    assert stub.calls == [LOCK], stub.calls


def test_no_backend(tmp):
    try:
        with load_lock().file_lock(Path(tmp, "none.lock")):
            raise AssertionError("locked with no backend")
    except RuntimeError as exc:
        assert "fcntl" in str(exc) and "msvcrt" in str(exc), exc


def main():
    failed = 0
    for name, test in sorted(globals().items()):
        if not name.startswith("test_"):
            continue
        with tempfile.TemporaryDirectory() as tmp:
            try:
                test(tmp)
                print("  ok   " + name)
            except Exception as exc:
                failed += 1
                print("  FAIL %s: %r" % (name, exc))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
