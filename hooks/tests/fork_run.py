"""`subprocess.run` for Python scripts that forks a warm interpreter (POSIX only).

Each script still gets its own process, fds, environment, cwd, exit code and
timeout. Only interpreter start-up is skipped. Other commands use the real
`subprocess.run`. A call with options this module does not copy fails loudly.
"""
import os
import signal
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = str(Path(__file__).resolve().parents[2])
_CODE = {}
PASSED = 3  # the status of a background check that reached its end; a silent `os._exit(0)` differs
# Code under test ends the importing process with `os._exit(0)`: that must fail the run.
_EXIT, _IMPORTER = os._exit, os.getpid()
os._exit = lambda status: _EXIT(status or int(os.getpid() == _IMPORTER))


class _Ended(BaseException):
    """The `main()` that `call_main` runs called `os._exit(0)`."""


def call_main(module):
    """Run `module.main()` in this process. Mode pre of agy/hook.py ends with `os._exit(0)`."""
    real, here = os._exit, os.getpid()

    def end(status):
        if os.getpid() != here:  # a guard that `forker` started
            real(status)
        assert status == 0, f"main() ended with status {status}"
        raise _Ended

    os._exit = end
    try:
        module.main()
    except _Ended:
        pass
    finally:
        os._exit = real


def _code(path):
    """Compile each script once, in the parent, so every fork inherits it."""
    key = (path, os.stat(path).st_mtime_ns, os.stat(path).st_size)
    if key not in _CODE:
        _CODE[key] = compile(Path(path).read_bytes(), path, "exec")
    return _CODE[key]


def _child(code_obj, argv, files, cwd, env, timeout, pycache):
    code = 1
    try:
        for fd, f in enumerate(files):
            os.dup2(f.fileno(), fd)
        sys.stdin, sys.stdout, sys.stderr = (
            open(fd, mode, encoding="utf-8", closefd=False) for fd, mode in ((0, "r"), (1, "w"), (2, "w")))
        os.environ.clear()
        os.environ.update(env)
        tempfile.tempdir = None  # else the fork keeps the folder of the parent and ignores its own TMPDIR
        os.chdir(cwd or os.getcwd())
        sys.argv = list(argv)
        # A fresh interpreter has not imported this repo's modules yet.
        for name, mod in list(sys.modules.items()):
            if name != "__main__" and str(getattr(mod, "__file__", "")).startswith(ROOT):
                del sys.modules[name]
        sys.path.insert(0, os.path.dirname(argv[0]))
        sys.pycache_prefix, sys.dont_write_bytecode = pycache, False
        if timeout:
            signal.setitimer(signal.ITIMER_REAL, timeout)
        try:
            exec(code_obj, {"__name__": "__main__", "__file__": argv[0]})
            code = 0
        except SystemExit as exc:
            if exc.code is None or isinstance(exc.code, int):
                code = exc.code or 0
            else:
                print(exc.code, file=sys.stderr)
        except BaseException:
            traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        os._exit(code)


def background(check, *args):
    """Start `check(*args)` in a fork. The returned call waits and fails if it failed."""
    sys.stdout.flush()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        code = 1
        try:
            check(*args)
            code = PASSED
        except BaseException:
            traceback.print_exc()
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(code)

    def join():
        assert os.waitpid(pid, 0)[1] == PASSED << 8, f"background {check.__name__} failed, see its traceback above"

    return join


def forker(pycache):
    """Return a `subprocess.run` stand-in that keeps bytecode under `pycache`."""
    def run(cmd, **kw):
        if cmd[0] != sys.executable or not str(cmd[1]).endswith(".py"):
            return subprocess.run(cmd, **kw)
        extra = set(kw) - {"input", "capture_output", "text", "encoding", "errors", "cwd", "env", "timeout"}
        text = kw.get("text") or kw.get("encoding") == "utf-8"
        assert not extra and kw.get("capture_output"), f"unsupported options: {kw}"
        with tempfile.TemporaryFile() as stdin, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            stdin.write((kw.get("input") or "").encode("utf-8") if text else kw.get("input") or b"")
            stdin.seek(0)
            sys.stdout.flush()
            sys.stderr.flush()
            code_obj = _code(str(cmd[1]))
            pid = os.fork()
            if pid == 0:
                _child(code_obj, [str(a) for a in cmd[1:]], (stdin, out, err), kw.get("cwd"),
                       dict(kw.get("env") or os.environ), kw.get("timeout"), pycache)
            code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
            if code == -signal.SIGALRM:
                raise subprocess.TimeoutExpired(cmd, kw["timeout"])
            out.seek(0)
            err.seek(0)
            read = [f.read() for f in (out, err)]
            read = [b.decode("utf-8", kw.get("errors") or "strict") for b in read] if text else read
            return subprocess.CompletedProcess(cmd, code, *read)

    return run
