#!/usr/bin/env python3
"""Self-test: the plugin and the agy adapter each start the mail check.

The Claude Code half takes the commands of the mail check from hooks/hooks.json
and runs them on a send call and a draft call. The agy half runs a copy of the
adapter and counts the starts of the check for one call. No call here runs: the
check only reads it.

Run: python3 hooks/tests/mail-wiring-selftest.py
"""
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from agy_adapter_faults import quiet_guards
from agy_plain_copy import ROOT

sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "agy"))
import installed  # noqa: E402

CHECK = "no-email-send.py"
# (tool name, tool input, the check must refuse it)
CALLS = (
    ("mcp__gmail__send_email", {}, True),
    ("mcp__gmail__messages_send", {}, True),
    ("mcp__gmail__create_draft", {}, False),
    ("Bash", {"command": "orca gmail send gmail:draft:r-1"}, True),
    ("Bash", {"command": "orca gmail draft --subject hello"}, False),
)
# agy tool calls that start the check
AGY_CALLS = (
    ("run_command", {"CommandLine": "orca gmail draft"}),
    ("mcp__gmail__create_draft", {}),
)
FAILS = []


def check(ok, label):
    if not ok:
        FAILS.append(label)
        print(f"FAIL {label}")


def commands(tool):
    """Each command of the mail check that hooks.json starts before a `tool` call."""
    wiring = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    found = []
    for group in wiring["PreToolUse"]:
        matcher = group.get("matcher", "*")
        if matcher == "*" or re.fullmatch(matcher, tool):
            for hook in group["hooks"]:
                argv = shlex.split(hook["command"].replace("${CLAUDE_PLUGIN_ROOT}", ROOT.as_posix()))
                if Path(argv[0]).name == CHECK:
                    found.append(argv)
    return found


def refused(argv, event, env, cwd):
    done = subprocess.run([sys.executable, *argv], input=json.dumps(event), capture_output=True,
                          text=True, cwd=cwd, env=env, timeout=30, check=True)
    out = json.loads(done.stdout) if done.stdout.strip() else {}
    return (out.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"


def plugin(tmp):
    env = dict(os.environ, HOME=str(tmp), USERPROFILE=str(tmp), PYTHONDONTWRITEBYTECODE="1")
    for tool, tool_input, deny in CALLS:
        event = {"tool_name": tool, "tool_input": tool_input, "cwd": str(tmp)}
        found = commands(tool)
        label = "plugin %s %s" % (tool, tool_input)
        check(len(found) == 1, label + ": %d entries start the check, not 1" % len(found))
        check(any([refused(argv, event, env, tmp) for argv in found]) == deny,
              label + (": no refusal" if deny else ": refused"))


def agy(tmp):
    """One call under agy starts the check one time."""
    plugin_dir, hooks, mark = tmp / "plugin", tmp / "hooks", tmp / "starts"
    plugin_dir.mkdir()
    quiet_guards(hooks)
    for name in installed.COPIED:
        (plugin_dir / name).write_bytes((ROOT / "agy" / name).read_bytes())
    (plugin_dir / "paths.json").write_text(json.dumps({"hooks": str(hooks)}), encoding="utf-8")
    (hooks / CHECK).write_text(f"open({mark.as_posix()!r}, 'a').write('x')\n", encoding="utf-8")
    env = dict(os.environ, HOME=str(tmp), USERPROFILE=str(tmp))
    for name, args in AGY_CALLS:
        mark.write_text("", encoding="utf-8")
        payload = {"toolCall": {"name": name, "args": dict(args, Cwd=str(tmp))},
                   "cwd": str(tmp), "workspacePaths": [str(tmp)]}
        done = subprocess.run([sys.executable, str(plugin_dir / "hook.py"), "pre"], input=json.dumps(payload),
                              capture_output=True, text=True, env=env, timeout=90)
        starts = len(mark.read_text(encoding="utf-8"))
        check(starts == 1, "agy %s: %d starts, out=%r err=%r" % (name, starts, done.stdout, done.stderr[-300:]))


for case in (plugin, agy):
    with tempfile.TemporaryDirectory(prefix="mail-wiring-") as folder:
        case(Path(os.path.realpath(folder)))
print("RESULT: %d failed" % len(FAILS))
sys.exit(1 if FAILS else 0)
