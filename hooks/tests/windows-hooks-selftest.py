#!/usr/bin/env python3
"""Self-test for the blocking hooks on Windows (#591, #839).

A `jq` stand-in gives the CRLF and failure cases on any OS. The CR check
clones HEAD, so commit a change to .gitattributes before you run it.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from guard_harness import (CJK, FAILED, FOOTER, GH, MERGE, ORCH, PRIVATE, ROOT, WORKER, blocked, check, drain,
                           expect, git, later, repo, stand_in)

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

    # A quoted full path, upper case names and a byte order mark (#857, #860).
    # With no repo to read, a merge only warns. A repo that only the shell knows blocks it.
    args = MERGE[2:] + ' -R "$R"'
    for command in (f'"/usr/local/bin/gh"{args}', f"'/opt/my tools/gh.exe'{args}", f'"/home/O\'Brien/gh"{args}',
                    f'cd x && "/usr/bin/gh"{args}',
                    f'echo a\n"/usr/bin/gh"{args}', f'( "/usr/bin/gh"{args} )'):
        expect("blocks", f"quoted path: {command!r}", "require-code-review", command, py)
    for lead in ("if true; then", "!", "{", "sudo", "nohup", "env", "env -u X", "command", "time", "timeout 60",
                 "timeout 5m", "timeout -k 5 10", 'A="b c"', "A=b"):
        expect("blocks", f"quoted path after {lead}", "require-code-review", f'{lead} "/usr/bin/gh"{args}', py)
    expect("blocks", "PowerShell & with a single-quoted path", "require-code-review",
           f"& 'C:\\Program Files\\GitHub CLI\\gh.exe'{args}", py, tool="PowerShell")
    expect("blocks", "quoted path: git", "pii-env-guard", '"/usr/bin/git" add .env', py)
    expect("blocks", "quoted path: orca", "model-rule", '"/opt/Orca/orca.cmd" orchestration worker-start --spec x', py)
    win = {"YW_HOOK_WINDOWS": "1"}
    for guard, command in (("require-code-review", f"GH.EXE{args}"),
                           ("require-code-review", f'"C:/Program Files/GitHub CLI/GH.EXE"{args}'),
                           ("model-rule", "ORCA.CMD orchestration worker-start --spec x"),
                           ("pii-env-guard", "GIT.EXE add .env")):
        expect("blocks", f"upper case: {command}", guard, command, py, **win)
    for guard, command in (("require-code-review", "gh" + args), ("no-ai-attribution", f"gh pr create --body '{FOOTER}'"),
                           ("model-rule", "orca orchestration worker-start --spec x"),
                           ("pii-env-guard", "git add .env")):
        expect("blocks", f"byte order mark: {guard}", guard, command, py, encoding="utf-8-sig")
    # Stays true: passes without the change too.
    message = "git commit -m 'call \"C:/Program Files/GitHub CLI/gh.exe\", not (\"bin/git\")'"
    for guard in ("require-code-review", "no-ai-attribution", "model-rule", "pii-env-guard"):
        for command in (message, f'rg "{MERGE[:-3]}"', 'echo "bin/gh" 24'):
            expect("passes", f"{guard} allows {command}", guard, command, py, **win)
    blocked(False, "git-safety-guard allows a quoted path in a message", message, top / "feat", **win)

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

    # When hook_io.py is missing or has a syntax error, each Python guard exits 2 with one clear stderr line (#1049).
    def run_hook_io_fail(script_path):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        event = {"tool_name": "Bash", "session_id": "t", "cwd": str(py), "tool_input": {"command": "git status"}}
        return subprocess.run(
            [sys.executable, str(script_path)],
            env=env,
            cwd=py,
            timeout=60,
            input=json.dumps(event).encode("utf-8"),
            capture_output=True,
        )

    for mode in ("missing", "syntax-error"):
        broken_io = top / f"hook-io-{mode}"
        shutil.copytree(ROOT / "hooks", broken_io / "hooks", ignore=shutil.ignore_patterns("tests", "__pycache__"))
        shutil.copytree(ROOT / "tools", broken_io / "tools", ignore=shutil.ignore_patterns("__pycache__"))
        io_copy = broken_io / "hooks" / "hook_io.py"
        if mode == "missing":
            io_copy.unlink()
        else:
            io_copy.write_text("def broken(:\n", encoding="utf-8")
        for guard in ("require-code-review", "no-ai-attribution", "model-rule", "pii-env-guard"):
            script_name = f"{guard}.py"

            def judge_io_fail(run, label=f"hook_io {mode}: {script_name}", name=script_name):
                err = run.stderr.decode("utf-8", errors="replace").strip()
                lines = err.splitlines()
                ok = (
                    run.returncode == 2
                    and len(lines) == 1
                    and name in lines[0]
                    and "hook_io.py" in lines[0]
                    and "Traceback" not in err
                )
                return ok, f"{label}: exit 2 + single stderr line naming {name} and hook_io.py (got exit {run.returncode}, stderr={err!r})"

            later(judge_io_fail, run_hook_io_fail, broken_io / "hooks" / script_name)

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

    drain()

handlers = [h for group in json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]["PreToolUse"]
            for h in group["hooks"] if "git-safety-guard.sh" in h["command"]]
check(any("if" not in h for h in handlers), "hooks.json runs the guard for each Bash command")
print(f"RESULT: {len(FAILED)} failed")
raise SystemExit(1 if FAILED else 0)
