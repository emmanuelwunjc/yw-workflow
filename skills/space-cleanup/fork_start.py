"""Fake tools and quick script starts for test_cleanup.py (POSIX only).

`install_fakes(folder)` writes a fake orca, gh, ps, lsof, sysctl and vm_stat. Files in the folder $FIX drive them.
`run_forked` is `subprocess.run`, but it forks this warm Python for a script that already had one real start.
"""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[2] / "hooks" / "tests"))
import fork_run  # noqa: E402

FAKE = r'''#!/usr/bin/env python3
import json, os, subprocess, sys
from pathlib import Path
fix, name, args = Path(os.environ["FIX"]), Path(sys.argv[0]).stem, sys.argv[1:]
def load(f, other):
    p = fix / f
    return json.loads(p.read_text()) if p.exists() else other
if name == "orca":
    args = [a for a in args if a != "--json"]
    key = " ".join(args[:2])
    with (fix / "calls").open("a") as f:
        f.write(" ".join(args) + "\n")
    if key in load("fail.json", []):
        sys.exit(1)
    env = next((args[i + 1] for i, a in enumerate(args) if a == "--environment" and i + 1 < len(args)), "local")
    result = {"worktree ps": {"worktrees": load(f"ws-{env}.json" if (fix / f"ws-{env}.json").exists() else "ws.json", []), "truncated": load("truncated.json", False), "hostScope": {"hostIds": [env], "omittedHostIds": []}},
              "terminal list": {"terminals": load("terms.json", []), "truncated": False},
              "automations list": {"automations": load("auto.json", [])}}.get(key, {})
    print(json.dumps({"ok": True, "result": result}))
elif name == "gh":  # `gh api` is Loop 1: a PASS from the Reviewer app, unless verdict.json says otherwise
    print(json.dumps(load("prs.json", []) if args[:1] != ["api"] else load("verdict.json", [[{"id": 1, "body": "PASS", "user": {"login": "yiming-reviewer[bot]"}, "created_at": "2026-01-01T00:00:00Z"}]]) if args[1].endswith("/comments") else {"labels": [], "state": "open"}))
elif name == "ps":
    procs = load("procs.json", {})
    ls = lambda p: p.get("lstart", "Mon Jan  1 00:00:00 2024")
    if args[:1] == ["-axo"]:
        for pid, p in procs.items():
            print(*((pid, p["ppid"], p.get("tty", "??"), p.get("etime", "10:00:00"), ls(p), p["name"]) if "comm=" in args[1] else (pid, p.get("command", p["name"]))))
    elif args[:1] == ["eww"]:
        print(procs.get(args[-1], {}).get("env", ""))
    elif args[:1] == ["-o"] and args[-1] in procs:
        r = subprocess.run(["/bin/ps", "-o", "stat=", "-p", args[-1]], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip(): print(r.stdout.split()[0], ls(procs[args[-1]]), procs[args[-1]]["name"])
    else: os.execv("/bin/ps", ["ps", *args])
elif name == "lsof" and "-iTCP" in args:
    if (fix / "lsof_fail").exists():
        sys.exit(1)
    for pid, addresses in load("ports.json", {}).items():
        print("\n".join(["p" + pid] + ["f1\nn" + a for a in addresses]))
elif name == "lsof":
    p = load("procs.json", {}).get(args[2], {})
    print("p" + args[2] + "\nn" + p.get("cwd", "/nowhere"))
elif name == "sysctl":
    print(load("swap.json", "total = 100.00M  used = 1.00M") if args[-1] == "vm.swapusage" else 1000000)
elif name == "vm_stat":
    print("(page size of 10 bytes)\nPages occupied by compressor: 1.")
'''

TOOLS = ("orca", "gh", "ps", "lsof", "sysctl", "vm_stat")

REAL, OWNER, STARTED = subprocess.run, os.getpid(), set()
PYCACHE = tempfile.mkdtemp()
atexit.register(shutil.rmtree, PYCACHE, True)  # a fork ends with os._exit, so only the test process does this
FORK = fork_run.forker(PYCACHE)
THREADED, START_THREAD = set(), threading.Thread.start  # the pids of the processes that started a thread
OPTIONS = {"input", "capture_output", "text", "encoding", "errors", "cwd", "env", "timeout"}  # what FORK can copy


def start_thread(thread):
    """`Thread.start` that records the process. `active_count()` is 1 while the last thread still ends."""
    THREADED.add(os.getpid())
    START_THREAD(thread)


threading.Thread.start = start_thread  # each fork inherits it


def install_fakes(folder):
    """Write each fake tool, and a link <tool>.py to it. The link follows a fake that a case replaces."""
    for tool in TOOLS:
        (folder / tool).write_text(FAKE)
        (folder / tool).chmod(0o755)
        (folder / f"{tool}.py").symlink_to(tool)


def run_forked(cmd, **kw):
    """`subprocess.run` that forks a captured Python script, and in it each script and fake tool that it captures.

    The first start of each script is a real one. Any other command is always a real one. So is each start in a
    process that started a thread, e.g. the pool of cleanup.py: a fork there can wait on a lock without end."""
    path = (kw.get("env") or os.environ).get("PATH")
    fake = shutil.which(f"{cmd[0]}.py", path=path)  # <tool>.py is a link to the fake <tool>
    full = [sys.executable, fake, *cmd[1:]] if fake else cmd
    script = str(full[1]) if len(full) > 1 else ""  # e.g. ["vm_stat"] has one word
    first = os.getpid() == OWNER and script not in STARTED
    STARTED.add(script)
    copied = kw.get("capture_output") and not set(kw) - OPTIONS and kw.get("encoding") in (None, "utf-8")
    if first or os.getpid() in THREADED or full[0] != sys.executable or not script.endswith(".py") or not copied:
        return REAL(cmd, **kw)
    before, subprocess.run = subprocess.run, run_forked  # the child inherits it
    try:
        out = FORK(full, **kw)
        assert "DeprecationWarning" not in str(out.stderr), out.stderr  # e.g. a fork in a process with threads
        return out
    finally:
        subprocess.run = before
