#!/usr/bin/env python3
"""Self-tests for the hooks/loop1_diff_lib.py split and re-exports. No network."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
HOOK = ROOT / "hooks" / "loop1-plan-guard.py"
LIB = ROOT / "hooks" / "loop1_diff_lib.py"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import inprocess_hook_testkit as tk  # noqa: E402

sys.dont_write_bytecode = True
TMP = pathlib.Path(os.path.realpath(tempfile.mkdtemp(prefix="loop1-diff-lib-")))
HOME_DIR = TMP / "home"
HOME_DIR.mkdir()
EXPORTED = (
    "_git_diff",
    "_parse_numstat",
    "_parse_copy_pairs",
    "_diff_parts",
    "diff_rows",
    "default_base",
    "_in_git_repo",
    "_local_review_lines",
)
FAILS = []


def base_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GH_", "SKIP_", "HUMAN_", "YW_", "AGY_"))}
    env.update(HOME=str(HOME_DIR), USERPROFILE=str(HOME_DIR), GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
    return env


def check(label, ok, detail=""):
    if not ok:
        FAILS.append("%s%s" % (label, (": " + detail) if detail else ""))


def test_module_and_reexports():
    if not LIB.is_file():
        check("hooks/loop1_diff_lib.py exists", False, "missing %s" % LIB)
        return
    hooks_dir = str(ROOT / "hooks")
    if hooks_dir not in sys.path:
        sys.path.insert(0, hooks_dir)
    import loop1_diff_lib as lib  # noqa: E402

    guard = tk.load("loop1_plan_guard_reexport", HOOK)
    for name in EXPORTED:
        lib_fn = getattr(lib, name, None)
        guard_fn = getattr(guard, name, None)
        check("lib.%s is callable" % name, callable(lib_fn))
        check("guard.%s re-exports lib.%s" % (name, name), guard_fn is lib_fn)
        check("guard.%s.__module__ is loop1_diff_lib" % name,
              getattr(guard_fn, "__module__", None) == "loop1_diff_lib")

    check("_parse_numstat single file", lib._parse_numstat("3\t2\ta.py\0") == [(("a.py",), 5)])
    check("_parse_numstat rename", lib._parse_numstat("1\t1\t\0old.py\0new.py\0") == [(("old.py", "new.py"), 2)])
    check("_parse_copy_pairs copy", lib._parse_copy_pairs("C100\0src.py\0dst.py\0") == [("src.py", "dst.py")])
    check("_in_git_repo outside git is False", lib._in_git_repo(str(TMP)) is False)
    check("default_base outside git falls back to main", lib.default_base(str(TMP)) == "main")


def test_real_subprocess_import():
    payload = json.dumps({"tool_name": "Bash", "cwd": str(TMP), "tool_input": {"command": "echo ok"}})
    res = subprocess.run(
        [sys.executable, str(HOOK)],
        input=payload,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=base_env(),
        cwd=str(TMP),
        timeout=30,
    )
    out = res.stdout + res.stderr
    check("real subprocess exits 0", res.returncode == 0, "got %s: %s" % (res.returncode, out.strip()[-200:]))
    check("real subprocess has no Traceback", "Traceback" not in out, out.strip()[-200:])


if __name__ == "__main__":
    try:
        test_module_and_reexports()
        test_real_subprocess_import()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n".join(["FAIL: %d failures" % len(FAILS)] + FAILS) if FAILS
          else "loop1-diff-lib-selftest: all cases passed")
    sys.exit(1 if FAILS else 0)
