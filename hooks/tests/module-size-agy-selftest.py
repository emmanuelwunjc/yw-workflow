#!/usr/bin/env python3
"""The file size notice in agy: `post` gives the Claude Code notice, `pre` refuses nothing."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HOOKS = ROOT / "hooks"
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "agy"))
from installed import COPIED  # noqa: E402


class FileSizeNoticeInAgy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.home, self.repo, adapter = self.root / "home", self.root / "repo", self.root / "adapter"
        for folder in (self.home, self.repo, adapter):
            folder.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        for name in COPIED:
            (adapter / name).write_bytes((ROOT / "agy" / name).read_bytes())
        (adapter / "paths.json").write_text(json.dumps({
            "hooks": str(HOOKS), "claude_hooks_dir": str(self.root / "none"), "english_only": None,
            "state": str(self.root / "state"), "sync_script": str(ROOT / "agy" / "sync.py"),
            "default_negation": False, "enable_ste_guard": False}), encoding="utf-8")
        self.adapter = adapter / "hook.py"

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, script, args, payload):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("AGY_", "ORCA_", "YW_"))}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home), PYTHONDONTWRITEBYTECODE="1")
        done = subprocess.run(
            [sys.executable, str(script), *args], input=json.dumps(payload).encode("utf-8"),
            capture_output=True, cwd=str(self.repo), env=env, timeout=60,
        )
        out, err = done.stdout.decode("utf-8"), done.stderr.decode("utf-8", errors="replace").replace("\r\n", "\n")
        self.assertEqual(done.returncode, 0, err)
        return out, err

    def saved(self, name, lines, newline="\n"):
        path = self.repo / name
        path.write_bytes((("x = 1" + newline) * lines).encode("utf-8"))
        return path

    def claude_notice(self, path):
        out, _ = self.run_script(HOOKS / "module-size.py", [], {
            "hook_event_name": "PostToolUse", "tool_name": "Write", "cwd": str(self.repo),
            "tool_input": {"file_path": str(path)}})
        return json.loads(out)["hookSpecificOutput"]["additionalContext"]

    def event(self, tool, args, **extra):
        return dict({"toolCall": {"name": tool, "args": dict(args, Cwd=str(self.repo))}}, **extra)

    def post(self, tool, args, **extra):
        out, err = self.run_script(self.adapter, ["post"], self.event(tool, args, **extra))
        return json.loads(out), err

    def test_each_edit_call_gets_the_claude_notice_after_its_result(self):
        path = self.saved("big.py", 401)
        notice = self.claude_notice(path)
        self.assertIn("`big.py` has 401 lines", notice)
        for tool in ("write_file", "write_to_file", "edit_file", "replace_file_content",
                     "multi_replace_file_content", "sed_file", "notebook_edit"):
            with self.subTest(tool=tool):
                answer, _ = self.post(tool, {"TargetFile": str(path)}, result="saved")
                self.assertEqual(answer, {"overwriteResult": "saved\n\n" + notice})

    def test_empty_result_gets_the_notice(self):
        path = self.saved("big.py", 401)
        answer, _ = self.post("write_file", {"Path": str(path)}, result="")
        self.assertEqual(answer, {"overwriteResult": "\n\n" + self.claude_notice(path)})

    def test_no_text_result_keeps_the_result_and_prints_the_notice(self):
        path = self.saved("big.py", 401)
        notice = self.claude_notice(path)
        for extra in ({}, {"result": None}, {"result": {"ok": True}}, {"result": ["saved"]}):
            with self.subTest(extra=extra):
                answer, err = self.post("write_file", {"Path": str(path)}, **extra)
                self.assertEqual(answer, {})
                self.assertIn(notice, err)

    def test_no_notice_for_a_short_file_a_failed_call_or_a_shell_call(self):
        short, long = self.saved("short.py", 350), self.saved("big.py", 401)
        for tool, args, extra in (
            ("write_file", {"Path": str(short)}, {}),
            ("write_file", {"Path": str(long)}, {"error": "failed"}),
            ("run_command", {"CommandLine": "echo ok"}, {}),
        ):
            with self.subTest(tool=tool, extra=extra):
                answer, err = self.post(tool, args, result="saved", **extra)
                self.assertEqual(answer, {})
                self.assertNotIn("File size", err)

    def test_crlf_file_gets_the_same_notice(self):
        path = self.saved("crlf.py", 401, newline="\r\n")
        answer, _ = self.post("replace_file_content", {
            "TargetFile": str(path), "TargetContent": "x = 0\r\n", "ReplacementContent": "x = 1\r\n",
        }, result="saved")
        self.assertEqual(answer, {"overwriteResult": "saved\n\n" + self.claude_notice(path)})

    def test_pre_does_not_refuse_a_long_write(self):
        out, err = self.run_script(self.adapter, ["pre"], self.event(
            "write_to_file", {"TargetFile": str(self.repo / "new.py"), "CodeContent": "x = 1\n" * 401}))
        self.assertEqual(out, "", err)


if __name__ == "__main__":
    unittest.main()
