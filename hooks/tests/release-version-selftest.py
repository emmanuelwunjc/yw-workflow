#!/usr/bin/env python3
"""Self-test for tools/release_version.py (#658).

Verifies x.y.zz tag validation and release vs tag-only decisions both in
process and through real subprocess invocations with an isolated environment.

Run: ./hooks/tests/release-version-selftest.py
"""
import importlib.util
import io
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout

ROOT = pathlib.Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "release_version.py"

sys.dont_write_bytecode = True

VALID_TAGS = (
    "v0.0.00",
    "v0.1.00",
    "v3.2.00",
    "v3.10.05",
    "v12.0.99",
)

INVALID_TAGS = (
    "v3.02.00",
    "v03.2.00",
    "v3.2.1",
    "v3.2.001",
    "v3.2.100",
    "3.2.00",
    "V3.2.00",
    "v3.2.00-rc1",
    "v3.2",
    "",
    "v3.2.00\n",
    "v3.2.00 ",
    " v3.2.00",
    "v3.2.ab",
    "v1.0.\u06600",
)

DECIDE_RELEASE_CASES = (
    ("first tag without prev", "v3.2.00", None),
    ("zero tag without prev", "v0.0.00", None),
    ("minor bump from x.y.zz", "v3.2.00", "v3.1.04"),
    ("minor bump after patch 99", "v3.3.00", "v3.2.99"),
    ("minor bump into two digits", "v3.10.00", "v3.9.00"),
    ("major bump resets minor and patch", "v4.0.00", "v3.9.05"),
    ("minor bump from legacy v-prefixed tag", "v1.5.00", "v1.4.0"),
    ("minor bump from legacy bare tag", "v1.5.00", "1.4.0"),
    ("minor bump from legacy 3-digit patch", "v1.5.00", "v1.4.100"),
)

DECIDE_TAG_ONLY_CASES = (
    ("patch bump from 00 to 01", "v3.2.01", "v3.2.00"),
    ("patch bump across 10", "v3.2.10", "v3.2.09"),
    ("patch bump from legacy v-prefixed tag", "v1.4.01", "v1.4.0"),
    ("patch bump from legacy bare tag", "v1.41.24", "1.41.23"),
    ("patch bump from legacy zero tag", "v0.0.01", "0.0.0"),
)

DECIDE_NOT_GREATER_CASES = (
    ("lower patch", "v3.2.00", "v3.2.01"),
    ("equal to legacy single-digit patch", "v1.4.00", "v1.4.0"),
    ("equal x.y.zz tags", "v3.2.00", "v3.2.00"),
    ("numeric minor ordering", "v3.9.00", "v3.10.00"),
    ("equal to legacy bare tag", "v1.41.23", "1.41.23"),
    ("lower major", "v2.9.99", "v3.0.00"),
    ("lower than legacy 3-digit patch", "v3.1.99", "v3.1.100"),
)

DECIDE_INVALID_PREV_CASES = (
    "bad-tag",
    "",
    "v3.2",
    "v3.2.0-rc1",
    "V3.2.0",
    "v3.2.0\n",
)


def isolated_env(home_dir: pathlib.Path) -> dict:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("GIT_", "GH_", "YW_"))
    }
    env["HOME"] = env["USERPROFILE"] = str(home_dir)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def load_tool():
    spec = importlib.util.spec_from_file_location("release_version", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def call_main(module, argv):
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
        code = module.main(argv)
    return code, stdout_buf.getvalue(), stderr_buf.getvalue()


def run_cli(args, env, cwd):
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=str(cwd),
        timeout=15,
    )


def main() -> int:
    failures = []

    def check(label: str, ok: bool, detail: str = "") -> None:
        if not ok:
            suffix = f": {detail}" if detail else ""
            failures.append(f"FAIL {label}{suffix}")

    if not TOOL.is_file():
        print(f"FAIL missing helper: {TOOL}")
        return 1

    mode = stat.S_IMODE(TOOL.stat().st_mode)
    check("tools/release_version.py is executable", bool(mode & stat.S_IXUSR), f"mode {oct(mode)}")

    mod = load_tool()

    for tag in VALID_TAGS:
        code, out, err = call_main(mod, ["check", tag])
        check(
            f"check valid {tag!r}",
            code == 0 and out == "ok\n" and err == "",
            f"code={code} out={out!r} err={err!r}",
        )

    for tag in INVALID_TAGS:
        code, out, err = call_main(mod, ["check", tag])
        want_err = f"invalid version: {tag}\n"
        check(
            f"check invalid {tag!r}",
            code == 1 and out == "" and err == want_err,
            f"code={code} out={out!r} err={err!r}",
        )

    for label, new_tag, prev_tag in DECIDE_RELEASE_CASES:
        argv = ["decide", "--new", new_tag]
        if prev_tag is not None:
            argv.extend(["--prev", prev_tag])
        code, out, err = call_main(mod, argv)
        check(
            f"decide release ({label})",
            code == 0 and out == "release\n" and err == "",
            f"code={code} out={out!r} err={err!r}",
        )

    for label, new_tag, prev_tag in DECIDE_TAG_ONLY_CASES:
        code, out, err = call_main(mod, ["decide", "--new", new_tag, "--prev", prev_tag])
        check(
            f"decide tag-only ({label})",
            code == 0 and out == "tag-only\n" and err == "",
            f"code={code} out={out!r} err={err!r}",
        )

    for label, new_tag, prev_tag in DECIDE_NOT_GREATER_CASES:
        code, out, err = call_main(mod, ["decide", "--new", new_tag, "--prev", prev_tag])
        want_err = f"new tag {new_tag} is not greater than previous tag {prev_tag}\n"
        check(
            f"decide not greater ({label})",
            code == 1 and out == "" and err == want_err,
            f"code={code} out={out!r} err={err!r}",
        )

    for bad_new in ("v3.2.1", "3.2.00", "v3.02.00"):
        code, out, err = call_main(mod, ["decide", "--new", bad_new])
        want_err = f"invalid version: {bad_new}\n"
        check(
            f"decide invalid --new {bad_new!r}",
            code == 1 and out == "" and err == want_err,
            f"code={code} out={out!r} err={err!r}",
        )

    code, out, err = call_main(mod, ["decide", "--new", "v3.2.1", "--prev", "v3.2.00"])
    check(
        "decide invalid --new with valid --prev",
        code == 1 and out == "" and err == "invalid version: v3.2.1\n",
        f"code={code} out={out!r} err={err!r}",
    )

    for bad_prev in DECIDE_INVALID_PREV_CASES:
        code, out, err = call_main(mod, ["decide", "--new", "v3.2.01", "--prev", bad_prev])
        want_err = f"invalid version: {bad_prev}\n"
        check(
            f"decide invalid --prev {bad_prev!r}",
            code == 1 and out == "" and err == want_err,
            f"code={code} out={out!r} err={err!r}",
        )

    tmp_dir = pathlib.Path(tempfile.mkdtemp(prefix="release-version-selftest-"))
    try:
        home_dir = tmp_dir / "home"
        home_dir.mkdir()
        env = isolated_env(home_dir)
        cli_cases = (
            ("cli check valid", ["check", "v3.10.05"], 0, "ok\n", ""),
            ("cli check invalid", ["check", "v3.2.1"], 1, "", "invalid version: v3.2.1\n"),
            ("cli decide release", ["decide", "--new", "v4.0.00", "--prev", "v3.9.05"], 0, "release\n", ""),
            ("cli decide tag-only", ["decide", "--new", "v1.41.24", "--prev", "1.41.23"], 0, "tag-only\n", ""),
            (
                "cli decide equal fails",
                ["decide", "--new", "v1.4.00", "--prev", "v1.4.0"],
                1,
                "",
                "new tag v1.4.00 is not greater than previous tag v1.4.0\n",
            ),
        )
        for label, argv, want_code, want_out, want_err in cli_cases:
            res = run_cli(argv, env, tmp_dir)
            check(
                label,
                res.returncode == want_code and res.stdout == want_out and res.stderr == want_err,
                f"code={res.returncode} out={res.stdout!r} err={res.stderr!r}",
            )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if failures:
        print("\n".join(failures))
        print(f"release-version-selftest: {len(failures)} FAILED")
        return 1
    print("release-version-selftest: all cases passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
