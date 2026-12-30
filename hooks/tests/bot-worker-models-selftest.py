#!/usr/bin/env python3
"""Self-test for `[orca_bot.worker_models]` (bot_worker_models.py, model-rule.py).

Loads the hook in process against a temp home. `solo-bot` has an entry and
`demo-bot` has none. No case starts `orca`.

Run: python3 hooks/tests/bot-worker-models-selftest.py
"""
import contextlib
import io
import json
import ntpath
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inprocess_hook_testkit import load  # noqa: E402

HOOK = Path(__file__).resolve().parent.parent / "model-rule.py"
rule = load("model_rule", HOOK)
own = rule.bot_worker_models
rule.handrail_config._git_root = lambda start: None  # no `git rev-parse` per config load

SPEC = "--agent antigravity --model gemini-4-neon --effort high"
ENTRY = {"agent": "antigravity", "model": "gemini-4-neon", "effort": "high"}
START = "orca orchestration worker-start --spec x "
CREATE = "orca worktree create --name fix-color --repo name:sample-repo --branch fix/new-color-name "
LAUNCH = "orca agent launch --worktree branch:fix/new-color-name "
FORMS = {
    "worker-start": START + SPEC,
    "worker-start new-child": START + "--worktree new-child --repo name:sample-repo --name fix-color " + SPEC,
    "worker-start new-top-level": START + "--worktree new-top-level --repo name:sample-repo " + SPEC,
    "worker-start selector": START + "--worktree branch:fix/new-color-name " + SPEC,
    "worker-start --flag=value": START + SPEC.replace("t a", "t=a").replace("l g", "l=g").replace("t h", "t=h"),
    "worktree create": CREATE + SPEC,
    "worktree create, terminal": CREATE + SPEC + " --surface terminal",
    "agent launch": LAUNCH + SPEC,
    "agent launch, terminal": LAUNCH + SPEC + " --surface terminal",
}


def toml(entry=ENTRY, name="solo-bot"):
    rows = "".join("%s = %s\n" % (key, json.dumps(value)) for key, value in entry.items())
    return "[orca_bot.worker_models.%s]\n%s" % (name, rows)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CLAUDE_PROJECT_DIR", None)
        self.home, self.repo = self.root / "home", self.root / "sample-repo"
        self.bots = self.home / ".orca" / "bots"
        for folder in (self.bots / "solo-bot" / "notes", self.bots / "demo-bot", self.repo):
            folder.mkdir(parents=True)
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(self.home)
        self.config(toml())

    def config(self, text, name=".handrail.toml"):
        (self.home / name).write_text(text, encoding="utf-8")

    def link(self, path, target):
        try:
            path.symlink_to(target, target_is_directory=target.is_dir())
        except (OSError, NotImplementedError):
            self.skipTest("this computer cannot create symlinks")

    def reason(self, command, start="solo-bot", agy=False, cwd=None, **args):
        """The refusal text for one command, or None. `start`: a bot name or a full path."""
        start = str(self.bots / start) if start is not None else None
        if agy:
            payload = {"conversationId": "t", "toolCall": {"name": "run_command", "args": dict(args, CommandLine=command)}}
            if start is not None:
                payload["cwd"] = start
        else:
            payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd or start or self.repo)}
        env = {} if agy or start is None else {"CLAUDE_PROJECT_DIR": start}
        with mock.patch.dict(os.environ, env):
            return rule.evaluate(payload, agy_mode=agy).get("reason")

    def assertHeld(self, command=FORMS["worktree create"], **kw):
        reason = self.reason(command, **kw)
        self.assertIsNotNone(reason, "%s %s" % (command, kw))
        return reason


class Forms(Base):
    def test_each_form(self):
        for label, command in FORMS.items():
            for text in (command, "cd %s && %s" % (self.repo, command), "bash -c '%s'" % command):
                for agy in (False, True):
                    with self.subTest(label, agy=agy, text=text):
                        self.assertIsNone(self.reason(text, agy=agy))
                        self.assertHeld(text, agy=agy, start="demo-bot")
                        self.assertHeld(text, agy=agy, start=str(self.repo))

    def test_worker_start_in_a_ready_terminal_stays_open_to_all(self):
        for start in ("solo-bot", "demo-bot"):
            self.assertIsNone(self.reason(START + "--terminal term_1", start=start))

    def test_other_flags_stay_refused(self):
        for bad in (SPEC.replace("antigravity", "claude"), "--agent claude --model opus --effort high",
                    SPEC.replace("neon", "hydrogen"), SPEC.replace("high", "xhigh"), SPEC.replace(" --effort high", ""),
                    "--agent antigravity", SPEC + " --surface chat", SPEC + " --surface"):
            for form in (START, CREATE, LAUNCH):
                with self.subTest(form + bad):
                    self.assertHeld(form + bad)

    def test_normal_worker_flags_still_pass(self):
        self.assertIsNone(self.reason(CREATE + "--agent claude --model sonnet --effort medium --surface terminal"))

    def test_other_roles_keep_their_rule(self):
        for name in ("review-color", "plan-color", "grill-color", "orch-color", "cli-color"):
            self.assertHeld(FORMS["worktree create"].replace("fix-color", name))
            self.assertHeld(FORMS["worker-start new-child"].replace("fix-color", name))

    def test_other_checks_stay(self):
        self.assertHeld("orca orchestration send --to bot:demo-bot --chat new")
        self.assertHeld("orca automations create --bot solo-bot --name x " + SPEC)
        self.assertHeld(FORMS["worktree create"] + "; " + CREATE + "--agent claude --model opus")

    def test_refusal_names_the_flags_of_this_bot(self):
        bad = CREATE + "--agent claude --model opus"
        self.assertIn(SPEC, self.assertHeld(bad))
        self.assertIn(SPEC, self.assertHeld(START + "--agent claude --model opus"))
        self.assertIn(SPEC, self.assertHeld(START + "--on sample-server --agent claude --model opus"))
        self.assertNotIn(SPEC, self.assertHeld(bad, start="demo-bot"))
        self.assertNotIn(SPEC, self.assertHeld(bad.replace("fix-color", "review-color")))


class Identity(Base):
    def test_a_folder_in_the_command_names_no_bot(self):
        home = self.bots / "solo-bot"
        for start in ("demo-bot", str(self.repo)):
            self.assertHeld("cd %s && %s" % (home, FORMS["worktree create"]), start=start)
            self.assertHeld(start=start, cwd=home)
            self.assertHeld(start=start, agy=True, Cwd=str(home))

    def test_no_start_folder(self):
        home = self.bots / "solo-bot"
        self.assertHeld(start=None, cwd=home)
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(home)}), mock.patch("os.getcwd", return_value=str(home)):
            self.assertHeld(start=None, agy=True, Cwd=str(home))

    def test_the_folder_of_an_earlier_cd_changes_nothing(self):
        self.assertIsNone(self.reason(FORMS["worktree create"], cwd=self.repo))
        self.assertIsNone(self.reason(FORMS["worktree create"], agy=True, Cwd=str(self.repo)))

    def test_folders_near_the_home(self):
        self.assertIsNone(self.reason(FORMS["worktree create"], start="solo-bot/notes"))
        for start in ("", "solo-bot-2", "solo-bot/../demo-bot", "../solo-bot"):
            self.assertHeld(start=start)
        for start in ("solo-bot", "", None, 7, "/a\0b"):
            self.assertEqual(own.bot_folder(start, str(self.bots)), "")

    def test_links(self):
        self.link(self.bots / "linked-bot", self.repo)
        self.link(self.bots / "alias-bot", self.bots / "demo-bot")
        self.config(toml(name="linked-bot") + toml(name="alias-bot"))
        self.assertHeld(start="linked-bot")
        self.assertHeld(start="alias-bot")

    def test_path_that_cannot_be_read(self):
        with mock.patch("os.path.realpath", side_effect=OSError):
            self.assertEqual(own.bot_folder(str(self.bots / "solo-bot"), str(self.bots)), "")

    def test_windows_paths(self):
        bots = r"C:\Users\Sample\.orca\bots"
        for start, want in ((r"C:\Users\Sample\.orca\bots\Solo-Bot", "solo-bot"),
                            (r"c:\users\sample\.ORCA\bots\solo-bot\notes", "solo-bot"),
                            ("C:/Users/Sample/.orca/bots/solo-bot", "solo-bot"), (bots, ""),
                            (r"C:\Users\Sample\.orca\bots-2\solo-bot", ""), (r"D:\Users\Sample\.orca\bots\solo-bot", ""),
                            (r"C:\Users\Sample\.orca\bots\solo-bot\..\demo-bot", "demo-bot")):
            self.assertEqual(own.bot_folder(start, bots, path=ntpath), want, start)


class Config(Base):
    def held(self, lines=0):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertHeld()
        self.assertEqual(err.getvalue().count("\n"), lines, err.getvalue())

    def test_good_entries_print_nothing(self):
        for text in (toml(), toml(name="SOLO-Bot"), '[orca_bot]\nworker_models = { solo-bot = { agent = "antigravity", '
                     'model = "gemini-4-neon", effort = "high" } }\n'):
            self.config(text)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertIsNone(self.reason(FORMS["worktree create"]))
            self.assertEqual(err.getvalue(), "")

    def test_no_effort_means_no_effort_flag(self):
        self.config(toml({"agent": "claude", "model": "opus"}))
        self.assertIsNone(self.reason(CREATE + "--agent claude --model opus"))
        self.assertHeld(CREATE + "--agent claude --model opus --effort high")
        for bare in ("--effort", "--effort=", "--surface"):
            self.assertHeld(CREATE + "--agent claude --model opus " + bare)

    def test_a_caller_can_give_the_home(self):
        payload = {"conversationId": "t", "cwd": str(self.bots / "solo-bot"),
                   "toolCall": {"name": "run_command", "args": {"CommandLine": FORMS["worktree create"]}}}
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(self.root / "empty")
        self.assertIsNone(rule.check_agy(payload, home=self.home))
        self.assertIsNotNone(rule.check_agy(payload))

    def test_absent_or_empty(self):
        for text in ("", "[orca_bot]\n", "[orca_bot.worker_models]\n", toml(name="other-bot")):
            self.config(text)
            self.held()

    def test_wrong_values(self):
        for text in ('[orca_bot]\nworker_models = ["solo-bot"]\n', '[orca_bot.worker_models]\nsolo-bot = "gemini-4-neon"\n',
                     toml({}), toml({"agent": "antigravity"}), toml(dict(ENTRY, model="")), toml(dict(ENTRY, agent=7)),
                     toml(dict(ENTRY, effort="hgih")), toml(dict(ENTRY, efort="high")), toml(dict(ENTRY, model=["a"])),
                     toml(dict(ENTRY, surface="terminal")), toml() + toml(name="Solo-Bot")):
            with self.subTest(text):
                self.config(text)
                self.held(lines=1)

    def test_a_wrong_entry_of_another_bot_changes_nothing(self):
        self.config(toml() + toml({"agent": 7}, name="demo-bot"))
        self.assertIsNone(self.reason(FORMS["worktree create"]))

    def test_config_that_cannot_be_read(self):
        self.config("[orca_bot\n")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertHeld()
        with mock.patch("os.lstat", side_effect=PermissionError), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(own.bot_needs_you.user_section(), {})

    def test_linked_config(self):
        real = self.root / "real.toml"
        (self.home / ".handrail.toml").rename(real)
        self.link(self.home / ".handrail.toml", real)
        self.assertHeld()

    def test_dangling_link_beside_a_json_config(self):
        (self.home / ".handrail.toml").unlink()
        self.config(json.dumps({"orca_bot": {"worker_models": {"solo-bot": ENTRY}}}), ".handrail.json")
        self.assertIsNone(self.reason(FORMS["worktree create"]))
        self.link(self.home / ".handrail.toml", self.root / "gone.toml")
        self.assertHeld()

    def test_repo_and_bot_configs_do_not_count(self):
        self.config("")
        for folder in (self.repo, self.bots / "solo-bot"):
            (folder / ".handrail.toml").write_text(toml(), encoding="utf-8")
        self.assertHeld()
        self.assertHeld(cwd=self.repo)

    def test_both_parsers_read_the_table_alike(self):
        parse = rule.handrail_config.parse_toml
        self.assertEqual(parse(toml(), use_tomllib=False), {"orca_bot": {"worker_models": {"solo-bot": ENTRY}}})
        self.assertEqual(parse(toml(), use_tomllib=False), parse(toml()))


class CommandLine(Base):
    """Real processes: the event on stdin, and PowerShell text as agy sends it on Windows."""

    def spawn(self, payload, *args, **env):
        return subprocess.run([sys.executable, str(HOOK), *args], input=json.dumps(payload), capture_output=True,
                              encoding="utf-8", timeout=60, cwd=str(self.repo), env=dict(os.environ, **env))

    def test_claude_code(self):
        payload = {"tool_name": "Bash", "tool_input": {"command": FORMS["worker-start"]}, "cwd": str(self.repo)}
        for bot, want in (("solo-bot", 0), ("demo-bot", 2)):
            done = self.spawn(payload, CLAUDE_PROJECT_DIR=str(self.bots / bot))
            self.assertEqual(done.returncode, want, done.stderr)
            self.assertEqual(done.stderr.count("\n"), 1 if want else 0, done.stderr)

    def test_agy_with_powershell_text(self):
        command = "Set-Location 'C:\\work\\sample-repo'; & orca.exe orchestration worker-start --spec 'x' " + SPEC
        for bot, denied in (("solo-bot", False), ("demo-bot", True)):
            payload = {"conversationId": "t", "cwd": str(self.bots / bot), "command_shell": "powershell",
                       "toolCall": {"name": "run_command", "args": {"CommandLine": command}}}
            done = self.spawn(payload, "--agy", YW_HOOK_WINDOWS="1")
            self.assertEqual((done.returncode, "deny" in done.stdout, done.stderr), (0, denied, ""), done.stdout)


if __name__ == "__main__":
    unittest.main()
