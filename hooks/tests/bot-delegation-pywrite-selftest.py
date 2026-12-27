#!/usr/bin/env python3
"""Self-test: the inline Python check of bot-delegation-guard.

A program that only edits text in memory is a repo read. A program that the
guard cannot show to be text only is a repo write.
"""
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from bot_delegation_rules import bot_home, classify_tool_call  # noqa: E402
from bot_delegation_testkit import EnvFixture  # noqa: E402

READ, WRITE = "repo_read", "deny_write"
SOURCE = "cd ~/code/demo-repo && git show HEAD:a.txt | "
TEXT_EDIT = 'import sys; print(len(sys.stdin.read().replace("a", "b")))'
PLAIN = 'print("".replace("a", "b"))'


def command(code, flags="-c", tail=""):
    return f"{SOURCE}python3 {flags} '{code}'{tail}"


# (label, command, wanted verdict)
CASES = [
    ("text edit in memory", command(TEXT_EDIT), READ),
    ("text edit in memory, -I -c", command(TEXT_EDIT, flags="-I -c"), READ),
    ("file move with os", command('import os; os.replace("a", "b")'), WRITE),
    ("file move with pathlib", command('from pathlib import Path; Path("a").replace("b")'), WRITE),
    ("file move with shutil", command('import shutil; shutil.move("a", "b"); ' + PLAIN), WRITE),
    ("alias import", command('import os as o; o.replace("a", "b")'), WRITE),
    ("method name in a string", command('print(".replace(")'), WRITE),
    ("dollar sign in the program", command('print("$".replace("a", "b"))'), WRITE),
    ("coding comment", command("# coding: utf-8\n" + PLAIN), WRITE),
    ("name with a leading underscore", command("_x = 1; " + PLAIN), WRITE),
    ("continued line, LF", command("x = 1 + \\\n2; " + PLAIN), WRITE),
    ("continued line, CRLF", command("x = 1 + \\\r\n2; " + PLAIN), WRITE),
    ("stderr redirect after the program", command(TEXT_EDIT, tail=" 2>/dev/null"), WRITE),
]


def check_verdicts(fx):
    failures = []
    with fx.environ():  # direct classifier calls read HOME from os.environ
        bot = bot_home(str(fx.bot))
        for label, cmd, wanted in CASES:
            got = classify_tool_call("Bash", {"command": cmd}, bot, str(fx.bot))[0]
            if got != wanted:
                failures.append(f"{label}: wanted {wanted}, got {got}")
    return failures


def check_read_limit(fx):
    """A permitted text edit counts against the repo read limit of 2."""
    event = {
        "session_id": "limit", "cwd": str(fx.bot),
        "tool_name": "Bash", "tool_input": {"command": command(TEXT_EDIT)},
    }
    results = [fx.run_guard(event) for _ in range(3)]
    if [denied for denied, _ in results] != [False, False, True] or "Rule 2" not in results[2][1]:
        return [f"read limit: wanted two passes and a Rule 2 refusal, got {results}"]
    return []


def main():
    with tempfile.TemporaryDirectory() as tmp:
        fx = EnvFixture(tmp)
        failures = check_verdicts(fx) + check_read_limit(fx)
    total = len(CASES) + 1
    for failure in failures:
        print(f"FAIL {failure}")
    if failures:
        print(f"bot-delegation-pywrite-selftest: {len(failures)} of {total} checks failed")
        return 1
    print(f"bot-delegation-pywrite-selftest: all {total} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
