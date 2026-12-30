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

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "hooks" / "needs-you-atomicity-guard.py"
sys.path[:0] = [str(ROOT / "hooks"), str(ROOT / "agy")]

spec = importlib.util.spec_from_file_location("needs_you_atomicity_guard", HOOK)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

import handrail_config  # noqa: E402
import pre_dispatch  # noqa: E402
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

    def test_blocks_multiple_asks(self):
        for cmd in (
            "orca bot item set 7 --status needs-you --ask 'Q1?' --option A --ask 'Q2?' --option B",
            "orca bot item set 7 --status=needs-you --ask='First?' --ask='Second?'",
            "bash skills/needs-you/ask.sh 7 --status needs-you --ask 'One?' --ask 'Two?'",
        ):
            self.assertIn("at most one --ask", self.eval_cmd(cmd) or "", cmd)

    def test_blocks_multiple_question_marks(self):
        for cmd in (
            "orca bot item set 7 --status needs-you --ask 'Keep A? Or switch to B?'",
            "orca bot item set 7 --status needs-you --ask '\u9009A\u5417\uff1f\u8fd8\u662fB\uff1f'",
        ):
            self.assertIn("multiple questions", self.eval_cmd(cmd) or "", cmd)

    def test_blocks_numbered_and_tagged_bundling(self):
        bundled_asks = (
            "1) \u9009A 2) \u9009B\uff1f",
            "1\u3001\u5f00\u53c9 2\u3001\u889c\u5b50\uff1f",
            "(1) \u989c\u8272 (2) \u5c3a\u7801\uff1f",
            "\uff081\uff09A \uff082\uff09B\uff1f",
            "\u2460 \u65b9\u6848A \u2461 \u65b9\u6848B\uff1f",
            "\u7b2c\u4e00\u9879\u9009A\uff0c\u7b2c\u4e8c\u9879\u9009B\uff1f",
            "\u95ee\u98981: A \u95ee\u98982: B\uff1f",
            "\u3010\u989c\u8272\u3011\u9ed1 \u3010\u957f\u5ea6\u3011\u77ed\uff1f",
            "Choose:\n- A\n- B",
            "1. First\n2. Second?",
        )
        for ask in bundled_asks:
            cmd = f"orca bot item set 7 --status needs-you --ask {shlex.quote(ask)}"
            self.assertIsNotNone(self.eval_cmd(cmd), ask)

    def test_blocks_multi_decision_bundlers(self):
        for phrase in (
            "\u8fd9\u4e24\u9879\u4e00\u5e76\u5b9a\u4e0b\u5417\uff1f",
            "\u987a\u4fbf\u786e\u8ba4\u4e0b\u4e00\u6b65\uff1f",
            "\u8fd9 2 \u4e2a\u95ee\u9898\u600e\u4e48\u9009\uff1f",
            "\u5206\u522b\u9009\u4e00\u4e0b\uff1f",
            "Answer both questions?",
        ):
            cmd = f"orca bot item set 7 --status needs-you --ask {shlex.quote(phrase)}"
            self.assertIn("multi-decision bundler", self.eval_cmd(cmd) or "", phrase)

    def test_omitted_ask_checks_comment_and_comment_file(self):
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment 'First? Second?'"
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
        self.assertIsNotNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment-file - <<'EOF'\nQ1?\nQ2?\nEOF"
        ))
        self.assertIsNotNone(self.eval_cmd(
            "cat <<'EOF' | orca bot item set 7 --status needs-you --comment-file -\nQ1?\nQ2?\nEOF"
        ))
        self.assertIsNone(self.eval_cmd(
            "orca bot item set 7 --status needs-you --comment-file - <<'EOF'\nContext only.\nEOF"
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
        good_asks = (
            "\u3010\u8863\u6a71\u6bd4\u4f8b 2/6\u3011\u82cf\u76c8\u5149\u817f\u548c\u9ed1\u4e1d\u5360\u6bd4\u600e\u4e48\u5b9a\uff1f",
            "Keep 1-2 sentences or 1 \u81f3 3 \u573a?",
            "\u8fd9\u4e24\u4e2a\u65b9\u6848\u9009\u54ea\u4e2a\uff1f",
            "\u7b2c15\u7ae0\u5148\u5199\u8fd8\u662f\u5148\u6539\u7b2c1\u30012\u7ae0\uff1f",
            "\u7528\u65b9\u6848A\u8fd8\u662fB\uff08\u4f8b\u5982\uff1a1\u3001\u9ed1\u4e1d\uff1b2\u3001\u5149\u817f\uff09\uff1f",
            "See https://example.com/a?x=1&y=2 and `?` in code: merge v1.2 (2026)?",
            "Which option (e.g. 'A?' or 'B?') should we pick?",
        )
        for ask in good_asks:
            cmd = f"orca bot item set 7 --status needs-you --ask {shlex.quote(ask)}"
            self.assertIsNone(self.eval_cmd(cmd), ask)

    def test_non_needs_you_and_help_pass(self):
        for cmd in (
            "orca bot item set 7 --status waiting --ask 'Q1?' --ask 'Q2?'",
            "orca bot item set 7 --status in-progress --comment 'A? B?'",
            "orca bot item set --help --status needs-you --ask 'Q1?' --ask 'Q2?'",
            "echo 'orca bot item set 7 --status needs-you --ask A --ask B'",
        ):
            self.assertIsNone(self.eval_cmd(cmd), cmd)

    def test_wrappers_and_subshells(self):
        for cmd in (
            "env FOO=1 orca --json bot item set 7 --status needs-you --ask 'A?' --ask 'B?'",
            "bash -c 'orca bot item set 7 --status needs-you --ask A --ask B'",
            "(orca bot item set 7 --status=needs-you --ask 'A?' --ask 'B?')",
            '"${ORCA_CLI_COMMAND:-orca}" bot item set 7 --status needs-you --ask A --ask B',
            "bash /x/skills/needs-you/ask.sh 7 --status needs-you --ask A --ask B",
        ):
            self.assertIsNotNone(self.eval_cmd(cmd), cmd)

        sub = self.cwd / "sub"
        sub.mkdir()
        (sub / "body.txt").write_text("Q1?\nQ2?\n", encoding="utf-8")
        self.assertIsNotNone(self.eval_cmd(
            "cd sub && orca bot item set 7 --status needs-you --comment-file body.txt"
        ))

    def test_windows_powershell_and_cli_fail_closed(self):
        for cmd in (
            "& 'C:\\Program Files\\Orca\\orca.exe' bot item set 7 --status needs-you --ask 'A?' --ask 'B?'",
            "ORCA.CMD bot item set 7 --status needs-you --ask @'\nQ1?\nQ2?\n'@",
        ):
            done = run_cli(
                {"tool_name": "PowerShell", "cwd": str(self.cwd), "tool_input": {"command": cmd}},
                env={"YW_HOOK_WINDOWS": "1"},
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            out = json.loads(done.stdout)
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny", cmd)

        bad = run_cli(b"{not json")
        self.assertEqual(bad.returncode, 0)
        self.assertEqual(json.loads(bad.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_config_ratchet(self):
        repo_cfg = self.cwd / ".handrail.toml"
        repo_cfg.write_text("[rules]\nneeds_you_atomicity_guard = false\n", encoding="utf-8")
        cmd = "orca bot item set 7 --status needs-you --ask A --ask B"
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
            self.assertEqual(found[0].get("onFailure"), "block")
        self.assertIs(handrail_config.DEFAULTS.get("needs_you_atomicity_guard"), True)
        self.assertIn("needs-you-atomicity-guard.py", pre_dispatch.IN_PROCESS_GUARDS)
        self.assertIn("needs-you-atomicity-guard.py", sync_global.PORTABLE_CLAUDE_HOOKS)
        self.assertIs(sync_global.CORE_BOT_HANDRAIL_RULES.get("needs_you_atomicity_guard"), True)


if __name__ == "__main__":
    unittest.main()
