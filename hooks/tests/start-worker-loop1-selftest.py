#!/usr/bin/env python3
"""Self-test of the Loop 1 gate in skills/space-cleanup/start_worker.py (#710).

refused() runs hooks/loop1-plan-guard.py with GH_REPO taken from --repo, and a start with both --ticket and
--repo asks tools/loop1_verdict.py before placement (SKIP_LOOP1_GATE=1 skips it). A shim routes `gh` and
`orca` to fakes on every OS, so there is no network and no real Orca. Test: python3 hooks/tests/start-worker-loop1-selftest.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
START = ROOT / "skills" / "space-cleanup" / "start_worker.py"
REPO, PASS_N, HOLD_N = "o/r", 5, 6
BOT = "yiming-reviewer[bot]"
FAKE_GH = r'''
import json, os, sys
data = json.load(open(os.environ["FAKE_GH_DATA"]))
path = next((a for a in sys.argv[1:] if a.startswith("repos/")), None)
if sys.argv[1:2] != ["api"] or path not in data:
    sys.exit("fake gh: 404 " + " ".join(sys.argv[1:]))
print(json.dumps([data[path]] if "--slurp" in sys.argv else data[path]))
'''
FAKE_ORCA = ('import json, sys; env = sys.argv[sys.argv.index("--environment") + 1] if "--environment" in sys.argv else "local"; '
             'print(json.dumps({"ok": True, "result": {"worktrees": [], "truncated": False, '
             '"hostScope": {"hostIds": [env], "omittedHostIds": []}}}))')
SHIM = r'''
import os, subprocess, sys
_init = subprocess.Popen.__init__
def _patched(self, args, *a, **k):
    if isinstance(args, list) and args[:1] == ["gh"]:
        args = [sys.executable, os.environ["FAKE_GH"]] + args[1:]
    _init(self, args, *a, **k)
subprocess.Popen.__init__ = _patched
'''
TMP = Path(tempfile.mkdtemp(prefix="start-loop1-selftest-"))
(TMP / "fake_gh.py").write_text(FAKE_GH, encoding="utf-8")
(TMP / "fake_orca.py").write_text(FAKE_ORCA, encoding="utf-8")
(TMP / "sitecustomize.py").write_text(SHIM, encoding="utf-8")
(TMP / "bin").mkdir()
EXE, FO = sys.executable, TMP / "fake_orca.py"
(TMP / "bin" / "orca").write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (EXE, FO), encoding="utf-8")
(TMP / "bin" / "orca").chmod(0o755)
(TMP / "bin" / "orca.cmd").write_text('@"%s" "%s" %%*\r\n' % (EXE, FO), encoding="utf-8", newline="")
home = TMP / "home"
home.mkdir()
passed = {"id": 1, "body": "PASS", "user": {"login": BOT}, "created_at": "2026-12-01T10:00:00Z"}
(TMP / "data.json").write_text(json.dumps({
    f"repos/{REPO}/issues/{PASS_N}": {"labels": [], "state": "open"}, f"repos/{REPO}/issues/{PASS_N}/comments": [passed],
    f"repos/{REPO}/issues/{HOLD_N}": {"labels": [], "state": "open"}, f"repos/{REPO}/issues/{HOLD_N}/comments": []}), encoding="utf-8")
ENV = dict(os.environ, FAKE_GH=str(TMP / "fake_gh.py"), FAKE_ORCA=str(TMP / "fake_orca.py"), FAKE_GH_DATA=str(TMP / "data.json"),
           PYTHONPATH=str(TMP), PATH=str(TMP / "bin") + os.pathsep + os.environ["PATH"], PYTHONDONTWRITEBYTECODE="1", HOME=str(home), USERPROFILE=str(home))
ENV.pop("SKIP_LOOP1_GATE", None)
ENV.pop("GH_REPO", None)
FAILS = []


def expect(name, ok, detail=""):
    if not ok:
        FAILS.append(f"{name}: {detail[:300]}")


def py(code, *tail):
    return [sys.executable, "-c", code, *tail]


def start(args, **env_extra):
    """Run start_worker.py. The remote-a command writes a marker, the Mac one writes another."""
    for m in ("remote", "mac"):
        (TMP / m).unlink(missing_ok=True)
    mark = lambda w: f"open({str(TMP / w)!r}, 'w').write('x')"
    cmd = [sys.executable, str(START), *args, "--remote", *py(mark("remote"), "--on", "remote-a"), "--local", *py(mark("mac"))]
    p = subprocess.run(cmd, capture_output=True, text=True, env={**ENV, **env_extra}, cwd=ROOT, timeout=120)
    return p.returncode, [m for m in ("remote", "mac") if (TMP / m).exists()], p.stdout + p.stderr


def git_start(args, branch):
    """The Mac command creates `branch` in a scratch repo, and the remote-a one fails, so the Mac one always runs."""
    repo = TMP / ("scratch-" + branch.replace("/", "_"))
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    cmd = [sys.executable, str(START), *args, "--remote", *py("import sys; sys.exit(1)", "--on", "remote-a"),
           "--local", "git", "-C", str(repo), "checkout", "-b", branch]
    p = subprocess.run(cmd, capture_output=True, text=True, env=ENV, cwd=ROOT, timeout=120)
    made = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", branch], capture_output=True).returncode == 0
    return p.returncode, made, p.stdout + p.stderr


def main():
    code, made, out = git_start(["--repo", REPO], f"feat/{HOLD_N}-fix")
    expect("local branch without a PASS is blocked", code == 2 and not made and "Loop 1" in out, f"{code} {made} {out}")
    code, made, out = git_start(["--repo", REPO], f"feat/{PASS_N}-fix")
    expect("local branch with a PASS is allowed", code == 0 and made, f"{code} {made} {out}")
    code, made, out = git_start(["--repo", REPO], f"review-{HOLD_N}-fix")
    expect("reviewer branch is exempt", code == 0 and made, f"{code} {made} {out}")
    code, started, out = start(["--ticket", str(HOLD_N), "--repo", REPO])
    expect("remote --on start with --ticket and --repo is blocked", code != 0 and not started and "Loop 1" in out, f"{code} {started} {out}")
    code, started, out = start(["--ticket", str(PASS_N), "--repo", REPO])
    expect("a PASS ticket starts", code == 0 and started, f"{code} {started} {out}")
    code, started, out = start(["--ticket", str(HOLD_N), "--repo", REPO], SKIP_LOOP1_GATE="1")
    expect("SKIP_LOOP1_GATE=1 starts", code == 0 and started, f"{code} {started} {out}")
    expect("SKIP_LOOP1_GATE=1 prints a notice", "SKIP_LOOP1_GATE=1" in out, out)
    code, started, out = start(["--ticket", str(HOLD_N)])
    expect("--ticket without --repo skips the direct check", "Loop 1" not in out, f"{code} {started} {out}")


if __name__ == "__main__":
    main()
    print("\n".join("FAIL " + f for f in FAILS) if FAILS else "ok   start-worker-loop1-selftest")
    sys.exit(1 if FAILS else 0)
