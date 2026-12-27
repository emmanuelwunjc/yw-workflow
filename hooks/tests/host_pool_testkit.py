#!/usr/bin/env python3
"""Fake orca and a runner of start_worker.py for host-pool-selftest.py. Offline. remote-a, -b and -c are invented.

Files in the fix folder drive each computer <h>: ws-<h>.json (its workspaces), silent-<h> (does not answer),
silent-once-<h> (does not answer one time), truncated-<h> (a list that cannot be trusted), exit-<h> (the exit
code of the start there), sleep-<h> (the start there takes long), late-<h> (workspaces that a failed start
leaves there), host-<h>.json (the host block of `orca diagnostics memory`, over a load and memory of 0, or null for
no block) and no-reading-<h> (that call fails)."""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import fork_run
import stdin_fault

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "space-cleanup"
REAL, OWNER, STARTED = subprocess.run, os.getpid(), set()
PYCACHE = tempfile.mkdtemp()
atexit.register(shutil.rmtree, PYCACHE, True)  # a fork ends with os._exit, so only the test process does this
FORK = fork_run.forker(PYCACHE)
OPTIONS = {"input", "capture_output", "text", "encoding", "errors", "cwd", "env", "timeout"}


def warm():
    """Import the scripts that most tests start once, so each fork inherits their standard modules."""
    path, prefix = list(sys.path), sys.pycache_prefix
    sys.path.insert(0, str(SKILL))  # start_worker.py imports the scripts beside it
    try:
        stdin_fault.warm([str(SKILL / "start_worker.py"), str(ROOT / "hooks" / "model-rule.py"),
                          str(ROOT / "hooks" / "loop1-plan-guard.py")], PYCACHE)
    finally:
        sys.path[:], sys.pycache_prefix = path, prefix


if hasattr(os, "fork"):
    warm()

ORCA = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
fix, args = Path(os.environ["FIX"]), sys.argv[1:]
env = args[args.index("--environment") + 1] if "--environment" in args else "local"
with (fix / "calls").open("a") as f:
    f.write(" ".join(args) + "\n")
if (fix / f"silent-once-{env}").exists():
    (fix / f"silent-once-{env}").unlink()
    sys.exit("no answer")
if (fix / f"silent-{env}").exists():
    sys.exit("no answer")
if args[:2] == ["diagnostics", "memory"]:
    if (fix / f"no-reading-{env}").exists():
        sys.exit("no reading")
    path, idle = fix / f"host-{env}.json", {"cpuCoreCount": 8, "loadAverage1m": 0, "memoryUsagePercent": 0}
    own = json.loads(path.read_text()) if path.exists() else {}
    print(json.dumps({"ok": True, "result": {} if own is None else {"host": {**idle, **own}}}))
    sys.exit()
rows = fix / f"ws-{env}.json"
result = {"worktrees": json.loads(rows.read_text()) if rows.exists() else [],
          "truncated": (fix / f"truncated-{env}").exists()} if args[:2] == ["worktree", "ps"] else {}
print(json.dumps({"ok": True, "result": result}))
'''

# The start command of one computer. Its last argument is the computer name, or "mac".
START = r'''import os, shutil, sys, time
from pathlib import Path
fix, me = Path(os.environ["FIX"]), sys.argv[-1]
with (fix / "started").open("a") as f:
    f.write(me + " ")
(fix / f"env-{me}").write_text(os.environ.get("YW_REMOTE_FAILED", "unset"))
if (fix / f"late-{me}").exists():
    shutil.copy(fix / f"late-{me}", fix / f"ws-{me}.json")
for name, path in (("silent", f"then-silent-{me}"), ("truncated", f"then-truncated-{me}")):
    if (fix / path).exists():
        (fix / f"{name}-{(fix / path).read_text()}").write_text("")
if (fix / f"sleep-{me}").exists():
    time.sleep(30)
code = fix / f"exit-{me}"
sys.exit(int(code.read_text()) if code.exists() else 0)
'''


def run_forked(cmd, **kw):
    """`subprocess.run` that forks a captured Python script, and in it each script and fake tool that it captures.

    The first start of each script is a real one. Any other command is always a real one, and so is a call with an
    option that fork_run.py does not copy, e.g. `stdout`. A process with a second thread, or with no `os.fork`,
    makes real starts only."""
    if kw.pop("check", False):  # before STARTED, so the call below still sees a first start
        out = run_forked(cmd, **kw)
        out.args = cmd  # the error names the command of the caller
        out.check_returncode()
        return out
    if not hasattr(os, "fork") or threading.active_count() > 1:
        return REAL(cmd, **kw)
    path = (kw.get("env") or os.environ).get("PATH")
    fake = shutil.which(f"{cmd[0]}.py", path=path)  # <tool>.py is a link to the fake <tool>
    full = [sys.executable, fake, *cmd[1:]] if fake else cmd
    script = str(full[1]) if len(full) > 1 else ""  # e.g. ["vm_stat"] has one word
    first = os.getpid() == OWNER and script not in STARTED
    STARTED.add(script)
    if first or full[0] != sys.executable or not script.endswith(".py") or not kw.get("capture_output") or set(kw) - OPTIONS:
        return REAL(cmd, **kw)
    if kw.get("encoding"):
        kw["text"] = True
    before, subprocess.run = subprocess.run, run_forked  # the child inherits it
    try:
        return FORK(full, **kw)
    finally:
        subprocess.run = before


def command(host, *flags):
    """A start command for `host`: ... --on <host>, and the host name again as the last argument."""
    return [sys.executable, "-c", START, *flags] + (["--on", host, host] if host != "mac" else ["mac"])


def agents(n, state="working"):
    return [{"path": f"/w/{i}", "hostId": "local", "agents": [{"state": state}]} for i in range(n)]


def late_worker(ticket=42):
    return [{"path": "/w/late", "hostId": "local", "linkedIssue": {"number": ticket}, "agents": [{"state": "working"}]}]


@unittest.skipIf(os.name == "nt", "space-cleanup is for macOS and Linux")
class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.fix, bin_ = self.root / "fix", self.root / "bin"
        for folder in (self.fix, bin_, self.root / "state"):
            folder.mkdir()
        (bin_ / "orca").write_text(ORCA)
        (bin_ / "orca").chmod(0o755)
        (bin_ / "orca.py").symlink_to("orca")  # run_forked reads this name
        self.cfg = json.loads((SKILL / "config.json").read_text())
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("ORCA_", "YW_"))}
        self.env.update(PATH=f"{bin_}:{os.environ['PATH']}", FIX=str(self.fix),
                        HOME=str(self.root), USERPROFILE=str(self.root), SPACE_CLEANUP_CONFIG=str(self.root / "config.json"),
                        PYTHONPYCACHEPREFIX=PYCACHE)  # a real start writes no __pycache__ into the checkout
        self.settings(state_dir=str(self.root / "state"), queue_load_per_core=0, kill_grace_seconds=0.1)

    def settings(self, **values):
        self.cfg.update(values)
        (self.root / "config.json").write_text(json.dumps(self.cfg))

    def pool(self, *hosts, **values):
        """config.local.json: remote_hosts from names or whole entries."""
        entries = [{"name": h} if isinstance(h, str) else h for h in hosts]
        (self.root / "state" / "config.local.json").write_text(json.dumps({"remote_hosts": entries, **values}))

    def fix_file(self, name, value=""):
        (self.fix / name).write_text(value if isinstance(value, str) else json.dumps(value))

    def calls(self, text):
        path = self.fix / "calls"
        return [c for c in path.read_text().splitlines() if text in c] if path.exists() else []

    def ledger(self):
        path = self.root / "state" / "ledger.tsv"
        return path.read_text() if path.exists() else ""

    def yw_remote_failed(self):
        return (self.fix / "env-mac").read_text()

    def run_worker(self, *args):
        """(exit code, the computers that got a start, the output)."""
        for path in (self.fix / "started", self.fix / "calls"):
            path.unlink(missing_ok=True)
        out = run_forked([sys.executable, str(SKILL / "start_worker.py"), *args], env=self.env,
                         capture_output=True, text=True, timeout=120, cwd=self.root)
        started = self.fix / "started"
        return out.returncode, started.read_text().split() if started.exists() else [], out.stdout + out.stderr

    def single(self, host, *flags):
        return self.run_worker("--heavy", *flags, "--remote", *command(host), "--local", *command("mac"))

    def repeated(self, *hosts, flags=()):
        remotes = [a for h in hosts for a in ("--remote", *command(h))]
        return self.run_worker("--heavy", *flags, *remotes, "--local", *command("mac"))

    def template(self, *flags, extra=("--on", "{host}", "{host}")):
        return self.run_worker("--heavy", *flags, "--remote-template", sys.executable, "-c", START, *extra,
                               "--local", *command("mac"))
