#!/usr/bin/env python3
"""Self-test for agy/hook.py _agents_md_warning (empty, unreadable, and existing cases)."""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[2]


def _load_agy_hook():
    spec = importlib.util.spec_from_file_location("agy_hook_agents_md_test", ROOT / "agy" / "hook.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


AGY_HOOK = _load_agy_hook()


class AgentsMdWarningTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="agy-agents-md-")
        self.repo = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_empty_agents_md_warns_with_copy_fix(self):
        (self.repo / "CLAUDE.md").write_text("# Repo rules\n", encoding="utf-8")
        agents = self.repo / "AGENTS.md"
        agents.write_text("", encoding="utf-8")

        warning = AGY_HOOK._agents_md_warning(self.repo)
        self.assertIsNotNone(warning)
        self.assertTrue(warning.startswith("[yw-harness] WARNING:"), warning)
        self.assertIn(f"{agents} is empty", warning)
        self.assertIn("cp CLAUDE.md AGENTS.md", warning)
        self.assertIn(f"Until then, read {self.repo / 'CLAUDE.md'} and follow it.", warning)

    def test_whitespace_only_agents_md_warns_with_copy_fix(self):
        (self.repo / ".git").mkdir()
        agents = self.repo / "AGENTS.md"
        agents.write_text("  \t\r\n  \n", encoding="utf-8")

        warning = AGY_HOOK._agents_md_warning(self.repo)
        self.assertIsNotNone(warning)
        self.assertTrue(warning.startswith("[yw-harness] WARNING:"), warning)
        self.assertIn(f"{agents} is empty", warning)
        self.assertIn("cp CLAUDE.md AGENTS.md", warning)
        self.assertIn(f"Write the repo rules in {self.repo / 'CLAUDE.md'} first.", warning)

    def test_unreadable_agents_md_warns_on_oserror(self):
        (self.repo / "CLAUDE.md").write_text("# Repo rules\n", encoding="utf-8")
        agents = self.repo / "AGENTS.md"
        agents.write_text("# Valid rules\n", encoding="utf-8")

        for exc in (OSError("i/o error"), PermissionError("permission denied")):
            with self.subTest(exc=type(exc).__name__):
                with mock.patch.object(Path, "read_text", side_effect=exc):
                    warning = AGY_HOOK._agents_md_warning(self.repo)
                self.assertIsNotNone(warning)
                self.assertTrue(warning.startswith("[yw-harness] WARNING:"), warning)
                self.assertIn(f"{agents} could not be read (fix its permissions first)", warning)
                self.assertIn("cp CLAUDE.md AGENTS.md", warning)

    def test_unreadable_agents_md_without_claude_md_warns(self):
        (self.repo / ".git").mkdir()
        agents = self.repo / "AGENTS.md"
        agents.write_text("# Valid rules\n", encoding="utf-8")

        with mock.patch.object(Path, "read_text", side_effect=OSError("unreadable")):
            warning = AGY_HOOK._agents_md_warning(self.repo)
        self.assertIsNotNone(warning)
        self.assertTrue(warning.startswith("[yw-harness] WARNING:"), warning)
        self.assertIn(f"{agents} could not be read (fix its permissions first)", warning)
        self.assertIn(f"Write the repo rules in {self.repo / 'CLAUDE.md'} first.", warning)

    def test_existing_cases_preserved(self):
        # Non-repo folder with no CLAUDE.md stays quiet.
        self.assertIsNone(AGY_HOOK._agents_md_warning(self.repo))

        (self.repo / "CLAUDE.md").write_text("# Repo rules\n", encoding="utf-8")
        agents = self.repo / "AGENTS.md"

        # Missing AGENTS.md warns.
        missing = AGY_HOOK._agents_md_warning(self.repo)
        self.assertIn(f"the repo at {self.repo} has no AGENTS.md", missing)
        self.assertIn("cp CLAUDE.md AGENTS.md", missing)

        # File-path-only AGENTS.md warns.
        for stub in ("CLAUDE.md", "@CLAUDE.md\n", "../shared/rules\n"):
            agents.write_text(stub, encoding="utf-8")
            got = AGY_HOOK._agents_md_warning(self.repo)
            self.assertIsNotNone(got)
            self.assertIn("holds only a file path", got)

        # Real rules stay quiet.
        agents.write_text("# Repo rules\nFollow these.\n", encoding="utf-8")
        self.assertIsNone(AGY_HOOK._agents_md_warning(self.repo))

        # Symlink warns with rm-first command.
        agents.unlink()
        agents.symlink_to("CLAUDE.md")
        linked = AGY_HOOK._agents_md_warning(self.repo)
        self.assertIn("is a symlink", linked)
        self.assertIn("rm AGENTS.md && cp CLAUDE.md AGENTS.md", linked)


if __name__ == "__main__":
    unittest.main()
