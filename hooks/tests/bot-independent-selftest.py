#!/usr/bin/env python3
"""Self-test for `[orca_bot] independent_bots` (issue #1212).

Loads the three hooks in process against a temp home with a stand-in for `orca`.
`lead-bot` is the boss, `demo-bot` is on the list, `solo-bot` is not.

Run: python3 hooks/tests/bot-independent-selftest.py
"""
import contextlib
import importlib.util
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HOOKS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOOKS))


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HOOKS / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # the guards `import bot_needs_you`: one copy
    spec.loader.exec_module(module)
    return module


needs = load("bot_needs_you", "bot_needs_you.py")
relay = load("bot_relay_sync_guard", "bot-relay-sync-guard.py")
turn_end = load("bot_needs_you_guard", "bot-needs-you-guard.py")
# No `git rev-parse` per config load. Every guard shares this module.
relay.handrail_config._git_root = lambda start: None

ENV = ("HOME", "USERPROFILE", "YW_BOSS_BOT", "YW_ORCA_BOTS_DIR", "ORCA_BOTS_DIR",
       "YW_HARNESS_STATE_DIR", "ORCA_TERMINAL_ID", "ORCA_TASK_ID", "ORCA_CLI_COMMAND",
       "ANTIGRAVITY_APP_DATA_DIR")
BOSS = '[orca_bot]\nboss_bot = "lead-bot"\n'
BOSS_JSON = json.dumps({"orca_bot": {"boss_bot": "lead-bot",
                                     "independent_bots": ["demo-bot"]}})


def config_text(entries='["demo-bot"]'):
    return BOSS + "independent_bots = %s\n" % entries


def orca(argv, **kwargs):
    """Stands in for subprocess.run: every bot list holds one open card."""
    bot = argv[argv.index("--bot") + 1]
    card = {"number": 7, "title": "%s: pick a color" % bot, "status": "needs_you",
            "description": None, "links": []}
    return subprocess.CompletedProcess(argv, 0, json.dumps({"result": {"items": [card]}}), "")


def mail(to):
    return ("orca orchestration send --to %s --type handoff --subject hello"
            % shlex.quote("bot:" + to))


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for key in ENV:
            os.environ.pop(key, None)
        self.home = self.root / "home"
        self.bots = self.home / ".orca" / "bots"
        self.bots.mkdir(parents=True)
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(self.home)
        os.environ["YW_HARNESS_STATE_DIR"] = str(self.root / "state")
        self.boss = self.make_bot("lead-bot")
        self.demo = self.make_bot("demo-bot")
        self.solo = self.make_bot("solo-bot")
        self.turns = 0

    def make_bot(self, folder, name=None):
        bot = self.bots / folder
        bot.mkdir(parents=True, exist_ok=True)
        (bot / "bot.json").write_text(json.dumps({"name": name or folder}), encoding="utf-8")
        (bot / "SOUL.md").write_text("soul\n", encoding="utf-8")
        return bot

    def config(self, text, name=".handrail.toml"):
        (self.home / name).write_text(text, encoding="utf-8")

    def link(self, path, target):
        try:
            path.symlink_to(target, target_is_directory=target.is_dir())
        except (OSError, NotImplementedError):
            self.skipTest("this computer cannot create symlinks")

    def relay_reason(self, to, cwd=None):
        payload = {"tool_name": "Bash", "tool_input": {"command": mail(to)}}
        return relay.evaluate(payload, cwd=str(cwd or self.boss), run=orca)

    def turn(self, command, cwd=None):
        """One Stop payload for a turn that ran `command`, or ran nothing."""
        self.turns += 1
        entries = [{"type": "user", "uuid": "u%d" % self.turns,
                    "message": {"role": "user", "content": "go"}}]
        if command:
            use = {"type": "tool_use", "id": "t1", "name": "Bash",
                   "input": {"command": command}}
            done = {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}
            entries += [{"type": "assistant", "message": {"content": [use]}},
                        {"type": "user", "message": {"content": [done]}}]
        path = self.root / ("turn%d.jsonl" % self.turns)
        path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
        return {"session_id": "s%d" % self.turns, "cwd": str(cwd or self.boss),
                "transcript_path": str(path), "last_assistant_message": "Sent."}

    def stop(self, to):
        """The turn-end guard after the boss mailed `to`, with a card that names `to`."""
        def cards(argv, **kwargs):
            card = {"number": 7, "title": "%s: pick a color" % to, "description": None,
                    "links": [], "status": "needs_you"}
            out = json.dumps({"result": {"items": [card]}})
            return subprocess.CompletedProcess(argv, 0, out, "")
        return turn_end.evaluate(self.turn(mail(to)), run=cards)

    def assertFree(self, to="demo-bot", folder=None):
        """`to` asks the owner itself, and both guards treat mail to it as plain mail."""
        self.assertEqual(needs.contract(folder or self.bots / to), needs.ALONE)
        self.assertIsNone(self.relay_reason(to))
        self.assertIsNone(self.stop(to))

    def assertHeld(self, to="solo-bot", folder=None):
        """`to` is under the boss, and both guards treat mail to it as relay mail."""
        self.assertIn("the boss bot `lead-bot`", needs.contract(folder or self.bots / to))
        self.assertIn("item 7", self.relay_reason(to) or "")
        self.assertIn("item 7", (self.stop(to) or {}).get("reason", ""))


class ValueRows(Base):
    """One test for each row of the value table in the issue."""

    def test_listed_and_unlisted(self):
        self.config(config_text())
        self.assertFree()
        self.assertHeld()

    def test_absent_or_empty_list(self):
        for text in (BOSS, config_text("[]")):
            self.config(text)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertHeld("demo-bot")
                self.assertHeld()
            self.assertEqual(err.getvalue(), "", text)

    def test_value_is_not_a_list(self):
        self.config(config_text('"demo-bot"'))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(needs.independent_folders(), set())
        self.assertEqual(err.getvalue().count("\n"), 1, err.getvalue())
        self.assertIn("independent_bots", err.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertHeld("demo-bot")
            self.assertHeld()

    def test_bad_entry_is_skipped(self):
        self.config(config_text('[7, "", "  ", "demo-bot"]'))
        self.assertEqual(needs.independent_folders(), {"demo-bot"})
        self.assertFree()
        self.assertHeld()

    def test_entry_that_matches_no_folder(self):
        self.config(config_text('["nobody", "../bots/demo-bot"]'))
        self.assertEqual(needs.independent_names(self.bots), set())
        self.assertHeld()
        self.assertIn("item 7", self.relay_reason("demo-bot") or "")

    def test_boss_on_the_list_stays_the_boss(self):
        self.config(config_text('["lead-bot", "demo-bot"]'))
        self.assertEqual(needs.contract(self.boss), needs.BOSS)
        self.assertFree()
        self.assertHeld()

    def test_key_in_a_repo_or_bot_config(self):
        self.config(BOSS)
        for bot in (self.demo, self.solo, self.boss):
            (bot / ".handrail.toml").write_text(
                config_text('["demo-bot", "solo-bot"]'), encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertHeld("demo-bot")
            self.assertHeld()

    def test_user_config_cannot_be_parsed(self):
        os.environ["YW_BOSS_BOT"] = "lead-bot"
        self.config("[orca_bot\n")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(needs.independent_folders(), set())
            self.assertEqual(needs.independent_names(self.bots), set())
            for name in ("demo-bot", "solo-bot"):
                self.assertIn("the boss bot", needs.contract(self.bots / name))
                self.assertIn("item 7", (self.stop(name) or {}).get("reason", ""))
                # As before: the relay guard allows each call on an unreadable config.
                self.assertIsNone(self.relay_reason(name))

    def test_symlinked_user_config(self):
        os.environ["YW_BOSS_BOT"] = "lead-bot"
        real = self.root / "real.toml"
        real.write_text(config_text(), encoding="utf-8")
        self.link(self.home / ".handrail.toml", real)
        self.assertHeld("demo-bot")
        self.assertHeld()

    def test_dangling_toml_link_beside_a_json_config(self):
        os.environ["YW_BOSS_BOT"] = "lead-bot"
        self.config(BOSS_JSON, ".handrail.json")
        self.assertFree()  # the JSON file alone counts
        self.link(self.home / ".handrail.toml", self.root / "gone.toml")
        self.assertHeld("demo-bot")
        self.assertHeld()

    def test_symlinked_bot_folder(self):
        self.link(self.bots / "linked-bot", self.solo)
        self.config(config_text('["linked-bot", "demo-bot"]'))
        self.assertEqual(needs.independent_names(self.bots), {"demo-bot"})
        self.assertFree()
        self.assertHeld()
        self.assertIn("item 7", self.relay_reason("linked-bot") or "")

    def test_missing_or_unreadable_bots_folder(self):
        self.config(config_text())
        self.assertEqual(needs.independent_names(self.root / "gone"), set())
        with mock.patch.object(Path, "iterdir", side_effect=PermissionError):
            self.assertEqual(needs.independent_names(self.bots), set())


class Names(Base):
    def test_mail_by_folder_name_and_bot_json_name(self):
        self.make_bot("demo-bot", name="Demo Helper")
        self.make_bot("solo-bot", name="Solo Helper")
        self.config(config_text())
        self.assertEqual(needs.independent_names(self.bots), {"demo-bot", "demo helper"})
        for to in ("demo-bot", "Demo Helper"):
            self.assertIsNone(self.relay_reason(to), to)
            self.assertIsNone(self.stop(to), to)
        for to in ("solo-bot", "Solo Helper"):
            self.assertIn("item 7", self.relay_reason(to) or "", to)
            self.assertIn("item 7", (self.stop(to) or {}).get("reason", ""), to)

    def test_folder_with_other_letter_case(self):
        mixed = self.make_bot("Mixed-Bot")
        self.config(config_text('["mIXED-bOT"]'))
        self.assertFree("Mixed-Bot", folder=mixed)

    def test_bot_json_that_adds_no_name(self):
        self.config(config_text())
        marker = self.demo / "bot.json"
        marker.write_text(json.dumps({"name": "   "}), encoding="utf-8")
        self.assertEqual(needs.independent_names(self.bots), {"demo-bot"})
        marker.unlink()
        marker.mkdir()
        self.assertEqual(needs.independent_names(self.bots), {"demo-bot"})
        marker.rmdir()
        self.link(marker, self.solo / "bot.json")
        self.assertEqual(needs.independent_names(self.bots), {"demo-bot"})


class Sessions(Base):
    def test_boss_session_that_starts_through_a_link(self):
        linked = self.root / "lead-link"  # its parent folder holds no bot
        self.link(linked, self.boss)
        self.config(config_text())
        self.assertIsNone(self.relay_reason("demo-bot", cwd=linked))
        self.assertIn("item 7", self.relay_reason("solo-bot", cwd=linked) or "")

    def test_folders_are_read_only_for_boss_mail(self):
        self.config(config_text())
        with mock.patch.object(needs, "independent_names", return_value=set()) as read:
            turn_end.evaluate(self.turn(None), run=orca)
            turn_end.evaluate(self.turn(mail("demo-bot"), cwd=self.solo), run=orca)
            self.assertEqual(read.call_count, 0)
            turn_end.evaluate(self.turn(mail("demo-bot")), run=orca)
            self.assertEqual(read.call_count, 1)


if __name__ == "__main__":
    unittest.main()
