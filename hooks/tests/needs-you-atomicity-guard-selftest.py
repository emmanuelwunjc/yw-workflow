#!/usr/bin/env python3
"""Self-test for hooks/needs-you-atomicity-guard.py. Offline, Python 3.9+ stdlib."""
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "hooks" / "needs-you-atomicity-guard.py"
sys.path[:0] = [str(ROOT / "hooks"), str(ROOT / "agy"), str(ROOT / "orca" / "loop"), str(ROOT / "tools")]

spec = importlib.util.spec_from_file_location("needs_you_atomicity_guard", HOOK)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

import handrail_config  # noqa: E402
import hook_io  # noqa: E402
import needs_you_atomicity_cases as cases  # noqa: E402
import pre_dispatch  # noqa: E402
import quota_watchdog_failover  # noqa: E402
import sync_global  # noqa: E402

REAL_GIT_ROOT = guard.handrail_config._git_root
ENV = ("HOME", "USERPROFILE", "YW_HOOK_WINDOWS", "ORCA_CLI_COMMAND", "TEMP")


def run_cli(payload, env=None, cwd=None):
    merged = dict(os.environ)
    if env:
        merged.update(env)
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8"),
        capture_output=True,
        env=merged,
        cwd=str(cwd) if cwd else None,
        timeout=30,
    )


class AtomicityGuardTests(unittest.TestCase):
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
        self.cwd = self.root / "work"
        self.cwd.mkdir()

    @staticmethod
    def _restore(saved):
        guard.handrail_config._git_root = REAL_GIT_ROOT
        for key, value in saved.items():
            os.environ.pop(key, None)
            if value is not None:
                os.environ[key] = value

    def eval_cmd(self, command, tool_name="Bash", cwd=None):
        payload = {
            "tool_name": tool_name,
            "cwd": str(cwd or self.cwd),
            "tool_input": {"command": command},
        }
        return guard.evaluate(payload, cwd=str(cwd or self.cwd))

    def test_allows_multiple_separate_asks(self):
        for cmd in (
            "orca bot item set 7 --status needs-you --ask 'Keep option A?' --option Yes --option No "
            "--ask 'Deploy today?' --option Now --option Later",
            "orca bot item set 7 --status=needs_you --ask='First choice?' --ask='Second choice?'",
            "bash skills/needs-you/ask.sh 7 --status needs-you --ask 'One?' --ask 'Two?'",
            "orca bot item set 7 --ask 'Re-send one question?' --option A --option B",
        ):
            self.assertIsNone(self.eval_cmd(cmd), cmd)

    def test_blocks_multiple_question_marks(self):
        for cmd in (
            "orca bot item set 7 --status needs-you --ask 'Keep A? Or switch to B?'",
            "orca bot item set 7 --status needs_you --ask 'Keep A? Or switch to B?'",
            "orca bot item set 7 --ask 'Keep A? Or switch to B?'",
            "orca bot item set 7 --status needs-you --ask 'Pick A\uff1f Pick B\uff1f'",
            "orca bot item set 7 --status needs-you --ask '\u9009A\u5417\uff1f\u8fd8\u662fB\uff1f'",
            "orca bot item set 7 --status needs-you --ask 'First?' --ask 'Second? Third?'",
        ):
            self.assertIn("multiple questions", self.eval_cmd(cmd) or "", cmd)

    def test_blocks_numbered_and_tagged_bundling(self):
        for ask in cases.BUNDLED_ASKS:
            cmd = f"orca bot item set 7 --status needs-you --ask {shlex.quote(ask)}"
            self.assertIsNotNone(self.eval_cmd(cmd), ask)

    def test_blocks_multi_decision_bundlers(self):
        for phrase in cases.BUNDLER_PHRASES:
            cmd = f"orca bot item set 7 --status needs-you --ask {shlex.quote(phrase)}"
            self.assertIn("multi-decision bundler", self.eval_cmd(cmd) or "", phrase)

    def test_rule_refusal_and_near_miss_pairs(self):
        for bad, good in cases.RULE_PAIRS:
            self.assertIsNotNone(
                self.eval_cmd(f"orca bot item set 7 --status needs-you --ask {shlex.quote(bad)}"),
                bad,
            )
            self.assertIsNone(
                self.eval_cmd(f"orca bot item set 7 --status needs-you --ask {shlex.quote(good)}"),
                good,
            )

    def test_repeated_flags_all_checked(self):
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --ask 'First? Second?' --ask 'Valid?'"
        ))
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment 'Also deploy?' --comment 'Context.' --ask 'Ship today?'"
        ))

    def test_comment_and_comment_file_rules(self):
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment 'First? Second?'"
        ))
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment 'Also run cleanup?' --ask 'Ship today?'"
        ))
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment 'Also run cleanup?' --ask 'Choose option A'"
        ))
        self.assertIsNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment 'Context only.' --ask 'Choose option A'"
        ))
        self.assertIsNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment 'Log said \"Why?\" yesterday.' --ask 'Ship today?'"
        ))
        self.assertIsNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment \"Log said 'Why?' yesterday.\" --ask 'Ship today?'"
        ))
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment \"It's broken. Should we revert? That's all.\" "
            "--ask 'Ship today?'"
        ))
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment \"The owners' view? It's unclear.\" "
            "--ask 'Ship today?'"
        ))
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment \"The users' quota failed. Should we retry? "
            "Check the owners' settings.\" --ask 'Ship today?'"
        ))
        self.assertIsNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment \"The users' quota failed. "
            "Check the owners' settings.\" --ask 'Ship today?'"
        ))
        self.assertIsNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment \"It's broken. That's all.\" --ask 'Ship today?'"
        ))
        self.assertIsNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment '> Quoted question?\nContext.' --ask 'Ship today?'"
        ))
        self.assertIsNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment 'Only one question?'"
        ))
        self.assertIsNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment 'Context only.'"
        ))

        cfile = self.cwd / "c.txt"
        cfile.write_text("First?\nSecond?\n", encoding="utf-8")
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment-file c.txt"
        ))
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --ask '' --comment-file c.txt"
        ))
        cfile.write_text("Extra question?\n", encoding="utf-8")
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --ask 'Ship today?' --comment-file c.txt"
        ))
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --ask 'Choose option A' --comment-file c.txt"
        ))
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment-file - <<'EOF'\nQ1?\nQ2?\nEOF"
        ))
        self.assertIsNotNone(self.eval_cmd(
            "cat <<'EOF' | orca bot item set 7 --status needs-you --comment-file -\nQ1?\nQ2?\nEOF"
        ))
        self.assertIsNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment-file - <<'EOF'\nContext only.\nEOF"
        ))
        cfile.write_text("Old question?\n", encoding="utf-8")
        self.assertIsNone(self.eval_cmd(
            "echo 'Context.' > c.txt && orca bot item set 7 --status needs-you --ask 'Ship today?' --comment-file c.txt"
        ))
        self.assertIsNone(self.eval_cmd(
            "printf 'Q1?\\nQ2?\\n' | orca bot item set 7 --status needs-you --comment-file -"
        ))
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --ask 'Ship today?' --comment-file - < c.txt"
        ))
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment \"The '90s quota failed? Check the owners' settings.\" --ask 'Ship today?'"
        ))
        self.assertIsNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment \"The '90s quota passed. Check the owners' settings.\" --ask 'Ship today?'"
        ))

    def test_symlinked_comment_file(self):
        real = self.cwd / "real.txt"
        real.write_text("Extra question?\n", encoding="utf-8")
        link = self.cwd / "link.txt"
        try:
            link.symlink_to(real)
        except OSError:
            self.skipTest("this computer cannot create symlinks")
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --ask 'Ship today?' --comment-file link.txt"
        ))

    def test_allows_comment_lists_options_multi_and_watchdog_alerts(self):
        self.assertIsNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you "
            "--comment 'Tried:\n1. Path A failed\n2. Path B timed out\n- Bot 1\n- Bot 2' "
            "--ask 'Pick channels?' --option '1. Alpha' --option '2. Beta' --option 'Both?' --multi"
        ))
        for ask, options in cases.WATCHDOG_ASKS:
            cmd = (
                f"orca bot item set 501 --status needs-you --comment {shlex.quote(cases.ALERT_COMMENT)} "
                f"--ask {shlex.quote(ask)} --option {shlex.quote(options[0])} "
                f"--option {shlex.quote(options[1])} --recommended 1"
            )
            self.assertIsNone(self.eval_cmd(cmd), ask)

        with mock.patch.object(quota_watchdog_failover.yw_models, "bot_spec", return_value={}), \
                mock.patch.object(quota_watchdog_failover.yw_models, "format_short", return_value="antigravity/gemini-4"):
            err_comment = quota_watchdog_failover._format_alert_comment(
                {"alpha": ["Home Chat default (claude)"]},
                {},
                [{"path": "/work/a"}],
                [],
                False,
                2,
                "Unknown flag. Did you mean --quota? `hint`",
                [("/work/a", "worker", 1, "Switch failed? Retry later")],
                quota_scope="agy",
            )
        _, err_ask, err_opts = quota_watchdog_failover._alert_copy(["alpha"], True, quota_scope="agy")
        self.assertIsNone(guard.check_atomicity([err_ask], [err_comment]), err_comment)
        self.assertIsNone(self.eval_cmd(
            f"orca bot item set 501 --status needs-you --comment {shlex.quote(err_comment)} "
            f"--ask {shlex.quote(err_ask)} --option {shlex.quote(err_opts[0])} "
            f"--option {shlex.quote(err_opts[1])} --recommended 1"
        ))

    def test_windows_posix_paths_and_cd(self):
        saved_win = guard.hook_io.WINDOWS
        try:
            guard.hook_io.WINDOWS = True
            temp_dir = self.root / "temp"
            sub = temp_dir / "sub"
            sub.mkdir(parents=True)
            (temp_dir / "c.txt").write_text("Q1?\nQ2?\n", encoding="utf-8")
            (sub / "body.txt").write_text("Q1?\nQ2?\n", encoding="utf-8")
            os.environ["TEMP"] = str(temp_dir)
            self.assertIsNotNone(self.eval_cmd(
                "orca bot item set 7 --status needs-you --comment-file /tmp/c.txt"
            ))
            self.assertIsNotNone(self.eval_cmd(
                "cd /tmp/sub && orca bot item set 7 --status needs-you --comment-file body.txt"
            ))
            drive, tail = os.path.splitdrive(str(temp_dir / "c.txt"))
            if drive:
                posix_drive = "/" + drive[0].lower() + tail.replace("\\", "/")
                self.assertIsNotNone(self.eval_cmd(
                    f"orca bot item set 7 --status needs-you --comment-file {shlex.quote(posix_drive)}"
                ))
        finally:
            guard.hook_io.WINDOWS = saved_win

    def test_false_positive_exemptions(self):
        for ask in cases.GOOD_ASKS:
            cmd = f"orca bot item set 7 --status needs-you --ask {shlex.quote(ask)}"
            self.assertIsNone(self.eval_cmd(cmd), ask)

        for bad_paren in cases.BAD_PARENS:
            cmd = f"orca bot item set 7 --status needs-you --ask {shlex.quote(bad_paren)}"
            self.assertIsNotNone(self.eval_cmd(cmd), bad_paren)

    def test_non_needs_you_and_help_pass(self):
        for cmd in (
            "orca bot item set 7 --status waiting --ask 'Q1? Q2?'",
            "orca bot item set 7 --status in-progress --comment 'A? B?'",
            "orca bot item set --help --status needs-you --ask 'Q1? Q2?'",
            "echo 'orca bot item set 7 --status needs-you --ask \"Q1? Q2?\"'",
        ):
            self.assertIsNone(self.eval_cmd(cmd), cmd)

    def test_wrappers_and_subshells(self):
        for cmd in (
            "env FOO=1 orca --json bot item set 7 --status needs-you --ask 'A? B?'",
            "bash -c 'orca bot item set 7 --status needs-you --ask \"A? B?\"'",
            "(orca bot item set 7 --status=needs-you --ask 'A? B?')",
            '"${ORCA_CLI_COMMAND:-orca}" bot item set 7 --status needs-you --ask "A? B?"',
            "/usr/local/bin/orca bot item set 7 --status needs-you --ask 'A? B?'",
            "orca.exe bot item set 7 --status needs-you --ask 'A? B?'",
            "bash /x/skills/needs-you/ask.sh 7 --status needs-you --ask 'A? B?'",
            "out=$(orca bot item set 7 --status needs-you --ask 'Keep A? Or pick B?')",
            "res=$(orca bot item set 7 --status needs-you --ask 'Keep A? Or pick B?' --json) && echo $res",
            'out="$(orca bot item set 7 --status needs-you --ask \'Keep A? Or pick B?\')"',
            "while true; do orca bot item set 7 --status needs-you --ask 'A? B?'; done",
            "echo $((1 << 2)) && orca bot item set 7 --status needs-you --ask 'A? B?'",
        ):
            self.assertIsNotNone(self.eval_cmd(cmd), cmd)

        os.environ["ORCA_CLI_COMMAND"] = "/opt/bin/orca-custom"
        self.assertIsNotNone(self.eval_cmd(
            "orca-custom bot item set 7 --status needs-you --ask 'A? B?'"
        ))
        sub = self.cwd / "sub"
        sub.mkdir()
        (sub / "body.txt").write_text("Q1?\nQ2?\n", encoding="utf-8")
        self.assertIsNotNone(self.eval_cmd(
            "cd sub && orca bot item set 7 --status needs-you --comment-file body.txt"
        ))

    def test_unreadable_comment_file_and_fail_open(self):
        self.assertIsNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --ask 'Ship today?' --comment-file missing.txt"
        ))
        (self.home / ".handrail.toml").write_text("[rules\n", encoding="utf-8")
        self.assertIsNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --ask 'A? B?'"
        ))
        with mock.patch.object(guard, "evaluate", side_effect=RuntimeError("boom")):
            with mock.patch.object(guard.hook_io, "event_or_exit", return_value={"tool_name": "Bash"}):
                self.assertEqual(guard.main(), 0)

    def test_windows_powershell_and_cli_unreadable(self):
        for cmd in (
            "& 'C:\\Program Files\\Orca\\orca.exe' bot item set 7 --status needs-you --ask 'A? B?'",
            "ORCA.CMD bot item set 7 --status needs-you --ask @'\nQ1?\nQ2?\n'@",
            "$r = orca bot item set 7 --status needs-you --ask 'Keep A? Or pick B?'",
            "& $env:ORCA_CLI_COMMAND bot item set 7 --status needs-you --ask 'Keep A? Or pick B?'",
        ):
            done = run_cli(
                {"tool_name": "PowerShell", "cwd": str(self.cwd), "tool_input": {"command": cmd}},
                env={"YW_HOOK_WINDOWS": "1"},
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            out = json.loads(done.stdout)
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny", cmd)
            self.assertIsNotNone(self.eval_cmd(cmd, tool_name="PowerShell"), cmd)

        bad = run_cli(b"{not json")
        self.assertEqual(bad.returncode, 0)
        self.assertEqual(json.loads(bad.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_config_ratchet(self):
        repo_cfg = self.cwd / ".handrail.toml"
        repo_cfg.write_text("[rules]\nneeds_you_atomicity_guard = false\n", encoding="utf-8")
        cmd = "orca bot item set 7 --status needs-you --ask 'A? B?'"
        self.assertIsNotNone(self.eval_cmd(cmd))
        (self.home / ".handrail.toml").write_text(
            "[rules]\nneeds_you_atomicity_guard = false\n", encoding="utf-8"
        )
        self.assertIsNone(self.eval_cmd(cmd))

    def test_wiring(self):
        hooks_json = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        pre = hooks_json["hooks"]["PreToolUse"]
        for tool in ("Bash", "PowerShell"):
            found = [
                h for g in pre if g.get("matcher") == tool
                for h in g.get("hooks", [])
                if h.get("command", "").endswith("/needs-you-atomicity-guard.py")
            ]
            self.assertEqual(len(found), 1, tool)
            self.assertNotIn("onFailure", found[0], tool)
        self.assertNotIn("needs-you-atomicity-guard.py", hook_io.CHECKS)
        self.assertIs(handrail_config.DEFAULTS.get("needs_you_atomicity_guard"), True)
        self.assertIn("needs-you-atomicity-guard.py", pre_dispatch.IN_PROCESS_GUARDS)
        self.assertIn("needs-you-atomicity-guard.py", sync_global.PORTABLE_CLAUDE_HOOKS)
        self.assertIs(sync_global.CORE_BOT_HANDRAIL_RULES.get("needs_you_atomicity_guard"), True)


if __name__ == "__main__":
    unittest.main()
