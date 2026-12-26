#!/usr/bin/env python3
"""Self-test for the shell mark that agy/yw_shell.py adds to a guard payload."""
import copy
import importlib.util
import json
import os
import subprocess
import sys
import types
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agy"), str(ROOT / "hooks")]
import hook_io  # noqa: E402
from tool_calls import claude_calls  # noqa: E402
from yw_shell import decided  # noqa: E402

ECHO = [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"]


def read(event):
    got = copy.deepcopy(event)
    hook_io.from_powershell(got)
    return got


def reader(check):
    """How the shared reader, hook_io.from_powershell, reads a marked call."""
    command = "Set-Location sub\r\nif ($?) { & git status } # note"
    tool = read({"tool_name": "PowerShell", "tool_input": {"command": command}})
    text = tool["tool_input"]["command"]
    check("the PowerShell tool text is rewritten", text.startswith("cd sub"), True)
    marked = read({"tool_name": "Bash", "command_shell": "powershell", "tool_input": {"command": command}})
    check("a marked call reads as the PowerShell tool does", marked,
          {"tool_name": "Bash", "tool_input": {"command": text}})
    once = {"tool_name": "Bash", "command_shell": "powershell", "tool_input": {"command": r"echo '\\a'"}}
    check("a second read changes nothing", read(read(once)), read(once))
    for key in ("CommandLine", "Input"):
        native = {"toolCall": {"name": "run_command", "args": {key: "Set-Location sub"}}, "command_shell": "powershell"}
        check(f"a marked native {key} is read", read(native),
              {"toolCall": {"name": "run_command", "args": {key: "cd sub"}}})
    for label, event in (("no mark", {"tool_name": "Bash", "tool_input": {"command": command}}),
                         ("a Python mark", {"tool_name": "Bash", "command_shell": "python",
                                            "tool_input": {"command": command}}),
                         ("no command text", {"command_shell": "powershell",
                                              "toolCall": {"name": "invoke_subagent", "args": "x"}}),
                         ("one dictionary with a value that is not text",
                          {"tool_name": "Bash", "command_shell": "powershell",
                           "tool_input": {"command": "Set-Location sub"},
                           "toolCall": {"args": {"CommandLine": ["Set-Location sub"]}}})):
        check(f"{label}: the event stays as it was", read(event), event)


def adapter(check):
    """Which payloads of the agy adapter get the mark."""
    script = "x = {1}  # keep\ny = 'a\\b'"
    workflow = claude_calls({"toolCall": {"name": "run_workflow", "args": {"Script": script}}})[-1]
    check("a workflow script names its language", workflow.get("command_shell"), "python")
    given = json.loads(decided(ECHO, workflow, windows=True).stdout)
    check("the adapter keeps a language that the payload names", given.get("command_shell"), "python")
    check("a workflow script text stays as written", read(given)["tool_input"]["command"], script)

    spec = importlib.util.spec_from_file_location("agy_hook", ROOT / "agy" / "hook.py")
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    sent = []

    def fake_run(plain, argv, *, input=None, **kw):
        sent.append(json.loads(input))
        return subprocess.CompletedProcess(argv, 0, "", "")

    hook._guard_run = fake_run
    for system, name, mark in (("nt", "run_command", "powershell"), ("nt", "send_command_input", "powershell"),
                               ("nt", "manage_task", "powershell"), ("nt", "invoke_subagent", None),
                               ("posix", "run_command", None)):
        hook.os = types.SimpleNamespace(name=system, environ=os.environ, path=os.path)  # only hook.py sees it
        hook.run_agy_model_rule(ROOT / "hooks" / "model-rule.py", {"toolCall": {"name": name, "args": {}}})
        check(f"model-rule mark on {system} for {name}", sent[-1].get("command_shell"), mark)


def main():
    failures = 0

    def check(name, got, want):
        nonlocal failures
        if got != want:
            failures += 1
            print(f"FAIL {name}: want={want!r} got={got!r}")

    def sent(payload, **kw):
        return json.loads(decided(ECHO, payload, **kw).stdout)

    bash = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    marked = dict(bash, command_shell="powershell")
    given = json.loads(json.dumps(bash))
    check("Windows marks a Bash payload", sent(given, windows=True), marked)
    check("the dictionary of the caller stays as it was", given, bash)
    check("no mark outside Windows", sent(bash, windows=False), bash)
    for label, payload in (("another tool", {"tool_name": "Write", "tool_input": {}}),
                           ("no tool name", {"tool_input": {}})):
        check(f"no mark for {label}", sent(payload, windows=True), payload)
    check("the default follows the computer", sent(bash), marked if os.name == "nt" else bash)

    reader(check)
    adapter(check)

    print("agy-shell-mark: all checks pass" if not failures
          else f"agy-shell-mark: {failures} FAILED")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
