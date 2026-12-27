#!/usr/bin/env python3
"""Refuse a `gh` or `git push` write to a repo on the no-write list (#922).

PreToolUse for Bash and PowerShell, in a bot home or an Orca terminal. The list
is in the user setting file only, `~/.handrail.toml` or `.json`:

    [no_write]
    repos = ["example-org/public-tool"]

    [no_write.owning_bot]
    "example-org/public-tool" = "sample-bot"

The owning bot writes only with NO_WRITE_OWNER_YES=1 as the first word of that
one command, in a session that started in its home. The guard errs toward
refusing: a target that it cannot read, or an error here, refuses the command.
Limits: docs/HOOKS.md, "No-write list". Self-tests:
hooks/tests/no-write-guard*-selftest.py
"""
import json
import os
import re
import sys
from pathlib import Path

try:
    HERE = Path(__file__).resolve().parent
    sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
    import hook_io
    from gh_shell_lib import normalize_repo
    from local_review import REPO_NAME, load_setting
    from no_write_scan import holds_text, scan
    import no_write_targets
    IMPORT_ERROR = None
except BaseException as why:
    IMPORT_ERROR = why

TABLE = "no_write"
YES = "NO_WRITE_OWNER_YES=1"
# For a guard that cannot run, so they need no module of its own.
CRUDE = re.compile(r"\bgh\b|\bgit\b[\s\S]*\b(?:push|send-pack|subtree)\b", re.IGNORECASE)
JOINTS = re.compile(r"""\\\r?\n|\$(?=['"])|['"\\]""")  # a line end or a quote inside a word
# A PowerShell way to set a variable that moves where `gh` or `git` writes.
PS_ENV = re.compile(
    r"\$\{?env:(?:GH_REPO|GIT_\w+)\}?\s*\+?=|\b(?:Set-Item|New-Item|si|ni)\b[^\n;|]*\benv:\\?(?:GH_REPO|GIT_)"
    r"|SetEnvironmentVariable\(\s*['\"](?:GH_REPO|GIT_)", re.IGNORECASE)
DRAFT = "Do not write there. Give the owner a draft instead."


def refuse(text):
    print(f"BLOCKED: no-write rule. {text}", file=sys.stderr)
    sys.exit(2)


def bots():
    return (Path.home() / ".orca" / "bots").resolve()


def in_scope(*folders):
    """True in an Orca terminal, or when a folder is in a bot home."""
    if os.environ.get("ORCA_TERMINAL_HANDLE"):
        return True
    return any(folder and bots() in Path(folder).resolve().parents for folder in folders)


def read_list():
    """(listed names, owning bots, the note for a damaged list, the broken file or None)."""
    path, data, names_table = load_setting(TABLE)
    if data is None:
        return set(), {}, "", path if names_table else None
    if TABLE not in data:
        return set(), {}, "", None
    table = data[TABLE]
    repos = table.get("repos") if isinstance(table, dict) else None
    if not isinstance(repos, list):
        return set(), {}, "", path
    good = [normalize_repo(r) for r in repos if isinstance(r, str) and r.isascii() and REPO_NAME.fullmatch(r)]
    names = set(good) - {None}
    damaged = len(good) != len(repos) or None in good
    if damaged and not names:
        return set(), {}, "", path
    owners = table.get("owning_bot", {})
    if not isinstance(owners, dict) or not all(
            isinstance(v, str) and re.fullmatch(r"[\w-][\w.-]*", v) for v in owners.values()):
        owners = {}
    note = f" One entry of the list in {path} is damaged." if damaged else ""
    return names, {str(k).lower(): v for k, v in owners.items()}, note, None


def owner_yes(write, listed, owners, start):
    """True for the owning bot with the yes on this one command."""
    if write.unreadable or write.command.first != YES or not start or not os.path.isabs(start):
        return False
    folder = Path(start).resolve()
    for repo in listed:
        home = (bots() / owners[repo]).resolve() if repo in owners else None
        if home is None or (folder != home and home not in folder.parents):
            return False
    return bool(listed)


def main(event):
    tool_input = event.get("tool_input")
    if event.get("tool_name") not in ("Bash", "PowerShell") or not isinstance(tool_input, dict):
        return
    command = tool_input.get("command")
    if not isinstance(command, str):
        return
    powershell = event.get("tool_name") == "PowerShell" or event.get("command_shell") == "powershell"
    ps_env = powershell and PS_ENV.search(command)
    if powershell:
        hook_io.from_powershell(event)  # reads the tool name or the agy mark
        command = event["tool_input"]["command"]
    command = hook_io.readable(command)
    if not holds_text(command):
        return
    # The command cannot move this folder: agy/hook.py passes the session folder.
    start = event["session_start_dir"] if "session_start_dir" in event else os.environ.get("CLAUDE_PROJECT_DIR")
    cwd = event.get("cwd") or os.getcwd()
    if not in_scope(start, cwd):
        return
    names, owners, note, broken = read_list()
    if not names and not broken:
        return
    commands, problem = scan(command, cwd, os.environ.get("GH_REPO", ""))
    unread = f"The list in {broken} cannot be read, so each gh or git push write is refused."
    if problem:
        refuse((unread if broken else f"The guard cannot read this command: {problem}.")
               + " Write it as plain commands, with a literal owner/repo." + note)
    for write in no_write_targets.check(commands):
        if broken:
            refuse(unread + " Ask the owner to repair it.")
        if ps_env:
            write.unreadable = "PowerShell sets GH_REPO or a GIT_ variable"
        listed = sorted(write.repos & names)
        if not listed and not write.unreadable:
            continue
        if not powershell and owner_yes(write, listed, owners, start):
            print(f"no-write: owner yes, one write to {', '.join(listed)} goes through.", file=sys.stderr)
            continue
        if listed:
            refuse(f"This command writes to {', '.join(listed)}, which is on the no-write list. {DRAFT}{note}")
        refuse(f"The guard cannot read where this command writes: {write.unreadable}. "
               f"Write it in the plain form, with a literal owner/repo. For a listed repo: {DRAFT}{note}")


def fail_closed(command, err):
    """Refuse a command that names `gh` or a push, when the guard cannot judge it."""
    if not command or CRUDE.search(command) or CRUDE.search(JOINTS.sub("", command)):
        refuse(f"The guard cannot run ({type(err).__name__}: {err}), so this command is refused.")


def run():
    """An error here refuses the command. It never exits 1."""
    if IMPORT_ERROR:  # no shared module to read the event with
        command = ""
        try:
            command = sys.stdin.buffer.read().decode("utf-8-sig", errors="replace")
            command = str(json.loads(command)["tool_input"]["command"])
        except Exception:  # not an event: the text as it came, or "", is judged
            pass
        fail_closed(command, IMPORT_ERROR)
        return
    event = hook_io.event_or_exit(__file__)
    try:
        main(event)
    except SystemExit:
        raise
    except BaseException as err:
        tool_input = event.get("tool_input")
        fail_closed(str(tool_input.get("command", "")) if isinstance(tool_input, dict) else "", err)


if __name__ == "__main__":
    run()
