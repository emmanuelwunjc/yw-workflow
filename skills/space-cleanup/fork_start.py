"""Fake tools and quick script starts for test_cleanup.py (POSIX only).

`install_fakes(folder)` writes a fake orca, gh, ps, lsof, sysctl and vm_stat. Files in the folder $FIX drive them.
`run_forked` comes from hooks/tests/host_pool_testkit.py. Here it never forks in a process that started a thread.
"""
import os
import sys
import threading
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[2] / "hooks" / "tests"))
import host_pool_testkit as testkit  # noqa: E402
from host_pool_testkit import run_forked  # noqa: E402, F401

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

FORK, THREADED, START_THREAD = testkit.FORK, set(), threading.Thread.start  # THREADED: pids that started a thread


def install_fakes(folder):
    """Write each fake tool, and a link <tool>.py to it. The link follows a fake that a case replaces."""
    for tool in TOOLS:
        (folder / tool).write_text(FAKE)
        (folder / tool).chmod(0o755)
        (folder / f"{tool}.py").symlink_to(tool)


def start_thread(thread):
    """`Thread.start` that records the process. `active_count()` is 1 while the last thread still ends."""
    THREADED.add(os.getpid())
    START_THREAD(thread)


def fork(cmd, **kw):
    """The fork step of `run_forked`. It is a real start in a process that started a thread, e.g. the pool of
    cleanup.py, because a fork there can wait on a lock without end. An encoding other than utf-8 is one too.
    With the macOS Python 3.9, a forked child can crash, so each call there is a real start."""
    old_mac = sys.platform == "darwin" and sys.version_info < (3, 10)
    if old_mac or os.getpid() in THREADED or kw.get("encoding") not in (None, "utf-8"):
        return testkit.REAL(cmd, **kw)
    out = FORK(cmd, **kw)
    assert "DeprecationWarning" not in str(out.stderr), out.stderr  # e.g. a fork in a process with threads
    return out


threading.Thread.start, testkit.FORK = start_thread, fork  # each fork inherits both
