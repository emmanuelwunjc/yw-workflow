#!/usr/bin/env python3
"""Make a Windows hook event readable for git-safety-guard.sh.

Reads the event JSON on stdin and prints it with the command rewritten. Only
the guard reads the result. The agent runs the original command.
"""
import json
import os
import re
import sys
import tempfile

# The env var is for tests and for a shell that found Windows. It only turns the flag on.
WINDOWS = sys.platform == "win32" or os.environ.get("YW_HOOK_WINDOWS") == "1"

_GIT_EXE = re.compile(r"(?<![\w.-])git\.exe(?![\w.-])")
_TMP = re.compile(r"^/tmp(?=/|$)")
_DRIVE = re.compile(r"^/([a-zA-Z])(?:/|$)")


def readable(command: str) -> str:
    return _GIT_EXE.sub("git", command)


def native_path(word: str) -> str:
    """One path word, after the command is split, as Windows Python can open it.

    Never put the result back into command text: it can hold a space, a quote or `$`.
    """
    if not WINDOWS:
        return word
    # Git Bash mounts /tmp on %TEMP%. gettempdir() alone reads TMPDIR first.
    tmp = (os.environ.get("TEMP") or tempfile.gettempdir()).replace("\\", "/")
    return _DRIVE.sub(r"\1:/", _TMP.sub(lambda _: tmp, word))


if __name__ == "__main__":
    # Bytes: Windows Python reads a text pipe in the system code page.
    event = json.load(sys.stdin.buffer)
    tool_input = event["tool_input"]
    tool_input["command"] = readable(tool_input.get("command") or "")
    print(json.dumps(event))
