#!/usr/bin/env python3
"""Self-test for hooks/bot-relay-sync-guard.py. Offline, under one second."""
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "bot-relay-sync-guard.py"
spec = importlib.util.spec_from_file_location("bot_relay_sync_guard", HOOK)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
# `git rev-parse` per case costs more than the rest of the test. The smoke tests keep it.
REAL_GIT_ROOT = guard.handrail_config._git_root

ENV = ("HOME", "USERPROFILE", "YW_BOSS_BOT", "ORCA_CLI_COMMAND", "ORCA_TASK_ID",
       "ORCA_TERMINAL_ID")
SEND = "orca orchestration send --to bot:peer --type handoff --subject s"
REST = SEND[len("orca "):]  # the words after the program, `{}` in the templates
BETWEEN = SEND.replace("orchestration ", "orchestration %s ")  # flags between the two
BOSS = '[orca_bot]\nboss_bot = "chief"\n'


def page(*numbers, cursor=None, status="needs_you"):
    items = [{"number": n, "title": "title %d" % n, "status": status} for n in numbers]
    return json.dumps({"result": {"items": items, "nextCursor": cursor}})


class FakeCli:
    """Stands in for subprocess.run. One reply per page, keeps every argv."""

    def __init__(self, *pages, code=0, error=None):
        self.pages, self.code, self.error, self.calls = list(pages), code, error, []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if self.error:
            raise self.error
        out = self.pages[min(len(self.calls), len(self.pages)) - 1]
        return subprocess.CompletedProcess(argv, self.code, out, "")


class GuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        saved = {k: os.environ.pop(k, None) for k in ENV}
        self.addCleanup(self._restore, saved)
        self.home = self.root / "home"
        self.home.mkdir()
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(self.home)
        guard.handrail_config._git_root = lambda start: None
        self.bot = self.root / "chief"
        self.bot.mkdir()
        self.write(self.bot / "bot.json", json.dumps({"name": "Chief Bot"}))
        self.write(self.home / ".handrail.toml", BOSS)

    @staticmethod
    def _restore(saved):
        guard.handrail_config._git_root = REAL_GIT_ROOT
        for key, value in saved.items():
            os.environ.pop(key, None)
            if value is not None:
                os.environ[key] = value

    def write(self, path, text):
        path.write_bytes(text.encode("utf-8"))
        return path

    def link(self, path, target):
        try:
            path.symlink_to(target)
        except OSError:
            self.skipTest("this computer cannot create symlinks")

    def check(self, command=SEND, cli=None, cwd=None, **payload):
        payload.setdefault("tool_name", "Bash")
        payload.setdefault("tool_input", {"command": command})
        return guard.evaluate(payload, cwd=str(cwd or self.bot),
                              run=cli or FakeCli(page(7, 12)))

    def assertDenied(self, reason, *needles):
        self.assertIsInstance(reason, str)
        for needle in needles or ("item 7: title 7", "item 12: title 12"):
            self.assertIn(needle, reason)

    def test_session_scope(self):
        self.assertDenied(self.check())
        self.assertIsNone(self.check(tool_name="Write"))
        for key in ("agent_id", "parentConversationId"):
            self.assertIsNone(self.check(**{key: "a1"}))
        for key, value in (("ORCA_TASK_ID", "x"), ("ORCA_TERMINAL_ID", "term_123")):
            os.environ[key] = value
            self.assertIsNone(self.check())
            del os.environ[key]
        os.environ["ORCA_TERMINAL_ID"] = "orca_session_id:abc"
        self.assertDenied(self.check())  # a bot chat, not a worker
        del os.environ["ORCA_TERMINAL_ID"]
        self.assertIsNone(self.check(cwd=self.home))  # not a bot home
        other = self.root / "helper"
        other.mkdir()
        self.write(other / "SOUL.md", "soul")
        self.assertIsNone(self.check(cwd=other))  # not the boss bot
        os.environ["YW_BOSS_BOT"] = "HELPER"
        self.assertDenied(self.check(cwd=other))
        self.assertIsNone(self.check())  # the env replaces the configured name

    def test_symlinked_markers(self):
        linked = self.root / "linked" / "chief"
        linked.mkdir(parents=True)
        self.link(linked / "bot.json", self.bot / "bot.json")
        self.assertIsNone(self.check(cwd=linked))
        config = self.home / ".handrail.toml"
        config.unlink()
        self.link(config, self.write(self.root / "real.toml", BOSS))
        self.assertIsNone(self.check())

    def test_config_sources(self):
        config = self.home / ".handrail.toml"
        self.write(config, '[orca_bot]\nboss_bot_names = ["CHIEF BOT"]\n')
        self.assertDenied(self.check())  # matches bot.json name
        self.write(config, "not = [toml")
        self.assertIsNone(self.check())
        config.unlink()
        self.assertIsNone(self.check())  # no boss bot configured
        self.write(self.home / ".handrail.json", '{"orca_bot": {"boss_bot": "chief"}}')
        self.assertDenied(self.check())
        (self.home / ".handrail.json").unlink()
        self.write(self.bot / ".handrail.toml", BOSS)  # a bot cannot name itself boss
        self.assertIsNone(self.check())
        self.write(config, BOSS + "[rules]\nbot_relay_sync_guard = false\n")
        self.assertIsNone(self.check())

    def test_shell_parsing(self):
        for command in (
                'echo "%s"' % SEND, "# " + SEND, "cat <<'EOF'\n%s\nEOF" % SEND,
                SEND.replace("handoff", "status"), SEND + " --on remote",
                SEND + " --on-client=laptop", SEND.replace("bot:peer", "bot:CHIEF"),
                SEND.replace("bot:peer", "term_1"), 'orca orchestration send "unclosed',
                "orca orchestration reply --id msg_1 --body ok"):
            self.assertIsNone(self.check(command), command)
        for command in (
                "cd /x && " + SEND, "true; " + SEND, "a || " + SEND, "a | " + SEND,
                "echo hi\n" + SEND, "(cd /x && %s)" % SEND, "X=1 " + SEND,
                'D="$(date)" ' + SEND, "out=$(%s)" % SEND,
                SEND.replace("--to bot:peer", "--to=bot:peer"),
                SEND.replace("orca ", '"$ORCA_CLI_COMMAND" ', 1),
                SEND.replace(" --type", " \\\n --type") + " 2>&1",
                SEND + " --body 'a # b; c && d'"):
            self.assertDenied(self.check(command))

    def test_item_and_body(self):
        for extra in ("--item 7", "--item=12", "--body 'see item:7'",
                      "--body 'Item #12 is answered'", "--body 'ITEM 7.'"):
            self.assertIsNone(self.check("%s %s" % (SEND, extra)), extra)
        for extra in ("--item 9", "--body 'item:70'", "--body 'items 7'",
                      "--subject 'item:7'", "--body-file -"):
            self.assertDenied(self.check("%s %s" % (SEND, extra)))
        note = self.write(self.bot / "note.md", "Decided. item:12\n")
        self.assertIsNone(self.check(SEND + " --body-file note.md"))
        self.assertIsNone(self.check(SEND + " --body-file " + note.as_posix()))
        sub = self.bot / "sub"
        sub.mkdir()
        self.write(sub / "n.md", "item 7")
        self.assertIsNone(self.check("cd sub && %s --body-file n.md" % SEND))
        self.link(self.bot / "link.md", note)
        self.assertDenied(self.check(SEND + " --body-file link.md"))

    def check_each(self, verdict, templates):
        """Check each template. `{}` stands for the words after `orca` in SEND."""
        for template in templates:
            with self.subTest(template):
                verdict(self.check(template.format(REST)))

    def test_program_spellings(self):
        self.check_each(self.assertDenied, (
            '"${{ORCA_CLI_COMMAND:-orca}}" {}', "${{ORCA_CLI_COMMAND:-orca}} {}",
            '"${{ORCA_CLI_COMMAND:-/opt/bin/orca}}" {}', "command -- orca {}",
            "command -p orca {}", "env -u FOO orca {}", "env -uFOO BAR=1 orca {}",
            "env --unset FOO orca {}", "env --unset=FOO -i orca {}", "env -i - orca {}",
            "env -- BAR=1 orca {}", "env -iu FOO orca {}", "/usr/bin/env -u FOO orca {}",
            "command env -u FOO -- orca {}", "(env -u FOO orca {})",
            "if command -- orca {}; then true; fi", '"${{ORCA_CLI_COMMAND-orca}}" {}'))
        self.check_each(self.assertIsNone, (
            "command -v orca {}", "command -V orca {}", "command -pv orca {}",
            "env -u orca {}", '"${{OTHER:-orca}}" {}'))

    def test_global_flags(self):
        self.check_each(self.assertDenied, (
            "orca --json {}", "orca --environment lab {}", "orca --environment=lab {}",
            "orca --pairing-code c1 {}", "orca --json --pairing-code=c1 --environment lab {}",
            "env -u FOO orca --json {}", "orca --help=false {}", "orca --help --help=false {}",
            "orca {} --help=false", BETWEEN % "--help=false", BETWEEN % "--json --environment lab"))
        for command in ("orca --help " + REST, "orca --json bot " + REST,
                        "orca --environment " + REST,
                        BETWEEN % "--help",
                        "orca --help=false --help " + REST, SEND + " --help=False"):
            with self.subTest(command):
                cli = FakeCli(page(7))
                self.assertIsNone(self.check(command, cli))
                self.assertEqual(cli.calls, [])

    def test_leading_server_flags_reach_the_lookup(self):
        def server(command):
            cli = FakeCli(page(7))
            self.assertDenied(self.check(command, cli), "item 7:")
            argv = cli.calls[0][0]
            return argv[argv.index("100") + 1:]

        for name in ("--environment", "--pairing-code"):
            for form in ("%s v1", "%s=v1"):
                with self.subTest(name=name, form=form):
                    self.assertEqual(server("orca %s %s" % (form % name, REST)), [name, "v1"])
        between = BETWEEN % "--environment mid"
        self.assertEqual(server("orca --environment first " + between[len("orca "):]),
                         ["--environment", "mid"])
        self.assertEqual(server(between + " --environment last"), ["--environment", "last"])
        self.assertEqual(server("orca --environment first %s --environment last" % REST),
                         ["--environment", "last"])

    def test_shell_command_strings(self):
        self.check_each(self.assertDenied, (
            "bash -c 'orca {}'", 'sh -c "orca {}"', "zsh -c 'orca {}'",
            "bash -lc 'orca {}'", "sh -eu -c 'orca {}'", "bash -euo pipefail -c 'orca {}'",
            "bash -c -l 'orca {}'", "bash -c -- 'orca {}'", "/bin/bash -c 'orca {}'",
            "/usr/bin/env bash -c 'orca {}'", "env -u FOO bash -c 'orca {}'",
            "command -- sh -c 'true && orca {}'", "(bash -c 'orca {}')",
            "bash --norc -c 'orca --json {}'",
            "bash -c '\"${{ORCA_CLI_COMMAND:-orca}}\" {}'"))
        self.check_each(self.assertIsNone, (
            "bash 'orca {}'", "bash run.sh -c 'orca {}'", "python3 -c 'orca {}'",
            "bash -c 'echo \"orca {}\"'", "bash -c"))

    def test_option_words_before_the_command_string(self):
        self.check_each(self.assertDenied, (
            "bash -oc pipefail -c 'orca {}'", "bash -Oc extglob -c 'orca {}'",
            "bash -eoc pipefail -c 'orca {}'", "sh -oc errexit -c 'orca {}'",
            "bash -oo errexit pipefail -c 'orca {}'", "sh -oo errexit nounset -c 'orca {}'",
            "bash --rcfile /dev/null -c 'orca {}'", "bash --init-file /dev/null -c 'orca {}'",
            "bash --rcfile=/dev/null -c 'orca {}'", "zsh -oerrexit -c 'orca {}'",
            "zsh -eoerrexit -c 'orca {}'", "zsh -o errexit -c 'orca {}'"))

    def test_body_file_folder_in_wrappers(self):
        sub = self.bot / "sub"
        sub.mkdir()
        self.write(sub / "n.md", "item 7")
        self.write(sub / "none.md", "no number")
        named, unnamed = (SEND + " --body-file " + name for name in ("n.md", "none.md"))
        for template in ("bash -c 'cd sub && {}'", "cd sub && bash -c '{}'", "env -C sub {}",
                         "env --chdir=sub {}", "env --chdir sub bash -c '{}'"):
            with self.subTest(template):
                self.assertIsNone(self.check(template.format(named)))
                self.assertDenied(self.check(template.format(unnamed)), "item 7: title 7")
        for command in ("bash -c 'cd sub'; " + named, "env -C sub true; " + named):
            with self.subTest(command):
                self.assertDenied(self.check(command))

    def test_nesting_is_capped(self):
        command = SEND
        for level in range(1, 6):
            command = "bash -c " + shlex.quote(command)
            with self.subTest(level=level):
                self.assertEqual(self.check(command) is None, level > 4)

    def test_query(self):
        cli = FakeCli(page(3, cursor="c2"), page(12))
        command = SEND + " --environment lab --pairing-code=orca://pair?x"
        self.assertDenied(self.check(command, cli), "item 3:", "item 12:")
        first, second = (argv for argv, _ in cli.calls)
        self.assertEqual(first[1:], [
            "bot", "item", "list", "--bot", "peer", "--status", "needs_you", "--json",
            "--limit", "100", "--environment", "lab", "--pairing-code", "orca://pair?x"])
        self.assertEqual(second[-2:], ["--cursor", "c2"])
        self.assertTrue(all(0 < kw["timeout"] <= 5 for _, kw in cli.calls))
        self.assertIsNone(self.check(cli=FakeCli(page())))
        self.assertIsNone(self.check(cli=FakeCli(page(7, status="done"))))
        for broken in (FakeCli(error=subprocess.TimeoutExpired("orca", 5)),
                       FakeCli(error=FileNotFoundError()), FakeCli(page(7), code=1),
                       FakeCli("not json"), FakeCli('{"ok": false}'),
                       FakeCli(page(7, cursor="again"))):
            self.assertIsNone(self.check(cli=broken))

    def test_batch_wrapper_never_sees_shell_characters(self):
        os.environ["ORCA_CLI_COMMAND"] = "orca.cmd"
        cli = FakeCli(page(7))
        self.assertIsNone(self.check(SEND.replace("bot:peer", "'bot:x&calc'"), cli))
        self.assertEqual(cli.calls, [])

    def test_multiline_body_heredoc(self):
        body = SEND + " --body \"$(cat <<'EOF'\nit's done, %s\nEOF\n)\""
        self.assertIsNone(self.check(body % "item:7"))
        self.assertDenied(self.check(body % "no number"))

    def test_agy_shapes(self):
        line = {"CommandLine": SEND}
        self.assertDenied(self.check(tool_name="run_command", tool_input=line))
        self.assertDenied(self.check(
            tool_name=None, tool_input=None, toolCall={"name": "run_command", "args": line}))


class SmokeTests(unittest.TestCase):
    """The real script, a real child process for the fake `orca`."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "bot.json").write_text('{"name": "chief"}', encoding="utf-8")
        fake = self.root / "fake.py"
        fake.write_text("#!%s\nprint(%r)\n" % (sys.executable, page(7)), encoding="utf-8")
        fake.chmod(0o755)
        if os.name == "nt":
            wrapper = self.root / "fake.cmd"
            wrapper.write_text('@"%s" "%s" %%*\n' % (sys.executable, fake), encoding="utf-8")
            fake = wrapper
        self.env = {k: v for k, v in os.environ.items() if k not in ENV}
        self.env.update(HOME=str(self.root), USERPROFILE=str(self.root), YW_BOSS_BOT="chief",
                        ORCA_CLI_COMMAND=str(fake), PYTHONDONTWRITEBYTECODE="1")

    def run_hook(self, stdin):
        done = subprocess.run([sys.executable, str(HOOK)], input=stdin, env=self.env,
                              cwd=str(self.root), capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def payload(self):
        return json.dumps({"tool_name": "Bash", "cwd": str(self.root),
                           "tool_input": {"command": SEND}})

    def test_deny_json(self):
        out = json.loads(self.run_hook(self.payload()))["hookSpecificOutput"]
        self.assertEqual((out["hookEventName"], out["permissionDecision"]),
                         ("PreToolUse", "deny"))
        self.assertIn("item 7: title 7", out["permissionDecisionReason"])

    def test_unreadable_input_is_refused(self):
        out = json.loads(self.run_hook("not json"))["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")

    def test_fail_open(self):
        self.env["ORCA_CLI_COMMAND"] = str(self.root / "missing")
        self.assertEqual(self.run_hook(self.payload()), "")


if __name__ == "__main__":
    unittest.main()
