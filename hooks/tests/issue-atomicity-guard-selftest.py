#!/usr/bin/env python3
"""Offline self-test for issue atomicity guard in issue-template-guard.py."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

TESTS_DIR = Path(__file__).resolve().parent
HOOKS_DIR = TESTS_DIR.parent
REPO_ROOT = HOOKS_DIR.parent
HOOK = str(HOOKS_DIR / "issue-template-guard.py")
sys.path.insert(0, str(HOOKS_DIR))
sys.path.insert(0, str(REPO_ROOT / "agy"))


def run_hook(command, cwd, env_extra=None):
    env = dict(os.environ, YW_ISSUE_TEMPLATE_NO_REMOTE="1", PYTHONDONTWRITEBYTECODE="1")
    if env_extra:
        env.update(env_extra)
    payload = json.dumps({"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}})
    return subprocess.run(
        [sys.executable, HOOK], input=payload, capture_output=True, text=True, env=env, cwd=str(cwd),
    )


def init_repo(path, origin="git@github.com:acme/demo.git"):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "remote", "add", "origin", origin], check=True)


def make_body(files_block="", extra="", eli5="Plain summary for this issue."):
    parts = [f"## ELI5\n{eli5}"]
    if files_block:
        parts.append(files_block)
    if extra:
        parts.append(extra)
    return "\n\n".join(parts)


class IssueAtomicityGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        init_repo(self.repo)
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = {"HOME": str(self.home), "USERPROFILE": str(self.home)}

    def tearDown(self):
        self.tmp.cleanup()

    def _run_body(self, body, title="Feat", labels=""):
        bfile = self.repo / "body.md"
        bfile.write_text(body, encoding="utf-8")
        lflag = f'-l "{labels}" ' if labels else ""
        return run_hook(f'gh issue create -t "{title}" {lflag}-F body.md', self.repo, self.env)

    def test_four_files_allowed_and_five_blocked(self):
        four = make_body("### Files\n- src/a.py\n- src/b.py\n- src/c.ts\n- src/d.go\n")
        r = self._run_body(four)
        self.assertEqual(r.returncode, 0, r.stderr)

        five = make_body("### Files\n- src/a.py\n- src/b.py\n- src/c.ts\n- src/d.go\n- src/e.rs\n")
        r = self._run_body(five)
        self.assertEqual(r.returncode, 2)
        self.assertIn("Atomicity:", r.stderr)
        self.assertIn("5", r.stderr)
        self.assertIn("src/e.rs", r.stderr)
        self.assertNotIn("Fix the issue body to include ## ELI5", r.stderr)

    def test_tests_docs_and_missing_files_section_allowed(self):
        body = make_body(
            "### Files\n"
            "- src/a.py\n- src/b.py\n- src/c.py\n- src/d.py\n"
            "- tests/test_a.py\n- src/b_test.py\n- hooks/tests/a-selftest.py\n"
            "- web/app.test.ts\n- web/app.spec.tsx\n- README.md\n- docs/HOOKS.md\n"
        )
        self.assertEqual(self._run_body(body).returncode, 0)
        self.assertEqual(self._run_body(make_body()).returncode, 0)

    def test_normalization_dedup_and_fenced_files(self):
        dedup = make_body(
            "### Files\n"
            "- ./src/a.py\n"
            "- `src/a.py:12`\n"
            "- [src/a.py](src/a.py)\n"
            "- `src/a.py:10-25`\n"
            "- src/dir/\n"
            "- src/b.py\n- src/c.py\n- src/d.py\n"
        )
        self.assertEqual(self._run_body(dedup).returncode, 0)

        fenced = make_body(
            "Example:\n```markdown\n### Files\n"
            "- src/a.py\n- src/b.py\n- src/c.py\n- src/d.py\n- src/e.py\n```\n"
            "~~~\n## Files\n- src/f.py\n- src/g.py\n- src/h.py\n- src/i.py\n- src/j.py\n~~~\n"
        )
        self.assertEqual(self._run_body(fenced).returncode, 0)

    def test_escape_hatches_and_negative_bypasses(self):
        five = "## Files\n- src/a.py\n- src/b.py\n- src/c.py\n- src/d.py\n- src/e.py\n"
        for marker in (
            "Split exemption: Touching five modules together keeps the shared schema migration atomic.",
            "- Cannot be split: Schema and all five callers must land in one commit to pass CI.",
            "**Mechanical rename:** Renaming old_helper to new_helper across five call sites safely.",
            "- **Mechanical deletion:** Removing obsolete v1 handler references across five files.",
        ):
            r = self._run_body(make_body(five, extra=marker))
            self.assertEqual(r.returncode, 0, f"{marker}: {r.stderr}")

        bypasses = (
            "This is not a mechanical rename, it just adds five unrelated features.",
            "```markdown\nSplit exemption: Hidden inside a fenced code block with enough chars.\n```",
            "<!-- Cannot be split: Hidden inside an HTML comment with enough rationale chars. -->",
            "Split exemption: TBD",
        )
        for bad in bypasses:
            r = self._run_body(make_body(five, extra=bad))
            self.assertEqual(r.returncode, 2, f"expected block for: {bad}")
            self.assertIn("Atomicity:", r.stderr)

    def test_label_title_and_handrail_exemptions(self):
        five = "### Files\n- src/a.py\n- src/b.py\n- src/c.py\n- src/d.py\n- src/e.py\n"
        for lbl in ("tracker", "layer", "type:tracker", "type:layer", "wayfinder:map"):
            r = self._run_body(make_body(five), labels=lbl)
            self.assertEqual(r.returncode, 0, f"label={lbl}: {r.stderr}")
        for title in ("Tracker: Sprint 1", "Layer: Auth foundation", "Map: Architecture"):
            r = self._run_body(make_body(five), title=title)
            self.assertEqual(r.returncode, 0, f"title={title}: {r.stderr}")
        (self.repo / ".handrail.toml").write_text(
            '[issue_template_guard]\nexempt_labels = ["bulk-chore"]\n', encoding="utf-8",
        )
        self.assertEqual(self._run_body(make_body(five), labels="bulk-chore").returncode, 0)

    def test_nested_files_in_problem_with_template(self):
        tdir = self.repo / ".github" / "ISSUE_TEMPLATE"
        tdir.mkdir(parents=True)
        (tdir / "ticket.md").write_text(
            "---\nname: Ticket\n---\n## ELI5\n\n## Problem\n\n## Verification\n\n", encoding="utf-8",
        )
        ok_nested = (
            "## ELI5\nPlain text.\n\n## Problem\n### Files\n"
            "- src/a.py\n- src/b.py\n- src/c.py\n- src/d.py\n\n## Verification\nRun tests.\n"
        )
        r = self._run_body(ok_nested)
        self.assertEqual(r.returncode, 0, r.stderr)

        bad_nested = ok_nested.replace("- src/d.py", "- src/d.py\n- src/e.py")
        r = self._run_body(bad_nested)
        self.assertEqual(r.returncode, 2)
        self.assertIn("Atomicity:", r.stderr)

        no_eli5 = "## Problem\n### Files\n- src/a.py\n"
        r = self._run_body(no_eli5)
        self.assertEqual(r.returncode, 2)
        self.assertIn("Fix the issue body to include ## ELI5", r.stderr)

    def test_agy_run_command_dispatch(self):
        import hook as agy_hook
        fake_hooks = self.root / "agy_hooks"
        fake_hooks.mkdir()
        for fname in (
            "issue-template-guard.py", "hook_io.py", "issue_cmd_parser.py", "gh_shell_lib.py", "gh_shell_split.py", "gh_shell_lex.py", "bot_relay_shell.py", "bot_delegation_wrappers.py", "bot_delegation_quote.py", "bot_delegation_heredoc.py",
            "issue_template_lookup.py", "issue_template_validate.py", "issue_atomicity.py",
            "module_size_lib.py", "text_reader.py", "handrail_config.py",
        ):
            src = HOOKS_DIR / fname
            if src.exists():
                shutil.copy2(src, fake_hooks / fname)
        (self.home / ".handrail.toml").write_text(
            "[rules]\nai_attribution = false\ngit_safety = false\n", encoding="utf-8",
        )
        old_env = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE", "YW_ISSUE_TEMPLATE_NO_REMOTE")}
        old_load = agy_hook.load_config
        os.environ.update(self.env, YW_ISSUE_TEMPLATE_NO_REMOTE="1")
        agy_hook.load_config = lambda: {"hooks": fake_hooks}
        try:
            five_cmd = (
                'gh issue create -t "Too big" -b "## ELI5\nBig change.\n\n### Files\n'
                '- a.py\n- b.py\n- c.py\n- d.py\n- e.py"'
            )
            deny = agy_hook.pre({
                "conversationId": "conv1", "cwd": str(self.repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": five_cmd}},
            })
            self.assertIsNotNone(deny)
            self.assertIn("Atomicity:", deny["reason"])
            self.assertNotIn("Fix the issue body to include ## ELI5", deny["reason"])
            four_cmd = five_cmd.replace("- e.py", "")
            self.assertIsNone(agy_hook.pre({
                "conversationId": "conv1", "cwd": str(self.repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": four_cmd}},
            }))
        finally:
            agy_hook.load_config = old_load
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_fenced_sections_and_comment_edge_cases(self):
        tdir = self.repo / ".github" / "ISSUE_TEMPLATE"
        tdir.mkdir(parents=True)
        (tdir / "ticket.md").write_text(
            "---\nname: Ticket\n---\n## ELI5\n\n## Problem\n\n## Reproduction\n\n## Acceptance criteria\n\n## Verification\n",
            encoding="utf-8",
        )
        base = "## ELI5\nPlain summary.\n\n## Problem\nBroken.\n\n## Reproduction\n```bash\nrepro.py\n```\n\n## Acceptance criteria\n- [ ] Fixed\n\n"
        ok = base + "## Verification\n```bash\npytest -q\n```\n"
        self.assertEqual(self._run_body(ok).returncode, 0)

        nested_ok = (
            "## ELI5\nPlain summary.\n\n## Problem\n"
            "````markdown\n```bash\necho hi\n```\n<!-- literal\n## Verification\nfake\n````\n"
            "```md\n### Files\n- a.py\n- b.py\n- c.py\n- d.py\n- e.py\nSplit exemption: Fenced rationale.\n```\n\n"
            "## Reproduction\n~~~\npython3 repro.py\n~~~\n\n## Acceptance criteria\n- [ ] Fixed\n\n"
            "## Verification\n~~~bash\n<!-- keep\npytest -q\n~~~\n"
        )
        self.assertEqual(self._run_body(nested_ok).returncode, 0)

        for bad_tail in (
            "## Verification\n```bash\n\n   \n```\n",
            "## Verification\n~~~\n\t\n~~~\n",
            "## Verification\n<!-- paste commands -->\n```bash\n```\n",
            "```markdown\n## Verification\npytest\n```\n",
            "```markdown\n**Verification:** pytest\n```\n",
            "<!--\n## Verification\npytest\n-->\n",
            "<!--\n**Verification:** pytest\n",
            "````md\n```sh\nx\n```\n## Verification\nfake\n````\n",
        ):
            r = self._run_body(base + bad_tail)
            self.assertEqual(r.returncode, 2, f"expected block for: {bad_tail!r}")

        for bad_eli5 in ("```md\nELI5: Fenced.\n```", "<!-- ELI5: Commented. -->"):
            self.assertEqual(self._run_body(bad_eli5, labels="tracker").returncode, 2)

        fenced_exempt = (
            base.replace("Broken.", "### Files\n- a.py\n- b.py\n- c.py\n- d.py\n- e.py\n```md\nSplit exemption: Ignored inside fence.\n```")
            + "## Verification\n```bash\npytest\n```\n"
        )
        r = self._run_body(fenced_exempt)
        self.assertEqual(r.returncode, 2)
        self.assertIn("Atomicity:", r.stderr)


if __name__ == "__main__":
    unittest.main()
