#!/usr/bin/env python3
"""Make a Windows or PowerShell hook event readable for the blocking hooks.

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

# Importing this module makes the program write UTF-8: its messages hold text that it read.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):  # a test can put a StringIO there
        _stream.reconfigure(encoding="utf-8", errors="backslashreplace")

# The env var is for tests and for a shell that found Windows. It only turns the flag on.
WINDOWS = sys.platform == "win32" or os.environ.get("YW_HOOK_WINDOWS") == "1"

# Windows also runs `GH.EXE`, so there the letter case does not count.
_PROGRAM = re.compile(r"(?<![\w.-])(?:(git|gh)\.exe|(orca)\.(?:exe|cmd))(?![\w.-])",
                      re.IGNORECASE if WINDOWS else 0)
# Words that can stand in front of a command without changing what it is.
# require-code-review.py reads its commands with these too.
SHELL_PREFIXES = {"{", "}", "!", "then", "do", "else", "elif", "if", "while",
                  "until", "time", "command", "builtin", "exec"}
# A quoted full path to a program, where a command starts. An argument stays as it is.
_BEFORE = "|".join([*map(re.escape, sorted(SHELL_PREFIXES)), "sudo", "nohup",
                    r"env(?:[ \t]+-u[ \t]+\S+)*",
                    r"timeout(?:[ \t]+-\w[ \t]+\S+)*[ \t]+\d+(?:\.\d+)?[smhd]?",
                    r"""[A-Za-z_]\w*=(?:"[^"\n]*"|'[^'\n]*'|[^\s"';&|])*"""])
_QUOTED = re.compile(rf"""
    (?P<lead> (?:^|[;&|(\n]) (?:[ \t]*(?:{_BEFORE})(?=[ \t]))* [ \t]* )
    (?P<q>["']) (?:(?!(?P=q))[^\n])*[/\\] (?P<name>gh|git|orca)(?:\.(?:exe|cmd))? (?P=q)
    (?![^\s;&|()<>])
""", re.VERBOSE)
_TMP = re.compile(r"^/tmp(?=/|$)")
_DRIVE = re.compile(r"^/([a-zA-Z])(?:/|$)")


def readable(command: str) -> str:
    command = _PROGRAM.sub(lambda m: (m[1] or m[2]).lower(), command)
    return _QUOTED.sub(lambda m: m["lead"] + m["name"], command)


# What a PowerShell command is read as, piece by piece. It is no parser: variables,
# script blocks and user-defined aliases are not followed.
_POWERSHELL = re.compile(r"""
    @(?P<q>['"])[ \t]*\n(?P<here>.*?)^(?P=q)@
  | '(?P<single>(?:[^']|'')*)'
  | "(?P<double>(?:`.|""|[^"`])*)"
  | (?P<block><\#.*?\#>)
  | (?<![^\s;|&(){}])(?P<comment>\#[^\n]*)
  | `(?P<escape>.)
  | (?P<slash>\\)
  | (?P<name>\$\{[^}\n]*\})
  | (?P<brace>[{}])
  | (?P<paren>[()])
  | (?<![&>])(?P<call>&)(?!&)
  | (?:^|(?<=[;|&({}]))(?P<lead>[ \t]*)
    (?: (?P<pop>pop-location|popd)(?![\w.-])(?P<popped>(?:[ \t]+-\w+(?:[ \t]+(?!-)[\w'"]+)?)*)
      | (?P<cd>set-location|push-location|pushd|sl|chdir)(?![\w.-])(?:[ \t]+-(?:literal)?path(?![\w-]))? )
""", re.VERBOSE | re.MULTILINE | re.DOTALL | re.IGNORECASE)


def _bash_single(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


def _bash_double(text: str) -> str:
    return '"' + re.sub(r'[\\"`]', r"\\\g<0>", text) + '"'


# `n, `t and `r in PowerShell. Other escapes keep their letter.
_CONTROL = {"n": "\n", "t": "\t", "r": "\r"}
_PUSH = ("push-location", "pushd")
_NO_ARGUMENT = re.compile(r"[ \t]*(?:$|[;|&)}#\n])")


def _pairs(command: str) -> set:
    """Where each Push-Location and Pop-Location that make a pair start.

    A pair is read as a subshell, so both ends must be inside the same parentheses.
    """
    paired, frames = set(), [[]]
    for m in _POWERSHELL.finditer(command):
        if m["paren"] == "(":
            frames.append([])
        elif m["paren"] == ")" and len(frames) > 1:
            frames.pop()
        elif (m["cd"] or "").lower() in _PUSH:
            frames[-1].append(m.start())
        elif m["pop"] and frames[-1]:
            paired |= {frames[-1].pop(), m.start()}
    return paired


def _control(text: str) -> str:
    return re.sub(r"`(.)", lambda e: _CONTROL.get(e[1], e[0]), text, flags=re.DOTALL)


def _as_bash(m: re.Match, paired: set) -> str:
    if m["q"]:
        # A here-string keeps its text. In @"..."@, `$(...)` still runs.
        text = m["here"].removesuffix("\n")
        return _bash_single(text) if m["q"] == "'" else _bash_double(_control(text))
    if m["single"] is not None:
        return _bash_single(m["single"].replace("''", "'").replace("\\", "/"))
    if m["double"] is not None:
        return '"' + re.sub(r'`(.)|""|\\', lambda e: '\\"' if e[0] == '""' else "/" if e[0] == "\\" else
                            "\\" + e[1] if e[1] in '"$`' else _CONTROL.get(e[1], e[1]), m["double"], flags=re.DOTALL) + '"'
    if m["escape"]:  # a backtick at the end of a line joins the next one
        if m["escape"] in _CONTROL:  # quoted, so that it stays in its word
            return f'"{_CONTROL[m["escape"]]}"'
        return " " if m["escape"] == "\n" else "\\" + m["escape"]
    if m["name"] or m["paren"]:
        return m[0]
    if m["brace"]:  # a script block: its commands end here
        return " ; "
    if m["call"]:  # `& git` runs git. At the end of a line, `&` also ends a command.
        return " ; "
    if m["pop"]:
        # With no Push-Location, `popd` leaves the folder unknown.
        return m["lead"] + (": )" if m.start() in paired else "popd" + m["popped"])
    if m["cd"]:
        word = "cd"
        if m["cd"].lower() in _PUSH and _NO_ARGUMENT.match(m.string, m.end()):
            word = ":"  # a bare Push-Location stays in its folder
        return m["lead"] + (" ( " if m.start() in paired else "") + word
    return "/" if m["slash"] else " "


def read_input() -> str:
    """Standard input as UTF-8 text, whatever the encoding of the computer is."""
    stream = getattr(sys.stdin, "buffer", None)
    if stream is None:  # `run`, or a test, put text there
        return sys.stdin.read()
    return stream.read().decode("utf-8-sig", errors="replace")


# One rule for input that cannot be read: the read fails, or the event does not match
# the expected shape. A hook that can refuse, before a tool call, then refuses. Each
# other run prints one line and blocks nothing. A registration gives the event as an
# argument when its program runs in more than one event and can refuse. No argument
# means PreToolUse.
def parse_event(text: str):
    """The event in `text`, or None when it cannot be read."""
    try:
        event = json.loads(text)
    except Exception:
        return None
    if not isinstance(event, dict):
        return None
    if "tool_name" in event and not isinstance(event["tool_name"], str):
        return None
    if "tool_input" in event:
        tool_input = event["tool_input"]
        if not isinstance(tool_input, dict):
            return None
        if (event.get("tool_name") in ("Bash", "PowerShell")
                and "command" in tool_input and not isinstance(tool_input["command"], str)):
            return None
    return event


def read_event():
    """The event on standard input, or None when it cannot be read."""
    try:
        return parse_event(read_input())
    except Exception:  # the read itself failed
        return None


def unreadable(hook: str, event: str = "PreToolUse") -> str:
    """The one line that `hook`, a file path, prints for input it cannot read."""
    name = Path(hook).stem
    if event == "PreToolUse":
        return json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": f"{name}: the hook input is unreadable, so this call is refused. "
                                        "If this repeats, a person must repair the plugin by hand."}})
    return json.dumps({"systemMessage": f"{name}: the hook input is unreadable, so this check did not run."})


def event_or_exit(hook: str, event: str = "PreToolUse") -> dict:
    """The event on standard input. When it cannot be read, print the line and exit 0."""
    found = read_event()
    if found is None:
        print(unreadable(hook, event))
        sys.exit(0)
    return found


def from_powershell(event: dict) -> None:
    """Turn a PowerShell call into the Bash text that the guards read.

    The tool name `PowerShell` or the agy adapter's `command_shell` mark says that
    the text is PowerShell. A mark is read one time.
    """
    tool = event.get("tool_name") == "PowerShell"
    if not tool and event.get("command_shell") != "powershell":
        return
    call = event.get("toolCall")
    found = [args for args in (event.get("tool_input"), call.get("args") if isinstance(call, dict) else None)
             if isinstance(args, dict)]
    texts = [(args, key) for args in found for key in ("command", "CommandLine", "Input") if key in args]
    # All values are checked before one changes, so an event is never left half read.
    if not found or not all(isinstance(args[key], str) for args, key in texts):
        return
    for args, key in texts:
        args[key] = _bash_text(args[key])
    event.pop("command_shell", None)
    if tool:
        event["tool_name"] = "Bash"


def _bash_text(command: str) -> str:
    command = command.replace("\r\n", "\n")
    # The review override as command text is not supported from PowerShell.
    command = command.replace("SKIP_REVIEW_GATE=", "SKIP_REVIEW_GATE_FROM_POWERSHELL=")
    paired = _pairs(command)
    return _POWERSHELL.sub(lambda m: _as_bash(m, paired), command)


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


def _args(event: dict) -> dict:
    call = event.get("toolCall")
    for candidate in (event.get("tool_input"), call.get("args") if isinstance(call, dict) else None):
        if isinstance(candidate, dict) and candidate:
            return candidate
    return {}


def _command(event: dict) -> str:
    args = _args(event)
    return str(args.get("command") or args.get("CommandLine") or args.get("Input") or "")


def _fork(event: dict) -> bool:
    args = _args(event)
    return str(args.get("subagent_type") or args.get("TypeName") or "").lower() == "fork"


# The calls each guard checks. A crash blocks these. `guard` is the guard's globals.
CHECKS = {
    "require-code-review.py": lambda event, guard: guard["DETECT"].search(guard["_join_lines"](_command(event))),
    "no-ai-attribution.py": lambda event, guard: re.search(r"\b(?:git|gh)\b", _command(event)),
    "loop1-plan-guard.py": lambda event, guard: guard["HINT"].search(_command(event)),
    "model-rule.py": lambda event, guard: _fork(event) or guard["SUBCOMMAND"].search(_command(event)),
    "pii-env-guard.py": lambda event, guard: (event.get("tool_name") in ("Write", "Edit", "NotebookEdit")
                                              or re.search(r"\b(?:git|gh|tee)\b|>|<<", _command(event))),
    "needs-you-atomicity-guard.py": lambda event, guard: re.search(
        r"(?:\bbot\s+item\s+set\b|ask\.sh\b)", _command(event), re.I
    ),
}


def run(main):
    """Run a guard's `main` on a readable event. A crash on a checked call exits 2."""
    if sys.argv[1:2] in (["scan"], ["check-pr"]):
        return main()
    try:
        text = read_input()
    except Exception:  # the read failed: "" is no event, and `main` decides
        text = ""
    event = {}
    try:
        event = json.loads(text)
        if isinstance(event, dict):
            from_powershell(event)
            call = event.get("toolCall")
            for args in (event.get("tool_input"), call.get("args") if isinstance(call, dict) else None):
                if isinstance(args, dict):
                    for key in ("command", "CommandLine", "Input"):
                        if isinstance(args.get(key), str):
                            args[key] = readable(args[key])
            text = json.dumps(event)
    except (ValueError, AttributeError, KeyError, TypeError, RecursionError):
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
    event = read_event()
    if event is None:
        sys.exit(1)  # the shell hook then refuses the call
    from_powershell(event)
    tool_input = event.get("tool_input")
    if isinstance(tool_input, dict) and isinstance(tool_input.get("command"), str):
        tool_input["command"] = readable(tool_input["command"])
    print(json.dumps(event))
