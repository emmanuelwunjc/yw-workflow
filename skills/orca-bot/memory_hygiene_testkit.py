#!/usr/bin/env python3
"""Shared temp-home and stub-orca helpers for test_memory_hygiene.py."""
import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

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
args = sys.argv[1:]
fact = ""
if "--fact" in args:
    fact = args[args.index("--fact") + 1]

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


def run_cli(args, env_extra=None):
    """Run memory_hygiene.py with the active Python interpreter."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
    }
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        env=env, capture_output=True, text=True,
    )


def read_stub_calls(log):
    """Return list of argv lists recorded by the stub orca CLI."""
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]
