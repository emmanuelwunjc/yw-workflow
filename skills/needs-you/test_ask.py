#!/usr/bin/env python3
"""Offline self-check of skills/needs-you (ask.sh and SKILL.md).

Runs ask.sh against a fake `orca` on PATH so nothing touches Orca.
Compatible with Python 3.9+ stdlib only and /bin/bash 3.2+.

Run: python3 skills/needs-you/test_ask.py
"""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ASK = HERE / "ask.sh"
SKILL = HERE / "SKILL.md"
BASH = "/bin/bash" if pathlib.Path("/bin/bash").exists() else shutil.which("bash") or "bash"
failures = []


def check(name, ok, detail=""):
    print(("  ok   " if ok else "  FAIL ") + name + (("  " + detail) if detail and not ok else ""))
    if not ok:
        failures.append(name)


def make_fake_orca(tmp, exit_code=0):
    bindir = tmp / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    log = tmp / "orca.log"
    orca = bindir / "orca"
    orca.write_text(
        "#!/bin/sh\n"
        "printf '%s\\n' \"$@\" > \"$ORCA_FAKE_LOG\"\n"
        "if [ -n \"${ORCA_CAPTURE_COMMENT_FILE:-}\" ]; then\n"
        "  prev=\"\"\n"
        "  for arg in \"$@\"; do\n"
        "    if [ \"$prev\" = \"--comment-file\" ]; then\n"
        "      cat \"$arg\" > \"$ORCA_CAPTURE_COMMENT_FILE\"\n"
        "    fi\n"
        "    case \"$arg\" in --comment-file=*) cat \"${arg#*=}\" > \"$ORCA_CAPTURE_COMMENT_FILE\" ;; esac\n"
        "    prev=\"$arg\"\n"
        "  done\n"
        "fi\n"
        f"exit {exit_code}\n",
        encoding="utf-8",
    )
    orca.chmod(0o755)
    return bindir, log


def run_ask(bindir, log, args, stdin_text=None, capture_file=None, cwd=None):
    path_parts = [str(bindir), "/usr/bin", "/bin"]
    py3 = shutil.which("python3")
    if py3:
        py3_dir = str(pathlib.Path(py3).parent)
        if py3_dir not in path_parts:
            path_parts.append(py3_dir)
    env = {
        "PATH": os.pathsep.join(path_parts),
        "ORCA_FAKE_LOG": str(log),
    }
    if os.name == "nt":
        for var in ("TEMP", "TMP", "TMPDIR"):
            if os.environ.get(var):
                env[var] = os.environ[var]
    if capture_file is not None:
        env["ORCA_CAPTURE_COMMENT_FILE"] = str(capture_file)
    return subprocess.run(
        [BASH, str(ASK), *args],
        input=stdin_text,
        env=env,
        cwd=str(cwd) if cwd is not None else None,
        capture_output=True,
        text=True,
    )


print("ask.sh built-in --selftest under %s" % BASH)
r = subprocess.run([BASH, str(ASK), "--selftest"], capture_output=True, text=True)
check("ask.sh --selftest exits 0", r.returncode == 0, r.stdout + r.stderr)

with tempfile.TemporaryDirectory() as d:
    tmp = pathlib.Path(d)
    bindir, log = make_fake_orca(tmp)

    print("clicks-only guard refusals")
    manual_words = ("run", "open", "terminal", "secpol", "command", "admin", "powershell", "pid")
    for word in manual_words:
        if log.exists():
            log.unlink()
        res = run_ask(bindir, log, ["42", "--status", "needs-you", "--comment", f"Please {word} this."])
        check(f"refuses '{word}' in --comment", res.returncode == 1 and not log.exists(), res.stderr.strip())

    for bad_args in (
        ["42", "--status=needs-you", "--ask", "Can you OPEN the panel?"],
        ["42", "--status", "needs-you", "--comment=Run the tool"],
        ["42", "--status", "needs-you", "--ask=Open console"],
        ["42", "--status", "needs-you", "--comment", "Run it", "--agent-cannot", ""],
        ["42", "--status", "needs-you", "--comment", "Run it", "--agent-cannot", "   "],
        ["42", "--status", "needs-you", "--comment", "Run it", "--agent-cannot="],
    ):
        if log.exists():
            log.unlink()
        res = run_ask(bindir, log, bad_args)
        check(f"refuses {' '.join(bad_args[2:])}", res.returncode == 1 and not log.exists(), res.stderr.strip())

    comment_file = tmp / "comment.txt"
    comment_file.write_text("Open a terminal and run setup.\n", encoding="utf-8")
    for flag_args in (
        ["42", "--status", "needs-you", "--comment-file", str(comment_file)],
        ["42", "--status=needs-you", f"--comment-file={comment_file}"],
    ):
        if log.exists():
            log.unlink()
        res = run_ask(bindir, log, flag_args)
        check(f"refuses {flag_args[2]}", res.returncode == 1 and not log.exists())

    if log.exists():
        log.unlink()
    res = run_ask(bindir, log, ["42", "--status", "needs-you", "--comment-file", "-"],
                  stdin_text="Please run the installer.\n")
    check("refuses manual step from stdin --comment-file -", res.returncode == 1 and not log.exists())

    print("atomicity guard refusals and allowances in ask.sh")
    for label, bad_args in (
        ("multiple question marks", ["42", "--status", "needs-you", "--ask", "Pick A? Or B?"]),
        ("full-width question marks", ["42", "--status", "needs_you", "--ask", "Pick A\uff1f Or B\uff1f"]),
        ("numbered bundling", ["42", "--status", "needs-you", "--ask", "1) Pick A 2) Pick B?"]),
        ("extra question in comment with ask",
         ["42", "--status", "needs-you", "--comment", "Also drop old?", "--ask", "Merge today?"]),
        ("extra question in comment with ask lacking question mark",
         ["42", "--status", "needs-you", "--comment", "Also drop old?", "--ask", "Choose option A"]),
        ("bundled first ask with clean second ask",
         ["42", "--status", "needs-you", "--ask", "First? Second?", "--ask", "Valid?"]),
        ("omitted --ask with 2 questions", ["42", "--status", "needs-you", "--comment", "Q1? Q2?"]),
        ("ask without --status", ["42", "--ask", "Pick A? Or B?"]),
    ):
        if log.exists():
            log.unlink()
        res = run_ask(bindir, log, bad_args)
        check(f"refuses {label}", res.returncode == 1 and not log.exists(), res.stderr.strip())

    for label, ok_args in (
        ("multiple separate --ask flags",
         ["42", "--status", "needs-you", "--ask", "Pick A?", "--option", "1", "--option", "2",
          "--ask", "Pick B?", "--option", "X", "--option", "Y"]),
        ("comment list with multi and options",
         ["42", "--status", "needs-you", "--comment", "Context:\n- Item 1\n- Item 2",
          "--ask", "Choose channels?", "--option", "A", "--option", "B", "--multi"]),
        ("single leading badge with single choice",
         ["42", "--status", "needs-you", "--ask",
          "\u3010\u8fdb\u5ea6 2/6\u3011\u4fdd\u7559\u65b9\u6848A\u8fd8\u662fB\uff1f",
          "--option", "A", "--option", "B"]),
    ):
        if log.exists():
            log.unlink()
        res = run_ask(bindir, log, ok_args)
        check(f"allows {label}", res.returncode == 0, res.stderr.strip())

    print("clicks-only guard allowances and passthrough")
    if log.exists():
        log.unlink()
    res = run_ask(
        bindir, log,
        ["42", "--status", "needs-you", "--comment", "Run the hardware reset.",
         "--agent-cannot", "requires physical button press"],
    )
    check("passes manual step with --agent-cannot", res.returncode == 0, res.stderr.strip())
    check(
        "strips --agent-cannot and preserves args",
        log.read_text(encoding="utf-8").splitlines()
        == ["bot", "item", "set", "42", "--status", "needs-you", "--comment", "Run the hardware reset."],
        log.read_text(encoding="utf-8"),
    )

    if log.exists():
        log.unlink()
    res = run_ask(
        bindir, log,
        ["42", "--status", "needs-you", "--ask", "Approve option A?", "--option", "A", "--option", "B"],
    )
    check("passes plain decision ask", res.returncode == 0, res.stderr.strip())

    if log.exists():
        log.unlink()
    res = run_ask(bindir, log, ["42", "--status", "waiting", "--note", "Run CI checks"])
    check("passes non-needs-you status with manual words", res.returncode == 0)

    if log.exists():
        log.unlink()
    res = run_ask(
        bindir, log,
        ["42", "--status", "needs-you", "--comment", "--status=waiting", "--ask", "Run command?"],
    )
    check("does not parse --comment value as a flag", res.returncode == 1 and not log.exists())

    two_arg_flags = (
        "--note",
        "--note-file",
        "--title",
        "--description",
        "--description-file",
        "--done-means",
        "--done-means-file",
        "--reason",
        "--reason-file",
        "--option",
        "--recommended",
        "--expected-version",
        "--file",
        "--id",
        "--pairing-code",
        "--environment",
    )
    for flag in two_arg_flags:
        for flag_like_val in ("--status=waiting", "--agent-cannot=bypass", "--comment"):
            if log.exists():
                log.unlink()
            res = run_ask(
                bindir, log,
                ["42", "--status", "needs-you", flag, flag_like_val, "--comment", "Run command?"],
            )
            check(
                f"does not parse {flag} value '{flag_like_val}' as a flag",
                res.returncode == 1 and not log.exists(),
                res.stderr.strip(),
            )

    if log.exists():
        log.unlink()
    res = run_ask(
        bindir, log,
        ["42", "--status", "needs-you", "--title", "--agent-cannot=bypass", "--comment", "Choose option A?"],
    )
    check(
        "passes through flag-like --title value unchanged",
        res.returncode == 0
        and log.read_text(encoding="utf-8").splitlines()
        == ["bot", "item", "set", "42", "--status", "needs-you", "--title", "--agent-cannot=bypass", "--comment", "Choose option A?"],
        res.stderr.strip(),
    )

    flag_named_file = tmp / "--status=waiting"
    flag_named_file.write_text("Run command?\n", encoding="utf-8")
    if log.exists():
        log.unlink()
    res = run_ask(
        bindir, log,
        ["42", "--status", "needs-you", "--comment-file", "--status=waiting"],
        cwd=tmp,
    )
    check("does not parse --comment-file value as a flag", res.returncode == 1 and not log.exists())

    print("stdin --comment-file - passthrough and temp cleanup")
    captured = tmp / "captured.txt"
    if log.exists():
        log.unlink()
    res = run_ask(
        bindir, log,
        ["42", "--status", "needs-you", "--comment-file", "-"],
        stdin_text="Choose environment A or B.\n",
        capture_file=captured,
    )
    check("passes plain stdin --comment-file -", res.returncode == 0, res.stderr.strip())
    check("forwarded stdin contents to orca", captured.read_text(encoding="utf-8") == "Choose environment A or B.\n")
    passed_args = log.read_text(encoding="utf-8").splitlines()
    tmp_arg = passed_args[-1]
    check("cleaned up temp stdin file after exit", not pathlib.Path(tmp_arg).exists(), tmp_arg)

    print("error handling and exit codes")
    for missing_args in (
        [],
        ["42", "--status", "needs-you", "--agent-cannot"],
        ["42", "--comment-file"],
        ["42", "--status", "needs-you", "--note"],
    ):
        if log.exists():
            log.unlink()
        res = run_ask(bindir, log, missing_args)
        check(f"exits non-zero on bad args {missing_args}", res.returncode != 0 and not log.exists())

    if log.exists():
        log.unlink()
    res = run_ask(bindir, log, ["42", "--status", "needs-you", "--comment-file", str(tmp / "missing.txt")])
    check("exits 1 on missing --comment-file", res.returncode == 1 and not log.exists())

    comment_dir = tmp / "dir_as_comment"
    comment_dir.mkdir()
    for label, dir_args in (
        ("--comment-file", ["42", "--status", "needs-you", "--comment-file", str(comment_dir)]),
        ("--comment-file=<path>", ["42", "--status", "needs-you", f"--comment-file={comment_dir}"]),
    ):
        if log.exists():
            log.unlink()
        res = run_ask(bindir, log, dir_args)
        check(
            f"exits 1 on directory for {label}",
            res.returncode == 1
            and not log.exists()
            and f"needs-you: cannot read --comment-file: {comment_dir}" in res.stderr
            and "Is a directory" not in res.stderr,
            res.stderr.strip(),
        )

    fail_bin, fail_log = make_fake_orca(tmp / "failorca", exit_code=7)
    res = run_ask(fail_bin, fail_log, ["42", "--status", "waiting"])
    check("preserves orca exit code", res.returncode == 7)

print("privacy and structure checks")
check("ask.sh is executable", os.access(ASK, os.X_OK))
skill_text = SKILL.read_text(encoding="utf-8")
ask_text = ASK.read_text(encoding="utf-8")
test_text = pathlib.Path(__file__).read_text(encoding="utf-8")
combined = "\n".join((skill_text, ask_text, test_text))
check("SKILL.md has one-line summary", "**In one line:**" in skill_text)
check("no hardcoded macOS/Linux user home paths", not re.search(r"/(?:Users|home)/[A-Za-z0-9_.-]+", combined))
check("no UUIDs in needs-you files", not re.search(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", combined, re.I))
check("no email addresses in needs-you files", not re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", combined))

print("RESULT: " + ("FAIL: " + ", ".join(failures) if failures else "needs-you checks pass"))
sys.exit(1 if failures else 0)
