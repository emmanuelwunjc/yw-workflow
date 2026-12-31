#!/usr/bin/env python3
"""Self-test: the three bot guards are wired into Claude Code and agy.

memory-write-guard.py (file edits only), bot-relay-sync-guard.py (Bash) and
bot-needs-you-guard.py (Stop) must appear in hooks/hooks.json, agy/hook.py,
agy/sync_global.py and handrail_config.DEFAULTS. Runs in-process and offline.
Run: python3 hooks/tests/bot-guards-wiring-selftest.py
"""
import importlib.util
import json
import os
import re
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
HOOKS = ROOT / "hooks"
sys.path[:0] = [str(HOOKS), str(ROOT / "agy")]

import handrail_config  # noqa: E402
import pre_dispatch  # noqa: E402
import sync_global  # noqa: E402

MEMORY, RELAY, NEEDS, ATOMIC = (
    "memory-write-guard.py",
    "bot-relay-sync-guard.py",
    "bot-needs-you-guard.py",
    "needs-you-atomicity-guard.py",
)
RULES = ("memory_write_guard", "bot_relay_sync_guard", "bot_needs_you_guard", "needs_you_atomicity_guard")
EDIT_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
ASK = "I can do either.\n\nShould I merge it now?"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


agy = load("agy_hook", ROOT / "agy" / "hook.py")
needs_guard = load("bot_needs_you_guard", HOOKS / NEEDS)
relay_guard = load("bot_relay_sync_guard", HOOKS / RELAY)


def wired(event, tool=None):
    """Script names hooks.json runs for one event, and for one tool if given."""
    groups = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))["hooks"][event]
    names = []
    for group in groups:
        matcher = group.get("matcher", "*")
        if tool and matcher != "*" and not re.fullmatch(matcher, tool):
            continue
        for hook in group["hooks"]:
            command = hook["command"]
            if command.startswith("${CLAUDE_PLUGIN_ROOT}/hooks/"):
                names.append(command.split("/")[-1])
    return names


def agy_guards(tool, **extra):
    payload = dict(extra, tool_name=tool, tool_input={}, cwd=".")
    return [g.name for g in agy._global_pre_guards({"hooks": HOOKS}, payload)]


class WiringTests(unittest.TestCase):
    def test_claude_code(self):
        for tool in EDIT_TOOLS:
            self.assertIn(MEMORY, wired("PreToolUse", tool))
            self.assertNotIn(RELAY, wired("PreToolUse", tool))
        self.assertIn(RELAY, wired("PreToolUse", "Bash"))
        self.assertIn(ATOMIC, wired("PreToolUse", "Bash"))
        self.assertIn(ATOMIC, wired("PreToolUse", "PowerShell"))
        self.assertNotIn(MEMORY, wired("PreToolUse", "Bash"))
        self.assertIn(NEEDS, wired("Stop"))

    def test_agy_pre(self):
        for tool in EDIT_TOOLS:
            self.assertIn(MEMORY, agy_guards(tool))
            self.assertNotIn(RELAY, agy_guards(tool))
            self.assertNotIn(ATOMIC, agy_guards(tool))
        self.assertIn(RELAY, agy_guards("Bash"))
        self.assertIn(ATOMIC, agy_guards("Bash"))
        self.assertIn(ATOMIC, pre_dispatch.IN_PROCESS_GUARDS)
        self.assertNotIn(MEMORY, agy_guards("Bash"))
        self.assertNotIn(MEMORY, agy_guards("Bash", _from_workflow=True))
        with tempfile.TemporaryDirectory() as tmp:
            off_home = Path(tmp)
            (off_home / ".handrail.toml").write_text("[rules]\nneeds_you_atomicity_guard = false\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"HOME": str(off_home), "USERPROFILE": str(off_home)}):
                policy = handrail_config.load(cwd=str(off_home))
                off_guards = [
                    g.name for g in agy._global_pre_guards(
                        {"hooks": HOOKS},
                        {"tool_name": "Bash", "tool_input": {}, "cwd": str(off_home)},
                        hc=handrail_config,
                        policy=policy,
                    )
                ]
                self.assertNotIn(ATOMIC, off_guards)

    def test_config_and_sync(self):
        hooks_json = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))
        self.assertFalse(sync_global._audit_unmapped_claude_hooks({}, hooks_json))
        for name in (MEMORY, RELAY, NEEDS, ATOMIC):
            self.assertIn(name, sync_global.PORTABLE_CLAUDE_HOOKS)
        for rule in RULES:
            self.assertIs(handrail_config.DEFAULTS.get(rule), True, rule)
            self.assertIs(sync_global.CORE_BOT_HANDRAIL_RULES.get(rule), True, rule)


class AgyStopTests(unittest.TestCase):
    """agy `stop()` runs the real needs-you guard in-process on an agy transcript."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(os.path.realpath(tmp.name))
        env = mock.patch.dict(os.environ, {
            "HOME": str(root), "USERPROFILE": str(root),
            "YW_HARNESS_STATE_DIR": str(root / "state"),
            "ANTIGRAVITY_APP_DATA_DIR": str(root / "app"),
        })
        env.start()
        self.addCleanup(env.stop)
        for key in ("ORCA_TERMINAL_ID", "ORCA_TASK_ID", "YW_BOSS_BOT",
                    "YW_ORCA_BOTS_DIR", "ORCA_BOTS_DIR"):
            os.environ.pop(key, None)
        self.bot = root / ".orca" / "bots" / "helper"
        self.bot.mkdir(parents=True)
        (self.bot / "bot.json").write_text('{"name": "Helper"}', encoding="utf-8")
        (self.bot / "SOUL.md").write_text("soul\n", encoding="utf-8")
        self.transcript = root / "transcript.jsonl"
        steps = [{"type": "USER_INPUT", "content": "merge it"},
                 {"type": "PLANNER_RESPONSE", "content": ASK}]
        self.transcript.write_text("".join(json.dumps(s) + "\n" for s in steps), encoding="utf-8")
        self.config = {"hooks": HOOKS, "state": root / "state"}
        self.sent = []

    def run_script(self, script, args, payload, cwd, env_extra=None):
        if script.name != NEEDS:
            return None, None
        self.sent.append(payload)
        verdict = needs_guard.evaluate(payload) or {}
        return verdict.get("reason"), None

    def stop(self, session, **extra):
        data = dict(extra, conversationId=session, cwd=str(self.bot),
                    transcriptPath=str(self.transcript))
        with mock.patch.object(agy, "load_config", lambda: self.config), \
                mock.patch.object(agy, "_load_policy", lambda *a, **k: (None, None)), \
                mock.patch.object(agy, "_run_claude_md_guard", lambda *a: {}), \
                mock.patch.object(agy, "_run_stop_script", self.run_script):
            return agy.stop(data)

    def test_main_session_is_blocked_with_the_real_transcript(self):
        result = self.stop("main-1")
        self.assertEqual(result["decision"], "continue")
        self.assertIn("bot-needs-you-guard", result["reason"])
        self.assertEqual(self.sent[0]["transcript_path"], str(self.transcript))

    def test_subagents_pass_with_their_identity_forwarded(self):
        cases = (({"agent_id": "a1"}, "agent_id", "a1"),
                 ({"agentId": "a2"}, "agent_id", "a2"),
                 ({"parentConversationId": "p"}, "parentConversationId", "p"),
                 ({"parent_conversation_id": "p"}, "parent_conversation_id", "p"),
                 ({"rootConversationId": "root"}, "rootConversationId", "root"))
        for number, (extra, key, value) in enumerate(cases):
            with self.subTest(extra=extra):
                self.assertIsNone(self.stop("sub-%d" % number, **extra))
                self.assertEqual(self.sent[-1][key], value)


class RelayAgySubagentTests(unittest.TestCase):
    """The relay guard reads the agy database: the input carries no id field."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(os.path.realpath(tmp.name))
        env = mock.patch.dict(os.environ, {
            "HOME": str(root), "USERPROFILE": str(root), "YW_BOSS_BOT": "boss",
            "ANTIGRAVITY_APP_DATA_DIR": str(root),
        })
        env.start()
        self.addCleanup(env.stop)
        for key in ("ORCA_TERMINAL_ID", "ORCA_TASK_ID", "ORCA_CLI_COMMAND"):
            os.environ.pop(key, None)
        self.home = root / "boss"
        self.home.mkdir()
        (self.home / "SOUL.md").write_text("soul\n", encoding="utf-8")
        db = sqlite3.connect(root / "conversation_summaries.db")
        db.execute("CREATE TABLE conversation_summaries "
                   "(conversation_id TEXT, parent_conversation_id TEXT, nesting_depth INT)")
        db.executemany("INSERT INTO conversation_summaries VALUES (?, ?, ?)",
                       [("main-1", "", 0), ("sub-1", "main-1", 1)])
        db.commit()
        db.close()

    def send(self, session):
        items = [{"number": 3, "status": "needs_you", "title": "t"}]
        done = types.SimpleNamespace(returncode=0,
                                     stdout=json.dumps({"result": {"items": items}}))
        payload = {"session_id": session, "cwd": str(self.home), "tool_name": "Bash",
                   "tool_input": {"command": "orca orchestration send --to bot:peer --subject s"}}
        return relay_guard.evaluate(payload, run=lambda *a, **k: done)

    def test_subagent_send_is_allowed(self):
        self.assertIsNone(self.send("sub-1"))

    def test_main_session_send_is_checked(self):
        self.assertIn("item 3", self.send("main-1") or "")


if __name__ == "__main__":
    unittest.main()
