#!/usr/bin/env python3
"""Make a Windows hook event readable for the blocking hooks.

As a script, for git-safety-guard.sh: reads the event JSON on stdin and prints
it with the command rewritten. The Python guards call `run(main)` instead. Only
the guard reads the result. The agent runs the original command.
"""
import io
import json
import os
import re
import sys
import tempfile
import traceback
from pathlib import Path

# The env var is for tests and for a shell that found Windows. It only turns the flag on.
WINDOWS = sys.platform == "win32" or os.environ.get("YW_HOOK_WINDOWS") == "1"

_PROGRAM = re.compile(r"(?<![\w.-])(?:(git|gh)\.exe|(orca)\.(?:exe|cmd))(?![\w.-])")
_TMP = re.compile(r"^/tmp(?=/|$)")
_DRIVE = re.compile(r"^/([a-zA-Z])(?:/|$)")


def readable(command: str) -> str:
    return _PROGRAM.sub(lambda m: m[1] or m[2], command)


def temp_dir() -> str:
    # Git Bash mounts /tmp on %TEMP%. gettempdir() alone reads TMPDIR first.
    return os.environ.get("TEMP") or tempfile.gettempdir()


def scratch_dirs() -> tuple:
    """The scratch folders that only Windows adds: where its /tmp is."""
    return (Path(temp_dir()),) if WINDOWS else ()


def native_path(word: str) -> str:
    """One path word, after the command is split, as Windows Python can open it.

    Never put the result back into command text: it can hold a space, a quote or `$`.
    """
    if not WINDOWS:
        return word
    tmp = temp_dir().replace("\\", "/")
    return _DRIVE.sub(r"\1:/", _TMP.sub(lambda _: tmp, word))


def _command(event: dict) -> str:
    args = event.get("tool_input") or (event.get("toolCall") or {}).get("args") or {}
    return str(args.get("command") or args.get("CommandLine") or args.get("Input") or "")


def _fork(event: dict) -> bool:
    args = event.get("tool_input") or (event.get("toolCall") or {}).get("args") or {}
    return str(args.get("subagent_type") or args.get("TypeName") or "").lower() == "fork"


# The calls each guard checks. A crash blocks these. `guard` is the guard's globals.
CHECKS = {
    "require-code-review.py": lambda event, guard: guard["DETECT"].search(guard["_join_lines"](_command(event))),
    "no-ai-attribution.py": lambda event, guard: re.search(r"\b(?:git|gh)\b", _command(event)),
    "model-rule.py": lambda event, guard: _fork(event) or guard["SUBCOMMAND"].search(_command(event)),
    "pii-env-guard.py": lambda event, guard: (event.get("tool_name") in ("Write", "Edit", "NotebookEdit")
                                              or re.search(r"\b(?:git|gh|tee)\b|>|<<", _command(event))),
}


def run(main):
    """Run a guard's `main` on a readable event. A crash on a checked call exits 2."""
    if sys.argv[1:2] in (["scan"], ["check-pr"]):
        return main()
    # Bytes: Windows Python reads a text pipe in the system code page.
    text = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    event = {}
    try:
        event = json.loads(text)
        for args in (event.get("tool_input"), (event.get("toolCall") or {}).get("args")):
            for key in ("command", "CommandLine", "Input"):
                if args and isinstance(args.get(key), str):
                    args[key] = readable(args[key])
        text = json.dumps(event)
    except (ValueError, AttributeError):
        pass  # not an event: `main` decides, from the text as it came
    sys.stdin = io.StringIO(text)
    try:
        return main()
    except Exception:
        guard = main.__globals__
        name = os.path.basename(guard["__file__"])
        if not (isinstance(event, dict) and CHECKS[name](event, guard)):
            raise
        traceback.print_exc()
        print(f"Blocked: {name} crashed, so this call is not checked.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    # Bytes: Windows Python reads a text pipe in the system code page.
    event = json.load(sys.stdin.buffer)
    tool_input = event["tool_input"]
    tool_input["command"] = readable(tool_input.get("command") or "")
    print(json.dumps(event))
