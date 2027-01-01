#!/usr/bin/env python3
"""Self-test for the words that the shell builds, config settings by meaning, and repo variables.

No case runs a commit or a push through the guard. Each case sends one event or text to it.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from guard_harness import FAILED, POOL, check, drain, stand_in
from push_harness import NET, outside_temp, permitted, posix, refused, repo, run, use_folders

with tempfile.TemporaryDirectory(dir=outside_temp(), prefix=".words-") as tmp:
    top = Path(os.path.realpath(tmp))
    TEMP, HOME = top / "tmp", top / "home"
    for folder in (TEMP, HOME):
        folder.mkdir()
    use_folders(HOME, TEMP)
    feat = repo(top / "feat", "feat/x", url=NET)
    alias = repo(top / "alias", "feat/x", url=NET, alias__x="!git $'push' origin main")

    # They read the environment that `use_folders` sets.
    import git_push_rule
    from git_push_target import REPO_ENV
    from git_safety_path import analyze_command
    from git_safety_words import _read_word

    print("=== the words that the shell builds ===")
    # `refused` starts the guard for its first command, so each of these has its own call.
    for command in ("git push origin main", "g''it push --force origin main", r"g\it commit --no-verify -m x",
                    "git $'commit' --no-verify -m x", "echo `true; git commit $'-n' -m x`"):
        refused(feat, command)
    refused(alias, "git x")
    permitted(feat, 'git commit -m "one two"', "git status 'a b'", "echo 'one two'")
    check(_read_word("$'commit' x", 0) == ([(None, "$"), ("'", "commit")], True, 9), "the parts of a $'...' word")
    found = analyze_command("git commit -m $'a'; " * 3, str(feat))["commands"]
    check(len(found) == 4, f"the second reading adds each command one time (got {len(found)})")

    print("=== the two readings share each git answer ===")
    real, starts = subprocess.run, []
    subprocess.run = lambda command, **kw: starts.append(tuple(command)) or real(command, **kw)
    for turn in ("first", "next"):
        starts.clear()
        git_push_rule.check("git checkout zz; : $'a'", str(feat))
        check(starts and len(starts) == len(set(starts)), f"{turn} command: one start for each question ({len(starts)} starts)")
    subprocess.run = real

    print("=== the time limit of the shell checks ===")
    # Bash takes the start value of SECONDS from its environment, so no case has to wait.
    for seconds, late in (("0", False), ("100", True)):
        answer = run("git status", feat, SECONDS=seconds)
        check(("too long" in str(answer)) is late, f"refused for time after {seconds} s: {late}")

    slow = stand_in(top / "slow", "git", "sleep 9\nexit 1")
    began = time.monotonic()
    answer = run("git push origin HEAD", feat, SECONDS="38", PATH=f"{posix(slow)}{os.pathsep}{os.environ['PATH']}")
    check("too long" in str(answer) and time.monotonic() - began < 8, f"the reading stops at the limit: {answer}")

    fault = top / "no-thread"
    fault.mkdir()
    (fault / "sitecustomize.py").write_text("import threading\ndef _fail(self):\n    raise RuntimeError('no thread')\n"
                                            "threading.Thread.start = _fail\n", encoding="utf-8")
    for command in ("git push origin main", "git commit -n -m x"):
        answer = run(command, feat, PYTHONPATH=str(fault))
        check('"deny"' in answer[1], f"refused when no timer can start: {command!r}")

    print("=== config settings by their meaning ===")
    permitted(feat, "git commit -m x", "git -c commit.gpgsign=true commit -m x")
    for key in ("core.hookspath", "CORE.HOOKSPATH", "core.hooksPath"):
        refused(feat, f"git -c {key}=/dev/null commit -m x", f"git -c {key}=/dev/null push origin feat/x",
                f"bash -c 'git -c {key}=/dev/null commit -m x'")
    for value in ("false", "False", "no", "off", "OFF", "0", "00", "0k", ""):
        read = subprocess.run(["git", "-c", f"commit.gpgsign={value}", "config", "--type=bool", "commit.gpgsign"],
                              capture_output=True, encoding="utf-8", cwd=feat)
        check(read.stdout.strip() == "false", f"git reads commit.gpgsign={value!r} as false")
        refused(feat, f"git -c commit.gpgsign={value} commit -m x")
    refused(feat, "git -c Commit.GpgSign=false commit -m x")

    print("=== a commit with a repo variable ===")
    refused(top, f"GIT_DIR={posix(feat)}/.git GIT_WORK_TREE={posix(feat)} git commit -m x")
    WAYS = ("{set} git commit -m x", "env {set} git commit -m x", "{set}; git commit -m x",
            "export {set}; git commit -m x", "declare {set}; git commit -m x", "typeset {set}; git commit -m x")
    BARE = ("export {name}; git commit -m x", "declare {name}; git commit -m x", "typeset {name}; git commit -m x")
    for entry in REPO_ENV:
        name = entry.rstrip("=")
        for way in WAYS + BARE:
            command = way.format(set=f"{name}=v", name=name)
            reason = git_push_rule.check(command, str(feat)) or ""
            check("git -C" in reason, f"refused with git -C: {command!r}")
    refused(feat, "export GIT_DIR; git commit -m x")
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE", "GIT_COMMITTER_NAME",
                 "GIT_COMMITTER_EMAIL", "GIT_COMMITTER_DATE"):
        for way in WAYS + BARE:
            command = way.format(set=f"{name}=v", name=name)
            check(git_push_rule.check(command, str(feat)) is None, f"permitted: {command!r}")
    permitted(feat, "GIT_AUTHOR_DATE=v git commit -m x", "export GIT_COMMITTER_DATE=v; git commit -m x")
    drain()

    print("=== the early exits ===")
    started = top / "started"
    stub = stand_in(top / "stub", "python", f"touch '{posix(started)}'\nexit 1") / "python"
    named = repo(top / "git-named", "feat/x")
    events = (top, "echo 'one two'"), (top, r'printf "%s\n" a\ b $' + "'c'"), (named, "echo 'one two'")
    for cwd, command in events:
        run(command, cwd, GIT_SAFETY_PYTHON=str(stub))
        check(not started.exists(), f"python3 does not start: {command!r} in {Path(cwd).name}")
    run("g''it status", top, GIT_SAFETY_PYTHON=str(stub))
    check(started.exists(), "python3 starts for a quoted git")

POOL.shutdown()
print(f"RESULT: {len(FAILED)} failed")
raise SystemExit(1 if FAILED else 0)
