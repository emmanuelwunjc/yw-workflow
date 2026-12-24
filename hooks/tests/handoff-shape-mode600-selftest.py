#!/usr/bin/env python3
"""Regression tests for mode-600 docs/ read failures in handoff_shape.py."""

import json
import os
import pathlib
import subprocess
import sys
import tempfile

HOOKS = pathlib.Path(__file__).resolve().parent.parent
HOOK = str(HOOKS / "handoff-freshness.py")
SKILL = HOOKS.parent / "skills" / "handoff" / "SKILL.md"
sys.path.insert(0, str(HOOKS))
from handoff_shape import FENCED  # noqa: E402


def git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd, check=True, capture_output=True,
    )


def stop_text(got):
    try:
        out = json.loads(got.stdout)["hookSpecificOutput"]
    except Exception:
        return ""
    if out.get("hookEventName") != "Stop" or got.returncode != 0:
        return ""
    return out.get("additionalContext", "")


def run_hook(cwd):
    env = {k: v for k, v in os.environ.items() if k != "SKIP_HANDOFF_CHECK"}
    with tempfile.TemporaryDirectory() as home:
        env["HOME"] = env["USERPROFILE"] = home
        return subprocess.run(
            [sys.executable, HOOK],
            input="{}",
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
        )


def check_mode600(label, content, forbid):
    with tempfile.TemporaryDirectory() as tmp:
        git(tmp, "init", "-q")
        docs = pathlib.Path(tmp, "docs")
        docs.mkdir()
        handoff = docs / "HANDOFF.md"
        handoff.write_text(content)
        git(tmp, "add", "docs/HANDOFF.md")
        docs.chmod(0o600)
        try:
            got = run_hook(tmp)
        finally:
            docs.chmod(0o755)
        err = stop_text(got)
        want = [f"cannot read docs/HANDOFF.md at {os.path.realpath(handoff)}"]
        missing = [w for w in want if w not in err]
        present = [f for f in forbid if f in err]
        if got.returncode != 0 or missing or present:
            print(
                f"FAIL {label}: exit={got.returncode} missing={missing} "
                f"unwanted={present}\n{err}\n{got.stderr}"
            )
            return 1
    return 0


def check_absent(label, create_docs_file=False):
    with tempfile.TemporaryDirectory() as tmp:
        git(tmp, "init", "-q")
        if create_docs_file:
            pathlib.Path(tmp, "docs").write_text("x\n")
            git(tmp, "add", "docs")
        got = run_hook(tmp)
        if got.returncode != 0 or got.stdout or got.stderr:
            print(
                f"FAIL {label}: exit={got.returncode} "
                f"stdout={got.stdout!r} stderr={got.stderr!r}"
            )
            return 1
    return 0


def main():
    good = FENCED.search(SKILL.read_text()).group(1) + "\n"
    failures = 0
    if os.geteuid() != 0:
        failures += check_mode600("mode-600 docs with valid handoff", good, [])
        failures += check_mode600(
            "mode-600 docs with invalid handoff",
            "# Handoff\n\nJust notes.\n",
            ["has no `## Start here` line"],
        )
    failures += check_absent("missing docs directory", create_docs_file=False)
    failures += check_absent("docs as regular file", create_docs_file=True)
    print("handoff-shape-mode600: all checks pass" if not failures
          else f"handoff-shape-mode600: {failures} FAILED")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
