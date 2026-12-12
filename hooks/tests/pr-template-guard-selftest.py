#!/usr/bin/env python3
"""Self-test for pr-template-guard.py and its parser/lookup/validator modules."""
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
HOOK = str(HOOKS_DIR / "pr-template-guard.py")
sys.path.insert(0, str(HOOKS_DIR))
sys.path.insert(0, str(REPO_ROOT / "agy"))

import gh_shell_lib  # noqa: E402
import pr_cmd_parser  # noqa: E402
import pr_template_lookup  # noqa: E402
import pr_template_validate  # noqa: E402


def run_hook(command, cwd, env_extra=None):
    env = dict(os.environ, YW_PR_TEMPLATE_NO_REMOTE="1", PYTHONDONTWRITEBYTECODE="1")
    if env_extra:
        env.update(env_extra)
    payload = json.dumps({"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}})
    return subprocess.run(
        [sys.executable, HOOK], input=payload, capture_output=True, text=True, env=env, cwd=str(cwd),
    )


def init_repo(path, origin=None):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    if origin:
        subprocess.run(["git", "-C", str(path), "remote", "add", "origin", origin], check=True)


class PrTemplateGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        init_repo(self.repo, "git@github.com:example-org/sample-repo.git")
        self.nonrepo = self.root / "nonrepo"
        self.nonrepo.mkdir()
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = {"HOME": str(self.home), "USERPROFILE": str(self.home)}

    def tearDown(self):
        self.tmp.cleanup()

    def test_repo_url_normalization(self):
        cases = {
            "Example-Org/Sample-Repo": "example-org/sample-repo",
            "github.com/Example-Org/Sample-Repo": "example-org/sample-repo",
            "https://github.com/Example-Org/Sample-Repo": "example-org/sample-repo",
            "http://github.com/Example-Org/Sample-Repo.git": "example-org/sample-repo",
            "https://github.com/Example-Org/Sample-Repo.git/?tab=1#top": "example-org/sample-repo",
            "git@github.com:Example-Org/Sample-Repo.git": "example-org/sample-repo",
            None: None,
            "": None,
            "not-a-repo": None,
            "../bad": None,
            "owner/..": None,
            "https://github.com/only-owner": None,
            "https://github.com/a/b/extra": None,
        }
        for raw, expected in cases.items():
            self.assertEqual(gh_shell_lib.normalize_repo(raw), expected, repr(raw))
        # Malformed -R / GH_REPO falls back cleanly without crashing
        self.assertEqual(run_hook('gh pr create -R "bad/repo/extra" -b "## ELI5\nOk."', self.nonrepo, self.env).returncode, 0)
        self.assertEqual(run_hook('GH_REPO="not_valid" gh pr create -b "## ELI5\nOk."', self.nonrepo, self.env).returncode, 0)

    def test_pr_create_basic_and_flags(self):
        self.assertEqual(run_hook('gh pr create -t "Fix" -b "## ELI5\nPlain fix."', self.repo, self.env).returncode, 0)
        # Missing body and --fill variants without body block
        self.assertEqual(run_hook('gh pr create -t "No body"', self.repo, self.env).returncode, 2)
        for fill in ("-f", "--fill", "--fill-first", "--fill-verbose"):
            self.assertEqual(run_hook(f'gh pr create -t "Fill" {fill}', self.repo, self.env).returncode, 2, fill)
        # --fill with explicit --body validates body and passes
        self.assertEqual(run_hook('gh pr create --fill -b "## ELI5\nExplicit body."', self.repo, self.env).returncode, 0)
        # --draft validated equally
        self.assertEqual(run_hook('gh pr create --draft -t "Draft" -b "No eli5"', self.repo, self.env).returncode, 2)
        self.assertEqual(run_hook('gh pr create --draft -t "Draft" -b "## ELI5\nDraft ok."', self.repo, self.env).returncode, 0)
        # Interactive flags without body allowed; --web with bad body blocked
        for flag in ("-h", "--help", "-w", "--web", "-e", "--editor"):
            self.assertEqual(run_hook(f"gh pr create {flag}", self.repo, self.env).returncode, 0, flag)
        self.assertEqual(run_hook('gh pr create --web -b "missing eli5"', self.repo, self.env).returncode, 2)
        # Non-command mentions allowed
        for cmd in (
            'echo "gh pr create -t x"',
            'git commit -m "document gh pr edit --body"',
            'grep "repos/o/r/pulls" README.md',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 0, cmd)

    def test_body_files_heredocs_and_stdin(self):
        bfile = self.repo / "pr.md"
        bfile.write_text("## ELI5\nFrom disk.\n", encoding="utf-8")
        for cmd in (
            'gh pr create -t "Disk" -F pr.md',
            'gh pr create -t "Disk" -Fpr.md',
            'gh pr create -t "Disk" --body-file=pr.md',
            'gh pr create -t "Stdin" -F - <<\'EOF\'\n## ELI5\nDon\'t break owner\'s apostrophe.\nEOF\n',
            'f=$(mktemp -t pr.XXXXXX); cat <<\'EOF\' > "$f"\n## ELI5\nApostrophe\'s fine.\nEOF\ngh pr create -t "Mk" -F "$f"',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 0, cmd)
        for cmd in (
            'gh pr create -t "Unres" -F "$UNSET_PR_BODY"',
            'cat dynamic_gen | gh pr create -t "Pipe" -F -',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 2, cmd)

    def test_pr_edit_and_cross_repo_url(self):
        # Non-body edits allowed
        for cmd in (
            'gh pr edit 42 --add-label bug',
            'gh pr edit 42 --title "New title" --base main',
            'gh pr edit https://github.com/example-org/sample-repo/pull/42 --add-reviewer alice',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 0, cmd)
        # Body edit checked
        self.assertEqual(run_hook('gh pr edit 42 -b "just text"', self.repo, self.env).returncode, 2)
        self.assertEqual(run_hook('gh pr edit 42 -b "## ELI5\nUpdated body."', self.repo, self.env).returncode, 0)
        # Cross-repo PR URL from non-repo cwd resolves repo template via projects.json
        (self.repo / ".github").mkdir()
        (self.repo / ".github" / "pull_request_template.md").write_text(
            "## ELI5\n\n## What changed\n", encoding="utf-8",
        )
        bots_dir = self.home / ".orca" / "bots" / "bot1"
        bots_dir.mkdir(parents=True)
        (bots_dir / "projects.json").write_text(
            json.dumps({"projects": {"sample": {"repo": "example-org/sample-repo", "git_dir": str(self.repo)}}}),
            encoding="utf-8",
        )
        self.assertEqual(run_hook(
            'gh pr edit https://github.com/example-org/sample-repo/pull/99 -b "## ELI5\nOnly ELI5."',
            self.nonrepo, self.env).returncode, 2)
        self.assertEqual(run_hook(
            'gh pr edit https://github.com/example-org/sample-repo/pull/99 -b "## ELI5\nOk.\n## What changed\nDone."',
            self.nonrepo, self.env).returncode, 0)
        # -R URL normalization on gh pr create
        self.assertEqual(run_hook(
            'gh pr create -R https://github.com/example-org/sample-repo.git -b "## ELI5\nMissing section."',
            self.nonrepo, self.env).returncode, 2)
        self.assertEqual(run_hook(
            'GH_REPO=github.com/example-org/sample-repo gh pr create -b "## ELI5\nOk.\n## What changed\nDone."',
            self.nonrepo, self.env).returncode, 0)

    def test_gh_api_create_and_patch(self):
        ok_body = "## ELI5\nAPI PR body."
        (self.repo / "api_ok.md").write_text(ok_body, encoding="utf-8")
        (self.repo / "api_bad.md").write_text("no eli5 here", encoding="utf-8")
        # POST create allowed & blocked
        for cmd in (
            f'gh api repos/example-org/sample-repo/pulls -X POST -f title=T -f "body={ok_body}"',
            f'gh api repos/example-org/sample-repo/pulls -ftitle=T -fbody="{ok_body}"',
            'gh api repos/example-org/sample-repo/pulls -Fbody=@api_ok.md',
            f'gh api -H "Accept: application/json" -q .number --hostname github.com repos/:owner/:repo/pulls -f "body={ok_body}"',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 0, cmd)
        for cmd in (
            'gh api repos/example-org/sample-repo/pulls -X POST -f title=T -f body="no eli5"',
            'gh api repos/example-org/sample-repo/pulls -fbody=@api_ok.md',
            'gh api repos/example-org/sample-repo/pulls -Fbody=@api_bad.md',
            'gh api -H "Accept: application/json" repos/example-org/sample-repo/pulls -f body=""',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 2, cmd)
        # PATCH non-body allowed; PATCH body checked
        for cmd in (
            'gh api repos/example-org/sample-repo/pulls/12 -X PATCH -f state=closed',
            'gh api repos/example-org/sample-repo/pulls/12 -XPATCH -f title="Retitled"',
            f'gh api repos/example-org/sample-repo/pulls/12 -X PATCH -f "body={ok_body}"',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 0, cmd)
        for cmd in (
            'gh api repos/example-org/sample-repo/pulls/12 -X PATCH -f body=""',
            'gh api repos/example-org/sample-repo/pulls/12 --method=patch -F body=@api_bad.md',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 2, cmd)
        # --input non-dict [] fails closed on both POST and PATCH; PATCH dict without body passes
        arr_json = self.repo / "arr.json"
        arr_json.write_text('["not", "an", "object"]', encoding="utf-8")
        patch_title = self.repo / "patch_title.json"
        patch_title.write_text('{"title": "New title"}', encoding="utf-8")
        patch_bad_body = self.repo / "patch_bad.json"
        patch_bad_body.write_text('{"body": "missing eli5"}', encoding="utf-8")
        self.assertEqual(run_hook('gh api repos/example-org/sample-repo/pulls --input arr.json', self.repo, self.env).returncode, 2)
        self.assertEqual(run_hook('gh api repos/example-org/sample-repo/pulls/12 -X PATCH --input arr.json', self.repo, self.env).returncode, 2)
        self.assertEqual(run_hook('gh api repos/example-org/sample-repo/pulls/12 -X PATCH --input patch_title.json', self.repo, self.env).returncode, 0)
        self.assertEqual(run_hook('gh api repos/example-org/sample-repo/pulls/12 -X PATCH --input patch_bad.json', self.repo, self.env).returncode, 2)

    def test_validation_headings_fences_placeholders_and_checklists(self):
        (self.repo / ".github").mkdir()
        (self.repo / ".github" / "pull_request_template.md").write_text(
            "## ELI5\n\n<!-- plain words -->\n\n"
            "## Summary\n\n- bullet one\n- bullet two\n\n"
            "## Why\n\nCloses #\n\n"
            "## Testing (optional)\n\n"
            "## Checklist\n\n- [ ] Ran tests\n- [ ] Checked docs\n\n"
            "## Handoff notes\n\nRounds:\n",
            encoding="utf-8",
        )
        # Good PR body with prose under ### subheading + checklist + modified Closes #1 + Rounds: 1
        good = (
            "## ELI5\nThis keeps PR descriptions complete.\n"
            "## Summary\n### Details\nReal prose under subheading.\n"
            "## Why\nFixes missing templates.\n\nCloses #663\n"
            "## Checklist\n- [ ] Ran tests\n- [x] Checked docs\n"
            "## Handoff notes\nRounds: 1\n"
        )
        self.assertEqual(run_hook(f'gh pr create -b "{good}"', self.repo, self.env).returncode, 0)
        # Heading-only subtree (no prose under ###) MUST block
        heading_only = good.replace("### Details\nReal prose under subheading.", "### Empty subheading")
        self.assertEqual(run_hook(f'gh pr create -b "{heading_only}"', self.repo, self.env).returncode, 2)
        # ## ELI5 inside fenced code block does NOT satisfy ELI5
        fenced_eli5 = (
            "```md\n## ELI5\nNot a real section.\n```\n"
            "## Summary\nReal summary.\n## Why\nCloses #663\n"
            "## Checklist\n- [x] Ran tests\n## Handoff notes\nRounds: 1\n"
        )
        self.assertEqual(run_hook(f'gh pr create -b "{fenced_eli5}"', self.repo, self.env).returncode, 2)
        # Bare placeholders in ELI5 and Summary block
        for bad_eli5 in ("TBD", "todo", "N/A", "none", "...", "placeholder", "<write here>", "[fill me]"):
            b = good.replace("This keeps PR descriptions complete.", bad_eli5)
            self.assertEqual(run_hook(f'gh pr create -b "{b}"', self.repo, self.env).returncode, 2, bad_eli5)
        for bad_sum in ("tbd", "TODO", "...", "placeholder", "<insert summary>"):
            b = good.replace("### Details\nReal prose under subheading.", bad_sum)
            self.assertEqual(run_hook(f'gh pr create -b "{b}"', self.repo, self.env).returncode, 2, bad_sum)
        # Untouched boilerplate (Closes #, Rounds:, bullet defaults) blocks
        self.assertEqual(run_hook(f'gh pr create -b "{good.replace("Fixes missing templates.\n\nCloses #663", "Closes #")}"', self.repo, self.env).returncode, 2)
        self.assertEqual(run_hook(f'gh pr create -b "{good.replace("Rounds: 1", "Rounds:")}"', self.repo, self.env).returncode, 2)
        self.assertEqual(run_hook(f'gh pr create -b "{good.replace("### Details\nReal prose under subheading.", "- bullet one\n- bullet two")}"', self.repo, self.env).returncode, 2)
        # Omitted checklist section blocks
        no_chk = good.replace("## Checklist\n- [ ] Ran tests\n- [x] Checked docs\n", "")
        self.assertEqual(run_hook(f'gh pr create -b "{no_chk}"', self.repo, self.env).returncode, 2)

    def test_template_discovery_priority_and_handrail_config(self):
        # ###-only template fallback
        (self.repo / "pull_request_template.md").write_text("### Context\n\n### Plan\n", encoding="utf-8")
        self.assertEqual(run_hook('gh pr create -b "## ELI5\nOk.\n### Context\nA.\n### Plan\nB."', self.repo, self.env).returncode, 0)
        self.assertEqual(run_hook('gh pr create -b "## ELI5\nOk.\n### Context\nA."', self.repo, self.env).returncode, 2)
        # Multi-template dir + --template + default_template + optional_sections + exempt_labels
        (self.repo / "pull_request_template.md").unlink()
        mdir = self.repo / ".github" / "PULL_REQUEST_TEMPLATE"
        mdir.mkdir(parents=True)
        (mdir / "feature.md").write_text("## ELI5\n\n## Feature\n\n## Rollout\n", encoding="utf-8")
        (mdir / "hotfix.md").write_text("## ELI5\n\n## Incident\n", encoding="utf-8")
        # Multi-template: passing any one template succeeds; failing all blocks
        self.assertEqual(run_hook('gh pr create -b "## ELI5\nHotfix.\n## Incident\nOutage."', self.repo, self.env).returncode, 0)
        self.assertEqual(run_hook('gh pr create -b "## ELI5\nNothing."', self.repo, self.env).returncode, 2)
        # --template selects specific template or fails closed if nonexistent
        self.assertEqual(run_hook('gh pr create -T feature.md -b "## ELI5\nHotfix.\n## Incident\nOutage."', self.repo, self.env).returncode, 2)
        self.assertEqual(run_hook('gh pr create -T missing.md -b "## ELI5\nHotfix.\n## Incident\nOutage."', self.repo, self.env).returncode, 2)
        # .handrail.toml: optional_sections, exempt_labels, default_template
        (self.repo / ".handrail.toml").write_text(
            '[pr_template_guard]\n'
            'default_template = "feature.md"\n'
            'optional_sections = ["Rollout"]\n'
            'exempt_labels = ["chore-exempt"]\n',
            encoding="utf-8",
        )
        self.assertEqual(run_hook('gh pr create -b "## ELI5\nFeat.\n## Feature\nAdded."', self.repo, self.env).returncode, 0)
        self.assertEqual(run_hook('gh pr create -l chore-exempt -b "## ELI5\nJust ELI5."', self.repo, self.env).returncode, 0)
        self.assertEqual(run_hook('gh pr create -l chore-exempt -b "No eli5"', self.repo, self.env).returncode, 2)
        # Mistyped repo config warns and falls back to defaults without crashing
        (self.repo / ".handrail.toml").write_text(
            '[pr_template_guard]\nexempt_labels = "bad"\noptional_sections = 123\ndefault_template = ["bad"]\n',
            encoding="utf-8",
        )
        r = run_hook('gh pr create -b "## ELI5\nHotfix.\n## Incident\nOutage."', self.repo, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        # Comment-only template -> ELI5-only
        shutil.rmtree(mdir)
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "pull_request_template.md").write_text("<!-- just a comment -->\n", encoding="utf-8")
        self.assertEqual(run_hook('gh pr create -b "## ELI5\nSimple."', self.repo, self.env).returncode, 0)

    def test_remote_lookup_cache_and_fail_closed_config(self):
        self.assertEqual(pr_template_lookup.load_pr_templates_remote("../bad"), {})
        self.assertEqual(pr_template_lookup.load_pr_templates_remote("owner/.."), {})
        cache_dir = self.root / "pr_cache"
        resp = json.dumps({"data": {"repository": {
            "f0": {"text": "## ELI5\n## Summary\n"},
            "d1": {"entries": [{"name": "bug.md", "type": "blob", "object": {"text": "## ELI5\n## Cause\n"}}]},
        }}})
        from unittest.mock import patch
        fake_done = subprocess.CompletedProcess([], 0, stdout=resp, stderr="")
        old_norem = os.environ.pop("YW_PR_TEMPLATE_NO_REMOTE", None)
        try:
            with patch.dict(os.environ, {"YW_PR_TEMPLATE_CACHE_DIR": str(cache_dir)}, clear=False), \
                 patch.object(pr_template_lookup.subprocess, "run", return_value=fake_done):
                got = pr_template_lookup.load_pr_templates_remote("example-org/remote-repo")
                self.assertIn(".github/pull_request_template.md", got)
                self.assertIn(".github/PULL_REQUEST_TEMPLATE/bug.md", got)
                self.assertTrue((cache_dir / "example-org__remote-repo.json").is_file())
            # Negative {} cache prevents repeated gh calls
            neg_resp = json.dumps({"data": {"repository": {"f0": None, "d0": None}}})
            neg_done = subprocess.CompletedProcess([], 0, stdout=neg_resp, stderr="")
            with patch.dict(os.environ, {"YW_PR_TEMPLATE_CACHE_DIR": str(cache_dir)}, clear=False), \
                 patch.object(pr_template_lookup.subprocess, "run", return_value=neg_done) as mock_run:
                self.assertEqual(pr_template_lookup.load_pr_templates_remote("example-org/no-tmpl"), {})
                self.assertEqual(pr_template_lookup.load_pr_templates_remote("example-org/no-tmpl"), {})
                self.assertEqual(mock_run.call_count, 1)
        finally:
            if old_norem is not None:
                os.environ["YW_PR_TEMPLATE_NO_REMOTE"] = old_norem
        # Corrupt user TOML fails closed
        (self.home / ".handrail.toml").write_text("= corrupt toml [\n", encoding="utf-8")
        self.assertEqual(run_hook('gh pr create -b "## ELI5\nFail closed."', self.repo, self.env).returncode, 2)
        # cfg.enabled("pr_template_guard") = false skips remote GraphQL lookup
        (self.home / ".handrail.toml").write_text("[rules]\npr_template_guard = false\n", encoding="utf-8")
        fake_bin = self.root / "bin"
        fake_bin.mkdir()
        (fake_bin / "gh").write_text("#!/bin/sh\nexit 99\n", encoding="utf-8")
        (fake_bin / "gh.bat").write_text("@echo off\nexit /b 99\n", encoding="utf-8")
        if os.name != "nt":
            os.chmod(fake_bin / "gh", 0o755)
        env_off = dict(self.env, PATH=str(fake_bin) + os.pathsep + os.environ["PATH"])
        env_off.pop("YW_PR_TEMPLATE_NO_REMOTE", None)
        r = subprocess.run(
            [sys.executable, HOOK],
            input=json.dumps({"tool_name": "Bash", "cwd": str(self.nonrepo),
                              "tool_input": {"command": 'gh pr create -R example-org/unknown -t "x"'}}),
            capture_output=True, text=True, env=env_off, cwd=str(self.nonrepo),
        )
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_agy_hook_dispatch(self):
        import hook as agy_hook
        fake_hooks = self.root / "agy_hooks"
        fake_hooks.mkdir()
        for fname in ("pr-template-guard.py", "pr_cmd_parser.py", "gh_shell_lib.py",
                      "pr_template_lookup.py", "pr_template_validate.py",
                      "issue_template_lookup.py", "handrail_config.py"):
            shutil.copy2(HOOKS_DIR / fname, fake_hooks / fname)
        old_norem = os.environ.get("YW_PR_TEMPLATE_NO_REMOTE")
        old_home = os.environ.get("HOME")
        old_userprofile = os.environ.get("USERPROFILE")
        old_load = agy_hook.load_config
        (self.home / ".handrail.toml").write_text(
            "[rules]\nai_attribution = false\ngit_safety = false\n", encoding="utf-8"
        )
        os.environ["HOME"] = str(self.home)
        os.environ["USERPROFILE"] = str(self.home)
        os.environ["YW_PR_TEMPLATE_NO_REMOTE"] = "1"
        agy_hook.load_config = lambda: {"hooks": fake_hooks}
        try:
            deny = agy_hook.pre({
                "conversationId": "conv1", "cwd": str(self.repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": 'gh pr create -t "No ELI5" -b "hi"'}},
            })
            self.assertIsNotNone(deny)
            allow = agy_hook.pre({
                "conversationId": "conv1", "cwd": str(self.repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": 'gh pr create -t "Ok" -b "## ELI5\nGood."'}},
            })
            self.assertIsNone(allow)
        finally:
            agy_hook.load_config = old_load
            for k, v in (("YW_PR_TEMPLATE_NO_REMOTE", old_norem), ("HOME", old_home), ("USERPROFILE", old_userprofile)):
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
