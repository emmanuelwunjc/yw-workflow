#!/usr/bin/env python3
"""Self-test for the blocking hooks with the PowerShell tool (#840)."""
import json
import os
import re
import tempfile
from pathlib import Path

from guard_harness import (CJK, FAILED, FOOTER, GH, MERGE, PRIVATE, ROOT, blocked, check, drain,
                           expect, repo, stand_in)

with tempfile.TemporaryDirectory() as tmp:
    top = Path(tmp)
    repo(top / "main", "main")
    repo(top / "feat", "feat/x")
    py = top / "py"
    repo(py, "feat/x")
    gh = stand_in(top / "gh", "gh", "")
    (gh / "gh").write_text(GH)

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
    # The call operator and a script block brace (PR 864 review, B1).
    for command in ("& git add .env", "git status; & git add .env", "if ($?) { git add .env }",
                    "if ($?) {git add .env}", f"& git commit -m '{PRIVATE}'", f"if ($?) {{ git commit -m '{PRIVATE}' }}"):
        expect("blocks", f"PowerShell: {command!r}", "pii-env-guard", command, py, tool="PowerShell")
    # Stays true: passes without the change too. `2>&1` and `${name}` are not a call or a block.
    for command in (r"& git add .\src\a.py", "if ($?) { git status }", f"echo {PRIVATE} 2>&1", "echo ${a>b}"):
        expect("passes", f"PowerShell: {command!r}", "pii-env-guard", command, py, tool="PowerShell")
    for command in ("& Set-Location ..\\main; git commit -m x", "if ($?) { git commit -m x }",
                    "if ($?) { Set-Location ..\\main; git commit -m x }", "git status && & sl ..\\main && git commit -m x"):
        cwd = "main" if command.startswith("if ($?) { git") else "feat"
        blocked(True, f"PowerShell on {cwd}: {command!r}", command, top / cwd, **ps)
    for command in ("if ($?) { git commit -m x }", "& git commit -m x"):
        blocked(False, f"PowerShell, feature branch: {command!r}", command, top / "feat", **ps)

    # Pop-Location goes back (B2).
    back = r"Push-Location ..\{} && git status && Pop-Location && git commit -m x"
    blocked(True, "PowerShell on main: commit after Pop-Location", back.format("feat"), top / "main", **ps)
    blocked(False, "PowerShell on feat: commit after Pop-Location", back.format("main"), top / "feat", **ps)

    # An escape for a new line, a tab or a CR does not join the next word (B3).
    token = "ghp_" + "a1B2" * 9
    billing = "-".join(("01A2B3", "4C5D6E", "7F8A9B"))
    for command in (f'git commit -m "title`n`n{token}"', f'git commit -m "title`t{billing}"',
                    f'git commit -m "title`r{token}"', f"git commit -m title`n{token}",
                    f'git commit -m @"\ntitle`n{token}\n"@'):
        expect("blocks", f"PowerShell escape: {command[:28]!r}", "pii-env-guard", command, py, tool="PowerShell")
    # Stays true: passes without the change too.
    expect("passes", "PowerShell escape: clean message", "pii-env-guard", 'git commit -m "a`n`tb"', py, tool="PowerShell")

    if os.name != "nt":
        for command, verdict, want in ((MERGE, f"BLOCK {CJK}", "blocks"), (MERGE, "PASS", "passes"),
                                       (f"export SKIP_REVIEW_GATE=1; {MERGE}", "BLOCK 1", "blocks")):
            expect(want, f"PowerShell {command}, verdict {verdict[:5]}", "require-code-review", command, py,
                   tool="PowerShell", path_dir=gh, VERDICT=verdict)
        # `..\other` passes its checks. The session folder, `py`, does not.
        repo(top / "other", "feat/y")
        expect("blocks", "PowerShell merge after Pop-Location", "require-code-review",
               rf"Push-Location ..\other; git pull; Pop-Location; {MERGE}", py, tool="PowerShell", path_dir=gh,
               VERDICT="PASS", MERGE_DIR=os.path.realpath(top / "other"))
    else:
        print("  SKIP: PowerShell merge cases (Windows cannot run the gh stand-in)")

    drain()

groups = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
handlers = [h for group in groups for h in group["hooks"] if "git-safety-guard.sh" in h["command"]]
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
