#!/usr/bin/env python3
"""Self-test for tmp-body-guard.py. Run it after any edit to that hook."""
import importlib.util
import json
import ntpath
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HOOK = str(Path(__file__).resolve().parent.parent / "tmp-body-guard.py")
BLOCK, ALLOW = 2, 0
TMPDIR = "/var/folders/ab/cd/T/"
SCRATCH = "/private/tmp/claude-504/s/123/scratchpad"

CASES = [
    # one block case per gh verb, and git commit -F
    ("pr create", BLOCK, "gh pr create -t x --body-file /tmp/pr.md"),
    ("pr edit", BLOCK, "gh pr edit 5 -F /tmp/body.md"),
    ("pr comment", BLOCK, "gh pr comment 5 --body-file=/private/tmp/body.md"),
    ("pr review", BLOCK, "gh pr review 5 --comment -F/tmp/msgs"),
    ("issue create", BLOCK, "gh issue create -t x -F $TMPDIR/issue.md"),
    ("issue edit", BLOCK, 'gh issue edit 5 --body-file "${TMPDIR}body.md"'),
    ("issue comment", BLOCK, "gh issue comment 5 -F %snote.md" % TMPDIR),
    ("git commit -F", BLOCK, "git commit -F /tmp/msg.txt"),
    # other spellings and ways to the same file
    ("git commit --file", BLOCK, "git -C /x commit --file=/tmp/msg"),
    ("bundled -qF", BLOCK, "git commit -qF /tmp/msg"),
    ("gh -R first", BLOCK, "gh -R o/r pr create -F /tmp/pr.md"),
    ("after &&", BLOCK, "echo hi > /tmp/pr.md && gh pr create -F /tmp/pr.md"),
    ("variable with a fixed path", BLOCK, 'f=/tmp/pr.md; gh pr create -F "$f"'),
    ("variable under TMPDIR", BLOCK, 'f="$TMPDIR/pr.md"\ngit commit -F "$f"'),
    ("cd then relative", BLOCK, "cd /tmp && gh pr create -F pr.md"),
    ("cd then dot name", BLOCK, r"cd /tmp && gh pr create -F '.\pr.md'"),
    ("in a substitution", BLOCK, "url=$(gh pr create -F /tmp/pr.md)"),
    ("number is no random part", BLOCK, "gh pr create -F /tmp/pr-642.md"),
    ("word and number", BLOCK, "gh pr create -F /tmp/issue642.md"),
    ("literal XXXXXX", BLOCK, "gh pr create -F /tmp/pr.XXXXXX.md"),
    ("heredoc writes it, then create", BLOCK,
     "cat > /tmp/pr.md <<'EOF'\nit's done\nEOF\ngh pr create -F /tmp/pr.md"),
    # each allowed shape
    ("message that starts with F", ALLOW, "cd /tmp/x.d && git commit -mFix"),
    ("mktemp path", ALLOW, "gh pr create -F /tmp/pr.Ab3dE9"),
    ("mktemp -t path on macOS", ALLOW,
     "git commit -F %spr.XXXXXX.k3Jd8sLq1a" % TMPDIR),
    ("variable from mktemp", ALLOW,
     'f=$(mktemp -t pr.XXXXXX); gh pr create --body-file "$f"'),
    ("quoted substitution", ALLOW,
     'f="$(mktemp -t pr.XXXXXX)"\ngit commit -F "$f"'),
    ("unset variable", ALLOW, 'gh pr create -F "$f"'),
    ("scratchpad", ALLOW, "gh pr create -F %s/pr.md" % SCRATCH),
    ("directly in a claude- folder", ALLOW,
     "gh pr create -F /private/tmp/claude-504/pr.md"),
    ("outside the temp dirs", ALLOW, "gh pr create -F docs/pr.md"),
    ("nested below tmp", ALLOW, "gh pr create -F /tmp/work/pr.md"),
    ("inline body", ALLOW, 'gh pr create --body "see /tmp/pr.md"'),
    ("inline message", ALLOW, 'git commit -m "drop -F /tmp/msg"'),
    ("stdin", ALLOW, "gh pr create -F -"),
    ("another verb", ALLOW, "gh pr view 5 -F /tmp/pr.md"),
    ("gh api field flag", ALLOW, "gh api x -F /tmp/pr.md"),
    ("another git command", ALLOW, "git tag -F /tmp/msg v1"),
    ("only a mention", ALLOW, "echo gh pr create -F /tmp/pr.md"),
    ("heredoc text", ALLOW,
     "cat > notes.md <<'EOF'\ngh pr create -F /tmp/pr.md\nEOF"),
]


def run(payload, home):
    env = dict(os.environ, HOME=home, USERPROFILE=home, TMPDIR=TMPDIR)
    return subprocess.run([sys.executable, HOOK], input=payload, env=env,
                          cwd=home, capture_output=True, text=True)


def bash(command):
    return json.dumps({"tool_name": "Bash", "cwd": "/",
                       "tool_input": {"command": command}})


def other_path_rules():
    """Run CASES again with the Windows path rules. Only for a child process:
    it changes os.path for the full process."""
    spec = importlib.util.spec_from_file_location("guard", HOOK)
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    guard._shell()  # load the helper hooks before os.path changes
    guard.os.path = ntpath
    checks = [(n, w, c, TMPDIR) for n, w, c in CASES]
    checks.append(("temp folder is the root", ALLOW,
                   "gh pr create -F /pr.md", "/"))
    failures = 0
    for name, want, command, tmpdir in checks:
        os.environ["TMPDIR"] = tmpdir
        got = BLOCK if guard.shared_paths(command, "/") else ALLOW
        if got != want:
            failures += 1
            print(f"FAIL other path rules want={want} got={got}  {name}")
    sys.exit(1 if failures else 0)


def main():
    failures = 0
    with tempfile.TemporaryDirectory() as home:
        checks = [(n, w, bash(c)) for n, w, c in CASES] + [
            ("non-Bash tool", ALLOW,
             json.dumps({"tool_name": "Read", "tool_input": {}})),
            ("malformed stdin", ALLOW, "{not json"),
        ]
        for name, want, payload in checks:
            got = run(payload, home)
            fix = 'f=$(mktemp -t pr.XXXXXX)' in got.stderr
            if got.returncode != want or fix != (want == BLOCK):
                failures += 1
                print(f"FAIL want={want} got={got.returncode}  {name}  "
                      f"stderr={got.stderr.strip()!r}")
        Path(home, ".handrail.toml").write_text(
            "[rules]\ntmp_body_path = false\n")
        if run(bash(CASES[0][2]), home).returncode != ALLOW:
            failures += 1
            print("FAIL the off switch did not turn the rule off")
    child = [sys.executable, __file__, "--other-path-rules"]
    if subprocess.run(child).returncode:
        failures += 1
    print("tmp-body-guard: all checks pass" if not failures
          else f"tmp-body-guard: {failures} FAILED")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    other_path_rules() if "--other-path-rules" in sys.argv else main()
