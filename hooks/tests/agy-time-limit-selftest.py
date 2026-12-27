#!/usr/bin/env python3
"""Self-test of the total time limit of mode `pre` of agy/hook.py.

Each case runs a copy of the adapter in its own process, with short limits set in
that process. A slow guard writes one file when it starts and one when it ends.
The second file must never appear: the adapter ended the guard before that. A
slow shell guard also writes the ID of its `sleep` child, which must be gone when
the adapter has ended. Each
case uses a fake HOME and temporary folders. No agy session and no network.
"""
import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agy_adapter_faults import make_repo, one_answer, quiet_guards
from agy_plain_copy import ROOT

sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "agy"))
import installed  # noqa: E402

WINDOWS = os.name == "nt"
TOTAL = 5  # the total limit that a case sets
ONE = 3  # the limit of one guard, in the cases that shorten it
LONG = 9  # a total limit that is well after ONE
SLEEP = 13  # how long a slow program runs when nothing ends it
FAILS = []


def check(name, ok, detail=""):
    print(f"ok   {name}" if ok else f"FAIL {name}: {detail}")
    if not ok:
        FAILS.append(name)


class Case:
    """One copy of the adapter with its own guards, repo and files."""

    def __init__(self, tmp, name):
        self.folder = tmp / name
        self.plugin, self.hooks = self.folder / "plugin", self.folder / "hooks"
        self.plugin.mkdir(parents=True)
        quiet_guards(self.hooks)
        for file in installed.COPIED:
            (self.plugin / file).write_bytes((ROOT / "agy" / file).read_bytes())
        (self.plugin / "paths.json").write_text(json.dumps({"hooks": str(self.hooks)}), encoding="utf-8")

    def mark(self, name):
        return (self.folder / name).as_posix()

    def python_sleeper(self, tag="", seconds=SLEEP):
        return (f"import time; open({self.mark('started' + tag)!r}, 'w').close(); time.sleep({seconds}); "
                f"open({self.mark('ended' + tag)!r}, 'w').close()\n")

    def shell_sleeper(self, tag="", seconds=SLEEP):
        pid = self.mark('pid' + tag)  # of the `sleep` child. Git Bash has its own IDs: /proc gives the one of Windows
        return (f"sleep {seconds} & cat /proc/$!/winpid > '{pid}' 2>/dev/null || echo $! > '{pid}'; "
                f"echo x > '{self.mark('started' + tag)}'; wait $!; echo x > '{self.mark('ended' + tag)}'")

    def guard(self, name, code):
        (self.hooks / name).write_bytes(code.encode("utf-8"))

    def module(self, name, code):
        """Add `code` to the end of one module of the adapter."""
        with (self.plugin / name).open("a", encoding="utf-8", newline="\n") as fh:
            fh.write("\n" + code)

    def command(self, total=TOTAL, before="", repo_command="exit 0"):
        """Mode pre on one shell call: (argv, payload, environment)."""
        payload = make_repo(self.folder / "repo", repo_command, trust_home=self.folder)
        hook = str(self.plugin / "hook.py")
        start = ("import runpy, sys; sys.dont_write_bytecode = True; "
                 f"sys.path.insert(0, {str(self.plugin)!r}); import yw_shell; yw_shell.TOTAL_SECONDS = {total}\n"
                 f"{before}\nsys.argv = [{hook!r}, 'pre']; runpy.run_path({hook!r}, run_name='__main__')")
        env = dict(os.environ, HOME=str(self.folder), USERPROFILE=str(self.folder))
        return [sys.executable, "-c", start], payload, env

    def run(self, **kw):
        """Run it: (status, stdout, stderr, seconds)."""
        argv, payload, env = self.command(**kw)
        self.began = began = time.monotonic()
        done = subprocess.run(argv, input=payload, capture_output=True, env=env, timeout=90)
        return done.returncode, done.stdout, done.stderr, time.monotonic() - began


def short_guard(name):
    """Code for a case: the guard `name` gets the limit ONE."""
    return ("real = yw_shell.guard_run\n"
            "def short(plain, argv, **kw):\n"
            f"    if str(argv[-1]).endswith({name!r}):\n"
            f"        kw['timeout'] = {ONE}\n"
            "    return real(plain, argv, **kw)\n"
            "yw_shell.guard_run = short")


def is_deny(status, out):
    return status == 0 and (one_answer(out) or {}).get("decision") == "deny" and len(out.splitlines()) == 1


def names_the_limit(out, seconds):
    reason = (one_answer(out) or {}).get("reason", "")
    return (f"time limit of {seconds} s" in reason
            and "Do not repeat the call more than one time, then stop and report it." in reason)


def alive(pid):
    if not WINDOWS:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True
    import ctypes
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    code = ctypes.c_ulong()
    running = bool(handle) and bool(kernel.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code)))
    if handle:
        kernel.CloseHandle(ctypes.c_void_p(handle))
    return running and code.value == 259  # STILL_ACTIVE


def none_lives_on(case, tags=("",)):
    """Right after the adapter: no `sleep` child runs. Then, past the end of each sleeper: none reached it."""
    time.sleep(0.5)
    sleeping = [int(f.read_text()) for f in case.folder.glob("pid*") if alive(int(f.read_text()))]
    time.sleep(max(0, case.began + SLEEP + 2 - time.monotonic()))
    started = [t for t in tags if (case.folder / f"started{t}").exists()]
    ended = [t for t in tags if (case.folder / f"ended{t}").exists()]
    return started == list(tags) and not ended and not sleeping, (started, ended, sleeping)


def at_total_limit(label, case, tags=("",), **kw):
    status, out, err, took = case.run(**kw)
    check(f"{label}: one deny with status 0", is_deny(status, out), (status, out, err[-400:]))
    check(f"{label}: the reason names the time limit", names_the_limit(out, TOTAL), out)
    check(f"{label}: within the limit plus 2 s", took < TOTAL + 2, f"{took:.1f} s")
    check(f"{label}: no process of the guard lives on", *none_lives_on(case, tags))


def shell_guard(tmp):
    case = Case(tmp, "shell")
    case.guard("git-safety-guard.sh", case.shell_sleeper() + "\n")
    at_total_limit("a shell guard", case)


def repo_hook(tmp):
    case = Case(tmp, "repo")
    at_total_limit("a repo hook", case, repo_command=case.shell_sleeper())


def model_rule(tmp):
    case = Case(tmp, "model")
    case.guard("model-rule.py", case.python_sleeper())
    at_total_limit("the model rule", case)


def python_child(tmp):
    case = Case(tmp, "child")
    code = (f"import subprocess, sys\nsubprocess.Popen([sys.executable, '-c', {case.python_sleeper('2')!r}])\n"
            + case.python_sleeper())
    case.guard("no-ai-attribution.py", code)
    at_total_limit("a guard with a child process", case, tags=("", "2"))


def shell_child(tmp):
    case = Case(tmp, "background")
    command = f"({case.shell_sleeper('2')}) & {case.shell_sleeper()}"
    at_total_limit("a repo hook with a background child", case, tags=("", "2"), repo_command=command)


def in_a_row(tmp):
    case = Case(tmp, "row")
    case.guard("no-ai-attribution.py", "import time; time.sleep(1.5)\n")
    case.guard("git-safety-guard.sh", "sleep 1.5\n")
    at_total_limit("several slow guards in a row", case, repo_command=case.shell_sleeper())


def own_import(tmp):
    case = Case(tmp, "import")
    case.module("repo_root.py", case.python_sleeper())
    at_total_limit("an import of an own module that does not end", case)


def own_function(tmp):
    case = Case(tmp, "function")
    case.guard("handrail_config.py", "DEFAULTS = {}\n\n\ndef load(cwd=None):\n    " + case.python_sleeper())
    at_total_limit("a function that does not end", case)


def one_guard_limit(tmp):
    case = Case(tmp, "one")
    code = (f"import subprocess, sys\nsubprocess.Popen([sys.executable, '-c', {case.python_sleeper('2')!r}])\n"
            + case.python_sleeper())
    case.guard("no-ai-attribution.py", code)
    status, out, err, took = case.run(total=LONG, before=short_guard("no-ai-attribution.py"))
    label = "the limit of one guard"
    check(f"{label}: one deny with status 0", is_deny(status, out), (status, out, err[-400:]))
    latest = LONG + 2 if WINDOWS else LONG - 1  # on Windows the answer can wait until the total limit
    check(f"{label}: the answer is in time", took < latest, f"{took:.1f} s")
    check(f"{label}: no process of the guard lives on", *none_lives_on(case, ("", "2")))


def left_behind(case, name):
    """A guard that ends in time and leaves a process that writes `name` 4 s later."""
    later = f"import time; time.sleep(4); open({case.mark(name)!r}, 'w').close()"
    case.guard("no-ai-attribution.py", "import subprocess, sys\nn = subprocess.DEVNULL\n"
               f"subprocess.Popen([sys.executable, '-c', {later!r}], stdin=n, stdout=n, stderr=n)\n")


def other_guard_lives(tmp):
    """Linux and macOS: the limit of one guard ends the processes of that guard only."""
    case = Case(tmp, "other")
    left_behind(case, "left")
    case.guard("git-safety-guard.sh", case.shell_sleeper() + "\n")
    status, out, err, _ = case.run(total=LONG, before=short_guard("git-safety-guard.sh"))
    check("one guard of two is at its limit: deny", is_deny(status, out), (status, out, err[-400:]))
    check("one guard of two is at its limit: its processes are ended", *none_lives_on(case))
    check("one guard of two is at its limit: a process of the other guard lives on", (case.folder / "left").exists())


def by_signal(tmp, name):
    """Linux and macOS: a signal to the adapter ends a running guard, then the adapter by the same signal."""
    case = Case(tmp, name)
    case.guard("git-safety-guard.sh", case.shell_sleeper() + "\n")
    usual = "signal.default_int_handler" if name == "SIGINT" else "signal.SIG_DFL"  # a runner can ignore one
    argv, payload, env = case.command(total=LONG, before=f"import signal; signal.signal(signal.{name}, {usual})")
    case.began = time.monotonic()
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=env) as adapter:
        adapter.stdin.write(payload)
        adapter.stdin.close()
        while not (case.folder / "started").exists() and time.monotonic() < case.began + LONG:
            time.sleep(0.05)
        adapter.send_signal(getattr(signal, name))
        status, out, err = adapter.wait(timeout=30), adapter.stdout.read(), adapter.stderr.read()
    check(f"{name}: the adapter ends by it, with no answer", (status, out) == (-getattr(signal, name), b""),
          (status, out, err[-400:]))
    check(f"{name}: the guard and its child are gone", *none_lives_on(case))


def by_sigterm(tmp):
    by_signal(tmp, "SIGTERM")


def by_sigint(tmp):
    by_signal(tmp, "SIGINT")


def by_sighup(tmp):
    by_signal(tmp, "SIGHUP")


def usual_end(tmp):
    case = Case(tmp, "usual")
    left_behind(case, "left")
    status, out, err, _ = case.run()
    check("a usual allow: no bytes, status 0", (status, out) == (0, b""), (status, out, err[-400:]))
    time.sleep(6)
    check("a usual end leaves the process of a guard alone", (case.folder / "left").exists())


def printing(tmp):
    """Text that a module or a function prints is on stderr, never in the answer."""
    usual = (json.dumps({"decision": "deny", "reason": "yw-test"}) + os.linesep).encode("utf-8")
    for label, command, wanted in (("allow", "exit 0", b""), ("deny", "echo yw-test >&2; exit 2", usual)):
        case = Case(tmp, f"print-{label}")
        case.module("tool_calls.py", "print('yw-noise at import')\n")
        case.guard("handrail_config.py", "DEFAULTS = {}\n\n\ndef load(cwd=None):\n    print('yw-noise in a call')\n")
        status, out, err, _ = case.run(repo_command=command)
        check(f"printed text, a usual {label}: the same bytes and status", (status, out) == (0, wanted),
              (status, out, err[-400:]))
        check(f"printed text, a usual {label}: the text is on stderr",
              b"yw-noise at import" in err and b"yw-noise in a call" in err, err[-400:])


def no_job(tmp):
    case = Case(tmp, "nojob")
    status, out, err, _ = case.run(before="yw_shell._join_job = lambda: 'BLOCKED: yw-no-job'")
    check("no job object: the call is denied", is_deny(status, out) and b"yw-no-job" in out, (status, out, err[-400:]))


def own_process():
    """This process: a load of hook.py starts nothing, and the self-test leaves nothing behind."""
    stdout = sys.stdout
    names = [n for n in ("SIGTERM", "SIGINT", "SIGHUP") if hasattr(signal, n)]
    handlers = [signal.getsignal(getattr(signal, n)) for n in names]
    spec = importlib.util.spec_from_file_location("agy_time_hook", ROOT / "agy" / "hook.py")
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
    shell = sys.modules.get("yw_shell")
    check("a load of hook.py changes no stdout", sys.stdout is stdout)
    check("no signal handler is left", [signal.getsignal(getattr(signal, n)) for n in names] == handlers)
    check("no timer and no other thread is left", threading.active_count() == 1, threading.enumerate())
    check("no time limit and no job object in this process",
          shell is not None and getattr(shell, "_armed", None) is False and getattr(shell, "_job", 0) is None)


def main():
    spec = installed.hook_spec(sys.executable)
    tool_limit = spec["PreToolUse"][0]["hooks"][0]["timeout"]
    import yw_shell
    total = getattr(yw_shell, "TOTAL_SECONDS", None)
    check("the total limit is at least 10 s below the PreToolUse timeout",
          total is not None and total + 10 <= tool_limit, (total, tool_limit))
    cases = [shell_guard, repo_hook, model_rule, python_child, shell_child, in_a_row, own_import, own_function,
             one_guard_limit, usual_end, printing, no_job] + (
                 [] if WINDOWS else [other_guard_lives, by_sigterm, by_sigint, by_sighup])
    with tempfile.TemporaryDirectory(prefix="yw-time-", ignore_cleanup_errors=True) as tmp:
        def one(case):
            try:
                case(Path(tmp).resolve())
            except Exception as why:  # one broken case must not hide the others
                check(case.__name__, False, repr(why))

        with ThreadPoolExecutor(len(cases)) as pool:
            list(pool.map(one, cases))
    own_process()
    if FAILS:
        print(f"{len(FAILS)} FAILED")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
