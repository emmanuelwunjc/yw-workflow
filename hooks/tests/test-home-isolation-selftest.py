#!/usr/bin/env python3
"""A test line that sets HOME must set USERPROFILE too (#617).

Python on Windows finds the home folder through USERPROFILE, so a test that
sets only HOME reaches the real folder. Exit 1, one line per fault. This file
skips itself, because its samples hold the pattern.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEST = re.compile(r"selftest|testkit|(^|/)tests/|(^|/)test[_-]|_cases|_checks|_harness|test_lib")
STRING_OR_COMMENT = re.compile(r"""("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(?<!\S)#.*""")


def setter(name):
    """A pattern for a line that sets `name`. A line that only reads it does not match."""
    item = r"[\w.]+(?:\[[^\]]*\])?"
    return re.compile(
        rf"(?<![A-Za-z0-9_$]){name}=(?!=)"  # shell assignment or keyword argument
        rf"""|["']{name}["']\s*:"""  # dict entry
        rf"""|(?:^|[;:]|=(?=\s))\s*(?:{item}\s*,\s*)*[\w.]+\[["']{name}["']\](?:\s*,\s*{item})*\s*=(?!=)""")


HOME, PROFILE = setter("HOME"), setter("USERPROFILE")


def faults(text):
    """Line numbers that set HOME and do not set USERPROFILE. Comments do not count."""
    bad = []
    for number, line in enumerate(text.split("\n"), 1):
        code = STRING_OR_COMMENT.sub(lambda m: m.group(1) or "", line)
        if HOME.search(code) and not PROFILE.search(code):
            bad.append(number)
    return bad


SAMPLES_BAD = (
    'env["HOME"] = tmp',
    'env = dict(os.environ, HOME=str(home))',
    'env = {"HOME": tmp, **extra}',
    'os.environ["HOME"], os.environ["X"] = str(home), x',
    'export HOME="$T/u"',
    'HOME="$T/u" python3 guard.py',
    'env["HOME"] = tmp  # USERPROFILE="also"',
)
SAMPLES_GOOD = (
    'env["HOME"] = env["USERPROFILE"] = tmp',
    'os.environ["HOME"] = os.environ["USERPROFILE"] = tmp',
    'env = dict(os.environ, HOME=tmp, USERPROFILE=tmp)',
    'env = {"HOME": tmp, "USERPROFILE": tmp}',
    'os.environ["HOME"], os.environ["USERPROFILE"] = a, a',
    'export HOME="$T/u" USERPROFILE="$T/u"',
    'run(input=json.dumps({"cwd": env["HOME"]}), text=True, env=env)',
    'if os.environ["HOME"] == tmp:',
    'export BOT_HOME="$T/home"',
    '# HOME=/nowhere',
)


def main():
    wrong = [s for s in SAMPLES_BAD if not faults(s)] + [s for s in SAMPLES_GOOD if faults(s)]
    for sample in wrong:
        print(f"the check judges this sample wrongly: {sample}")
    listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "*.py", "*.sh"],
                            capture_output=True, text=True, check=True).stdout.splitlines()
    me = Path(__file__).resolve()
    found = 0
    for name in filter(TEST.search, listed):
        if (ROOT / name).resolve() == me:
            continue
        for number in faults((ROOT / name).read_text(encoding="utf-8", errors="replace")):
            print(f"{name}:{number}: sets HOME and not USERPROFILE")
            found += 1
    print(f"{found} fault(s)")
    return 1 if wrong or found else 0


if __name__ == "__main__":
    sys.exit(main())
