#!/usr/bin/env python3
"""tools/python_floor.py keeps each tracked Python file at the version README.md names (#1191).

Each case is a small git repo with invented files. The last case is this repo.

Usage: python3 hooks/tests/python-floor-selftest.py
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "python_floor.py"
SENTENCE = "The hooks, tools and self-tests need Python %s or later.\n"
FUTURE = "from __future__ import annotations\n"
# form: (refused example, permitted example, words in the refusal)
EXAMPLES = {
    "union": ("def f(a: int | None): pass\n", FUTURE + "def f(a: int | None) -> str | None: pass\n", "X | Y"),
    "newline": ("p.write_text(t, newline='')\n", "p.write_bytes(t.encode())\n", "newline="),
    "cleanup": ("tempfile.TemporaryDirectory(ignore_cleanup_errors=True)\n",
                "tempfile.TemporaryDirectory(prefix='x')\n", "ignore_cleanup_errors="),
    "chdir": ("import contextlib\ncontextlib.chdir('.')\n", "from testkit import chdir\nchdir('.')\n",
              "contextlib.chdir"),
    "backslash": ("x = f\"{a.replace('\\n', '')}\"\n", "x = f\"{a}\\n\"\n", "backslash"),
}
# More spellings of the same forms.
MORE_REFUSED = {
    "returns.py": "def f() -> int | None: pass\n",
    "variable.py": "x: int | None = None\n",
    "imported.py": "from contextlib import chdir\n",
    "script-with-no-suffix": "#!/usr/bin/env python3\np.write_text(t, newline='')\n",
}
FAILED = []
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
ENV.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")


def check(label, ok, detail=""):
    print("ok  " if ok else "FAIL", label)
    if not ok:
        FAILED.append(label)
        print("     %a" % (detail,))


def floor(*args):
    """(exit code, output) of one run of the check."""
    done = subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True,
                          text=True, encoding="utf-8", env=ENV, timeout=120)
    return done.returncode, done.stdout + done.stderr


def repo(folder, files, readme=SENTENCE % "3.9"):
    folder.mkdir()
    for name, text in dict(files, **{"README.md": readme}).items():
        (folder / name).write_text(text, encoding="utf-8")
    for args in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, env=ENV)
    return folder


def main():
    with tempfile.TemporaryDirectory(prefix="python-floor-") as raw:
        tmp = Path(raw)
        refused = dict({form + ".py": bad for form, (bad, _, _) in EXAMPLES.items()}, **MORE_REFUSED)
        code, out = floor(repo(tmp / "refused", refused))
        check("the check fails on the refused examples", code == 1, (code, out))
        for form, (_, _, words) in EXAMPLES.items():
            lines = [line for line in out.splitlines() if line.startswith(form + ".py:")]
            # A Python below 3.12 cannot parse the backslash example, and says so.
            said = words in "".join(lines) or form == "backslash" and sys.version_info < (3, 12)
            check("refused: %s" % form, bool(lines) and said, out)
        for name in MORE_REFUSED:
            check("refused: %s" % name, name + ":" in out, out)

        permitted = {form + ".py": good for form, (_, good, _) in EXAMPLES.items()}
        code, out = floor(repo(tmp / "permitted", permitted))
        check("the check permits each permitted example", code == 0, (code, out))

        later = {"newline.py": EXAMPLES["newline"][0], "chdir.py": EXAMPLES["chdir"][0]}
        code, out = floor(repo(tmp / "later", later, SENTENCE % "3.10"))
        check("the version comes from README.md", code == 1 and "chdir.py:" in out and "newline.py:" not in out,
              (code, out))

        code, out = floor(repo(tmp / "silent", {}, "# A README with no version\n"))
        check("the check fails when README.md has no version sentence",
              code == 1 and "README.md" in out, (code, out))

    code, out = floor()
    check("each tracked Python file of this repo passes", code == 0, out)
    print("%d FAILED" % len(FAILED) if FAILED else "ALL PASS")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
