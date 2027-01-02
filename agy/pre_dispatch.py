"""One worker process for the Python guards of mode `pre`, in place of one process for each guard.

hook.py sends one JSON line for each guard. The worker runs the file of the guard, unchanged, and
answers with one JSON line. A worker that dies, or that sends another line, is an error, and hook.py
then denies the call. yw_shell.py ends the worker with all that its guards started: at the limit of
one guard, at the total limit, and on a signal. YW_AGY_SUBPROCESS_GUARDS=1 turns the worker off.

--apply copies this file beside hook.py. Stdlib only and no side effects on import.
"""
import io
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

OFF_SWITCH = "YW_AGY_SUBPROCESS_GUARDS"
WORKER = [sys.executable, str(Path(__file__).resolve())]
# The guards that may share a process. Before you add one, check that it does not change os.environ or the
# folder, sets no signal or exit handler, and writes only to sys.stdout and sys.stderr.
IN_PROCESS_GUARDS = frozenset((
    "bot-delegation-guard.py", "bot-handover.py", "bot-relay-sync-guard.py", "branch-name-guard.py", "chrome-keychain-guard.py",
    "issue-template-guard.py", "light-mode-only.py", "loop1-plan-guard.py", "memory-write-guard.py", "model-rule.py",
    "needs-you-atomicity-guard.py", "no-ai-attribution.py", "no-email-send.py", "no-write-guard.py",
    "pii-env-guard.py", "pr-template-guard.py",
    "require-code-review.py", "run-length-guard.py", "slack-language.py", "tmp-body-guard.py", "zsh-trap-guard.py"))
_flag = None  # in the worker: YW_HOOK_WINDOWS when the modules of the guards were loaded


class GuardBatch:
    """The worker of one tool call."""

    def __init__(self, hooks_dir):
        self.hooks_dir, self.worker = Path(hooks_dir).resolve(), None

    def takes(self, argv):
        """True for a guard of the list whose file is in the hooks folder. A link to another folder is not."""
        script = Path(argv[1]).resolve()
        return argv[0] == sys.executable and script.name in IN_PROCESS_GUARDS and script.parent == self.hooks_dir

    def start(self):
        from yw_shell import open_group_process

        self.worker = open_group_process(WORKER, stderr=subprocess.DEVNULL,
                                         env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))

    def run(self, argv, input, timeout, *, cwd=None, env=None, encoding=None, errors=None, capture_output=True):
        """What subprocess.run gives for `argv`."""
        given = input.encode(encoding) if encoding else input
        request = {"argv": argv[1:], "stdin": given.decode("latin-1"), "cwd": cwd,
                   "env": dict(os.environ) if env is None else env}
        try:
            if self.worker is None:
                self.start()
            line = self._exchange(json.dumps(request).encode("ascii") + b"\n", argv, timeout)
            parts = _parts(line)
            if parts is None:
                raise RuntimeError(f"{Path(argv[1]).name}: its worker process ended or sent a bad answer: {line[:100]!r}")
        except BaseException:
            self.close(kill=True)
            raise
        status, *texts = parts
        if encoding:
            texts = [io.TextIOWrapper(io.BytesIO(text), encoding, errors).read() for text in texts]
        return subprocess.CompletedProcess(argv, status, *texts)

    def _exchange(self, line, argv, timeout):
        """Send `line` and read one line back. A thread does it: Windows has no pipe read with a time limit."""
        worker, got = self.worker, []

        def talk():
            try:
                worker.stdin.write(line)
                worker.stdin.flush()
                got.append(worker.stdout.readline())
            except (OSError, ValueError):  # the worker is gone
                got.append(b"")

        thread = threading.Thread(target=talk, daemon=True)
        thread.start()
        thread.join(timeout)
        if not got:
            raise subprocess.TimeoutExpired(argv, timeout)
        return got[0]

    def close(self, kill=False):
        """End the worker: by the end of its input, or at once with all that its guards started."""
        from yw_shell import close_group_process

        worker, self.worker = self.worker, None
        if worker is None:
            return
        if kill:  # first: a thread can hold stdin until the worker is gone
            close_group_process(worker, kill=True)
        try:
            worker.stdin.close()
        except OSError:  # the worker is gone
            pass
        if not kill:
            close_group_process(worker)
        worker.stdout.close()


def _parts(line):
    """(status, stdout, stderr) of one answer, or None for any other line."""
    try:
        answer = json.loads(line) if line.endswith(b"\n") else None
        status, out, err = answer["status"], answer["stdout"], answer["stderr"]
        if type(status) is int:
            return status, out.encode("latin-1"), err.encode("latin-1")
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return None


def start_batch(hooks_dir):
    """Let one worker run the guards of `hooks_dir`, in a process of mode `pre` only."""
    import yw_shell

    verified = hooks_dir and (Path(hooks_dir) / "hook_io.py").is_file()
    if verified and yw_shell.armed() and os.environ.get(OFF_SWITCH) != "1":
        yw_shell.batch = GuardBatch(hooks_dir)
        yw_shell.batch.start()  # now, so that it loads while hook.py reads its settings


def end_batch():
    import yw_shell

    batch, yw_shell.batch = yw_shell.batch, None
    if batch:
        batch.close()


def bot_delegation_payload(data, call):
    """Build a normalized PreToolUse payload for hooks/bot-delegation-guard.py."""
    args = call.get("args") or {}
    session_cwd = data.get("cwd") or os.getcwd()
    payload = {
        "session_id": data.get("conversationId", "nosession"),
        "cwd": session_cwd,
        "hook_event_name": "PreToolUse",
        "tool_name": call.get("name", ""),
        "tool_input": args,
    }
    if args.get("Cwd"):
        payload["tool_cwd"] = args["Cwd"]
    if isinstance(data.get("transcriptPath"), str) and data["transcriptPath"]:
        payload["transcript_path"] = data["transcriptPath"]
    agent_id = data.get("agent_id") or data.get("agentId")
    if agent_id:
        payload["agent_id"] = agent_id
    for key in ("parentConversationId", "parent_conversation_id"):
        if data.get(key):
            payload[key] = data[key]
    return payload


# From here: the worker.

def _set_env(env):
    for key in set(os.environ) - set(env):
        del os.environ[key]
    for key, value in env.items():
        if os.environ.get(key) != value:
            os.environ[key] = value


def _forget_modules(hooks_dir):
    """hook_io.py reads YW_HOOK_WINDOWS when it loads. After a change, each module of the guards loads again."""
    global _flag
    before, _flag = _flag, os.environ.get("YW_HOOK_WINDOWS")
    if before != _flag:
        folders = (hooks_dir, os.path.join(os.path.dirname(hooks_dir), "tools"))
        for name, module in list(sys.modules.items()):
            if os.path.dirname(getattr(module, "__file__", None) or "") in folders:
                del sys.modules[name]


def _run_guard(argv, stdin, cwd, env):
    """Run one guard file as its own program would run. Then put back all that it can change."""
    import runpy  # here: hook.py loads this file too, and does not need these two
    import traceback

    saved = sys.stdin, sys.stdout, sys.stderr, sys.argv, list(sys.path)
    saved_env = dict(os.environ)
    try:
        folder = os.getcwd()
    except OSError:  # the folder is deleted
        folder = None
    hooks_dir = os.path.dirname(os.path.realpath(argv[0]))
    out, err = io.BytesIO(), io.BytesIO()
    stdout, stderr = (io.TextIOWrapper(raw, encoding="utf-8", errors="backslashreplace") for raw in (out, err))
    status = 0
    try:
        _set_env(env)
        if cwd:
            os.chdir(cwd)
        _forget_modules(hooks_dir)
        sys.stdin = io.TextIOWrapper(io.BytesIO(stdin.encode("latin-1")), encoding="utf-8", errors="replace")
        sys.stdout, sys.stderr, sys.argv = stdout, stderr, list(argv)
        sys.path.insert(0, hooks_dir)  # runpy does not add it
        runpy.run_path(argv[0], run_name="__main__")
    except SystemExit as end:
        if isinstance(end.code, int):
            status = int(end.code)
        elif end.code is not None:  # Python prints any other value, and the status is 1
            print(end.code, file=stderr)
            status = 1
    except BaseException:
        traceback.print_exc(file=stderr)
        status = 1
    finally:
        sys.stdin, sys.stdout, sys.stderr, sys.argv, sys.path = saved
        _set_env(saved_env)
        if folder:
            os.chdir(folder)
    stdout.flush()
    stderr.flush()
    return {"status": status, "stdout": out.getvalue().decode("latin-1"), "stderr": err.getvalue().decode("latin-1")}


def _work():
    """One request for each line of stdin, until its end. An error here ends the worker, and hook.py denies."""
    requests, answers = os.fdopen(os.dup(0), "rb"), os.fdopen(os.dup(1), "wb")
    null = os.open(os.devnull, os.O_RDWR)
    os.dup2(null, 0)  # a program that a guard starts gets these two: it must not read a request
    os.dup2(null, 1)  # and it must not write into an answer
    os.close(null)
    here = os.path.dirname(WORKER[1])
    sys.path[:] = [folder for folder in sys.path if folder != here]  # the modules of the adapter are not for guards
    for line in requests:
        answers.write(json.dumps(_run_guard(**json.loads(line))).encode("ascii") + b"\n")
        answers.flush()
    os._exit(0)  # at once: nothing is left to do, and hook.py waits


if __name__ == "__main__":
    _work()
