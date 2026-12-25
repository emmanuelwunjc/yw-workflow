#!/usr/bin/env python3
"""Self-test for hooks/bot-needs-you-guard.py. Offline, under one second on Linux."""
import importlib.util
import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "bot-needs-you-guard.py"
spec = importlib.util.spec_from_file_location("bot_needs_you_guard", HOOK)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

ENV = ("HOME", "USERPROFILE", "YW_ORCA_BOTS_DIR", "ORCA_BOTS_DIR", "YW_BOSS_BOT",
       "YW_HARNESS_STATE_DIR", "ORCA_TERMINAL_ID", "ORCA_TASK_ID", "ORCA_CLI_COMMAND",
       "ANTIGRAVITY_APP_DATA_DIR")
ASK = "I can do either.\n\nShould I merge it now?"
SEND = 'orca orchestration send --to "bot:scout" --type handoff --subject go'
IDS = itertools.count()


def user(text):
    return {"type": "user", "uuid": "u%d" % next(IDS),
            "message": {"role": "user", "content": text}}


def say(text):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def tool(name, command=None, ok=True):
    use_id = "t%d" % next(IDS)
    use = {"type": "tool_use", "id": use_id, "name": name, "input": {"command": command}}
    result = {"type": "tool_result", "tool_use_id": use_id, "is_error": not ok, "content": "done"}
    return [{"type": "assistant", "message": {"content": [use]}},
            {"type": "user", "message": {"content": [result]}}]


def sh(command, ok=True):
    return tool("Bash", command, ok)


def item(number, title, **extra):
    return dict({"number": number, "title": title, "description": None, "links": []}, **extra)


class FakeOrca:
    """Stands in for subprocess.run: one JSON page per call."""

    def __init__(self, *pages, code=0, error=None):
        self.pages, self.code, self.error, self.calls = pages, code, error, []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        if self.error:
            raise self.error
        index = len(self.calls) - 1
        result = {"items": self.pages[index] if self.pages else []}
        if index + 1 < len(self.pages):
            result["nextCursor"] = "page%d" % (index + 2)
        return subprocess.CompletedProcess(argv, self.code, json.dumps({"result": result}), "")


class GuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        saved = {k: os.environ.pop(k, None) for k in ENV}
        self.addCleanup(self._restore, saved)
        self.home = self.root / "home"
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(self.home)
        os.environ["YW_HARNESS_STATE_DIR"] = str(self.root / "state")
        self.bot = self.make_bot(self.home / ".orca" / "bots" / "helper")

    @staticmethod
    def _restore(saved):
        for key, value in saved.items():
            os.environ.pop(key, None)
            if value is not None:
                os.environ[key] = value

    def make_bot(self, folder, name="Chief"):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "bot.json").write_text(json.dumps({"name": name}), encoding="utf-8")
        (folder / "SOUL.md").write_text("soul\n", encoding="utf-8")
        return folder

    def write(self, name, entries):
        path = self.root / name
        path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
        return path

    def payload(self, message=ASK, turn=(), prompt="please look", **extra):
        flat = [user(prompt)]
        for part in turn:
            flat += part if isinstance(part, list) else [part]
        number = next(IDS)
        data = {"session_id": "s%d" % number, "cwd": str(self.bot),
                "transcript_path": str(self.write("t%d.jsonl" % number, flat)),
                "last_assistant_message": message}
        data.update(extra)
        return data

    def stop(self, message=ASK, turn=(), run=None, **extra):
        out = guard.evaluate(self.payload(message, turn, **extra), run=run or FakeOrca())
        if out is None:
            return None
        self.assertEqual(out["decision"], "block")
        return out["reason"]

    def link(self, target, source):
        try:
            os.symlink(source, target, target_is_directory=source.is_dir())
        except (OSError, NotImplementedError):
            self.skipTest("this account cannot create symlinks")

    def test_scope(self):
        self.assertIn("ask_question", self.stop())
        nested = self.make_bot(self.bot / "sub")
        outside = self.make_bot(self.root / "elsewhere")
        no_soul = self.make_bot(self.bot.parent / "bare")
        (no_soul / "SOUL.md").unlink()
        for folder in (nested, outside, no_soul):
            self.assertIsNone(self.stop(cwd=str(folder)))
        os.environ["ORCA_BOTS_DIR"] = str(self.root)
        self.assertIsNotNone(self.stop(cwd=str(outside)))

    def test_symlinked_markers(self):
        for marker in ("bot.json", "SOUL.md"):
            folder = self.make_bot(self.bot.parent / ("linked-" + marker))
            (folder / marker).unlink()
            self.link(folder / marker, self.bot / marker)
            self.assertIsNone(self.stop(cwd=str(folder)))

    def test_subagents_and_workers(self):
        for extra in ({"agent_id": "a"}, {"agentId": "a"}, {"parentConversationId": "p"},
                      {"parent_conversation_id": "p"}, {"rootConversationId": "other"}):
            self.assertIsNone(self.stop(**extra), extra)
        for key, value in (("ORCA_TERMINAL_ID", "term_1"), ("ORCA_TASK_ID", "task_1")):
            os.environ[key] = value
            self.assertIsNone(self.stop(), key)
            del os.environ[key]

    def test_early_allows(self):
        self.assertIsNone(self.stop("NO_REPLY"))
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertIsNone(self.stop(prompt="[Orca: a worker finished]"))
        (self.home / ".handrail.toml").write_text("[rules]\nbot_needs_you_guard = false\n",
                                                  encoding="utf-8")
        self.assertIsNone(self.stop())

    def test_decision_asks_block(self):
        for message in (ASK, "Which option do you want?", "Please confirm: ship today?",
                        "1. Keep it\n2. Drop it\n\nWhat now?",
                        "\u8981\u4e0d\u8981\u73b0\u5728\u5408\u5e76\uff1f",
                        "\u8bf7\u786e\u8ba4\u65b9\u6848\uff1f"):
            self.assertIsNotNone(self.stop(message), message)
        self.assertIsNotNone(self.stop("", [say(ASK)]))
        self.assertIsNotNone(self.stop(None, [say(ASK), sh("ls")]))

    def test_plain_replies_allow(self):
        for message in ("Done. 2 tests pass.", "Why did it fail? The disk was full.",
                        "```\nShould I merge?\n```", "Run `should I merge?` to test.",
                        "See https://example.com/x?tab=1 which option docs.",
                        "> Should I merge it?\n\nMerged.",
                        "1. Fixed the bug\n2. Added a test\n\nAll green."):
            self.assertIsNone(self.stop(message), message)
        self.assertIsNone(self.stop("", [say("Merged.")]))

    def test_asking_the_right_way_allows(self):
        for turn in (tool("AskUserQuestion"), tool("ask_question"),
                     sh("orca bot item set 3 --status needs-you --ask Merge"),
                     sh("orca bot item set 3 --status=needs-you 2>&1"),
                     sh("bash /x/skills/needs-you/ask.sh 3 --status needs-you"),
                     sh('"${ORCA_CLI_COMMAND:-orca}" bot item set 3 --status needs-you '
                        "--comment-file - <<'EOF'\nit's ready\nEOF")):
            self.assertIsNone(self.stop(turn=[turn]), turn[0])
        for turn in (sh("orca bot item set 3 --status needs-you", ok=False),
                     sh("bash skills/needs-you/ask.sh 3 --status waiting"),
                     sh("echo 'orca bot item set 3 --status needs-you'")):
            self.assertIsNotNone(self.stop(turn=[turn]), turn[0])
        # A tool call from an earlier turn does not count.
        self.assertIsNotNone(self.stop(turn=[tool("ask_question"), user("next")]))

    def test_agy_truncated_transcript(self):
        call = {"name": "run_command",
                "args": {"CommandLine": "orca bot item set 3 --status needs-you"}}
        head = {"type": "USER_INPUT", "step_index": 0, "content": "go"}
        self.write("transcript.jsonl", [head, {"type": "PLANNER_RESPONSE",
                                               "truncated_fields": ["tool_calls"]}])
        for calls, output in (([call], "Command exited with code 0."),
                              ([{"name": "ask_question", "args": {}}], "answered")):
            self.write("transcript_full.jsonl", [
                head, {"type": "PLANNER_RESPONSE", "tool_calls": calls},
                {"type": "GENERIC", "content": output}])
            self.assertIsNone(self.stop(transcript_path=str(self.root / "transcript.jsonl")))
        self.write("transcript_full.jsonl", [head, {"type": "PLANNER_RESPONSE", "content": ASK}])
        self.assertIsNotNone(self.stop("", transcript_path=str(self.root / "transcript.jsonl")))

    def test_relay_sync_blocks(self):
        os.environ["YW_BOSS_BOT"] = "chief"
        run = FakeOrca([item(1, "Unrelated")], [item(7, "Plan for Scout")])
        reason = self.stop("Sent.", [sh(SEND)], run=run)
        self.assertIn("item 7", reason)
        self.assertIn("orca bot item done 7", reason)
        self.assertNotIn("item 1 ", reason)
        self.assertEqual(run.calls[0][1:8], ["bot", "item", "list", "--bot", "Chief",
                                             "--status", "needs_you"])
        self.assertEqual(run.calls[1][-2:], ["--cursor", "page2"])
        relay = sh(SEND + " --item 12")
        for card in (item(8, "Answer for item 12"), item(8, "Card #12"),
                     item(8, "Card", description="see item #12"),
                     item(8, "Card", links=[{"ref": "scout"}]),
                     item(8, "\u95eescout\u7684\u65b9\u6848")):
            self.assertIn("item 8", self.stop("Sent.", [relay], run=FakeOrca([card])), card)
        for card in (item(8, "Fix PR #12"), item(8, "owner/repo#12"), item(8, "item 120"),
                     item(8, "scouting")):
            self.assertIsNone(self.stop("Sent.", [relay], run=FakeOrca([card])), card)

    def test_relay_sync_allows(self):
        os.environ["YW_BOSS_BOT"] = "helper"
        cards = [item(7, "Plan for scout")]
        for clear in ("orca bot item set 7 --status in-progress",
                      "orca bot item set --status=waiting 7", "orca bot item done 7",
                      "orca bot item cancel 7"):
            self.assertIsNone(self.stop("Sent.", [sh(SEND), sh(clear)], run=FakeOrca(cards)), clear)
        self.assertIsNotNone(self.stop(
            "Sent.", [sh(SEND), sh("orca bot item done 7", ok=False)], run=FakeOrca(cards)))
        for command in (SEND.replace("handoff", "status"), SEND + " --on box",
                        SEND + " --on-client pc", SEND.replace("bot:scout", "bot:Chief"),
                        SEND.replace("bot:scout", "term_1"),
                        "orca orchestration reply --id msg_1 --body ok"):
            run = FakeOrca(cards)
            self.assertIsNone(self.stop("Sent.", [sh(command)], run=run), command)
            self.assertEqual(run.calls, [])
        for run in (FakeOrca(error=FileNotFoundError()), FakeOrca(cards, code=1),
                    FakeOrca(error=subprocess.TimeoutExpired("orca", 5))):
            self.assertIsNone(self.stop("Sent.", [sh(SEND)], run=run))

    def test_boss_comes_from_user_config_only(self):
        cards = [item(7, "Plan for scout")]
        spoof = '[orca_bot]\nboss_bot = "helper"\n'
        (self.bot / ".handrail.toml").write_text(spoof, encoding="utf-8")
        self.assertIsNone(self.stop("Sent.", [sh(SEND)], run=FakeOrca(cards)))
        config = self.home / ".handrail.json"
        config.write_text(json.dumps({"orca_bot": {"boss_bot_names": ["CHIEF"]}}),
                          encoding="utf-8")
        self.assertIsNotNone(self.stop("Sent.", [sh(SEND)], run=FakeOrca(cards)))
        config.write_text("{broken", encoding="utf-8")
        self.assertIsNone(self.stop("Sent.", [sh(SEND)], run=FakeOrca(cards)))
        config.unlink()
        (self.home / ".handrail.toml").write_text(spoof, encoding="utf-8")
        self.assertIsNotNone(self.stop("Sent.", [sh(SEND)], run=FakeOrca(cards)))
        (self.home / ".handrail.toml").rename(self.root / "real.toml")
        self.link(self.home / ".handrail.toml", self.root / "real.toml")
        self.assertIsNone(self.stop("Sent.", [sh(SEND)], run=FakeOrca(cards)))

    def test_loop_cap(self):
        data = self.payload()
        self.assertEqual([bool(guard.evaluate(data)) for _ in range(3)], [True, True, False])
        folder = self.root / "state" / "bot-needs-you-guard"
        self.assertTrue((folder / data["session_id"]).is_file())
        data.update(session_id="../../x", transcript_path=str(self.write("n.jsonl", [user("n")])))
        self.assertIsNotNone(guard.evaluate(data))
        self.assertTrue((folder / "x").is_file())

    def test_symlinked_state_fails_open(self):
        (self.root / "state").mkdir()
        (self.root / "other").mkdir()
        self.link(self.root / "state" / "bot-needs-you-guard", self.root / "other")
        self.assertIsNone(self.stop())

    def test_cli(self):
        def cli(stdin):
            return subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True,
                                  timeout=30)
        done = cli(json.dumps(self.payload()).encode("utf-8"))
        self.assertEqual(done.returncode, 0)
        self.assertEqual(json.loads(done.stdout)["decision"], "block")
        done = cli(b"\xff not json")
        self.assertEqual(done.returncode, 0)
        self.assertEqual(list(json.loads(done.stdout)), ["systemMessage"])


if __name__ == "__main__":
    unittest.main()
