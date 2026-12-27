"""How hook.py starts other programs: Git for Windows for the shell, and one reading of the answer.
Also the total time limit of mode `pre`, and the end of each running guard then: its process group on
Linux and macOS, each process of the job object on Windows.

--apply copies this file beside hook.py. Stdlib only and no side effects on import.
"""
import json
import locale
import os
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path

TOTAL_SECONDS = 45  # all of mode `pre`: at least 10 s below its PreToolUse timeout in installed.hook_spec

_armed = False  # True after start_limit(): this process is one run of mode `pre`
_out = None  # its stdout, kept for the one answer
_job = None  # Windows: (kernel32, the job object that holds this process and all that it starts)
_guard_timed_out = False  # a guard reached its own limit
_answering = threading.Lock()  # who writes the one answer. Never released: the process ends
_starting = threading.Lock()  # a guard is started and recorded in one step
_groups = set()  # Linux and macOS: the process group of each guard that runs now
batch = None  # the pre_dispatch.GuardBatch of this tool call, while its guards run
_signal = None  # a signal that arrived while a guard was started: it ends the adapter after the record


def _join_job():
    """Windows: put this process in a new job object, which each child joins too. Returns a fault text or None."""
    global _job
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.restype = kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        job = kernel.CreateJobObjectW(None, None)  # no flags: a usual end leaves each process alone
        if job and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
            _job = (kernel, job)
            return None
        why = f"error {ctypes.get_last_error()}"
    except (ImportError, OSError, AttributeError) as err:
        why = str(err)
    return f"BLOCKED: the agy guard adapter cannot make the job object that ends its guards: {why}"


def _end_group(pid):
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:  # the group is gone
        pass


def _end_by(signum):
    """End the group of each running guard, then end this process by `signum`."""
    for pid in list(_groups):
        _end_group(pid)
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)


def _on_signal(signum, frame):
    global _signal
    if _starting.locked():  # a guard is not recorded yet: _run_in_group ends the adapter after it
        _signal = signum
    else:
        _end_by(signum)


def _time_is_up():
    """The timer thread: write the one deny, end each running guard, and end this process with status 0."""
    _answering.acquire()  # held by the usual end: then the process is gone before this returns
    try:
        reason = (f"BLOCKED: the agy guard adapter reached its time limit of {TOTAL_SECONDS} s. "
                  "Do not repeat the call more than one time, then stop and report it.")
        if _out:
            _out.write(json.dumps({"decision": "deny", "reason": reason}) + "\n")
            _out.flush()
    finally:
        try:
            _starting.acquire(timeout=1)  # no guard starts from here
            for pid in list(_groups):
                _end_group(pid)
            if _job:
                _job[0].TerminateJobObject(_job[1], 0)  # ends this process too
        finally:
            os._exit(0)


def start_limit():
    """Start the total time of mode `pre`. Text that is printed goes to stderr from here. Returns a fault text or None."""
    global _armed, _out
    _armed, _out, sys.stdout = True, sys.stdout, sys.stderr
    timer = threading.Timer(TOTAL_SECONDS, _time_is_up)
    timer.daemon = True
    timer.start()
    if os.name != "nt":  # each guard has its own session, so a signal to the adapter does not reach it
        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            if signal.getsignal(signum) != signal.SIG_IGN:  # an ignored signal stays ignored
                signal.signal(signum, _on_signal)
    return _join_job()


def armed():
    return _armed


def answer_stream():
    """Where the one answer goes. While a time limit runs, the timer can write no answer after this."""
    if not _armed:
        return sys.stdout
    _answering.acquire()
    return _out


def end_run():
    """After the answer. Windows: a guard that reached its own limit can have left processes in the job."""
    if _job and _guard_timed_out:
        _job[0].TerminateJobObject(_job[1], 0)  # status 0, as the usual end


def git_shell(name, windows=os.name == "nt", git=None):
    """The `bash` or `sh` to start. On Windows the one of Git for Windows, found from git.exe."""
    if not windows:
        return name
    git = git or shutil.which("git")
    if git and os.path.isabs(git):
        # git.exe is in cmd, bin or mingw64\bin of the Git folder. A drive root is not that folder.
        for root in list(Path(git).parents)[1:3]:
            found = root / "bin" / f"{name}.exe"
            if root != root.parent and found.is_file():
                return str(found)
    raise FileNotFoundError(f"no Git Bash was found: no bin\\{name}.exe in the folder of git ({git or 'not on PATH'})")


def guard_run(plain, argv, *, input=None, timeout=None, shared=False, **kw):
    """`plain(argv, ...)`, which is subprocess.run. While a time limit runs on Linux and macOS, each guard
    gets its own process group, which its own limit and the total one end. With `shared`, `batch` may run it."""
    global _guard_timed_out
    try:
        if shared and batch and batch.takes(argv):
            return batch.run(argv, input, timeout, **kw)
        if not _armed or os.name == "nt":  # Windows: the job object holds each process
            return plain(argv, input=input, timeout=timeout, **kw)
        return _run_in_group(argv, input, timeout, **kw)
    except subprocess.TimeoutExpired:
        _guard_timed_out = True
        raise


def open_group_process(argv, stderr=subprocess.PIPE, **kw):
    """Start `argv` with pipes, in its own recorded process group. On Windows the job object holds it."""
    pipe = subprocess.PIPE
    if os.name == "nt":
        return subprocess.Popen(argv, stdin=pipe, stdout=pipe, stderr=stderr, **kw)
    with _starting:
        process = subprocess.Popen(argv, stdin=pipe, stdout=pipe, stderr=stderr, start_new_session=True, **kw)
        _groups.add(process.pid)
    if _signal:
        _end_by(_signal)
    return process


def close_group_process(process, kill=False):
    """Wait for the end of `process`. With `kill`, or after 2 s, end it and the rest of its own group."""
    try:
        if not kill:
            try:
                process.wait(timeout=2)
                return
            except subprocess.TimeoutExpired:
                pass
        if os.name == "nt":  # end_run ends what it started
            process.kill()
        else:
            _end_group(process.pid)
        process.wait()
    finally:
        _groups.discard(process.pid)


def _run_in_group(argv, input, timeout, capture_output, **kw):
    process = open_group_process(argv, **kw)
    try:
        out, err = process.communicate(input, timeout=timeout)
    except BaseException:
        close_group_process(process, kill=True)
        raise
    close_group_process(process)
    return subprocess.CompletedProcess(argv, process.returncode, out, err)


def shell_mark(payload):
    """`payload` with the shell that reads its command. A payload that names one keeps it."""
    return dict({"command_shell": "powershell"}, **payload)


def decided(argv, payload, windows=os.name == "nt", **kw):  # a decision is read as UTF-8, else as the encoding of the computer
    if windows and payload.get("tool_name") == "Bash":  # agy runs its commands in PowerShell on Windows
        payload = shell_mark(payload)
    done = guard_run(subprocess.run, argv, input=json.dumps(payload).encode("utf-8"), capture_output=True, **kw)
    for name, raw in (("stdout", done.stdout), ("stderr", done.stderr)):
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode(locale.getpreferredencoding(False), errors="replace")
        setattr(done, name, text.replace("\r\n", "\n").replace("\r", "\n"))
    return done


def clean_payload(payload):
    return {k: v for k, v in payload.items() if not k.startswith("_")}


def parse_pre_output(script_name, done):
    """Interpret a Claude PreToolUse hook's exit code and stdout."""
    if done.returncode == 2:
        return done.stderr.strip() or f"{script_name} blocked this call", None
    if done.returncode != 0:
        raise RuntimeError(f"{script_name} exited {done.returncode}: {done.stderr[-300:]}")
    if not done.stdout.strip():
        return None, None
    parsed = json.loads(done.stdout)
    if not isinstance(parsed, dict):
        raise RuntimeError(f"{script_name} returned non-object JSON")
    if str(parsed.get("decision")).lower() in ("block", "deny"):
        return str(parsed.get("reason") or f"{script_name} blocked this call"), None
    out = parsed.get("hookSpecificOutput") or {}
    if str(out.get("permissionDecision")).lower() == "deny":
        return out.get("permissionDecisionReason") or f"{script_name} blocked this call", None
    msg = parsed.get("systemMessage")
    return None, (str(msg) if msg else None)
