#!/usr/bin/env python3
"""Self-test for the blocking hooks with the PowerShell tool (#840)."""
import json
import os
import re
import tempfile
from pathlib import Path

from guard_harness import (CJK, FAILED, FOOTER, GH, MERGE, ORCH, PRIVATE, ROOT, blocked, check, drain,
                           expect, git, repo, stand_in)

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

    # A Push-Location and Pop-Location pair comes back (PR 864 review, F1 and F2).
    sub = top / "feat" / "sub"
    sub.mkdir()
    (sub / "m.txt").write_text(PRIVATE)
    for command in ("Push-Location sub; git status; Pop-Location; git commit -m x",
                    "Push-Location sub\ngit status\nPop-Location\ngit commit -m x",
                    "Push-Location sub; git status; Pop-Location; git push",
                    "Push-Location sub; try { git status } finally { Pop-Location }; git commit -m x",
                    "Push-Location sub && git status && Pop-Location && git commit -m x",
                    "Push-Location; git status; Pop-Location; git commit -m x",
                    r"Push-Location; cd ..\main; Pop-Location; git commit -m x",
                    r"Push-Location sub; Push-Location ..\..\main; Pop-Location; Pop-Location; git commit -m x",
                    r"Push-Location sub; cd ..\..\main; Pop-Location -PassThru; git commit -m x",
                    r"Push-Location ..\main; if ($?) { git status; Pop-Location }; git commit -m x",
                    "pushd sub; git status; popd; git commit -m x"):
        blocked(False, f"PowerShell pair on feat: {command!r}", command, top / "feat", **ps)
    for command, cwd in ((r"Push-Location ..\main; Push-Location ..\feat; Pop-Location; git commit -m x", "feat"),
                         (r"Push-Location sub; cd ..\..\main; git commit -m x; Pop-Location", "feat"),
                         (r"if ($?) { Push-Location ..\main }; git commit -m x; Pop-Location", "feat"),
                         (r"pushd ..\main; git commit -m x; popd", "feat"),
                         (r"Push-Location ..\main; git commit -m x", "feat"),
                         ("Pop-Location; git commit -m x", "main"),
                         (r"Set-Location ..\feat & git commit -m x", "main")):
        blocked(True, f"PowerShell pair on {cwd}: {command!r}", command, top / cwd, **ps)
    for command in ("Push-Location sub; git commit -F m.txt", "Push-Location sub; git commit -F m.txt; Pop-Location",
                    "Push-Location sub; gh pr create --title t --body-file m.txt", "pushd sub; git commit -F m.txt; popd"):
        expect("blocks", f"PowerShell: {command!r}", "pii-env-guard", command, top / "feat", tool="PowerShell")
    (top / "orch-1" / ".git").mkdir(parents=True)
    expect("passes", "PowerShell: agent launch after Push-Location", "model-rule",
           f"Push-Location '{top / 'orch-1'}'; orca agent launch {ORCH}", py, tool="PowerShell")
    # `&` in the middle of a line ends a command (N0).
    expect("blocks", "PowerShell: worker start after `&`", "model-rule",
           "git status & orca orchestration worker-start --spec x", py, tool="PowerShell")

    (py / "sub").mkdir()
    (py / "sub" / "m.txt").write_text(PRIVATE)
    # agy on Windows: a `Bash` call with the adapter's shell mark reads as the PowerShell tool does.
    mark = {"command_shell": "powershell"}
    for command, cwd in ((r"Set-Location ..\main; git commit -m x", "feat"), (r"sl ..\main; git commit -m x", "feat"),
                         ("git `\n  commit -m x", "main")):
        blocked(True, f"marked call on {cwd}: {command!r}", command, top / cwd, extra=mark, YW_HOOK_WINDOWS="1")

    def marked(want, guard, command, **env):
        event = {"tool_name": "Bash", "session_id": "t", "cwd": str(py), "tool_input": {"command": command}, **mark}
        expect(want, f"marked {guard}: {command[:40]!r}", guard, command, py, event=event, **env)

    for command in ("if ($?) {git add .env}", "Push-Location sub; git commit -F m.txt"):
        marked("blocks", "pii-env-guard", command)
    if os.name != "nt":
        # The checks pass in the session folder only, so a `Set-Location` that is not read lets the merge pass.
        marked("blocks", "require-code-review", rf"Set-Location ..\main; {MERGE}", path_dir=gh, VERDICT="PASS",
               MERGE_DIR=os.path.realpath(py))
        marked("blocks", "require-code-review", f"export SKIP_REVIEW_GATE=1; {MERGE}", path_dir=gh, VERDICT="BLOCK 1")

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
        for command in (f"Push-Location sub; git status; Pop-Location; {MERGE}",
                        f"Push-Location sub\ngit status\nPop-Location\n{MERGE}"):
            expect("passes", f"PowerShell reviewed merge: {command!r}", "require-code-review", command, py,
                   tool="PowerShell", path_dir=gh, VERDICT="PASS", MERGE_DIR=os.path.realpath(py))
    else:
        print("  SKIP: PowerShell merge cases (Windows cannot run the gh stand-in)")

    expect("blocks", "PowerShell: bundled needs-you ask", "needs-you-atomicity-guard",
           "orca bot item set 7 --status needs-you --ask 'Keep A? Or pick B?'", py, tool="PowerShell")
    expect("passes", "PowerShell: separate needs-you asks", "needs-you-atomicity-guard",
           "orca bot item set 7 --status needs-you --ask 'Keep A?' --ask 'Pick B?'", py, tool="PowerShell")

    # The plan and template checks read a PowerShell call as Bash text. `strict` has templates, `lax` has none.
    template = "## ELI5\n\n## Testing\n"
    good, bad = "'## ELI5\nSmall change.\n\n## Testing\nAll pass.'", "'no sections'"
    offline = {"YW_PR_TEMPLATE_NO_REMOTE": "1", "YW_ISSUE_TEMPLATE_NO_REMOTE": "1"}
    for name in ("strict", "lax"):
        repo(top / name, "feat/x")
        git("-C", str(top / name), "remote", "add", "origin", f"https://github.com/acme/{name}.git")
    (top / "strict" / ".github" / "ISSUE_TEMPLATE").mkdir(parents=True)
    (top / "strict" / ".github" / "pull_request_template.md").write_text(template)
    (top / "strict" / ".github" / "ISSUE_TEMPLATE" / "t.md").write_text(f"---\nname: T\nabout: t\n---\n\n{template}")
    asked = top / "asked.log"
    failing = stand_in(top / "failing-gh", "gh", f"echo \"$*\" >> '{asked}'\nexit 1")

    def both(want, guard, command):
        """One command as the PowerShell tool and as a marked call. Both read the same."""
        for tool, extra in (("PowerShell", {}), ("Bash", mark)):
            event = {"tool_name": tool, "session_id": "t", "cwd": str(top / "strict"),
                     "tool_input": {"command": command}, **extra}
            expect(want, f"{tool} {guard}: {command[:60]!r}", guard, command, top / "strict", event=event,
                   path_dir=failing, **offline)

    pair = "Push-Location ..\\lax\ngit status\nPop-Location\n"
    for guard, noun in (("pr-template-guard", "pr"), ("issue-template-guard", "issue")):
        head = f"gh {noun} create -t t"
        for want, command in (("passes", f"{head} `\n-b {good}"), ("blocks", f"{head} `\n-b {bad}"),
                              ("passes", f"{head} -b @'\n## ELI5\nit's small.\n\n## Testing\nAll pass.\n'@"),
                              ("blocks", f"Get-Date\n{head} -b {bad}"), ("blocks", f"{pair}{head} -b {bad}"),
                              ("blocks", f"{pair.strip()}; {head} -b {bad}".replace("\n", "; ")),
                              ("passes", f"{pair}{head} -b {good}"),
                              ("passes", f"Push-Location ..\\lax\n{head} -b '## ELI5\nText.'\nPop-Location")):
            both(want, guard, command)
    if os.name != "nt":
        for command in ("gh issue `\ndevelop 5", f"{pair}gh issue develop 5"):
            both("blocks", "loop1-plan-guard", command)

    drain()
    if os.name != "nt":
        text = asked.read_text() if asked.exists() else ""
        check("acme/strict" in text and "acme/lax" not in text, "PowerShell loop1-plan-guard: asks for the session repo")

groups = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
handlers = [h for group in groups for h in group["hooks"] if "git-safety-guard.sh" in h["command"]]
check(any(h.get("if") == "PowerShell(*git*)" for h in handlers), "hooks.json runs the guard if PowerShell(*git*)")
groups = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
for name in ("git-safety-guard.sh", "require-code-review.py", "no-ai-attribution.py", "model-rule.py",
             "pii-env-guard.py", "needs-you-atomicity-guard.py"):
    runs = any(re.fullmatch(g["matcher"].replace("*", ".*"), "PowerShell")
               and any(name in h["command"] and h.get("if", "PowerShell(").startswith("PowerShell(")
                       for h in g["hooks"]) for g in groups)
    check(runs, f"hooks.json runs {name} for PowerShell")

print(f"RESULT: {len(FAILED)} failed")
raise SystemExit(1 if FAILED else 0)
