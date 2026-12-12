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

    def test_write_new_under_warn_and_block(self):
        r_ok = _run_hook({
            "tool_name": "Write", "cwd": str(self.repo),
            "tool_input": {"file_path": str(self.repo / "ok.py"), "content": _lines(100)},
        }, self.repo, self.home)
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        self.assertEqual(r_ok.stdout.strip(), "")

        r_warn = _run_hook({
            "tool_name": "Write", "cwd": str(self.repo),
            "tool_input": {"file_path": str(self.repo / "warn.py"), "content": _lines(360)},
        }, self.repo, self.home)
        self.assertEqual(r_warn.returncode, 0, r_warn.stderr)
        msg = json.loads(r_warn.stdout)["systemMessage"]
        self.assertIn("360 lines", msg)

        r_blk = _run_hook({
            "tool_name": "Write", "cwd": str(self.repo),
            "tool_input": {"file_path": str(self.repo / "big.py"), "content": _lines(401)},
        }, self.repo, self.home)
        self.assertEqual(r_blk.returncode, 2)
        self.assertIn("big.py", r_blk.stderr)
        self.assertIn("401 lines", r_blk.stderr)
        self.assertIn("400", r_blk.stderr)

    def test_write_append_simulation(self):
        target = self.repo / "app.py"
        target.write_text(_lines(390), encoding="utf-8")
        r_ok = _run_hook({
            "tool_name": "Write", "cwd": str(self.repo),
            "tool_input": {"file_path": str(target), "content": _lines(10, "y"), "append": True},
        }, self.repo, self.home)
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)

        r_blk = _run_hook({
            "tool_name": "Write", "cwd": str(self.repo),
            "tool_input": {"file_path": str(target), "content": _lines(20, "y"), "append": True},
        }, self.repo, self.home)
        self.assertEqual(r_blk.returncode, 2)
        self.assertIn("410", r_blk.stderr)

    def test_edit_single_replace_all_and_batch_edits(self):
        target = self.repo / "mod.py"
        base = "MARKER\n" * 3 + _lines(397)
        target.write_text(base, encoding="utf-8")  # 400 lines

        # Single replace_all=False expands 1 MARKER by +1 line -> 401 lines -> blocked
        r_one = _run_hook({
            "tool_name": "Edit", "cwd": str(self.repo),
            "tool_input": {"file_path": str(target), "old_string": "MARKER", "new_string": "A\nB", "replace_all": False},
        }, self.repo, self.home)
        self.assertEqual(r_one.returncode, 2)

        # Single replace_all=True expands all 3 MARKERs -> 403 lines -> blocked
        target.write_text("MARKER\n" * 3 + _lines(395), encoding="utf-8")  # 398 lines
        r_pass_one = _run_hook({
            "tool_name": "Edit", "cwd": str(self.repo),
            "tool_input": {"file_path": str(target), "old_string": "MARKER", "new_string": "A\nB", "replace_all": False},
        }, self.repo, self.home)
        self.assertEqual(r_pass_one.returncode, 0)  # 399 <= 400
        r_blk_all = _run_hook({
            "tool_name": "Edit", "cwd": str(self.repo),
            "tool_input": {"file_path": str(target), "old_string": "MARKER", "new_string": "A\nB", "replace_all": True},
        }, self.repo, self.home)
        self.assertEqual(r_blk_all.returncode, 2)  # 401 > 400

        # Batch tool_input["edits"] preferred over top-level old/new
        target.write_text("FIRST\nSECOND\n" + _lines(410), encoding="utf-8")  # 412 lines (non-exempt)
        r_shrink = _run_hook({
            "tool_name": "Edit", "cwd": str(self.repo),
            "tool_input": {
                "file_path": str(target),
                "old_string": "IGNORED",
                "new_string": "IGNORED\nIGNORED\nIGNORED",
                "edits": [
                    {"old_string": "FIRST\nSECOND\n", "new_string": "ONE\n", "replace_all": True},
                    {"old_string": "x_0 = 0\nx_1 = 1\n", "new_string": "x_0 = 0\n", "replace_all": False},
                ],
            },
        }, self.repo, self.home)
        self.assertEqual(r_shrink.returncode, 0, r_shrink.stderr)

    def test_skip_empty_old_string_and_missing_file_for_run_workflow(self):
        existing = self.repo / "workflow_script.py"
        existing.write_text(_lines(450), encoding="utf-8")
        r_empty_old = _run_hook({
            "tool_name": "Edit", "cwd": str(self.repo),
            "tool_input": {"file_path": str(existing), "old_string": "", "new_string": "print(1)"},
        }, self.repo, self.home)
        self.assertEqual(r_empty_old.returncode, 0)

        r_missing = _run_hook({
            "tool_name": "Edit", "cwd": str(self.repo),
            "tool_input": {"file_path": str(self.repo / "absent.py"), "old_string": "a", "new_string": "b"},
        }, self.repo, self.home)
        self.assertEqual(r_missing.returncode, 0)

    def test_legacy_exempt_vs_non_exempt_matrix(self):
        (self.repo / ".handrail.toml").write_text(
            '[module_size]\nlegacy_exempt = ["legacy.py"]\n', encoding="utf-8"
        )
        legacy = self.repo / "legacy.py"
        legacy.write_text(_lines(450), encoding="utf-8")
        non_ex = self.repo / "normal.py"
        non_ex.write_text(_lines(450), encoding="utf-8")

        # legacy_exempt: neutral allowed, shrink allowed, growth blocked
        self.assertEqual(_run_hook({
            "tool_name": "Edit", "cwd": str(self.repo),
            "tool_input": {"file_path": str(legacy), "old_string": "x_0 = 0", "new_string": "x_0 = 99"},
        }, self.repo, self.home).returncode, 0)
        self.assertEqual(_run_hook({
            "tool_name": "Edit", "cwd": str(self.repo),
            "tool_input": {"file_path": str(legacy), "old_string": "x_0 = 0\nx_1 = 1\n", "new_string": "x_0 = 0\n"},
        }, self.repo, self.home).returncode, 0)
        self.assertEqual(_run_hook({
            "tool_name": "Edit", "cwd": str(self.repo),
            "tool_input": {"file_path": str(legacy), "old_string": "x_0 = 0", "new_string": "x_0 = 0\nx_new = 1"},
        }, self.repo, self.home).returncode, 2)

        # non-exempt oversized: neutral blocked, shrink allowed, growth blocked
        self.assertEqual(_run_hook({
            "tool_name": "Edit", "cwd": str(self.repo),
            "tool_input": {"file_path": str(non_ex), "old_string": "x_0 = 0", "new_string": "x_0 = 99"},
        }, self.repo, self.home).returncode, 2)
        self.assertEqual(_run_hook({
            "tool_name": "Edit", "cwd": str(self.repo),
            "tool_input": {"file_path": str(non_ex), "old_string": "x_0 = 0\nx_1 = 1\n", "new_string": "x_0 = 0\n"},
        }, self.repo, self.home).returncode, 0)

        # Below ceiling is ALWAYS allowed regardless of legacy_exempt
        legacy.write_text(_lines(300), encoding="utf-8")
        self.assertEqual(_run_hook({
            "tool_name": "Edit", "cwd": str(self.repo),
            "tool_input": {"file_path": str(legacy), "old_string": "x_0 = 0", "new_string": "x_0 = 0\nx_new = 1"},
        }, self.repo, self.home).returncode, 0)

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
        r_conf = _run_hook({
            "tool_name": "Write", "cwd": str(self.repo),
            "tool_input": {"file_path": str(self.repo / "a.py"), "content": "x = 1\n"},
        }, self.repo, self.home)
        self.assertEqual(r_conf.returncode, 2)
        self.assertIn("conflicting", r_conf.stderr.lower())

    def test_mistyped_handrail_fallback_non_code_and_off_switch(self):
        (self.repo / ".handrail.toml").write_text(
            '[module_size]\nsplit_trigger = "bad"\nhard_ceiling = true\nlegacy_exempt = "nope"\n',
            encoding="utf-8",
        )
        cfg = module_size_lib.load_module_size_config(self.repo)
        self.assertEqual(cfg.hard_ceiling, 400)
        self.assertEqual(cfg.split_trigger, 350)
        self.assertEqual(cfg.legacy_exempt, ())

        # Non-code file ignored even at 500 lines
        r_md = _run_hook({
            "tool_name": "Write", "cwd": str(self.repo),
            "tool_input": {"file_path": str(self.repo / "notes.md"), "content": _lines(500)},
        }, self.repo, self.home)
        self.assertEqual(r_md.returncode, 0)

        # Repo [rules] module_size = false cannot disarm (ratchet); user ~/.handrail.toml can
        (self.repo / ".handrail.toml").write_text("[rules]\nmodule_size = false\n", encoding="utf-8")
        self.assertEqual(_run_hook({
            "tool_name": "Write", "cwd": str(self.repo),
            "tool_input": {"file_path": str(self.repo / "big.py"), "content": _lines(450)},
        }, self.repo, self.home).returncode, 2)

        (self.home / ".handrail.toml").write_text("[rules]\nmodule_size = false\n", encoding="utf-8")
        self.assertEqual(_run_hook({
            "tool_name": "Write", "cwd": str(self.repo),
            "tool_input": {"file_path": str(self.repo / "big.py"), "content": _lines(450)},
        }, self.repo, self.home).returncode, 0)

    def test_ci_checker_suite(self):
        ci_test = HOOKS_DIR.parent / "tools" / "test_check_module_size.py"
        res = subprocess.run([sys.executable, str(ci_test)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stdout + "\n" + res.stderr)


if __name__ == "__main__":
    unittest.main()
