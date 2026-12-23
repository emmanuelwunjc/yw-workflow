#!/usr/bin/env python3
"""Self-test for the blocking hooks on Windows (#591, #839) and for PowerShell (#840).

A `jq` stand-in gives the CRLF and failure cases on any OS. The CR check
clones HEAD, so commit a change to .gitattributes before you run it.
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "hooks" / "git-safety-guard.sh"
# From PowerShell, a bare `bash` is the WSL one. Claude Code runs hooks with Git Bash.
_GIT_BASH = Path(shutil.which("git")).parents[1] / "bin" / "bash.exe"
BASH = str(_GIT_BASH) if os.name == "nt" and _GIT_BASH.exists() else "bash"
FAILED = []
# Each case is its own process, so the cases run at the same time.
POOL = ThreadPoolExecutor(os.cpu_count() or 4)
PENDING = []


def check(ok, name):
    print(f"  {'PASS' if ok else 'FAIL'}: {name}")
    if not ok:
        FAILED.append(name)


def later(judge, call, *args, **kw):
    PENDING.append((POOL.submit(call, *args, **kw), judge))


def drain():
    """Report the pending cases, in the order they were added. Call it before a folder they use goes away."""
    for future, judge in PENDING:
        check(*judge(future.result()))
    PENDING.clear()


def blocked(want, name, *args, **kw):
    later(lambda got: (got is want, name), denied, *args, **kw)


def git(*args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   check=True, capture_output=True)


def repo(path, branch):
    git("init", "-q", "-b", branch, str(path))
    git("-C", str(path), "commit", "-q", "--allow-empty", "-m", "i")


def stand_in(folder, name, body):
    folder.mkdir()
    (folder / name).write_text(f"#!/bin/sh\n{body}\n", newline="\n")
    (folder / name).chmod(0o755)
    return folder


def denied(command, cwd, path_dir=None, extra=None, indent=None, **env):
    base = {k: v for k, v in os.environ.items() if k not in ("YW_HOOK_WINDOWS", "OSTYPE")}
    base.update(env, TMPDIR=str(cwd))
    if path_dir:
        base["PATH"] = f"{path_dir}{os.pathsep}{base['PATH']}"
    event = {"tool_name": "Bash", "session_id": "t", "cwd": str(cwd), "tool_input": {"command": command}, **(extra or {})}
    # Claude Code sends raw UTF-8, so the text is not escaped here.
    run = subprocess.run([BASH, str(GUARD)], input=json.dumps(event, ensure_ascii=False, indent=indent), env=base,
                         capture_output=True, encoding="utf-8", timeout=30)
    return run.returncode == 2 or '"deny"' in run.stdout


def hook(name, command, cwd, tool="Bash", hooks=ROOT / "hooks", argv=(), event=None, path_dir=None, **env):
    """"blocks", "passes" or "exit N" for one call of a Python guard. HOME is `cwd`."""
    base = {k: v for k, v in os.environ.items() if k not in ("YW_HOOK_WINDOWS", "OSTYPE", "TEMP")}
    base.update({"HOME": str(cwd), "USERPROFILE": str(cwd), **env})
    if path_dir:
        base["PATH"] = f"{path_dir}{os.pathsep}{base['PATH']}"
    tool_input = command if isinstance(command, dict) else {"command": command}
    event = event or {"tool_name": tool, "session_id": "t", "cwd": str(cwd), "tool_input": tool_input}
    run = subprocess.run([sys.executable, str(hooks / f"{name}.py"), *argv], env=base, cwd=cwd, timeout=60,
                         input=json.dumps(event, ensure_ascii=False).encode(), capture_output=True)
    if run.returncode == 2 or b'"deny"' in run.stdout:
        return "blocks"
    return "passes" if run.returncode == 0 else f"exit {run.returncode}"


def expect(want, label, *args, **kw):
    later(lambda got: (got == want, f"{label}: {want} (got {got})"), hook, *args, **kw)


# Built from parts, so that the repo scans do not match this file.
FOOTER = "Generated with " + "Claude" + " Code"
PRIVATE = "someone@" + "private-domain.org"
CJK = "\u4fee"
ORCH = "--agent claude --model opus --surface terminal"
WORKER = "--agent claude --model sonnet --effort medium --surface terminal"
MERGE = "gh pr me" + "rge 24"

# A `gh` for one PR, #24 of o/r. MERGE_DIR names the folder where its checks pass.
GH = """#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
def out(text):
    sys.stdout.buffer.write(text.encode("utf-8"))
if a[:2] == ["pr", "checks"]:
    if os.environ.get("MERGE_DIR") not in (None, os.getcwd()):
        out("FAILURE ci")
elif a[:2] == ["pr", "view"]:
    out("https://github.com/o/r/pull/24")
elif "files" in a[1]:
    out(json.dumps([[{"filename": "a.py", "additions": 100, "deletions": 0}]]))
elif "reviews" in a[1]:
    out(json.dumps([[{"id": 1, "state": "COMMENTED", "commit_id": "h", "submitted_at": "1",
                      "user": {"login": "yiming-reviewer[bot]"}, "body": os.environ["VERDICT"]}]],
                   ensure_ascii=False))
else:
    out(json.dumps({"head": {"sha": "h"}, "base": {"ref": "main"}}))
"""


with tempfile.TemporaryDirectory() as tmp:
    top = Path(tmp)
    repo(top / "main", "main")
    repo(top / "feat", "feat/x")
    real_jq = shlex.quote(shutil.which("jq"))
    crlf = stand_in(top / "crlf", "jq", f"{real_jq} \"$@\" | awk '{{printf \"%s\\r\\n\",$0}}'")
    broken = stand_in(top / "broken", "jq", "exit 3")

    for label, path_dir in (("jq", None), ("CRLF jq", crlf)):
        for command in ("git commit -m x", "git.exe commit -m x", '"/c/Git/cmd/git.exe" commit -m x'):
            blocked(True, f"{label}: {command} on main is denied", command, top / "main", path_dir)
    # Stays true: passes without the change too.
    blocked(False, "git.exe commit on a feature branch is allowed", "git.exe commit -m x", top / "feat")

    for command in ("git commit -m x", "git push", f"git -C {top / 'main'} commit -m x", "git.exe commit -m x"):
        blocked(True, f"failing jq: {command} is blocked", command, top / "main", broken)
    blocked(False, "failing jq: git status is allowed", "git status", top / "main", broken)

    # `/c/repo` names the folder `c:/repo`, here relative to the event cwd.
    # Windows cannot hold that folder name, and there /c/ is the real drive.
    if os.name != "nt":
        for branch, want in (("feat/x", False), ("main", True)):
            for how, env in (("flag", {"YW_HOOK_WINDOWS": "1"}), ("OSTYPE=msys", {"OSTYPE": "msys"})):
                cwd = top / f"c-{branch[:4]}-{how}"
                repo(cwd / "c:" / "repo", branch)
                blocked(want, f"{how}: /c/ commit on {branch} is {'blocked' if want else 'allowed'}",
                        "git -C /c/repo commit -m x", cwd, **env)

    # The Windows folder can hold a space, a quote or `$` (a user name, for one).
    if os.name != "nt":
        for user in ("John Smith", "O'Brien", 'say "hi"', "pay$day"):
            temp = top / user / "Temp"
            temp.mkdir(parents=True)
            repo(temp / "main", "main")
            repo(temp / "feat", "feat/x")
            win = {"YW_HOOK_WINDOWS": "1", "TEMP": str(temp)}
            for form in ("git -C /tmp/{} commit -m x", 'git -C "/tmp/{}" commit -m x',
                         "git -C '/tmp/{}' commit -m x", "cd /tmp/{} && git commit -m x"):
                blocked(True, f"TEMP under {user}: {form} on main is denied", form.format("main"), top, **win)
                blocked(False, f"TEMP under {user}: {form} on feat/x is allowed", form.format("feat"), top, **win)

    # Windows Python reads a pipe in the system code page. The event is UTF-8.
    cp = {"YW_HOOK_WINDOWS": "1", "PYTHONIOENCODING": "cp1252"}
    for text in ("\u201cquoted\u201d", "\u00c1"):
        blocked(False, f"cp1252: {ascii(text)} on feat/x is allowed", f"git commit -m '{text}'", top / "feat", **cp)
    repo(top / "Jos\u00e9" / "main", "main")
    for env in (cp, {"PYTHONIOENCODING": "cp1252"}):
        blocked(True, f"cp1252 {sorted(env)}: commit on main under a non-ASCII folder is denied", "git commit -m x", top / "Jos\u00e9" / "main", **env)

    # A jq that exits 0 without the fields, and a hook_io.py that prints nothing.
    for name, out in (("empty", ""), ("cut", "cmd='git comm"), ("garbage", "}{ nonsense")):
        bad = stand_in(top / name, "jq", f"printf %s {shlex.quote(out)}")
        for command in ("git commit -m x", f"git -C {top / 'main'} commit -m x", "git push -f origin main"):
            blocked(True, f"{name} jq: {command} is blocked", command, top / "main", bad)
    silent = stand_in(top / "silent", "python3", "exit 0")
    blocked(True, "silent hook_io.py: git.exe commit is blocked", "git.exe commit -m x", top / "main", GIT_SAFETY_PYTHON=str(silent / "python3"))
    blocked(False, "failing jq: git status with `commit` in another field is allowed", "git status", top / "main", broken, extra={"description": "before the commit"})
    # Much text after the command line: a reader that stops early must not let the commit pass.
    blocked(True, "failing jq: a commit in a 200 KB event is blocked", "git commit -m x", top / "main", broken, extra={"notes": ["y" * 100] * 2000}, indent=1)

    # Git Bash /tmp is %TEMP%. A TMPDIR set by the user must not move it.
    repo(top / "temp" / "feat", "feat/x")
    (top / "other").mkdir()
    blocked(False, "/tmp/ commit follows TEMP, not TMPDIR", "git -C /tmp/feat commit -m x", top / "other",
                     YW_HOOK_WINDOWS="1", TEMP=str(top / "temp"))

    git("clone", "-q", "-c", "core.autocrlf=true", str(ROOT), str(top / "clone"))
    scripts = list((top / "clone").rglob("*.sh"))
    with_cr = [str(p.relative_to(top / "clone")) for p in scripts if b"\r" in p.read_bytes()]
    check(scripts and not with_cr, f"core.autocrlf=true clone: no CR in {len(scripts)} .sh files {with_cr[:3]}")

    # The Python guards (#839).
    py = top / "py"
    repo(py, "feat/x")
    for guard, command in (("require-code-review", f'cd "$D" && {MERGE}'),
                           ("require-code-review", f'cd "$D" && gh.exe{MERGE[2:]}'),
                           ("no-ai-attribution", f"gh pr create --body '{FOOTER}'"),
                           ("model-rule", "orca orchestration worker-start --spec x"),
                           ("model-rule", "orca.exe orchestration worker-start --spec x"),
                           ("model-rule", "orca.cmd orchestration worker-start --spec x"),
                           ("pii-env-guard", "git add .env"),
                           ("pii-env-guard", "git.exe add .env")):
        expect("blocks", f"{guard}: {command}", guard, command, py)
        expect("blocks", f"{guard}, PYTHONSAFEPATH: {command}", guard, command, py, PYTHONSAFEPATH="1")
    expect("blocks", "gbk console: footer after a CJK letter", "no-ai-attribution",
           f"gh pr create --body '{CJK}{FOOTER}'", py, PYTHONIOENCODING="gbk")
    for tool, key in (("run_command", "CommandLine"), ("send_command_input", "Input")):
        agy = {"toolCall": {"name": tool, "args": {key: "orca.exe orchestration worker-start --spec x"}}}
        expect("blocks", f"agy {key}: orca.exe", "model-rule", "", py, event=agy, argv=("--agy",))

    # A crash on a call that the guard checks blocks. A crash on another call does not.
    crash = top / "crash"
    shutil.copytree(ROOT / "hooks", crash / "hooks", ignore=shutil.ignore_patterns("tests", "__pycache__"))
    shutil.copytree(ROOT / "tools", crash / "tools", ignore=shutil.ignore_patterns("__pycache__"))
    calls = {"require-code-review": [("Bash", "gh pr \\\nme" + "rge 24")],
             "no-ai-attribution": [("Bash", "git status"), ("Bash", "gh.exe pr list")],
             "model-rule": [("Bash", "orca agent launch"), ("Agent", {"subagent_type": "fork"})],
             "pii-env-guard": [("Write", {}), ("Edit", {}), ("NotebookEdit", {}), ("Bash", "echo x > f"),
                               ("Bash", "echo x | tee f"), ("Bash", "git status"),
                               ("Bash", f"cat <<EOF | ssh host\n{PRIVATE}\nEOF")]}
    for guard, rows in calls.items():
        path = crash / "hooks" / f"{guard}.py"
        source = path.read_text(encoding="utf-8")
        line = "    import hook_io; hook_io.run(main)" if "hook_io.run(main)" in source else "    main()"
        path.write_text(source.replace(line + "\n", f"    def main(): raise RuntimeError('crash')\n{line}\n"),
                        encoding="utf-8")
        for tool, command in rows:
            expect("blocks", f"crash {guard} {tool} {command}", guard, command, py, tool=tool, hooks=crash / "hooks")
        expect("exit 1", f"crash {guard}, another call", guard, "ls", py, hooks=crash / "hooks")

    gh = stand_in(top / "gh", "gh", "")
    (gh / "gh").write_text(GH)
    # Windows cannot run a `#!` stand-in for gh.
    if os.name != "nt":
        locale = {"LC_ALL": "C", "PYTHONCOERCECLOCALE": "0", "PYTHONUTF8": "0"}
        for body, want in ((f"PASS\n{CJK}", "passes"), (f"BLOCK {CJK}", "blocks")):
            expect(want, f"non-ASCII review body {ascii(body)}", "require-code-review", MERGE, py,
                   path_dir=gh, VERDICT=body, **locale)
    else:
        print("  SKIP: non-ASCII review body cases (Windows cannot run the gh stand-in)")

    for label, selector in (("slash", "path:C:/w/orch-1"), ("backslash", r"path:C:\w\orch-1")):
        for flags, want in ((ORCH, "passes"), (WORKER, "blocks")):
            expect(want, f"{label} folder selector, {flags}", "model-rule",
                   f"orca agent launch --worktree '{selector}' {flags}", py)

    # `/c/repo` is `c:/repo` under the event cwd, as above.
    if os.name != "nt":
        win = {"YW_HOOK_WINDOWS": "1"}
        here = top / "win"
        repo(here / "c:" / "repo", "feat/x")
        for name, text in (("bad.md", FOOTER), ("ok.md", "text"), ("m.txt", PRIVATE)):
            (here / "c:" / "repo" / name).write_text(text)
        expect("blocks", "footer in a /c/ body file", "no-ai-attribution",
               "gh pr create --body-file /c/repo/bad.md", here, **win)
        # Stays true: passes without the change too.
        expect("passes", "clean /c/ body file", "no-ai-attribution",
               "gh pr create --body-file /c/repo/ok.md", here, **win)
        for command in ("git commit -F /c/repo/m.txt", "cd /c/repo && git commit -F m.txt",
                        "git -C /c/repo commit -F m.txt"):
            expect("blocks", f"private data: {command}", "pii-env-guard", command, here, **win)
        expect("passes", "cd /c/repo merge is judged there", "require-code-review",
               f"cd /c/repo && {MERGE}", here, path_dir=gh, VERDICT="PASS",
               MERGE_DIR=os.path.realpath(here / "c:" / "repo"), **win)

        (here / "c:" / "orch-1" / ".git").mkdir(parents=True)
        (here / "c:" / "orch-1" / "sub").mkdir()
        for flags, want in ((ORCH, "passes"), (WORKER, "blocks")):
            expect(want, f"cd /c/orch-1/sub, {flags}", "model-rule",
                   f"cd /c/orch-1/sub && orca agent launch {flags}", here, **win)
    else:
        print("  SKIP: /c/ folder cases of the Python guards (Windows cannot hold a `c:` folder)")

    # /tmp stays scratch. On Linux `top` is under /tmp too, so each path here is absolute.
    (top / "temp2").mkdir()
    (top / "temp2" / "m.txt").write_text(PRIVATE)
    win = {"YW_HOOK_WINDOWS": "1", "TMPDIR": str(top / "temp2")}
    for command in (f"echo {PRIVATE} > /tmp/x.md", f"cat > /tmp/x.md <<EOF\n{PRIVATE}\nEOF"):
        # Stays true: passes without the change too.
        expect("passes", f"scratch: {command!r}", "pii-env-guard", command, py, **win)
    expect("passes", "Write into the temp folder", "pii-env-guard",
           {"file_path": str(top / "temp2" / "x.md"), "content": PRIVATE}, py, tool="Write", **win)
    expect("blocks", "private data in a /tmp message file", "pii-env-guard",
           "git commit -F /tmp/m.txt", py, **win)
    # Stays true: passes without the change too.
    expect("blocks", "private data to a file outside the temp folder", "pii-env-guard",
           f"echo {PRIVATE} > /srv/out.md", py, **win)

    # A tracked file, with TEMP in a folder that does not hold the repo. The repo
    # must be outside /tmp, which is always scratch.
    if os.name != "nt" and not ROOT.is_relative_to(Path("/tmp").resolve()):
        with tempfile.TemporaryDirectory(dir=ROOT.parent, prefix=".t839-") as out:
            here = Path(out)
            repo(here / "c:" / "repo", "feat/x")
            (here / "c:" / "repo" / ".env").write_text("A=1\n")
            git("-C", str(here / "c:" / "repo"), "add", "-f", ".env")
            expect("blocks", "private data to a tracked /c/ file", "pii-env-guard",
                   f"echo {PRIVATE} > /c/repo/.env", here, YW_HOOK_WINDOWS="1", TEMP=str(top / "temp2"))
            drain()
    else:
        print("  SKIP: tracked /c/ file case (Windows, or the repo is under /tmp)")

    # The PowerShell tool (#840). The session is on feat/x, and `..\main` is on main.
    ps = {"extra": {"tool_name": "PowerShell"}}
    for cd in ("Set-Location", "set-location", "sl", "chdir", "Push-Location", "Set-Location -Path"):
        blocked(True, f"PowerShell: {cd} to main, then commit", rf"{cd} ..\main; git commit -m x", top / "feat", **ps)
    note = "@'\nit's done\n'@"
    for command, cwd in ((f"$m = {note}\nSet-Location ..\\main\ngit commit -m $m", "feat"),
                         ("Set-Location $repo; git commit -m x", "feat"), ("git commit -m x", "main"),
                         ("git `\n  commit -m x", "main"), ("# it's a note\ngit commit -m x", "main")):
        blocked(True, f"PowerShell on {cwd}: {command!r}", command, top / cwd, **ps)
    # Stays true in a session: today no hook runs for a PowerShell call.
    for command in (f"git commit -m {note}", r"cd ..\feat; git commit -m x", r"Set-Location ..\feat; git commit -m x",
                    r"git -C ..\feat commit -m x"):
        blocked(False, f"PowerShell, feature branch: {command!r}", command, top / "feat", **ps)

    body = "gh pr create --body @'\nit's done\n{}\n'@"
    for guard, command in (("pii-env-guard", "git add .env"), ("model-rule", "orca orchestration worker-start --spec x"),
                           ("no-ai-attribution", f"gh pr create --body '{FOOTER}'"),
                           ("no-ai-attribution", body.format(FOOTER)),
                           ("pii-env-guard", f"git commit -m @'\nit's {PRIVATE}\n'@")):
        expect("blocks", f"PowerShell {guard}: {command!r}", guard, command, py, tool="PowerShell")
    # Stays true: passes without the change too.
    for guard in ("no-ai-attribution", "pii-env-guard"):
        expect("passes", f"PowerShell {guard}: clean here-string", guard, body.format("text"), py, tool="PowerShell")
    if os.name != "nt":
        for command, verdict, want in ((MERGE, f"BLOCK {CJK}", "blocks"), (MERGE, "PASS", "passes"),
                                       (f"export SKIP_REVIEW_GATE=1; {MERGE}", "BLOCK 1", "blocks")):
            expect(want, f"PowerShell {command}, verdict {verdict[:5]}", "require-code-review", command, py,
                   tool="PowerShell", path_dir=gh, VERDICT=verdict)
    else:
        print("  SKIP: PowerShell merge cases (Windows cannot run the gh stand-in)")

    drain()

handlers = [h for group in json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]["PreToolUse"]
            for h in group["hooks"] if "git-safety-guard.sh" in h["command"]]
for rule in ("Bash(git *)", "Bash(git.exe *)"):
    check(any(h.get("if") == rule for h in handlers), f"hooks.json runs the guard if {rule}")
for rule in ("PowerShell(git *)", "PowerShell(git.exe *)"):
    check(any(h.get("if") == rule for h in handlers), f"hooks.json runs the guard if {rule}")
groups = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
for name in ("git-safety-guard.sh", "require-code-review.py", "no-ai-attribution.py", "model-rule.py",
             "pii-env-guard.py"):
    runs = any(re.fullmatch(g["matcher"].replace("*", ".*"), "PowerShell")
               and any(name in h["command"] and h.get("if", "PowerShell(").startswith("PowerShell(")
                       for h in g["hooks"]) for g in groups)
    check(runs, f"hooks.json runs {name} for PowerShell")

print(f"RESULT: {len(FAILED)} failed")
raise SystemExit(1 if FAILED else 0)
