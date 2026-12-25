#!/usr/bin/env python3
"""Self-test: the forms of a git command that hooks/pii-env-guard.py reads."""
import sys
import tempfile
from pathlib import Path

from guard_harness import FAILED, PRIVATE, drain, expect, repo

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

sys.exit(1 if FAILED else 0)
