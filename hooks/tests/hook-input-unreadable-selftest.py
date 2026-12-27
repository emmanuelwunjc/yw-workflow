#!/usr/bin/env python3
"""Self-test: one rule for hook input that cannot be read.

Each registration in hooks/hooks.json runs as written, for its event, with a
temporary home folder and false git, gh and orca programs. Additional event
shapes follow the same unreadable-input rule. The agy adapter, the shell hook,
and shared helper checks have their own rows. Run on Linux.

Run: python3 hooks/tests/hook-input-unreadable-selftest.py
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from fork_run import forker
from inprocess_hook_testkit import load

ROOT = Path(__file__).resolve().parents[2]
SHELL_HOOK = ROOT / "hooks" / "git-safety-guard.sh"
FOLDER = tempfile.TemporaryDirectory(prefix="hook-input-unreadable-")
TMP = Path(os.path.realpath(FOLDER.name))
HOME, CWD, STUBS = TMP / "home", TMP / "cwd", TMP / "stubs"
PYC = str(TMP / "pyc")  # one bytecode cache for real starts and forks. The checkout gets none.
FORK = forker(PYC)  # call it with no other thread running: it uses os.fork
# The agy rows with a real start. In `table`, `starter` picks which of these rows get one.
REAL_START = ("empty", "write-only stdin", "closed stdin")
# What a hook can get in place of its event. The last two make the read itself fail.
UNREADABLE = {
    "empty": b"",
    "no JSON": b"{not json",
    "cut short": b'{"tool_name": "Bash", "tool_input": {"command": "git commit',
    "a list": b"[1]",
    "a string": b'"text"',
    "null": b"null",
    "two objects": b"{} {}",
    "nested too deep": b"[" * 100000,
    "write-only stdin": "write-only",
    "closed stdin": "closed",
}
FIELD_SHAPE = {
    "bash input text": json.dumps({"tool_name": "Bash", "tool_input": "git status"}).encode(),
    "bash input empty": json.dumps({"tool_name": "Bash", "tool_input": ""}).encode(),
    "bash input list": json.dumps({"tool_name": "Bash", "tool_input": ["git"]}).encode(),
    "bash input empty list": json.dumps({"tool_name": "Bash", "tool_input": []}).encode(),
    "bash input number": json.dumps({"tool_name": "Bash", "tool_input": 123}).encode(),
    "bash input zero": json.dumps({"tool_name": "Bash", "tool_input": 0}).encode(),
    "bash input true": json.dumps({"tool_name": "Bash", "tool_input": True}).encode(),
    "bash input false": json.dumps({"tool_name": "Bash", "tool_input": False}).encode(),
    "bash input null": json.dumps({"tool_name": "Bash", "tool_input": None}).encode(),
    "powershell input text": json.dumps({"tool_name": "PowerShell", "tool_input": "git status"}).encode(),
    "powershell input null": json.dumps({"tool_name": "PowerShell", "tool_input": None}).encode(),
    "write input text": json.dumps({"tool_name": "Write", "tool_input": "x"}).encode(),
    "mcp input null": json.dumps({"tool_name": "mcp__gmail__create_draft", "tool_input": None}).encode(),
    "bash command number": json.dumps({"tool_name": "Bash", "tool_input": {"command": 123}}).encode(),
    "bash command list": json.dumps({"tool_name": "Bash", "tool_input": {"command": ["git"]}}).encode(),
    "bash command null": json.dumps({"tool_name": "Bash", "tool_input": {"command": None}}).encode(),
    "powershell command number": json.dumps({"tool_name": "PowerShell", "tool_input": {"command": 123}}).encode(),
    "powershell command null": json.dumps({"tool_name": "PowerShell", "tool_input": {"command": None}}).encode(),
    "tool number": json.dumps({"tool_name": 123, "tool_input": {}}).encode(),
    "tool list": json.dumps({"tool_name": ["Bash"], "tool_input": {}}).encode(),
    "tool null": json.dumps({"tool_name": None, "tool_input": {}}).encode(),
}
FAILS = []


def put(path, text, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)


def setup():
    for folder in (HOME, CWD):
        folder.mkdir(parents=True)
    for name in ("git", "gh", "orca"):
        put(STUBS / name, "#!/bin/sh\nexit 1\n", 0o755)


def environment(path=None, **extra):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("SKIP_", "ORCA_", "YW_", "AGY_", "CLAUDE_"))}
    env.pop("PYTHONDONTWRITEBYTECODE", None)  # it would turn the shared cache off
    env.update(HOME=str(HOME), USERPROFILE=str(HOME), PYTHONPYCACHEPREFIX=PYC,
               PATH=path or str(STUBS) + os.pathsep + os.environ["PATH"], **extra)
    return env


def run(argv, stdin, env=None, start=subprocess.run):
    kw = dict(capture_output=True, cwd=CWD, env=env or environment(), timeout=20)
    try:
        return fed(argv, stdin, kw, start)
    except subprocess.TimeoutExpired:  # a hook that never ends is a failed row
        return subprocess.CompletedProcess(argv, 124, b"", b"timed out")


def forked(argv, stdin):
    """`run` for a Python hook, in a fork of this process. The shell hook gets a real start."""
    if argv[0].endswith(".py"):
        argv = [sys.executable, *argv]
    return run(argv, stdin, start=FORK)


def starter(argv, event, case, begun):
    """`run`, the command as written, for "empty" and the first Python row of an event that fails to read."""
    first = argv[0].endswith(".py") and begun.setdefault((event, case), argv) is argv
    return run if case == "empty" or (first and case in REAL_START) else forked


def fed(argv, stdin, kw, start):
    if start is FORK and argv[0] == sys.executable and isinstance(stdin, str):
        return start([sys.executable, f"{ROOT}/hooks/tests/stdin_fault.py", stdin, *argv[1:]], input=b"", **kw)
    if stdin == "closed":
        return subprocess.run(argv, preexec_fn=lambda: os.close(0), **kw)
    if stdin == "write-only":
        with open(TMP / "write-only", "wb") as handle:
            return subprocess.run(argv, stdin=handle, **kw)
    return start(argv, input=stdin, **kw)


def check(label, problem, done=None):
    if problem:
        shown = "" if done is None else " | exit %d out=%r err=%r" % (
            done.returncode, done.stdout[:160], done.stderr[-160:])
        FAILS.append("FAIL %s: %s%s" % (label, problem, shown))


def parsed(done):
    try:
        out = json.loads(done.stdout)
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


def refusal_problem(done, name):
    """Why `done` is not the deny of a PreToolUse hook, or None."""
    if done.returncode != 0:
        return "exit code is not 0"
    out = parsed(done).get("hookSpecificOutput") or {}
    if out.get("hookEventName") != "PreToolUse" or out.get("permissionDecision") != "deny":
        return "no deny"
    if name not in str(out.get("permissionDecisionReason")):
        return "the reason does not name the hook"
    return None


def line_problem(done, name):
    """Why `done` is not one line that blocks nothing, or None."""
    if done.returncode != 0:
        return "exit code is not 0"
    if len(done.stdout.strip().splitlines()) != 1:
        return "not one line"
    out = parsed(done)
    if "decision" in out or "permissionDecision" in (out.get("hookSpecificOutput") or {}):
        return "it decides something"
    if name == "no-write-repos":  # it keeps its rule text
        text = str((out.get("hookSpecificOutput") or {}).get("additionalContext"))
        return None if "no-write list" in text else "the rule text is gone"
    return None if name in str(out.get("systemMessage")) else "the line does not name the hook"


def registrations():
    """Each (event, argv) of hooks.json, once."""
    wiring = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    rows = dict.fromkeys((event, hook["command"]) for event, groups in wiring.items()
                         for group in groups for hook in group["hooks"])
    return [(event, shlex.split(command.replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT)))) for event, command in rows]


def warm():
    """Import each Python hook once: a fork inherits its standard modules and patterns, not its repo modules."""
    sys.pycache_prefix = PYC
    path = list(sys.path)  # each hook adds folders to it
    for script in sorted({argv[0] for _, argv in registrations() if argv[0].endswith(".py")}):
        load("warm_" + Path(script).stem, script)
    sys.path[:] = path


def table():
    ran, begun = 0, {}
    for event, argv in registrations():
        name = Path(argv[0]).stem
        problem = refusal_problem if event == "PreToolUse" else line_problem
        for case, stdin in UNREADABLE.items():
            done = starter(argv, event, case, begun)(argv, stdin)
            check("%s %s %s, %s" % (event, name, argv[1:], case), problem(done, name), done)
            ran += 1
    return ran


def field_shape():
    """Additional event shapes follow the same unreadable-input rule."""
    ran = 0
    for event, argv in registrations():
        if event not in ("PreToolUse", "PostToolUse"):
            continue
        name = Path(argv[0]).stem
        problem = refusal_problem if event == "PreToolUse" else line_problem
        for case, stdin in FIELD_SHAPE.items():
            done = forked(argv, stdin)
            check("%s %s %s, %s" % (event, name, argv[1:], case), problem(done, name), done)
            ran += 1
    return ran


def a_report_stays():
    """A hook that has a report on input it cannot read gives that report alone."""
    stubs = TMP / "reporting"
    # The remote is on GitHub and each other git call fails, so the report is its failure.
    put(stubs / "git", "#!/bin/sh\n[ \"$1\" = config ] && "
        "echo remote.origin.url https://github.com/acme/demo.git && exit 0\nexit 1\n", 0o755)
    env = environment(str(stubs) + os.pathsep + os.environ["PATH"])
    done = run([sys.executable, str(ROOT / "hooks" / "unpushed-branches.py")], b"", env)
    out = done.stdout.decode("utf-8", "replace")
    check("unpushed-branches keeps its report",
          None if done.returncode == 0 and out.strip() and "unreadable" not in out
          else "not the report alone", done)


def agy():
    script = str(ROOT / "agy" / "hook.py")
    for case, stdin in UNREADABLE.items():
        label = "agy %s, " + case
        start = run if case in REAL_START else forked
        done = start([sys.executable, script, "pre"], stdin)
        check(label % "pre", None if done.returncode == 0 and parsed(done).get("decision") == "deny"
              else "no deny", done)
        done = start([sys.executable, script, "post"], stdin)
        check(label % "post", None if done.returncode == 0 and parsed(done) == {} else "not {}", done)
        done = start([sys.executable, script, "stop"], stdin)
        check(label % "stop", None if done.returncode == 0 and parsed(done) == {"decision": ""}
              and b"unreadable" in done.stderr else "not one free line", done)
        for mode in ("session-start", "pre-invocation", "post-invocation"):
            done = start([sys.executable, script, mode], stdin)
            steps = parsed(done).get("injectSteps") or []
            text = str(steps)
            check(label % mode, None if done.returncode == 0 and len(steps) == 1
                  and "unreadable" in text and "decision" not in parsed(done)
                  else "not one line", done)


def tools(folder, *names):
    """A PATH folder that holds only these programs."""
    folder.mkdir()
    for name in names:
        os.symlink(shutil.which(name), folder / name)
    return str(folder)


def shell_hook():
    """jq and python3 can each be absent. Good input then keeps its result."""
    base = ("bash", "cat", "tr", "grep", "sed", "tail", "head", "dirname")
    paths = {
        "no jq, no python3": tools(TMP / "bare", *base),
        "no jq": tools(TMP / "nojq", *base, "python3"),
        "no python3": tools(TMP / "nopython", *base, "jq"),
        "all programs": os.environ["PATH"],
    }

    def event(command):
        return json.dumps({"tool_name": "Bash", "cwd": str(CWD),
                           "tool_input": {"command": command}}).encode("utf-8")

    for label, path in paths.items():
        for windows in ({}, {"YW_HOOK_WINDOWS": "1"}):
            env = environment(path, **windows)
            where = "shell hook, %s%s, " % (label, ", Windows branch" if windows else "")
            for case, stdin in (*UNREADABLE.items(), *FIELD_SHAPE.items()):
                # With no parser, only the outer braces show that the text is an object.
                if label == "no jq, no python3" and (case == "two objects" or case in FIELD_SHAPE):
                    continue
                done = run([str(SHELL_HOOK)], stdin, env)
                check(where + case, refusal_problem(done, "git-safety-guard"), done)
            done = run([str(SHELL_HOOK)], event("git status"), env)
            check(where + "good git status", None if (done.returncode, done.stdout) == (0, b"")
                  else "not free", done)
    # Good input with a program that is absent is not "cannot read".
    for label in ("no jq, no python3", "no jq"):
        done = run([str(SHELL_HOOK)], event("git commit -m x"), environment(paths[label]))
        check("shell hook, %s, good git commit" % label,
              None if done.returncode == 2 and not done.stdout and b"cannot read this call" in done.stderr
              else "not the result of an absent program", done)
    for label in ("no python3", "all programs"):
        for bom in (b"", b"\xef\xbb\xbf"):
            done = run([str(SHELL_HOOK)], bom + event("git commit --no-verify -m x"),
                       environment(paths[label]))
            check("shell hook, %s, good --no-verify %r" % (label, bom),
                  None if b"never skip hooks" in done.stdout else "the rule did not run", done)


def hook_io_helpers():
    """Shared input helper checks for CLI and direct calls."""
    sys.path.insert(0, str(ROOT / "hooks"))
    import hook_io

    cli = [sys.executable, str(ROOT / "hooks" / "hook_io.py")]
    for payload in ({"tool_name": "Bash"}, {"tool_name": "PowerShell"}):
        raw = json.dumps(payload).encode("utf-8")
        done = run(cli, raw)
        ok = done.returncode == 0 and not done.stderr and parsed(done) == payload
        check("hook_io cli absent input %s" % payload["tool_name"],
              None if ok else "unexpected cli output", done)
    for label, payload in (
        ("input text", {"tool_name": "Bash", "tool_input": "git status"}),
        ("command number", {"tool_name": "Bash", "tool_input": {"command": 123}}),
    ):
        done = run(cli, json.dumps(payload).encode("utf-8"))
        ok = done.returncode == 1 and not done.stderr
        check("hook_io cli %s" % label, None if ok else "expected exit 1 with empty stderr", done)

    payload = {"tool_name": "PowerShell", "tool_input": {"command": "git add .env"}, "toolCall": "x"}
    done = run([sys.executable, str(ROOT / "hooks" / "pii-env-guard.py")],
               json.dumps(payload).encode("utf-8"))
    out = parsed(done).get("hookSpecificOutput") or {}
    ok = done.returncode == 0 and out.get("permissionDecision") == "deny"
    check("hook_io run powershell rewrite", None if ok else "no deny", done)

    for label, sample in (
        ("input text", {"tool_input": "x"}),
        ("call text", {"toolCall": "x"}),
        ("args text", {"toolCall": {"args": "x"}}),
    ):
        try:
            got = (hook_io._command(sample), hook_io._fork(sample))
            problem = None if got == ("", False) else "got %r" % (got,)
        except Exception as exc:
            problem = "%s: %s" % (exc.__class__.__name__, exc)
        check("hook_io helpers %s" % label, problem)

    non_shell = {"tool_name": "mcp__demo__run", "tool_input": {"command": ["a"]}}
    got = hook_io.parse_event(json.dumps(non_shell))
    check("hook_io parse_event non-shell", None if got == non_shell else "got %r" % (got,))


setup()
warm()
ran = table() + field_shape()
a_report_stays()
agy()
shell_hook()
hook_io_helpers()
for line in FAILS:
    print(line)
print("%d table runs, %d failed checks" % (ran, len(FAILS)))
sys.exit(1 if FAILS else 0)
