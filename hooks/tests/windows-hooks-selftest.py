#!/usr/bin/env python3
"""The blocking hooks must block on Windows too. See "Windows" in docs/HOOKS.md.

Runs on every OS. The PowerShell, non-ASCII and crash cases are portable. The
`/c/...` and `.exe` cases only mean something on Windows and run only there.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent
WINDOWS = sys.platform == "win32"
# On Windows a bare "bash" can resolve to WSL, so ask for the one beside git.
BASH = (next(str(p / "bin" / "bash.exe") for p in Path(shutil.which("git")).parents
             if (p / "bin" / "bash.exe").exists()) if WINDOWS else "bash")
BLOCKING = ("git-safety-guard.sh", "no-ai-attribution.py",
            "require-code-review.py", "model-rule.py", "pii-env-guard.py")
CJK = "修"  # one CJK character: GBK eats the ASCII letter after it
failures, total = [], 0


def check(label, ok, detail=""):
    global total
    total += 1
    if not ok:
        failures.append("%s %s" % (label, detail))


def run(hook, command, cwd, tool="Bash", home=None, hooks=HOOKS, path=None):
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONUTF8", "PYTHONIOENCODING", "SKIP_REVIEW_GATE")
           and not k.startswith("ORCA_")}
    env.update(HOME=str(home), USERPROFILE=str(home))
    if path:
        env["PATH"] = str(path) + os.pathsep + env["PATH"]
    payload = {"tool_name": tool, "cwd": str(cwd), "session_id": "selftest-win",
               "tool_input": {"command": command}}
    argv = ([BASH, (hooks / hook).as_posix()] if hook.endswith(".sh")
            else [sys.executable, str(hooks / hook)])
    return subprocess.run(argv, input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                          capture_output=True, env=env, cwd=str(cwd), timeout=90)


def blocked(done):
    return done.returncode == 2 or b'"deny"' in done.stdout


def expect(label, want, hook, command, cwd, **kw):
    done = run(hook, command, cwd, **kw)
    check("%s: %s" % (hook, label), blocked(done) is want and done.returncode in (0, 2),
          "(exit %d) %s" % (done.returncode, done.stderr.decode("utf-8", "replace")[-300:]))


def git(*args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   check=True, capture_output=True)


def msys(path):
    text = Path(path).as_posix()
    return "/" + text[0].lower() + text[2:]


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as raw_tmp:
    tmp = Path(raw_tmp).resolve()
    home = tmp / "home"
    home.mkdir()
    repo, feat = tmp / ("repo-" + CJK), tmp / "feat"
    git("init", "-q", "-b", "main", str(repo))
    git("-C", str(repo), "commit", "-q", "--allow-empty", "-m", "i")
    git("-C", str(repo), "worktree", "add", "-q", str(feat), "-b", "feat/x")
    email = "someone" + "@" + "realcorp.io"
    footer = "Generated with " + "Claude Code"
    kw = {"home": home}
    start = "orca orchestration worker-start --spec x"

    # Plain cases, with a repo folder whose name is not ASCII.
    expect("commit on main", True, "git-safety-guard.sh", "git commit -m x", repo, **kw)
    expect("commit on a branch", False, "git-safety-guard.sh", "git commit -m x", feat, **kw)
    expect("footer right after CJK", True, "no-ai-attribution.py",
           "gh pr create --body '%s%s'" % (CJK, footer), feat, **kw)

    # The PowerShell tool runs the same commands, so it gets the same answers.
    ps = dict(kw, tool="PowerShell")
    expect("PowerShell commit on main", True, "git-safety-guard.sh", "git commit -m x", repo, **ps)
    expect("PowerShell Set-Location to main", True, "git-safety-guard.sh",
           'Set-Location "%s"; git commit -m x' % repo, feat, **ps)
    expect("PowerShell backslash path to a branch", False, "git-safety-guard.sh",
           'git -C "%s" commit -m x' % feat, repo, **ps)
    here_string = "git commit -m @'\nfix: don't stop\n'@"
    expect("PowerShell here-string with an apostrophe", False, "git-safety-guard.sh",
           here_string, feat, **ps)
    expect("PowerShell footer in a here-string", True, "no-ai-attribution.py",
           "gh pr create --body @'\nit's done\n%s\n'@" % footer, feat, **ps)
    expect("PowerShell footer", True,"no-ai-attribution.py",
           'gh pr create --body "%s"' % footer, feat, **ps)
    expect("PowerShell unreadable merge", True, "require-code-review.py",
           "Set-Location $D; gh pr merge 24", feat, **ps)
    expect("PowerShell worker-start", True, "model-rule.py", start, feat, **ps)
    expect("PowerShell add .env", True, "pii-env-guard.py", "git add .env", feat, **ps)
    groups = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    for hook in BLOCKING:
        check("hooks.json sends PowerShell to " + hook, any(
            re.fullmatch(g["matcher"].replace("*", ".*"), "PowerShell")
            and any(hook in h["command"] for h in g["hooks"]) for g in groups))

    # A workspace folder written with the OS separator still names its role.
    review = tmp / "orch-1"
    git("init", "-q", str(review))
    launch = "orca agent launch --agent claude"
    got = run("model-rule.py", launch, review, **kw).stderr.decode("utf-8", "replace")
    check("model-rule.py: the cwd folder name gives the role",
          "the orchestrator role" in got, got)

    # A guard that crashes blocks what it guards and nothing else.
    crash = ("import sys; sys.path.insert(0, %r); import hook_io\n"
             "def boom(): raise RuntimeError('x')\n"
             "hook_io.run(boom, lambda e: 'danger' in e['tool_input']['command'])" % str(HOOKS))
    for command, want in (("danger", 2), ("harmless", 1)):
        done = subprocess.run([sys.executable, "-c", crash], capture_output=True,
                              input=json.dumps({"tool_input": {"command": command}}).encode())
        check("a crash on a %s command exits %d" % (command, want),
              done.returncode == want, "got %d" % done.returncode)
    broken = tmp / "broken-bin"
    broken.mkdir()
    (broken / "jq").write_bytes(b"#!/bin/sh\nexit 1\n")
    (broken / "jq").chmod(0o755)
    expect("broken jq, commit", True, "git-safety-guard.sh", "git commit -m x", repo,
           path=broken, **kw)
    expect("broken jq, status", False, "git-safety-guard.sh", "git status", repo,
           path=broken, **kw)

    # A guard whose imports fail, e.g. a Unix-only module, still blocks.
    alone = tmp / "alone"
    alone.mkdir()
    for name in ("model-rule.py", "hook_io.py"):
        shutil.copy(HOOKS / name, alone / name)
    expect("import failure, agent start", True, "model-rule.py", start, feat,
           hooks=alone, **kw)
    done = run("model-rule.py", "orca status", feat, hooks=alone, **kw)
    check("model-rule.py: import failure lets other orca commands pass",
          not blocked(done), "(exit %d)" % done.returncode)

    if WINDOWS:
        message = tmp / "msg.txt"
        message.write_text(footer + "\n", encoding="utf-8")
        secret = tmp / "pii.txt"
        secret.write_text(email, encoding="utf-8")
        expect("/c path to main", True, "git-safety-guard.sh",
               "git -C '%s' commit -m x" % msys(repo), feat, **kw)
        expect("/c path to a branch", False, "git-safety-guard.sh",
               "git -C '%s' commit -m x" % msys(feat), repo, **kw)
        expect("git.exe on main", True, "git-safety-guard.sh", "git.exe commit -m x", repo, **kw)
        expect("/c body file", True, "no-ai-attribution.py",
               "gh pr create --body-file '%s'" % msys(message), feat, **kw)
        expect("gh.exe unreadable merge", True, "require-code-review.py",
               'cd "$D" && gh.exe pr merge 24', feat, **kw)
        for spelling in ("orca.exe", "orca.cmd", "ORCA.EXE"):
            expect(spelling, True, "model-rule.py", start.replace("orca", spelling, 1), feat, **kw)
        expect("/c message file", True, "pii-env-guard.py",
               "git commit -F '%s'" % msys(secret), feat, **kw)
        expect("git.exe add .env", True, "pii-env-guard.py", "git.exe add .env", feat, **kw)

for line in failures:
    print("FAIL " + line)
print("windows-hooks selftest: %d cases, %d failed" % (total, len(failures)))
sys.exit(1 if failures else 0)
