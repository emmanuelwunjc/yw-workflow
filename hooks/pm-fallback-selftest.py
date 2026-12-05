#!/usr/bin/env python3
"""Self-test for skills/pm/SKILL.md Orca detection and terminal worker launch rules.

Extracts the bash snippet under "### 1. Pick the path, and say it" and runs
it in temporary git checkouts, verifying it prints "fallback" when no orca
binary is on PATH and handles workspace and runtime checks as documented.
Also checks that skills/pm/SKILL.md starts Orca workers in a CLI terminal
using yw-models flags and never opens a chat with worker-start --agent.

Run: ./hooks/pm-fallback-selftest.py
"""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKILL_MD = ROOT / "skills" / "pm" / "SKILL.md"
HEADING = "### 1. Pick the path, and say it"


def extract_snippet(text):
    pattern = re.compile(
        re.escape(HEADING) + r"\s+```bash\n(.*?)\n```", re.DOTALL
    )
    match = pattern.search(text)
    if not match:
        raise RuntimeError("Detection snippet not found under %r in %s" % (HEADING, SKILL_MD))
    return match.group(1)


def make_tool_bin(directory):
    directory.mkdir()
    for tool in ("git", "sed", "grep"):
        resolved = shutil.which(tool)
        if not resolved:
            raise RuntimeError("Required tool %r not found on PATH" % tool)
        os.symlink(resolved, directory / tool)


def write_fake_orca(directory):
    directory.mkdir()
    script = directory / "orca"
    script.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "status" ]; then\n'
        '  echo "runtimeReachable: ${FAKE_ORCA_REACHABLE:-true}"\n'
        'elif [ "$1" = "skills" ] && [ "$2" = "list" ]; then\n'
        '  echo "orchestration: 1.0.0"\n'
        "else\n"
        "  exit 1\n"
        "fi\n"
    )
    script.chmod(0o755)


def run_snippet(bash_bin, snippet, cwd, env):
    return subprocess.run(
        [bash_bin, "-c", snippet],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
    )


def check_terminal_worker_rules(text):
    """Verify skills/pm/SKILL.md uses terminal-only worker-start and yw-models flags."""
    errors = []
    if re.search(r"worker-start\b[^\n]*--agent\b", text):
        errors.append("found chat-opening worker-start --agent")
    if "--agent claude" in text:
        errors.append("found hardcoded --agent claude")
    for token in ("yw-models flags worker", "yw-models flags reviewer",
                  "outcome.handle", "term_", "--surface terminal"):
        if token not in text:
            errors.append("missing %r" % token)

    blocks = re.findall(r"```bash\n(.*?)\n[ \t]*```", text, re.DOTALL)
    worker_cmds = []
    for block in blocks:
        flat = block.replace("\\\n", " ")
        for line in flat.splitlines():
            if "orchestration worker-start" in line:
                worker_cmds.append(line.strip())
    if not worker_cmds:
        errors.append("no orchestration worker-start command in bash blocks")
    for cmd in worker_cmds:
        if "--terminal" not in cmd:
            errors.append("worker-start missing --terminal: %s" % cmd)
        for bad in ("--agent", "--model", "--effort"):
            if bad in cmd:
                errors.append("worker-start combines %s with --terminal: %s" % (bad, cmd))
    return errors


def main():
    bash_bin = shutil.which("bash")
    if not bash_bin:
        print("FAIL: bash not found on PATH")
        return 1

    skill_text = SKILL_MD.read_text()
    snippet = extract_snippet(skill_text)

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = pathlib.Path(tmp_str).resolve()
        no_orca_bin = tmp / "no-orca-bin"
        make_tool_bin(no_orca_bin)

        if shutil.which("orca", path=str(no_orca_bin)) is not None:
            print("FAIL: orca unexpectedly found on no_orca_bin PATH")
            return 1

        orca_bin = tmp / "orca-bin"
        write_fake_orca(orca_bin)
        with_orca_path = str(orca_bin) + os.pathsep + str(no_orca_bin)

        primary = tmp / "primary"
        linked = tmp / "linked"
        subprocess.run(["git", "init", "-q", "-b", "main", str(primary)], check=True)
        for cfg in (["config", "user.email", "test@example.com"],
                    ["config", "user.name", "test"],
                    ["commit", "-q", "--allow-empty", "-m", "init"],
                    ["worktree", "add", "-q", "-b", "feat", str(linked)]):
            subprocess.run(["git", "-C", str(primary), "-c", "commit.gpgsign=false"] + cfg, check=True)

        cases = [
            ("no orca on PATH, matching workspace -> fallback",
             primary, {"PATH": str(no_orca_bin), "ORCA_WORKSPACE_ID": "ws::" + str(primary)}, "fallback"),
            ("no orca on PATH, unset ORCA_WORKSPACE_ID -> fallback",
             primary, {"PATH": str(no_orca_bin)}, "fallback"),
            ("fake orca on PATH, matching primary workspace -> orca",
             primary, {"PATH": with_orca_path, "ORCA_WORKSPACE_ID": "ws::" + str(primary)}, "orca"),
            ("fake orca unreachable -> fallback",
             primary, {"PATH": with_orca_path, "ORCA_WORKSPACE_ID": "ws::" + str(primary),
                       "FAKE_ORCA_REACHABLE": "false"}, "fallback"),
            ("fake orca on PATH, linked worktree workspace -> fallback",
             linked, {"PATH": with_orca_path, "ORCA_WORKSPACE_ID": "ws::" + str(linked)}, "fallback"),
        ]

        failures = 0
        for name, cwd, env, want in cases:
            res = run_snippet(bash_bin, snippet, cwd, env)
            got = res.stdout.strip()
            if res.returncode != 0 or got != want:
                failures += 1
                print("FAIL %s: rc=%d want=%r got=%r stderr=%r"
                      % (name, res.returncode, want, got, res.stderr))

    doc_errors = check_terminal_worker_rules(skill_text)
    for err in doc_errors:
        failures += 1
        print("FAIL doc check: %s" % err)

    total = len(cases) + 1
    print("pm-fallback: all %d checks pass" % total if not failures
          else "pm-fallback: %d FAILED" % failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
