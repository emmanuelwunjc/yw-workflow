#!/usr/bin/env python3
"""Self-test: the forms of a write or command that hooks/pii-env-guard.py reads."""
import json
import os
import shlex
import sys
import tempfile
from pathlib import Path

from guard_harness import FAILED, PRIVATE, check, drain, expect, git, repo

HOOKS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOOKS))
import pii_words  # noqa: E402

# Invented, and no known sample key. Built from parts for the repo scans.
KEY = "AKIA" + "Q7ZP3MWK9RTB2XVD"

BOTH = ("Bash", "PowerShell")


def case(want, command, cwd, *tools):
    for tool in tools:
        label = f"{tool}: {command.replace(PRIVATE, '<address>')}"
        expect(want, label, "pii-env-guard", command, cwd, tool=tool)


with tempfile.TemporaryDirectory() as tmp:
    top = Path(tmp) / "feat"
    repo(top, "feat/x")
    (top / "msg.txt").write_text(PRIVATE, encoding="utf-8")

    # A second command after `&`, and a command inside `$(`.
    case("blocks", "git status & git add .env", top, "Bash")
    case("blocks", "$(git add .env)", top, *BOTH)

    # PowerShell forms in front of git.
    for command in ("$null = git add .env",
                    "$r=git add .env",
                    f"$r = git commit -m '{PRIVATE}'",
                    "[void](git add .env)",
                    ". git add .env",
                    "$env:X = git add .env",
                    "$a.b = git add .env",
                    "[string]$r = git add .env",
                    "[string]$r=git add .env",
                    "$x += git add .env",
                    "$x+=git add .env",
                    "$r= git add .env"):
        case("blocks", command, top, "PowerShell")

    # Shell words in front of git.
    for command in ("if true; then git add .env; fi",
                    "if git add .env; then true; fi",
                    "while true; do git add .env; done",
                    "if false; then true; else git add .env; fi",
                    "! git add .env",
                    "{ git add .env; }"):
        case("blocks", command, top, "Bash")

    # Both splitters count: the old one keeps `$(cat ...)` in one piece.
    case("blocks", "git add .env &>/dev/null", top, "Bash")
    case("blocks", "git commit -m $(cat msg.txt)", top, "Bash")

    case("passes", "git status 2>&1", top, *BOTH)
    case("passes", "git status && git log", top, *BOTH)
    case("passes", "$null = git add src/a.py", top, "PowerShell")
    case("passes", "git commit -m 'a; git add .env'", top, *BOTH)
    # The general GitHub ssh address after an escape in a string (#901). A
    # commit message, because a redirect in /tmp is exempt.
    ssh = "git" + chr(64) + "github.com"
    for escape in (r"\n", r"\t", r"\r"):
        case("passes", f"git commit -m 'x{escape}{ssh}'", top, "Bash")
    other = "someone" + chr(64) + "github.com"
    case("blocks", "git commit -m 'x\\n" + other + "'", top, "Bash")
    case("blocks", f"git commit -m 'n{ssh}'", top, "Bash")
    drain()


def call(want, label, tool, tool_input, cwd):
    expect(want, label, "pii-env-guard", tool_input, cwd, tool=tool)


def outside_scratch():
    """A temp parent outside /tmp, which the guard skips. On Linux the default is /tmp."""
    default = Path(tempfile.gettempdir()).resolve()
    scratch = (Path("/tmp").resolve(), Path("/private/tmp").resolve())
    if not any(default.is_relative_to(s) for s in scratch):
        return str(default)
    return os.environ.get("RUNNER_TEMP") or "/var/tmp"


with tempfile.TemporaryDirectory(dir=outside_scratch()) as tmp:
    top = Path(tmp) / "feat"
    repo(top, "feat/x")
    (top / "app.py").write_text("x = 1\n", encoding="utf-8")
    git("-C", str(top), "add", "app.py")

    # The control write and the six forms of the ticket.
    for value in (KEY, PRIVATE):
        kind = "key" if value == KEY else "address"
        write = {"file_path": str(top / "app.py"), "content": value}
        call("blocks", f"control Write, {kind}", "Write", write, top)
        edit = {"file_path": str(top / "app.py"), "edits": [{"old_string": "x = 1", "new_string": value}]}
        call("blocks", f"MultiEdit, {kind}", "MultiEdit", edit, top)
        gh = f"gh issue create --title t --body '{value}'"
        for command in (f"bash -c {shlex.quote(gh)}", f"env -u FOO {gh}", f"command -- {gh}", f"timeout 10 {gh}"):
            case("blocks", command, top, "Bash")

    # A `.env` link: the real file decides.
    env = top / ".env"
    content = {"file_path": str(env), "content": KEY}
    env.symlink_to(top / "app.py")
    call("blocks", "Write .env link to a tracked file", "Write", content, top)
    case("blocks", f"echo {KEY} > .env", top, "Bash")
    drain()
    env.unlink()
    call("passes", "Write plain untracked .env", "Write", content, top)
    drain()
    env.symlink_to(top / ".env.local")
    call("passes", "Write .env link to an untracked .env.local", "Write", content, top)
    drain()
    env.unlink()
    env.symlink_to(env)
    call("blocks", "Write .env link loop", "Write", content, top)
    drain()
    env.unlink()

    # MultiEdit: each edit is compared on its own.
    def multi(want, label, *pairs):
        edits = [{"old_string": old, "new_string": new} for old, new in pairs]
        call(want, label, "MultiEdit", {"file_path": str(top / "app.py"), "edits": edits}, top)

    multi("passes", "MultiEdit keeps a value", (f"a {KEY}", f"b {KEY}"))
    multi("passes", "MultiEdit removes a value", (KEY, "gone"), ("x", "y"))
    multi("blocks", "MultiEdit removes and adds", (KEY, "gone"), ("x", KEY))
    call("blocks", "MultiEdit that crashes the guard", "MultiEdit",
         {"file_path": str(top / "app.py"), "edits": [1]}, top)

    # Permitted through the same readers.
    case("passes", f"bash -c 'echo {KEY} > /tmp/pii-forms.txt'", top, "Bash")
    for command in ("env -u FOO gh issue create --title t --body clean",
                    "timeout 10 gh issue view 1", "eval 'echo hello'", "command -v git"):
        case("passes", command, top, "Bash")

    # The shared shell and `eval` readers.
    gh = f"gh issue create --title t --body {KEY}"
    for shell in ("bash -c --", "bash -e -c", "bash -ce", "eval"):
        case("blocks", f"{shell} {shlex.quote(gh)}", top, "Bash")

    # Past the fixed depth the script text itself is scanned.
    nested = f"echo {KEY} > app.py"
    for _ in range(6):
        nested = f"bash -c {shlex.quote(nested)}"
    case("blocks", nested, top, "Bash")

    # A leading word that only the guard's own test drops.
    case("blocks", f"1A=2 {gh}", top, "Bash")

    # A nested script runs in the folders of the outer command.
    (top / "sub").mkdir()
    (top / "sub" / "m.txt").write_text(KEY, encoding="utf-8")
    inner = "gh issue create --title t --body-file m.txt"
    case("blocks", f"cd sub && bash -c {shlex.quote(inner)}", top, "Bash")

    # A script inside a script is read as a command, so its message file is read.
    inner = "gh issue create --title t --body-file sub/m.txt"
    case("blocks", f"bash -c {shlex.quote('bash -c ' + shlex.quote(inner))}", top, "Bash")

    # A redirect in front of the shell does not hide its script.
    home = "/" + "Users" + "/somebody/notes"
    inner = f'gh issue create --title t --body "see {home}"'
    case("blocks", f">/dev/null bash -c {shlex.quote(inner)}", top, "Bash")

    # A script from a here-document is read with its body.
    case("blocks", f"""eval "$(cat <<'E'\necho {KEY} > app.py\nE\n)\"""", top, "Bash")
    drain()

entries = [(group.get("matcher", ""), hook)
           for group in json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
           for hook in group["hooks"] if hook["command"].endswith("/pii-env-guard.py")]
check(any("MultiEdit" in matcher.split("|") and hook.get("onFailure") == "block" for matcher, hook in entries),
      "hooks.json runs the guard for MultiEdit and blocks on a failure")

pii_words.shell_script = lambda shell, args: "shell stub"
pii_words.eval_text = lambda args: "eval stub"
check(pii_words.nested_scripts("bash -c x; eval y") == ["shell stub", "eval stub"], "nested_scripts uses the shared readers")

sys.exit(1 if FAILED else 0)
