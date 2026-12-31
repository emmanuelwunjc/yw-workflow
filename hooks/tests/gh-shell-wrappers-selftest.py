#!/usr/bin/env python3
"""The three guards that share gh_shell_lib read `command`, `exec`, a shell `-c` call and `eval` (#1090)."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import inprocess_hook_testkit as tk  # noqa: E402

loop1 = tk.load("loop1_selftest", TESTS / "loop1-plan-guard-selftest.py")
TEMPLATE_GUARDS = [(tk.load(name.replace("-", "_"), TESTS.parent / (name + ".py")), sub)
                   for name, sub in (("issue-template-guard", "issue"), ("pr-template-guard", "pr"))]
ENV = {"YW_ISSUE_TEMPLATE_NO_REMOTE": "1", "YW_PR_TEMPLATE_NO_REMOTE": "1"}

RUNS = (
    "command -p {}", "command -- {}", "exec -c {}", "exec -l {}", "exec -a name {}", "exec -- {}",
    "bash -c -- '{}'", "bash -e -c '{}'", "bash -ce '{}'", "bash +e -c '{}'", "bash -o pipefail -c '{}'",
    "bash -O extglob -c '{}'", "bash --rcfile file -c '{}'", "bash --init-file file -c '{}'",
    "eval '{}'", "eval -- '{}'",
)
DOES_NOT_RUN = ("command -v {}", "command -V {}", "bash script.sh -c '{}'")


def main():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        home = {"HOME": repo, "USERPROFILE": repo}
        for forms, blocked in ((RUNS, True), (DOES_NOT_RUN, False)):
            for form in forms:
                for guard, sub in TEMPLATE_GUARDS:
                    cmd = form.format(f"gh {sub} create -t t -b bad")
                    payload = json.dumps({"tool_name": "Bash", "cwd": repo, "tool_input": {"command": cmd}})
                    got = tk.call(guard.main, stdin=payload, env=dict(ENV, **home), cwd=repo)
                    loop1.expect(cmd, got.returncode, 2 if blocked else 0, got.stderr)
                loop1.hook(form, form.format("gh issue develop 6 -R o/r"), 2 if blocked else 0)
    print("\n".join(loop1.FAILS) if loop1.FAILS else "gh-shell-wrappers-selftest: all cases passed")
    return 1 if loop1.FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
