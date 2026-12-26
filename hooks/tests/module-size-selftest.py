#!/usr/bin/env python3
"""Self-test for hooks/module_size_lib.py and hooks/module-size.py."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TESTS_DIR = Path(__file__).resolve().parent
HOOKS_DIR = TESTS_DIR.parent
HOOK = str(HOOKS_DIR / "module-size.py")
sys.path.insert(0, str(HOOKS_DIR))
import module_size_lib  # noqa: E402


NOTICE = """File size: `{path}` has {n} lines. The warning starts above 350 lines. The limit is 400 lines.
The change is saved. Do not undo it.
If your task creates this file or changes the structure of this code, split the file by responsibility.
If it does not, keep your change as you wrote it and continue. Name the file and its line count in your report.
If the file had more than 400 lines before your change, add this line to the pull request text: `size-exemption: {path} | <reason>`. Only the reviewer can accept it.
Do not join lines. Do not remove comments or blank lines. Do not write the file in another form."""


def _lines(n, prefix="x"):
    return "\n".join(f"{prefix}_{i} = {i}" for i in range(n)) + "\n"


def _init_repo(path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)


def _run_hook(payload, cwd, home):
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(
        [sys.executable, HOOK],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=str(cwd),
        env=env,
    )


class ModuleSizeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        _init_repo(self.repo)

    def tearDown(self):
        self.tmp.cleanup()

    def _after_save(self, name, lines, tool="Write"):
        path = self.repo / name
        path.write_text(_lines(lines), encoding="utf-8")
        return self._post(path, tool)

    def _post(self, path, tool="Write", event="PostToolUse"):
        done = _run_hook({
            "hook_event_name": event, "tool_name": tool, "cwd": str(self.repo),
            "tool_input": {"file_path": str(path)},
        }, self.repo, self.home)
        self.assertEqual(done.returncode, 0, done.stderr)
        if not done.stdout.strip():
            return None
        out = json.loads(done.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PostToolUse")
        return out["additionalContext"]

    def test_saved_file_of_401_lines_gets_the_fixed_text(self):
        self.assertEqual(self._after_save("b.py", 401), NOTICE.format(path="b.py", n=401))

    def test_saved_file_above_and_at_the_split_trigger(self):
        self.assertEqual(self._after_save("warn.py", 360), NOTICE.format(path="warn.py", n=360))
        self.assertIsNone(self._after_save("ok.py", 350))

    def test_each_edit_tool_gets_the_notice(self):
        for tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
            with self.subTest(tool=tool):
                self.assertIsNotNone(self._after_save("a.py", 401, tool))

    def test_legacy_exempt_file_gets_the_notice(self):
        (self.repo / ".handrail.toml").write_text(
            '[module_size]\nlegacy_exempt = ["legacy.py"]\n', encoding="utf-8"
        )
        self.assertEqual(self._after_save("legacy.py", 450), NOTICE.format(path="legacy.py", n=450))

    def test_no_output_before_a_save_for_a_missing_file_or_for_text(self):
        long = self.repo / "long.py"
        long.write_text(_lines(401), encoding="utf-8")
        self.assertIsNone(self._post(long, event="PreToolUse"))
        self.assertIsNone(self._post(self.repo / "absent.py"))
        self.assertIsNone(self._after_save("notes.md", 500))

    def test_hooks_json_lists_the_script_after_the_save_only(self):
        wiring = json.loads((HOOKS_DIR / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        listed = [(event, group.get("matcher")) for event, groups in wiring.items()
                  for group in groups for hook in group["hooks"] if "module-size.py" in hook["command"]]
        self.assertEqual(listed, [("PostToolUse", "Write|Edit|MultiEdit|NotebookEdit")])

    def test_claude_md_agents_md_comments_and_clamp(self):
        # Unclosed HTML comment ignored; real limit parsed; N <= 50 safely clamped
        (self.repo / "CLAUDE.md").write_text(
            "<!-- Module size limit: 999 lines -->\n"
            "Module size limit: 40 lines\n"
            "<!-- unclosed comment Module size limit: 10 lines\n",
            encoding="utf-8",
        )
        cfg = module_size_lib.load_module_size_config(self.repo)
        self.assertEqual(cfg.hard_ceiling, 40)
        self.assertGreater(cfg.split_trigger, 0)
        self.assertLessEqual(cfg.split_trigger, 40)

        # Conflicting CLAUDE.md vs AGENTS.md fails closed
        (self.repo / "AGENTS.md").write_text("Module size limit: 200 lines\n", encoding="utf-8")
        with self.assertRaises(module_size_lib.ModuleSizeConfigError):
            module_size_lib.load_module_size_config(self.repo)
        self.assertIn("conflicting", self._after_save("a.py", 1).lower())

    def test_mistyped_handrail_fallback_non_code_and_off_switch(self):
        (self.repo / ".handrail.toml").write_text(
            '[module_size]\nsplit_trigger = "bad"\nhard_ceiling = true\nlegacy_exempt = "nope"\n',
            encoding="utf-8",
        )
        cfg = module_size_lib.load_module_size_config(self.repo)
        self.assertEqual(cfg.hard_ceiling, 400)
        self.assertEqual(cfg.split_trigger, 350)
        self.assertEqual(cfg.legacy_exempt, ())

        # Repo [rules] module_size = false cannot disarm (ratchet); user ~/.handrail.toml can
        (self.repo / ".handrail.toml").write_text("[rules]\nmodule_size = false\n", encoding="utf-8")
        self.assertIsNotNone(self._after_save("big.py", 450))

        (self.home / ".handrail.toml").write_text("[rules]\nmodule_size = false\n", encoding="utf-8")
        self.assertIsNone(self._after_save("big.py", 450))

    def test_ci_checker_suite(self):
        for name in ("test_check_module_size.py", "test_check_module_size_base.py"):
            with self.subTest(script=name):
                ci_test = HOOKS_DIR.parent / "tools" / name
                res = subprocess.run([sys.executable, str(ci_test)], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stdout + "\n" + res.stderr)


if __name__ == "__main__":
    unittest.main()
