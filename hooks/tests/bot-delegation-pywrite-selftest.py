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

READ, WRITE, OTHER = "repo_read", "deny_write", "other"
SOURCE = "cd ~/code/demo-repo && git show HEAD:a.txt | "
TEXT_EDIT = 'import sys; print(len(sys.stdin.read().replace("a", "b")))'
PLAIN = 'print("".replace("a", "b"))'


def plain(code):
    return f"cd ~/code/demo-repo && python3 -c '{code}'"


def body(code):
    return f"cd ~/code/demo-repo && python3 - <<'E'\n{code}\nE"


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
    # the parser sees the same call in each form
    ("imported name", plain('from os import replace; replace("a", "b")'), WRITE),
    ("imported name, new name", plain('from os import path, rename as r; r("a", "b")'), WRITE),
    ("imported name, brackets", plain('from shutil import (\n    copyfile,\n)\ncopyfile("a", "b")'), WRITE),
    ("all names", plain('from os import *; rename("a", "b")'), WRITE),
    ("blanks around the dot", plain('import os; os . replace("a", "b")'), WRITE),
    ("module with a new name", plain('import os as o; o.rename("a", "b")'), WRITE),
    ("mode by name", plain('open("a", mode="w").write("x")'), WRITE),
    ("mode by name, first", plain('open(mode="a", file="a").write("x")'), WRITE),
    ("mode after a call", plain('open(str("a"), "w").write("x")'), WRITE),
    ("mode that updates", plain('open("a", "r+").write("x")'), WRITE),
    ("mode of a path", plain('from pathlib import Path; Path("a").open("w").write("x")'), WRITE),
    ("mode in a variable", plain('m = "w"; open("a", m).write("x")'), WRITE),
    ("mode of a path, variable", plain('from pathlib import Path; m = "w"; Path("a").open(m).write("x")'), WRITE),
    ("mode of a path, joined", plain('from pathlib import Path; Path("a").open("w" + "").write("x")'), WRITE),
    ("arguments from a list", plain('args = ("a", "w"); open(*args).write("x")'), WRITE),
    ("arguments by name from a dict", plain('open(**{"file": "a", "mode": "w"}).write("x")'), WRITE),
    ("mode from a dict", plain('open("a", **{"mode": "w"}).write("x")'), WRITE),
    ("open with a new name", plain('from io import open as o; o("a", "w").write("x")'), WRITE),
    ("import name used again, Path", plain('from pathlib import Path; Path = Path("a"); m = "w"; Path.open(m).write("x")'), WRITE),
    ("import name used again, sys", plain('import sys; from pathlib import Path; sys = Path("a"); m = "w"; sys.open(m).write("x")'), WRITE),
    ("import name used again, io", plain('import io; from pathlib import Path; io = Path("a"); m = "w"; io.open(m).write("x")'), WRITE),
    ("import name as an argument", plain('import io; from pathlib import Path; m = "w"; (lambda io: io.open(m).write("x"))(Path("a"))'), WRITE),
    ("import name in a loop", plain('import io; from pathlib import Path; m = "w"; [io.open(m).write("x") for io in [Path("a")]]'), WRITE),
    ("import name for another module", plain('import pathlib as io; m = "w"; io.Path("a").open(m).write("x")'), WRITE),
    ("import name as a function", body("import io\nfrom pathlib import Path\nm = 'w'\ndef io(): pass\nio.open = Path('a').open\nio.open(m).write('x')"), WRITE),
    ("import name as a class", body("import io\nfrom pathlib import Path\nm = 'w'\nclass io: open = Path('a').open\nio.open(m).write('x')"), WRITE),
    ("import name as an error", body("import io\nfrom pathlib import Path\nm = 'w'\nclass E(Exception): open = Path('a').open\ntry: raise E\nexcept E as io: io.open(m).write('x')"), WRITE),
    ("open in a variable", plain('from pathlib import Path; o = Path("a").open; m = "w"; o(m).write("x")'), WRITE),
    ("import name from a module", plain('import io; from pathlib import Path as io; m = "w"; io("a").open(m).write("x")'), WRITE),
    ("read, other module", plain('import fitz; p = "a"; print(fitz.open(p))'), OTHER),
    ("read, image", plain('from PIL import Image; p = "a"; print(Image.open(p).size)'), OTHER),
    ("read, module with a new name", plain('import io as x; p = "a"; print(x.open(p).read())'), OTHER),
    ("read, module name as a keyword", plain('import io; p = "a"; print(dict(io=1), io.open(p).read())'), OTHER),
    ("read, path in a variable", plain('import io; p = "a"; print(io.open(p).read())'), OTHER),
    ("read, open of a path", plain('from pathlib import Path; print(Path("a").open().read())'), OTHER),
    ("read, no mode", plain('print(open("a").read())'), OTHER),
    ("read, mode by name", plain('print(open("a", mode="rb").read())'), OTHER),
    ("read, import from os", plain('from os import listdir, path; print(listdir("."))'), OTHER),
    ("read, two names in a call", plain('print(open("a").read().split("w"))'), OTHER),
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
