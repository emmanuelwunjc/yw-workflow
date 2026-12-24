#!/usr/bin/env python3
"""Shared temp-home and stub-orca helpers for test_memory_hygiene.py."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import memory_hygiene
import memory_hygiene_apply

HERE = Path(__file__).resolve().parent
CLI = HERE / "memory_hygiene.py"

STUB_SCRIPT = """#!/usr/bin/env python3
import json
import os
import sys

log_path = os.environ["ORCA_STUB_LOG"]
with open(log_path, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")

mode = os.environ.get("ORCA_STUB_MODE", "ok")
fail_on = os.environ.get("ORCA_STUB_FAIL_ON", "")
resp_json = os.environ.get("ORCA_STUB_RESPONSE_JSON", "")
args = sys.argv[1:]
fact = ""
if "--fact" in args:
    fact = args[args.index("--fact") + 1]

if resp_json and (not fail_on or fail_on in fact):
    print(resp_json)
    sys.exit(0)

if fail_on and fail_on in fact:
    if mode == "exit":
        sys.stderr.write("stub boom\\n")
        sys.exit(2)
    if mode == "bad_json":
        sys.stdout.write("{not-json\\n")
        sys.exit(0)
    if mode == "not_ok":
        print(json.dumps({"ok": False, "error": "fact rejected"}))
        sys.exit(0)
    if mode == "nested_fail":
        print(json.dumps({"ok": True, "result": {"forgotten": False}}))
        sys.exit(0)

if mode == "exit" and not fail_on:
    sys.stderr.write("stub boom\\n")
    sys.exit(2)
if mode == "bad_json" and not fail_on:
    sys.stdout.write("{not-json\\n")
    sys.exit(0)
if mode == "not_ok" and not fail_on:
    print(json.dumps({"ok": False, "error": "fact rejected"}))
    sys.exit(0)
if mode == "nested_fail" and not fail_on:
    print(json.dumps({"ok": True, "result": {"forgotten": False}}))
    sys.exit(0)

print(json.dumps({"ok": True, "result": {"forgotten": True, "fact": fact}}))
"""


def make_stub_orca(tmp):
    """Create an executable Python stub for `orca` and its invocation log."""
    stub = tmp / "stub-orca.py"
    stub.write_text(STUB_SCRIPT, encoding="utf-8")
    stub.chmod(0o755)
    log = tmp / "orca-calls.jsonl"
    return stub, log


def make_bot(bots_root, folder_name, bot_name=None, memory_lines=None):
    """Create a bot home directory with optional bot.json and MEMORY.md."""
    home = bots_root / folder_name
    (home / "memory").mkdir(parents=True, exist_ok=True)
    if bot_name is not None:
        (home / "bot.json").write_text(json.dumps({"name": bot_name}), encoding="utf-8")
    if memory_lines is not None:
        (home / "MEMORY.md").write_text("\n".join(memory_lines) + "\n", encoding="utf-8")
    return home


def write_dated_file(path, text, mtime_sec):
    """Create a file with deterministic mtime/atime in seconds."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.utime(str(path), (mtime_sec, mtime_sec))


def snapshot(root):
    """Capture regular files and symlinks under root without following links."""
    state = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        for name in sorted(dirnames + filenames):
            p = dp / name
            rel = str(p.relative_to(root))
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                state[rel] = ("symlink", os.readlink(p))
            elif stat.S_ISREG(st.st_mode):
                state[rel] = ("file", hashlib.sha256(p.read_bytes()).hexdigest())
            elif stat.S_ISDIR(st.st_mode):
                state[rel] = ("dir",)
    return state


def run_cli(args, env_extra=None, cwd=None):
    """Run memory_hygiene.py with the active Python interpreter."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"), "USERPROFILE": os.environ.get("HOME", "/tmp"),
    }
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        env=env, cwd=cwd, capture_output=True, text=True,
    )


def _cli_env(env_extra):
    """Return the minimal environment a CLI run sees, plus env_extra."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"), "USERPROFILE": os.environ.get("HOME", "/tmp"),
    }
    env.update(env_extra or {})
    return env


def run_cli_inproc(args, env_extra=None, cwd=None, forget_runner=None):
    """Run memory_hygiene.run_cli(args) here; return a CompletedProcess.

    Faster than run_cli because no interpreter starts. forget_runner, when
    given, stands in for the subprocess.run that calls `orca`. Environment,
    working directory and that hook are restored on every exit.
    """
    saved_env = dict(os.environ)
    saved_cwd = os.getcwd()
    saved_run = memory_hygiene_apply.subprocess.run
    env = _cli_env(env_extra)
    out, err = io.StringIO(), io.StringIO()
    try:
        os.environ.clear()
        os.environ.update(env)
        if cwd is not None:
            os.chdir(cwd)
        if forget_runner is not None:
            memory_hygiene_apply.subprocess.run = forget_runner
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = memory_hygiene.run_cli(list(args))
            except SystemExit as exc:  # argparse rejects bad flags this way
                code = exc.code
    finally:
        memory_hygiene_apply.subprocess.run = saved_run
        os.chdir(saved_cwd)
        os.environ.clear()
        os.environ.update(saved_env)
    return subprocess.CompletedProcess(args, code, out.getvalue(), err.getvalue())


def read_stub_calls(log):
    """Return list of argv lists recorded by the stub orca CLI."""
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]


def prepare_symlink_case(kind, bots, outside):
    """Create one symlink-escape fixture under bots pointing into outside."""
    if kind == "bot_home":
        (bots / "bad-bot").symlink_to(outside)
        return
    home = make_bot(bots, "bad-bot")
    if kind == "memory_dir":
        (home / "memory").rmdir()
        (home / "memory").symlink_to(outside)
    elif kind == "archive_dir":
        (home / "memory" / "archive").symlink_to(outside)
    elif kind == "memory_md":
        target = outside / "target.md"
        target.write_text("- 2026-12-01 Handover: memory/handoff-1.md\n", encoding="utf-8")
        (home / "MEMORY.md").symlink_to(target)
    elif kind == "handoff_md":
        target = outside / "handoff.md"
        target.write_text("# outside\n", encoding="utf-8")
        (home / "memory" / "HANDOFF.md").symlink_to(target)
    elif kind == "unarchived_file":
        (home / "memory" / "handoff-2026-12-01.md").symlink_to(outside / "missing.md")


def run_apply_with_payload(payload, real=False):
    """Run --apply against an orca stub returning payload; return result tuple.

    By default the CLI runs in-process and the `orca` call is faked. real=True
    starts both the CLI and stub-orca.py as subprocesses.
    """
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        bots = tmp / "bots"
        stub, log = make_stub_orca(tmp)
        home = make_bot(
            bots, "alpha-bot",
            memory_lines=[
                "- 2026-12-01 Handover: memory/handoff-1.md",
                "- 2026-12-02 Handover: memory/handoff-2.md",
            ],
        )
        old_file = home / "memory" / "handoff-1.md"
        write_dated_file(old_file, "# old\n", 1700000000)
        argv = ["--apply", "--bot", "alpha-bot", "--bots-root", str(bots),
                "--orca-cmd", str(stub), "--json"]
        if real:
            res = run_cli(argv, env_extra={
                "ORCA_STUB_LOG": str(log),
                "ORCA_STUB_RESPONSE_JSON": json.dumps(payload),
            })
            calls = read_stub_calls(log)
        else:
            calls = []

            def fake_orca(cmd, **_kwargs):
                if cmd[0] != str(stub):
                    raise AssertionError("unexpected orca command: %r" % cmd)
                calls.append(cmd[1:])
                return subprocess.CompletedProcess(cmd, 0, json.dumps(payload) + "\n", "")

            res = run_cli_inproc(argv, forget_runner=fake_orca)
        return res, json.loads(res.stdout), calls, old_file.exists()


FAIL_FORGET_PAYLOADS = [
    {"ok": True, "forgotten": False},
    {"ok": True, "removed": 0},
    {"ok": True, "matched": 0},
    {"ok": True, "result": {"removed": 0}},
    {"ok": True, "result": {"matched": 0}},
    {"ok": True, "result": {"forgotten": False}},
    {"ok": True, "removed": []},
    {"ok": True, "removed": False},
    {"ok": True, "removed": None},
    {"ok": True, "found": 0},
    {"ok": True, "changed": False},
    {"ok": True, "result": {"deletedCount": 0}},
    {"ok": True, "result": {"forgottenLines": []}},
    {"ok": True, "forgotten": []},
    {"ok": True, "result": {"forgotten": []}},
    {"ok": True, "forgotten": None},
    {"ok": True, "result": {"forgotten": None}},
    {"ok": True, "forgotten": ""},
    {"ok": True, "forgotten": "false"},
    {"ok": True, "forgotten": "0"},
    {"ok": True, "removed": "0"},
    {"ok": True, "removed": "-1"},
    {"ok": True, "removed": ""},
    {"ok": True, "matched": "0"},
    {"ok": True, "count": "0"},
    {"ok": True, "result": {"removed": "0"}},
    {"ok": True, "result": {"matched": "0"}},
    {"ok": True, "removed": "0.0"},
    {"ok": True, "removed": " 0 "},
    {"ok": True, "removed": "00"},
    {"ok": True, "removed": "-0"},
    {"ok": True, "removed": "nan"},
    {"ok": True, "removed": "-inf"},
]

OK_FORGET_PAYLOADS = [
    {"ok": True},
    {"ok": True, "result": {}},
    {"ok": True, "forgotten": True},
    {"ok": True, "forgotten": 1},
    {"ok": True, "removed": 1},
    {"ok": True, "matched": 1},
    {"ok": True, "removed": ["fact"]},
    {"ok": True, "removed": True},
    {"ok": True, "removed": "1"},
    {"ok": True, "result": {"removed": 1}},
    {"ok": True, "result": {"forgotten": True}},
]


def empty_flag_cases(bots, stub):
    """Return CLI argv lists testing empty and whitespace-only flags."""
    return [
        ["--apply", "--bot-home", "", "--bot", "alpha", "--bots-root", str(bots), "--orca-cmd", str(stub), "--json"],
        ["--apply", "--bot-home", "   ", "--bot", "alpha", "--bots-root", str(bots), "--orca-cmd", str(stub), "--json"],
        ["--bots-root", "", "--json"],
        ["--bots-root", "   ", "--json"],
        ["--bot", "", "--bots-root", str(bots), "--json"],
        ["--bot", "   ", "--bots-root", str(bots), "--json"],
        ["--apply", "--bot", "alpha", "--bots-root", str(bots), "--forget-fact", "", "--orca-cmd", str(stub), "--json"],
        ["--apply", "--bot", "alpha", "--bots-root", str(bots), "--forget-fact", "   ", "--orca-cmd", str(stub), "--json"],
        ["--apply", "--bot", "alpha", "--bots-root", str(bots), "--orca-cmd", "   ", "--json"],
    ]


def setup_dry_run_bots(bots):
    """Create ok, warn, urgent, and cliff bot fixtures under bots."""
    make_bot(bots, "ok-bot", memory_lines=["- Rule %d" % i for i in range(60)])
    make_bot(bots, "warn-bot", memory_lines=["- Rule %d" % i for i in range(61)])
    make_bot(bots, "urgent-bot", memory_lines=["- Rule %d" % i for i in range(151)])
    cliff_lines = [
        "- Current Home Chat handover: memory/HANDOFF.md",
        "- 2026-12-01 Home Chat handover: memory/handoff-2026-12-01-101010.md · from: home-chat",
        "- 2026-12-02 Handover: memory/handoff.md",
        "- Rule: archive memory/handoff-*.md to memory/archive/",
        "- 2026-12-03 Merged PR #42 at abc1234 via worker-12",
        "- 2026-12-03 Dispatched task_feeb1234 in ctx_6b372488",
        "- Rule: send worker_done when finished",
    ] + ["- Padding %d" % i for i in range(193)]
    cliff = make_bot(bots, "cliff-bot", bot_name="Cliff Display", memory_lines=cliff_lines)
    write_dated_file(cliff / "memory" / "HANDOFF.md", "# Canonical\n", 1700000000)
    write_dated_file(cliff / "memory" / "handoff-2026-12-01.md", "# Old\n", 1700000100)
    write_dated_file(cliff / "memory" / "archive" / "handoff-2026-11-30.md", "# Archived\n", 1700000050)
