#!/usr/bin/env python3
"""Self-test of agy/pre_dispatch.py: the Python guards of mode `pre` run in one worker process.

It checks: the worker gives the answers that one process for each guard gives
(agy_batch_cases.py), a guard cannot change the next one, a worker that dies or
sends a bad line is a deny, and each limit and signal ends what a guard started.

Run: python3 hooks/tests/agy-pre-dispatch-selftest.py
"""
import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import agy_batch_cases
from agy_plain_copy import ROOT

sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location("limits", ROOT / "hooks" / "tests" / "agy-time-limit-selftest.py")
limits = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(limits)
check, FAILS, WINDOWS = limits.check, limits.FAILS, limits.WINDOWS
COPIED = limits.installed.COPIED
FIRST, SECOND, THIRD = "model-rule.py", "no-ai-attribution.py", "branch-name-guard.py"  # they start in this order
PID = "import os\nopen({!r}, 'w').write(str(os.getpid()))\n"
try:
    import pre_dispatch
except ImportError as why:  # the check of the module says so, and the other cases still run
    pre_dispatch = None
    MISSING = str(why)


class Case(limits.Case):
    """A copy of the adapter. Its hooks folder is a verified one: it holds hook_io.py."""

    def __init__(self, tmp, name, verified=True):
        super().__init__(tmp, name)
        if verified:
            self.guard("hook_io.py", (ROOT / "hooks" / "hook_io.py").read_text(encoding="utf-8"))

    def pid_guard(self, name, code=""):
        """A guard that writes its process ID, then runs `code`."""
        self.guard(name, PID.format(self.mark(name + ".pid")) + code)

    def pid(self, name):
        path = self.folder / (name + ".pid")
        return int(path.read_text()) if path.exists() else None

    def answer(self, **kw):
        """(the one answer or None, all of the run)."""
        done = self.run(**kw)
        return limits.one_answer(done[1]), done


def is_deny(answer, *parts):
    return bool(answer) and answer.get("decision") == "deny" and all(part in answer["reason"] for part in parts)


def gone(pid):
    """True when process `pid` ends within 2 s."""
    end = time.monotonic() + 2
    while limits.alive(pid):
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    return True


def module(tmp):
    """The new module: where it is installed, which guards it runs, and what a broken one does."""
    check("pre_dispatch.py is installed before hook.py", "pre_dispatch.py" in COPIED
          and COPIED.index("pre_dispatch.py") < COPIED.index("hook.py"), COPIED)
    check("the list of guards is the list of the parity cases",
          pre_dispatch is not None and set(pre_dispatch.IN_PROCESS_GUARDS) == agy_batch_cases.GUARDS,
          pre_dispatch and set(pre_dispatch.IN_PROCESS_GUARDS) ^ agy_batch_cases.GUARDS)
    for name in ("yw_shell.py", "tool_calls.py", "repo_root.py", "pre_dispatch.py"):
        case = Case(tmp, "exit-" + name)
        (case.plugin / name).write_text("import sys\nsys.exit()\n", encoding="utf-8")
        done = subprocess.run([sys.executable, str(case.plugin / "hook.py"), "pre"], input=b"{}", capture_output=True)
        check(f"{name} exits at import: a deny that names it", done.returncode == 0
              and is_deny(limits.one_answer(done.stdout), name), done)


# What the worker would send in place of an answer.
BAD_LINES = {"no JSON": "not json\n", "a list": "[]\n", "no status": '{"stdout": "", "stderr": ""}\n',
             "a text status": '{"status": "0", "stdout": "", "stderr": ""}\n',
             "a bool status": '{"status": false, "stdout": "", "stderr": ""}\n',
             "no text": '{"status": 0, "stdout": null, "stderr": ""}\n',
             "half a line": '{"status": 0, "stdout": "", "stderr": ""}', "nothing": ""}


def broken_worker(tmp):
    """A worker that dies, or that sends a bad line, is a deny. A guard that ends with status 0 is no excuse."""
    for label, code in (("ends with status 0", "import os; os._exit(0)\n"),
                        ("is killed", "import os; os.kill(os.getpid(), 9)\n")):
        case = Case(tmp, "worker " + label)
        case.guard(SECOND, code)
        answer, done = case.answer()
        check(f"the worker {label}: deny", is_deny(answer, SECOND), done)
    for label, line in BAD_LINES.items():
        case = Case(tmp, "sends " + label)
        fake = f"import sys; sys.stdin.readline(); sys.stdout.write({line!r})"
        answer, done = case.answer(before="import pre_dispatch; pre_dispatch.WORKER = "
                                          f"[sys.executable, '-c', {fake!r}]")
        check(f"the worker sends {label}: deny", is_deny(answer, SECOND), done)


def guard_ends(tmp):
    """The ends of a guard that are no crash of the worker."""
    for label, code, parts in (("raises", "raise RuntimeError('yw-raised')\n", ("yw-raised",)),
                               ("exits with a text", "import sys\nsys.exit('yw-text')\n", ("yw-text", "exited 1")),
                               ("exits with status 3", "import sys\nsys.exit(3)\n", ("exited 3",)),
                               ("is interrupted", "raise KeyboardInterrupt\n", ("KeyboardInterrupt",))):
        case = Case(tmp, "guard " + label)
        case.guard(SECOND, code)
        answer, done = case.answer()
        check(f"a guard {label}: deny", is_deny(answer, *parts), done)
    case = Case(tmp, "guard-half")
    case.guard(SECOND, "import sys\nsys.stderr.write('yw-\\udc80')\nsys.exit(2)\n")
    answer, done = case.answer()
    check("half a character on stderr: the text arrives, escaped",
          answer == {"decision": "deny", "reason": "yw-\\udc80"}, done)
    case = Case(tmp, "guard-none")
    case.pid_guard(SECOND, "import sys\nsys.exit(None)\n")
    case.pid_guard(THIRD, "import sys\nsys.exit(0)\n")
    answer, done = case.answer()
    check("a guard exits with no status: allow", done[:2] == (0, b"") and case.pid(THIRD), done)


SPOIL = """
import os, sys
os.environ['YW_LEAK'] = '1'
del os.environ['HOME']
os.chdir(os.path.abspath(os.sep))
sys.path[:] = ['yw-leak']
sys.argv.append('yw-leak')
sys.stdin = sys.stdout = sys.stderr = None
"""
STATE = """
import json, sys
event = json.loads(sys.stdin.buffer.read())
with open({!r}, 'w') as fh:
    json.dump([os.environ.get('YW_LEAK'), os.environ.get('HOME'), os.getcwd(), sys.path[0], 'yw-leak' in sys.path,
               sys.argv, event['tool_name'], sys.flags.dont_write_bytecode, os.environ['PYTHONDONTWRITEBYTECODE'],
               __name__], fh)
"""
CHILD = """
import subprocess, sys
code = "import sys; print('yw-noise', flush=True); sys.exit(len(sys.stdin.read()))"
sys.exit(subprocess.run([sys.executable, '-c', code], timeout=10).returncode)
"""


def isolation(tmp):
    """A guard, or a program that it starts, changes nothing for the next guard."""
    case = Case(tmp, "isolation")
    case.pid_guard(FIRST, CHILD)
    case.pid_guard(SECOND, SPOIL)
    case.pid_guard(THIRD, STATE.format(case.mark("state")))
    answer, done = case.answer()
    check("a child reads end of file at once, and its text is not in the answer",
          done[:2] == (0, b"") and done[3] < limits.TOTAL, done)
    script = case.hooks / THIRD
    state = json.loads((case.folder / "state").read_text()) if (case.folder / "state").exists() else None
    check("the next guard sees no change", state == [
        None, str(case.folder), str(case.folder / "repo"), str(case.hooks), False, [str(script)], "Bash", 1, "1",
        "__main__"], state)
    ids = [case.pid(name) for name in (FIRST, SECOND, THIRD)]
    check("the three guards ran in one process", None not in ids and len(set(ids)) == 1, ids)


def put_back(tmp):
    """The worker itself is as it was after a guard, not only what the next request sets again."""
    case = Case(tmp, "back")
    case.guard(SECOND, SPOIL)
    script = str(case.hooks / SECOND)
    code = ("import json, os, sys, pre_dispatch\n"
            "state = lambda: [dict(os.environ), os.getcwd(), sys.path, sys.argv, sys.stdin, sys.stdout, sys.stderr]\n"
            "before = [x.copy() if isinstance(x, (dict, list)) else x for x in state()]\n"
            f"done = pre_dispatch._run_guard([{script!r}], '', {str(case.folder)!r}, dict(os.environ, YW_NEW='1'))\n"
            "print(done['status'], state() == before)\n")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, encoding="utf-8", timeout=60,
                          env=dict(os.environ, PYTHONPATH=str(case.plugin),
                                   HOME=str(case.folder), USERPROFILE=str(case.folder)))
    check("a guard ends: the environment, the folder, the path and the streams are put back",
          done.stdout.split() == ["0", "True"], done)


def own_process(tmp):
    """What never runs in the worker: guards of another folder, and each guard of a folder without hook_io.py."""
    case = Case(tmp, "stubs", verified=False)
    for name in (FIRST, SECOND, THIRD):
        case.pid_guard(name)
    case.answer()
    ids = [case.pid(name) for name in (FIRST, SECOND, THIRD)]
    check("a folder without hook_io.py: one process for each guard", None not in ids and len(set(ids)) == 3, ids)

    case = Case(tmp, "outside")
    others = case.folder / "claude"
    others.mkdir()
    for name in ("english.py", "no-email-send.py", "github-pause.py"):
        (others / name).write_text(PID.format(case.mark(name + ".pid")), encoding="utf-8")
    case.pid_guard(SECOND)
    case.pid_guard("zsh-trap-guard.py")
    (case.folder / "linked.py").write_text(PID.format(case.mark(THIRD + ".pid")), encoding="utf-8")
    if not WINDOWS:
        (case.hooks / THIRD).symlink_to(case.folder / "linked.py")
    (case.plugin / "paths.json").write_text(json.dumps({
        "hooks": str(case.hooks), "claude_hooks_dir": str(others), "english_only": str(others / "english.py")}))
    argv, payload, env = case.command()
    case.guard("tmp-body-guard.py", "")
    hook = {"type": "command", "command": sys.executable, "args": [str(case.hooks / "pii-env-guard.py")]}
    case.pid_guard("pii-env-guard.py")
    (case.folder / "repo" / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [hook]}]}}), encoding="utf-8")
    done = subprocess.run(argv, input=payload, capture_output=True, env=env, timeout=60)
    worker = case.pid(SECOND)
    check("the worker runs the guards of the hooks folder", worker and worker == case.pid("zsh-trap-guard.py"), done)
    names = ["english.py", "no-email-send.py", "github-pause.py"] + ([] if WINDOWS else [THIRD])
    for name in names + ["pii-env-guard.py"]:  # the last start of pii-env-guard.py is the repo hook
        check(f"{name} from elsewhere has its own process", case.pid(name) not in (None, worker), (name, done))


def in_this_process(tmp):
    """The worker without the adapter: the Windows mark, and hook_io.py after a change of YW_HOOK_WINDOWS."""
    if pre_dispatch is None:
        return check("pre_dispatch.py loads", False, MISSING)
    import yw_shell
    case = Case(tmp, "direct")
    case.guard(SECOND, "import sys, hook_io\nprint(hook_io.WINDOWS, sys.stdin.read())\n")
    batch = pre_dispatch.GuardBatch(case.hooks)
    payload = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    given = json.loads(json.dumps(payload))
    seen = []
    yw_shell.batch = batch
    try:
        for flag in ("1", "0", "1"):
            done = yw_shell.decided([sys.executable, str(case.hooks / SECOND)], given, windows=True, shared=True,
                                    timeout=20, cwd=str(case.folder), env=dict(os.environ, YW_HOOK_WINDOWS=flag))
            seen.append(done.stdout.strip().split(" ", 1))
        case.guard(THIRD, "import os\nprint(len(os.environ))\n")
        empty = batch.run([sys.executable, str(case.hooks / THIRD)], b"", 20, env={})
    finally:
        yw_shell.batch = None
        worker = batch.worker
        batch.close()
    check("hook_io.py follows YW_HOOK_WINDOWS", [s[0] for s in seen] == ["True", str(WINDOWS), "True"], seen)
    check("Windows: the worker gets the shell mark", json.loads(seen[0][1]) == dict(payload, command_shell="powershell"),
          seen)
    check("the dictionary of the caller stays as it was", given == payload, given)
    check("a usual end: the worker ends by itself", worker.returncode == 0 and not yw_shell._groups,
          (worker.returncode, yw_shell._groups))
    check("a usual end: both pipes are closed", worker.stdin.closed and worker.stdout.closed)
    check("an empty environment stays empty", empty.stdout.strip() == b"0", empty)

    usual, pre_dispatch.WORKER = pre_dispatch.WORKER, [sys.executable, "-c", "import time; time.sleep(20)"]
    began, why = time.monotonic(), None
    try:  # more text than a pipe holds
        pre_dispatch.GuardBatch(case.hooks).run([sys.executable, str(case.hooks / SECOND)], b"x" * 1000000, 1)
    except subprocess.TimeoutExpired as limit:
        why = limit
    finally:
        pre_dispatch.WORKER = usual
    check("a worker that reads nothing: the limit of the guard still holds",
          why is not None and time.monotonic() - began < 5 and not yw_shell._groups, (why, time.monotonic() - began))


def sleeper(case):
    """A guard in the worker that starts a program that sleeps, and waits for it."""
    case.pid_guard(FIRST)
    code = PID.format(case.mark("child.pid")) + "import time; time.sleep(20)\n"
    case.pid_guard(SECOND, f"import subprocess, sys\nsubprocess.run([sys.executable, '-c', {code!r}])\n")


def ended(label, case):
    worker, child = case.pid(SECOND), case.pid("child")
    check(f"{label}: the guard ran in the worker", worker and worker == case.pid(FIRST), (worker, case.pid(FIRST)))
    check(f"{label}: the worker and the program that the guard started are gone",
          bool(worker and child) and gone(worker) and gone(child), (worker, child))


def at_a_limit(tmp):
    for label, total, before in (("the total limit", 5, ""), ("the limit of one guard", 12, limits.short_guard(SECOND))):
        case = Case(tmp, label)
        sleeper(case)
        answer, done = case.answer(total=total, before=before)
        check(f"{label}: deny", done[0] == 0 and is_deny(answer), done)
        check(f"{label}: in time", done[3] < total + (2 if WINDOWS or not before else -2), done)
        ended(label, case)


def by_signal(tmp):
    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        case = Case(tmp, name)
        sleeper(case)
        usual = "signal.default_int_handler" if name == "SIGINT" else "signal.SIG_DFL"  # a runner can ignore one
        argv, payload, env = case.command(total=15, before=f"import signal; signal.signal(signal.{name}, {usual})")
        with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=env) as adapter:
            adapter.stdin.write(payload)
            adapter.stdin.close()
            end = time.monotonic() + 12
            while not (case.folder / "child.pid").exists() and time.monotonic() < end:
                time.sleep(0.05)
            time.sleep(0.2)  # the ID is in the file
            adapter.send_signal(getattr(signal, name))
            status, out = adapter.wait(timeout=30), adapter.stdout.read()
        check(f"{name}: the adapter ends by it, with no answer", (status, out) == (-getattr(signal, name), b""),
              (status, out))
        ended(name, case)


def parity(tmp):
    folder = tmp / "parity"
    folder.mkdir()
    agy_batch_cases.parity(folder, check)


def main():
    cases = [module, broken_worker, guard_ends, isolation, put_back, own_process, in_this_process, at_a_limit, parity]
    with tempfile.TemporaryDirectory(prefix="yw-batch-", ignore_cleanup_errors=True) as tmp:
        def one(case):
            try:
                case(Path(tmp).resolve())
            except Exception as why:  # one broken case must not hide the others
                check(case.__name__, False, repr(why))

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(one, cases + ([] if WINDOWS else [by_signal])))
    print(f"{len(FAILS)} FAILED" if FAILS else "ALL PASS")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
