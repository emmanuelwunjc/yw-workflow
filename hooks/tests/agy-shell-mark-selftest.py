#!/usr/bin/env python3
"""Self-test for the shell mark that agy/yw_shell.py adds to a guard payload."""
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agy"))
from yw_shell import decided  # noqa: E402

ECHO = [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"]


def main():
    failures = 0

    def check(name, got, want):
        nonlocal failures
        if got != want:
            failures += 1
            print(f"FAIL {name}: want={want!r} got={got!r}")

    def sent(payload, **kw):
        return json.loads(decided(ECHO, payload, **kw).stdout)

    bash = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    marked = dict(bash, command_shell="powershell")
    given = json.loads(json.dumps(bash))
    check("Windows marks a Bash payload", sent(given, windows=True), marked)
    check("the dictionary of the caller stays as it was", given, bash)
    check("no mark outside Windows", sent(bash, windows=False), bash)
    for label, payload in (("another tool", {"tool_name": "Write", "tool_input": {}}),
                           ("no tool name", {"tool_input": {}})):
        check(f"no mark for {label}", sent(payload, windows=True), payload)
    check("the default follows the computer", sent(bash), marked if os.name == "nt" else bash)

    print("agy-shell-mark: all checks pass" if not failures
          else f"agy-shell-mark: {failures} FAILED")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
