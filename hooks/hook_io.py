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
# The start of a path word: the line start, a space, a quote, an operator or `-C`.
_WORD = r"""(?:(?<![^\s"'=;&|()<>])|(?<=-C))"""
_DRIVE = re.compile(_WORD + r"/([a-zA-Z])/")
_TMP = re.compile(_WORD + r"""/tmp(?=[/\s"';&|)]|$)""")


def readable(command: str) -> str:
    command = _GIT_EXE.sub("git", command)
    if WINDOWS:
        # Git Bash mounts /tmp on %TEMP%. gettempdir() alone reads TMPDIR first.
        tmp = (os.environ.get("TEMP") or tempfile.gettempdir()).replace("\\", "/")
        command = _DRIVE.sub(r"\1:/", _TMP.sub(lambda _: tmp, command))
    return command


if __name__ == "__main__":
    event = json.load(sys.stdin)
    tool_input = event["tool_input"]
    tool_input["command"] = readable(tool_input.get("command") or "")
    print(json.dumps(event))
