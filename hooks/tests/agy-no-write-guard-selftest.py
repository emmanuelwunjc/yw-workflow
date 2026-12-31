#!/usr/bin/env python3
"""Self-test for hooks/no-write-guard.py through agy/hook.py (#922).

Each case runs a copy of the adapter in its own process. Its hooks folder holds
the real guard and the two passing stubs that the adapter always starts.

Run: python3 hooks/tests/agy-no-write-guard-selftest.py
"""
import json
import os
import shutil
import subprocess
import sys

from agy_adapter_faults import one_answer, quiet_guards
from no_write_testkit import FAILED, HOME, HOOKS, L, LISTED, OWNER, PLAIN, ROOT, TOP, drain, later

sys.path.insert(0, str(ROOT / "agy"))
import installed  # noqa: E402

plugin, hooks, tools = TOP / "agy" / "plugin", TOP / "agy" / "hooks", TOP / "agy" / "tools"
for folder in (plugin, tools):
    folder.mkdir(parents=True)
quiet_guards(hooks)
for name in ("no-write-guard.py", "no_write_scan.py", "no_write_targets.py", "no_write_data.json",
             "no_write_lex.py", "hook_io.py", "gh_shell_lib.py", "gh_shell_split.py", "gh_shell_lex.py", "bot_relay_shell.py", "bot_delegation_wrappers.py", "bot_delegation_quote.py", "bot_delegation_heredoc.py", "handrail_config.py"):
    shutil.copy(HOOKS / name, hooks / name)
shutil.copy(ROOT / "tools" / "local_review.py", tools)
for name in installed.COPIED:
    shutil.copy(ROOT / "agy" / name, plugin / name)
(plugin / "paths.json").write_text(json.dumps({"hooks": str(hooks)}), encoding="utf-8")


def pre(call_args, cwd, name="run_command", env=None):
    """Mode pre on one tool call. `cwd` None leaves the payload without one."""
    data = {"conversationId": "t", "toolCall": {"name": name, "args": call_args}}
    if cwd is not None:
        data["cwd"] = str(cwd)
    base = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GH_", "CLAUDE_PROJECT"))}
    base.update(HOME=str(HOME), USERPROFILE=str(HOME), ORCA_TERMINAL_HANDLE="term_test",
                PYTHONDONTWRITEBYTECODE="1", **(env or {}))
    return subprocess.run([sys.executable, str(plugin / "hook.py"), "pre"], input=json.dumps(data), env=base,
                          cwd=str(PLAIN), capture_output=True, encoding="utf-8", timeout=90)


def case(label, denied, *args, **kw):
    def judge(done):
        answer = one_answer(done.stdout) or {} if done.stdout.strip() else {}
        reason = str(answer.get("reason"))
        got = answer.get("decision") == "deny" and "BLOCKED: no-write" in reason
        clean = done.returncode == 0 and (denied or not answer)
        return got is denied and clean, f"{label}: {'deny' if denied else 'no answer'} (got {done.stdout!r})"
    later(judge, pre, *args, **kw)


WRITE = f"gh issue comment 1 -R {L} --body hi"
YES = "NO_WRITE_OWNER_YES=1 " + WRITE
case("a write in Bash mode", True, {"CommandLine": WRITE}, PLAIN)
case("a write with send_command_input", True, {"Input": WRITE}, PLAIN, name="send_command_input")
case("a read", False, {"CommandLine": f"gh issue view 1 -R {L}"}, PLAIN)
case("a push in the folder of args.Cwd", True, {"CommandLine": "git push", "Cwd": str(LISTED)}, PLAIN)
case("Cwd in the bot home, session outside it", True, {"CommandLine": YES, "Cwd": str(OWNER)}, PLAIN)
case("CLAUDE_PROJECT_DIR inherited as the bot home", True, {"CommandLine": YES, "Cwd": str(OWNER)}, PLAIN,
     env={"CLAUDE_PROJECT_DIR": str(OWNER)})
case("no payload cwd", True, {"CommandLine": YES, "Cwd": str(OWNER)}, None,
     env={"CLAUDE_PROJECT_DIR": str(OWNER)})
case("payload cwd in the bot home", False, {"CommandLine": YES}, OWNER)
case("payload cwd in the bot home, no yes", True, {"CommandLine": WRITE}, OWNER)
# A workflow script is Python text: the guard judges each program that it starts, and no other text in it.
case("a workflow that names a write", False, {"Script": f"x = {WRITE!r}"}, PLAIN, name="run_workflow")
case("a workflow that starts a write", True, {"Script": f"import os\nos.system({WRITE!r})"}, PLAIN, name="run_workflow")
drain()

registered = (ROOT / "agy" / "sync_global.py").read_text(encoding="utf-8")
portable = registered.split("PORTABLE_CLAUDE_HOOKS = {", 1)[1].split("}", 1)[0]
if '"no-write-guard.py"' not in portable:
    FAILED.append("PORTABLE_CLAUDE_HOOKS")
    print("FAIL: agy/sync_global.py does not list no-write-guard.py as portable")

print(f"agy-no-write-guard: {len(FAILED)} failed")
raise SystemExit(1 if FAILED else 0)
