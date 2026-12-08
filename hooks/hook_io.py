#!/usr/bin/env python3
"""What the blocking hooks need to read a tool call the same way on every OS.

- `run(main, guards)`: the hook's entry point. Reads the event as UTF-8 (a
  Windows console code page such as GBK garbles it), normalizes it, then calls
  `main`. If `main` crashes on a call that `guards(event)` says the hook is
  there to stop, it exits 2, so a broken guard blocks instead of waving through.
- `normalize(event)`: the PowerShell tool is read as Bash, and `git.exe`,
  `gh.cmd`, `orca.exe` are read as `git`, `gh`, `orca`.
- `native_path(path)`: turns a Git Bash path (`/c/x`, `/tmp/x`) into one that
  Windows Python can open. Elsewhere it returns the path unchanged.

Run as a script, it prints the normalized event: git-safety-guard.sh uses that.
Self-test: tests/windows-hooks-selftest.py.
"""
import io
import json
import os
import re
import shlex
import sys
import tempfile

WINDOWS = sys.platform == "win32"
_PROGRAM_SUFFIX = re.compile(r"(?i)(?<![\w.-])(git|gh|orca)\.(?:exe|cmd|bat)(?![\w.-])")
_PS_LOCATION = (("cd", r"set-location|chdir|sl"), ("pushd", r"push-location"),
                ("popd", r"pop-location"))
_DRIVE = re.compile(r"^/([A-Za-z])(?=/|$)")


def native_path(path):
    if not WINDOWS or not path:
        return path
    if path == "/tmp" or path.startswith("/tmp/"):
        return tempfile.gettempdir() + path[4:]
    return _DRIVE.sub(lambda m: m.group(1) + ":", path)


def _from_powershell(command):
    """Enough of a PowerShell command, written as Bash, for the guards to read.

    A backtick continues a line or escapes a character, and a backslash is an
    ordinary path character. A here-string (`@'` ... `'@`) becomes one quoted
    word, so an apostrophe in a commit message does not read as an open quote.
    """
    command = re.sub(r"(?s)@(['\"])\r?\n(.*?)\r?\n\1@",
                     lambda m: shlex.quote(m.group(2)), command)
    command = re.sub(r"`\r?\n", " ", command).replace("`", "").replace("\\", "/")
    for bash_name, names in _PS_LOCATION:
        command = re.sub(
            r"(?im)(^|[;&|({]\s*)(?:%s)(?:\s+-(?:literal)?path)?(?![\w-])" % names,
            r"\g<1>" + bash_name, command)
    return command


def normalize(event):
    """The event as the guards read it. The agent runs the original command."""
    tool_input = event.get("tool_input") if isinstance(event, dict) else None
    if not isinstance(tool_input, dict) or not isinstance(tool_input.get("command"), str):
        return event
    command, tool = tool_input["command"], event.get("tool_name")
    if tool == "PowerShell":
        command, tool = _from_powershell(command), "Bash"
    if WINDOWS:
        command = _PROGRAM_SUFFIX.sub(lambda m: m.group(1).lower(), command)
    return dict(event, tool_name=tool, tool_input=dict(tool_input, command=command))


def _read_event():
    """(the stdin text to hand on, the parsed event or None)."""
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        event = normalize(json.loads(raw))
    except ValueError:
        return raw, None
    return json.dumps(event), event


def _utf8_output():
    for stream in (sys.stdout, sys.stderr):
        if WINDOWS and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def run(main, guards):
    _utf8_output()
    text, event = _read_event()
    sys.stdin = io.StringIO(text)
    try:
        main()
    except Exception as exc:
        if not (isinstance(event, dict) and guards(event)):
            raise
        # The kind of failure only: its message can quote the command back.
        print("Blocked: a guard hook crashed (%s) on a call it checks. Report "
              "this at the plugin's issue tracker." % type(exc).__name__,
              file=sys.stderr)
        sys.exit(2)


def command_matches(pattern):
    """A `guards` test: does the event's shell command match `pattern`?"""
    regex = re.compile(pattern)
    return lambda event: bool(regex.search(
        str((event.get("tool_input") or {}).get("command") or "")))


if __name__ == "__main__":
    _utf8_output()
    sys.stdout.write(_read_event()[0])
