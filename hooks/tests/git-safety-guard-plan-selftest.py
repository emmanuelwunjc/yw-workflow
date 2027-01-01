#!/usr/bin/env python3
"""The plan of git-safety-guard.sh judges each text that it is given."""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOOKS))
import git_push_rule  # noqa: E402
import git_safety_plan  # noqa: E402

FAILED = []


def check(label, got, want):
    if got != want:
        FAILED.append(f"{label}: got {got!r}, want {want!r}")


def denied(command, cwd):
    return git_safety_plan.plan(command, cwd)["action"] == "deny"


def stubbed(stub, command, cwd):
    real, git_safety_plan.forms = git_safety_plan.forms, stub
    try:
        return denied(command, cwd)
    finally:
        git_safety_plan.forms = real


with tempfile.TemporaryDirectory() as folder:
    repo = str(Path(folder, "r"))
    for args in (["init", "-q", "-b", "feat/x", repo],
                 ["-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "i"],
                 ["-C", repo, "config", "remote.origin.url", "https://example.invalid/a/b.git"],
                 ["init", "-q", "-b", "other", str(Path(folder, "o"))]):
        subprocess.run(["git", *args], check=True, capture_output=True)
    other = str(Path(folder, "o"))

    check("a form that is written plainly", git_safety_plan.forms("echo `date` $x"), ["echo $(date\n) $x"])
    check("no other form", git_safety_plan.forms("git status"), [])
    check("a form is judged", stubbed(lambda text: ["git push origin main"], "git status", repo), True)
    check("a form of a nested text is judged",
          stubbed(lambda text: ["git push origin main"] if text == "git status" else [], "bash -c 'git status'", repo), True)
    check("a branch that only one form moves to is not known",
          stubbed(lambda text: ["git checkout -q -b main"] if text == "git status" else [],
                  "bash -c 'git status'; git push", repo), True)

    real, git_safety_plan.forms = git_safety_plan.forms, lambda text: [f"cd {other} && eval ls; git log"] if text == "git status" else []
    got = git_safety_plan.judge("git status", repo, {"action": "fallback", "commands": [], "fallback_dirs": []})
    git_safety_plan.forms = real
    check("the start folder stays checked", repo in got["fallback_dirs"], True)

    for fault in ("raise SystemExit(0)\n", "raise SystemExit(1)\n", "(\n", None):
        copy = Path(folder, "hooks")
        shutil.rmtree(copy, ignore_errors=True)
        shutil.copytree(HOOKS, copy, ignore=shutil.ignore_patterns("tests", "__pycache__"))
        if fault is None:
            (copy / "git_safety_plan.py").unlink()
        else:
            (copy / "git_safety_plan.py").write_text(fault, encoding="utf-8")
        for command, want in (('git commit -m "$x"', True), ("git status $x", False)):
            event = json.dumps({"tool_name": "Bash", "cwd": repo, "tool_input": {"command": command}})
            done = subprocess.run(["bash", str(copy / "git-safety-guard.sh")], input=event, capture_output=True, text=True)
            check(f"second plan {fault!r}: {command}", '"deny"' in done.stdout, want)
    slow = ("import sys, time; sys.path.insert(0, sys.argv[1]); import git_safety_plan as p; p._LIMIT = 0.2; "
            "p.plan = lambda *a: time.sleep(5); p.main()")
    event = json.dumps({"tool_input": {"command": "git status $x"}, "cwd": repo})
    done = subprocess.run([sys.executable, "-c", slow, str(HOOKS)], input=event, capture_output=True, text=True, timeout=4)
    check("a plan past the time limit is a refusal", '"action": "deny"' in done.stdout, True)
    check("status", denied("git status", repo), False)
    check("commit", denied("git commit -m 'one two'", repo), False)
    check("push", denied("git push origin main", repo), True)
    check("push of a quoted name", denied("git push origin 'main'", repo), True)

print("\n".join(FAILED) or "PASS: git-safety-guard plan")
sys.exit(1 if FAILED else 0)
