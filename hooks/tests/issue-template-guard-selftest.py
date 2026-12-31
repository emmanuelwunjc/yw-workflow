#!/usr/bin/env python3
"""Self-test for issue-template-guard.py and its parser/lookup/validator modules."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
HOOKS_DIR = TESTS_DIR.parent
REPO_ROOT = HOOKS_DIR.parent
HOOK = str(HOOKS_DIR / "issue-template-guard.py")
sys.path.insert(0, str(HOOKS_DIR))
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(REPO_ROOT / "agy"))

import handrail_config
import issue_cmd_parser
import issue_template_lookup
import issue_template_validate

import inprocess_hook_testkit as tk  # noqa: E402

guard = tk.load("issue_template_guard", HOOK)


def payload_for(command, cwd):
    return json.dumps({"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}})


def run_hook(command, cwd, env_extra=None):
    """In-process run with the remote template lookup switched off."""
    env = dict(env_extra or {}, YW_ISSUE_TEMPLATE_NO_REMOTE="1")
    return tk.call(guard.main, stdin=payload_for(command, cwd), env=env, cwd=cwd)


def init_repo(path, origin=None):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    if origin:
        subprocess.run(["git", "-C", str(path), "remote", "add", "origin", origin], check=True)


class IssueTemplateGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        init_repo(self.repo, "git@github.com:acme/demo.git")
        self.nonrepo = self.root / "nonrepo"
        self.nonrepo.mkdir()
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = {"HOME": str(self.home), "USERPROFILE": str(self.home)}

    def tearDown(self):
        self.tmp.cleanup()

    def test_issue_create_and_new_variants(self):
        r = run_hook('gh issue create -t "Bug" -b "## ELI5\nPlain text."', self.repo, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run_hook('gh issue new -t "Bug" -b "## ELI5\nPlain text."', self.repo, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run_hook('gh issue create -t "No body"', self.repo, self.env)
        self.assertEqual(r.returncode, 2)
        r = run_hook('gh issue create -t "Fill" -f', self.repo, self.env)
        self.assertEqual(r.returncode, 2)
        for flag in ("-h", "--help", "-w", "--web", "-e", "--editor"):
            r = run_hook(f"gh issue create {flag}", self.repo, self.env)
            self.assertEqual(r.returncode, 0, f"{flag}: {r.stderr}")

    def test_heredocs_and_body_files(self):
        cmd_sub = (
            'gh issue create -t "Quote" --body "$(cat <<\'EOF\'\n'
            "## ELI5\nDon't break shlex on owner's text or gh issue create -t bad!\n"
            "EOF\n)\""
        )
        self.assertEqual(run_hook(cmd_sub, self.repo, self.env).returncode, 0)
        bfile = self.repo / "body.md"
        bfile.write_text("## ELI5\nFrom disk file.\n", encoding="utf-8")
        self.assertEqual(run_hook(f'gh issue create -t "Disk" -F body.md', self.repo, self.env).returncode, 0)
        same_cmd = (
            'f=$(mktemp -t issue.XXXXXX); cat <<\'EOF\' > "$f"\n'
            "## ELI5\nSame command mktemp.\nEOF\n"
            'gh issue create -t "Mktemp" -F "$f"'
        )
        self.assertEqual(run_hook(same_cmd, self.repo, self.env).returncode, 0)
        stdin_hd = "gh issue create -t \"Stdin\" -F - <<'EOF'\n## ELI5\nStdin heredoc.\nEOF\n"
        self.assertEqual(run_hook(stdin_hd, self.repo, self.env).returncode, 0)
        self.assertEqual(run_hook('gh issue create -t "Unres" -F "$UNSET_VAR"', self.repo, self.env).returncode, 2)
        self.assertEqual(run_hook('cat unknown_gen | gh issue create -t "Pipe" -F -', self.repo, self.env).returncode, 2)
        sub_dir = self.repo / "sub"
        sub_dir.mkdir()
        (sub_dir / "rel.md").write_text("## ELI5\nVia env -C.\n", encoding="utf-8")
        self.assertEqual(run_hook(f'env -C "{sub_dir}" gh issue create -t "EnvC" -F rel.md', self.nonrepo, self.env).returncode, 0)

    def test_gh_api_variants(self):
        ok_body = "## ELI5\nAPI body."
        for cmd in (
            f'gh api repos/acme/demo/issues -X POST -f title=T -f "body={ok_body}"',
            f'gh api repos/acme/demo/issues -XPOST -f title=T -f "body={ok_body}"',
            f'gh api repos/acme/demo/issues --method=post -f title=T -f "body={ok_body}"',
            f'gh api "https://api.github.com/repos/acme/demo/issues?foo=bar" -f title=T -f "body={ok_body}"',
            f'gh api repos/:owner/:repo/issues -f title=T -f "body={ok_body}"',
            f'gh api repos/acme/demo/issues -f title=T -F "body={ok_body}"',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 0, cmd)
        # Missing ELI5 blocked
        for cmd in (
            'gh api repos/acme/demo/issues -X POST -f title=T -f body="no eli5"',
            'gh api repos/acme/demo/issues -XPOST -f title=T -f body="no eli5"',
            'gh api "https://api.github.com/repos/acme/demo/issues?foo=bar" -f title=T -f body="no eli5"',
            'gh api repos/acme/demo/issues -f body=@not_a_file',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 2, cmd)
        # GET and comments allowed
        for cmd in (
            'gh api repos/acme/demo/issues -f state=open -X GET',
            'gh api repos/acme/demo/issues',
            'gh api repos/acme/demo/issues/123/comments -f body="just a comment"',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 0, cmd)
        # -F body=@file and --input JSON
        (self.repo / "api.md").write_text(ok_body, encoding="utf-8")
        (self.repo / "bad_api.md").write_text("no eli5", encoding="utf-8")
        self.assertEqual(run_hook('gh api repos/acme/demo/issues -F body=@api.md', self.repo, self.env).returncode, 0)
        # Attached and '=' forms of -f/--raw-field and -F/--field
        for cmd in (
            f'gh api repos/acme/demo/issues -fbody="{ok_body}"',
            f'gh api repos/acme/demo/issues --field=body="{ok_body}"',
            f'gh api repos/acme/demo/issues --raw-field=body="{ok_body}"',
            'gh api repos/acme/demo/issues -Fbody=@api.md',
            'gh api repos/acme/demo/issues -flabels[]=tracker -fbody="ELI5: Tracked."',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 0, cmd)
        for cmd in (
            'gh api repos/acme/demo/issues -fbody="no eli5"',
            'gh api repos/acme/demo/issues --field=body="no eli5"',
            'gh api repos/acme/demo/issues --raw-field=body="no eli5"',
            'gh api repos/acme/demo/issues -Fbody=@bad_api.md',
            'gh api repos/acme/demo/issues -fbody=@api.md',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 2, cmd)
        # Value-taking and boolean flags before endpoint
        for cmd in (
            f'gh api -H "Accept: application/json" repos/acme/demo/issues -X POST -f "body={ok_body}"',
            f'gh api -q .number --hostname github.com repos/acme/demo/issues -f "body={ok_body}"',
            f'gh api -t "{{{{.title}}}}" --cache 60s -p corsair repos/acme/demo/issues -f "body={ok_body}"',
            f'gh api -H"Accept: application/json" --header="X-Test: 1" repos/acme/demo/issues -f "body={ok_body}"',
            f'gh api --paginate --slurp -i repos/acme/demo/issues -f "body={ok_body}"',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 0, cmd)
        for cmd in (
            'gh api -H "Accept: application/json" repos/acme/demo/issues -X POST -f body="no eli5"',
            'gh api -q .number --hostname github.com repos/acme/demo/issues -f body="no eli5"',
            'gh api -t "{{.title}}" --cache 60s -p corsair repos/acme/demo/issues -f body="no eli5"',
            'gh api -H"Accept: application/json" --header="X-Test: 1" repos/acme/demo/issues -f body="no eli5"',
            'gh api --paginate --slurp -i repos/acme/demo/issues -f body="no eli5"',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 2, cmd)
        (self.repo / "payload.json").write_text(
            json.dumps({"title": "T", "body": "no eli5", "labels": [{"name": "bug"}]}), encoding="utf-8")
        self.assertEqual(run_hook('gh api repos/acme/demo/issues --input payload.json', self.repo, self.env).returncode, 2)
        (self.repo / "payload_ok.json").write_text(
            json.dumps({"title": "T", "body": ok_body, "labels": ["tracker"]}), encoding="utf-8")
        self.assertEqual(run_hook('gh api repos/acme/demo/issues --input payload_ok.json', self.repo, self.env).returncode, 0)
        # GH_REPO expansion
        self.assertEqual(run_hook(
            f'GH_REPO=acme/other gh api repos/:owner/:repo/issues -f "body={ok_body}"',
            self.nonrepo, self.env).returncode, 0)

    def test_non_command_mentions_allowed(self):
        for cmd in (
            'echo "gh issue create --title x"',
            'grep "gh api repos/o/r/issues" README.md',
            'git commit -m "block gh issue create"',
            'gh pr create --title "PR" --body "fixes gh issue create"',
        ):
            self.assertEqual(run_hook(cmd, self.repo, self.env).returncode, 0, cmd)

    def test_templates_and_forms(self):
        tdir = self.repo / ".github" / "ISSUE_TEMPLATE"
        tdir.mkdir(parents=True)
        (tdir / "ticket.md").write_text(
            "---\nname: Ticket\nlabels: [\"field:report\", \"bug\"]\n---\n"
            "## ELI5\n\n<!-- explain -->\n\n## What is broken\n\n<!-- details -->\n",
            encoding="utf-8",
        )
        (tdir / "bold.md").write_text(
            "---\nname: Bold\nlabels: bold-kind\n---\n**Goal:** \n**Scope:** \n", encoding="utf-8",
        )
        (tdir / "form.yml").write_text(
            "name: Form\nlabels: [form-kind]\nbody:\n"
            "  - type: markdown\n    attributes:\n      value: |\n        Note: colons: here\n"
            "  - type: textarea\n    attributes:\n      label: ELI5\n      placeholder: Write plain words\n"
            "  - type: textarea\n    attributes:\n      label: Steps\n      value: |\n        1: step\n        2: step\n"
            "    validations:\n      required: true\n"
            "  - type: checkboxes\n    attributes:\n      label: Checks\n      options:\n"
            "        - label: Option A\n          required: true\n",
            encoding="utf-8",
        )
        # .md template with comma-separated -l
        self.assertEqual(run_hook(
            'gh issue create -l "field:report,P1" -b "## ELI5\nYes.\n## What is broken\nAuth."',
            self.repo, self.env).returncode, 0)
        self.assertEqual(run_hook(
            'gh issue create -l "field:report,P1" -b "## ELI5\nYes.\n## What is broken\n<!-- only comment"',
            self.repo, self.env).returncode, 2)
        # bold-key template
        self.assertEqual(run_hook(
            'gh issue create -l bold-kind -b "## ELI5\nYes.\n**Goal:** Ship\n**Scope:** Small"',
            self.repo, self.env).returncode, 0)
        # YAML form: ELI5 required even without validations.required, untouched ELI5 placeholder rejected, checkboxes label preserved, untouched default rejected
        self.assertEqual(run_hook(
            'gh issue create -l form-kind -b "## ELI5\nWrite plain words\n## Steps\nReal steps.\n## Checks\n- [x] Option A"',
            self.repo, self.env).returncode, 2)
        self.assertEqual(run_hook(
            'gh issue create -l form-kind -b "## ELI5\nYes.\n## Steps\n1: step\n2: step\n## Checks\n- [x] Option A"',
            self.repo, self.env).returncode, 2)
        self.assertEqual(run_hook(
            'gh issue create -l form-kind -b "## ELI5\nYes.\n## Steps\nReal steps.\n## Checks\n- [x] Option A"',
            self.repo, self.env).returncode, 0)
        # 4-space indented YAML Issue Form
        (tdir / "form4.yml").write_text(
            "name: Form4\nlabels:\n    - form4-kind\nbody:\n"
            "    - type: textarea\n      attributes:\n          label: ELI5\n          placeholder: Plain four\n"
            "    - type: textarea\n      attributes:\n          label: Details\n"
            "      validations:\n          required: true\n"
            "    - type: checkboxes\n      attributes:\n          label: Confirm\n          options:\n"
            "              - label: Verified\n                required: true\n",
            encoding="utf-8",
        )
        self.assertEqual(run_hook(
            'gh issue create -l form4-kind -b "## ELI5\nPlain four\n## Details\nInfo.\n## Confirm\n- [x] Verified"',
            self.repo, self.env).returncode, 2)
        self.assertEqual(run_hook(
            'gh issue create -l form4-kind -b "## ELI5\nReal words.\n## Details\n"',
            self.repo, self.env).returncode, 2)
        self.assertEqual(run_hook(
            'gh issue create -l form4-kind -b "## ELI5\nReal words.\n## Details\nInfo.\n## Confirm\n- [x] Verified"',
            self.repo, self.env).returncode, 0)
        # Exemptions keep ELI5 mandatory, tracker allows ELI5: prefix
        self.assertEqual(run_hook(
            'gh issue create -l tracker -b "ELI5: Tracks milestone."', self.repo, self.env).returncode, 0)
        self.assertEqual(run_hook(
            'gh issue create -l wayfinder:grilling -b "no eli5"', self.repo, self.env).returncode, 2)
        # blank_issues_enabled: false
        (tdir / "config.yml").write_text("blank_issues_enabled: false\n", encoding="utf-8")
        self.assertEqual(run_hook('gh issue create -b "## ELI5\nUnmatched."', self.repo, self.env).returncode, 2)

    def test_cross_repo_handrail_and_disabling(self):
        tdir = self.repo / ".github" / "ISSUE_TEMPLATE"
        tdir.mkdir(parents=True)
        (tdir / "bug.md").write_text("---\nname: Bug\n---\n## ELI5\n\n## Impact\n", encoding="utf-8")
        (self.repo / ".handrail.toml").write_text(
            '[issue_template_guard]\nexempt_labels = ["custom-exempt"]\n'
            'label_templates = { "ops" = "bug.md" }\ndefault_template = "bug.md"\n',
            encoding="utf-8",
        )
        bots_dir = self.home / ".orca" / "bots" / "bot1"
        bots_dir.mkdir(parents=True)
        (bots_dir / "projects.json").write_text(
            json.dumps({"projects": {"demo": {"repo": "acme/demo", "git_dir": str(self.repo)}}}),
            encoding="utf-8",
        )
        with patch.dict(os.environ, self.env):  # bot files only, never the public sample
            self.assertEqual(issue_template_lookup._projects_files(), [bots_dir / "projects.json"])
            self.assertEqual(issue_template_lookup.resolve_local_repo_root("acme/demo", self.nonrepo), self.repo.resolve())
        # Cross-repo -R and gh api from non-repo cwd
        r = run_hook(
            'gh issue create -R acme/demo -l custom-exempt -b "## ELI5\nExempt."',
            self.nonrepo, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(run_hook(
            'gh api repos/acme/demo/issues -f "body=## ELI5\nMissing impact."',
            self.nonrepo, self.env).returncode, 2)
        # Malformed [issue_template_guard] warns and defaults; corrupt user TOML fails closed
        (self.repo / ".handrail.toml").write_text('[issue_template_guard]\nexempt_labels = "bad"\n', encoding="utf-8")
        r = run_hook(
            'gh issue create -R acme/demo -b "## ELI5\nStill ok.\n## Impact\nLow."', self.nonrepo, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        (self.home / ".handrail.toml").write_text("= corrupt toml [\n", encoding="utf-8")
        self.assertEqual(run_hook(
            'gh issue create -R acme/demo -b "## ELI5\nFail closed."', self.nonrepo, self.env).returncode, 2)
        # User disable skips remote fetch completely
        (self.home / ".handrail.toml").write_text("[rules]\nissue_template_guard = false\n", encoding="utf-8")
        fake_bin = self.root / "bin"
        fake_bin.mkdir()
        (fake_bin / "gh").write_text("#!/bin/sh\nexit 99\n", encoding="utf-8")
        (fake_bin / "gh.bat").write_text("@echo off\nexit /b 99\n", encoding="utf-8")
        env_off = dict(self.env, PATH=str(fake_bin) + os.pathsep + os.environ["PATH"])
        env_off.pop("YW_ISSUE_TEMPLATE_NO_REMOTE", None)
        r = tk.smoke(HOOK, payload_for('gh issue create -R acme/unknown -t "x"', self.nonrepo),
                     env=env_off, cwd=self.nonrepo)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_remote_lookup_and_cache(self):
        self.assertEqual(issue_template_lookup.load_templates_remote("../bad"), {})
        self.assertEqual(issue_template_lookup.load_templates_remote("owner/.."), {})
        cache_dir = self.root / "cache"
        fake_bin = self.root / "fakebin"
        fake_bin.mkdir()
        resp = json.dumps({"data": {"repository": {"object": {"entries": [
            {"name": "bug.md", "type": "blob", "object": {"text": "## ELI5\n## Cause\n"}}
        ]}}}})
        py_exec = sys.executable.replace("\\", "/")
        (fake_bin / "gh").write_text(
            f"#!{py_exec}\nimport sys\nsys.stdout.write({resp!r})\n", encoding="utf-8"
        )
        if os.name == "nt":
            (fake_bin / "gh.bat").write_text(f'@"{sys.executable}" -c "import sys; sys.stdout.write({resp!r})"\n', encoding="utf-8")
        else:
            os.chmod(fake_bin / "gh", 0o755)
        if os.name == "nt":
            fake_done = subprocess.CompletedProcess([], 0, stdout=resp, stderr="")
            with patch.dict(os.environ, {"YW_ISSUE_TEMPLATE_CACHE_DIR": str(cache_dir)}, clear=False), \
                 patch.object(issue_template_lookup.subprocess, "run", return_value=fake_done):
                os.environ.pop("YW_ISSUE_TEMPLATE_NO_REMOTE", None)
                got = issue_template_lookup.load_templates_remote("acme/remote")
                self.assertIn("bug.md", got)
                self.assertTrue((cache_dir / "acme__remote.json").is_file())
            return
        old_path, old_cache, old_norem = os.environ.get("PATH", ""), os.environ.get("YW_ISSUE_TEMPLATE_CACHE_DIR"), os.environ.pop("YW_ISSUE_TEMPLATE_NO_REMOTE", None)
        try:
            os.environ["PATH"] = str(fake_bin) + os.pathsep + old_path
            os.environ["YW_ISSUE_TEMPLATE_CACHE_DIR"] = str(cache_dir)
            got = issue_template_lookup.load_templates_remote("acme/remote")
            self.assertIn("bug.md", got)
            self.assertTrue((cache_dir / "acme__remote.json").is_file())
        finally:
            os.environ["PATH"] = old_path
            if old_cache is None: os.environ.pop("YW_ISSUE_TEMPLATE_CACHE_DIR", None)
            else: os.environ["YW_ISSUE_TEMPLATE_CACHE_DIR"] = old_cache
            if old_norem is not None: os.environ["YW_ISSUE_TEMPLATE_NO_REMOTE"] = old_norem

    def test_real_process_allow_and_block(self):
        """Fresh processes: real stdin, argv and stderr, one allowed and one blocked command."""
        for text, want in (("## ELI5\nPlain.", 0), ("no heading", 2)):
            r = tk.smoke(HOOK, payload_for('gh issue create -t "x" -b "%s"' % text, self.repo),
                         env=dict(self.env, YW_ISSUE_TEMPLATE_NO_REMOTE="1"), cwd=self.repo)
            self.assertEqual(r.returncode, want, r.stderr)
            self.assertEqual(bool(r.stderr.strip()), want == 2, r.stderr)

    def test_agy_hook_dispatch(self):
        import hook as agy_hook
        import shutil
        fake_hooks = self.root / "agy_hooks"
        fake_hooks.mkdir()
        for fname in ("issue-template-guard.py", "issue_cmd_parser.py", "gh_shell_lib.py", "gh_shell_split.py", "gh_shell_lex.py", "bot_relay_shell.py", "bot_delegation_wrappers.py", "bot_delegation_quote.py", "bot_delegation_heredoc.py", "issue_atomicity.py", "text_reader.py",
                      "issue_template_lookup.py", "issue_template_validate.py", "handrail_config.py", "module_size_lib.py", "hook_io.py"):
            shutil.copy2(HOOKS_DIR / fname, fake_hooks / fname)
        (self.home / ".handrail.toml").write_text(
            "[rules]\nai_attribution = false\ngit_safety = false\n", encoding="utf-8"
        )
        env = {"HOME": str(self.home), "USERPROFILE": str(self.home), "YW_ISSUE_TEMPLATE_NO_REMOTE": "1"}
        calls = [('gh issue create -t "No ELI5" -b "hi"', False), ('gh issue create -t "Ok" -b "## ELI5\nGood."', True)]
        with patch.dict(os.environ, env), patch.object(agy_hook, "load_config", lambda: {"hooks": fake_hooks}):
            for cmd, allowed in calls:
                got = agy_hook.pre({"conversationId": "conv1", "cwd": str(self.repo),
                                    "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}})
                self.assertEqual(got is None, allowed, cmd)

    def test_real_ticket_template_with_split_first_comment(self):
        tdir = self.repo / ".github" / "ISSUE_TEMPLATE"
        tdir.mkdir(parents=True)
        real_ticket = (REPO_ROOT / ".github" / "ISSUE_TEMPLATE" / "ticket.md").read_text(encoding="utf-8")
        self.assertIn("yw-workflow:split-first", real_ticket)
        (tdir / "ticket.md").write_text(real_ticket, encoding="utf-8")

        unfilled_body = (
            "## ELI5\nFix the parser bug.\n\n"
            "## Problem\nParser fails on empty input.\n\n"
            "## Reproduction\npython3 -c 'parse(\"\")'\n\n"
            "## Acceptance criteria\n"
            "- [ ] A criterion that is objectively true or false, e.g. \"exit code 0 on 12 rows\".\n\n"
            "## Verification\npython3 -m unittest\n"
        )
        (self.repo / "unfilled.md").write_text(unfilled_body, encoding="utf-8")
        r_unfilled = run_hook('gh issue create -t "Fix" -F unfilled.md', self.repo, self.env)
        self.assertEqual(r_unfilled.returncode, 2, r_unfilled.stderr)

        routine_body = (
            "## ELI5\nFix the parser bug.\n\n"
            "## Problem\nParser fails on empty input.\n\n"
            "## Reproduction\npython3 -c 'parse(\"\")'\n\n"
            "## Acceptance criteria\n"
            "- [ ] Empty input returns an empty list with exit code 0.\n\n"
            "## Verification\npython3 -m unittest\n"
        )
        (self.repo / "routine.md").write_text(routine_body, encoding="utf-8")
        r_routine = run_hook('gh issue create -t "Fix" -F routine.md', self.repo, self.env)
        self.assertEqual(r_routine.returncode, 0, r_routine.stderr)


if __name__ == "__main__":
    unittest.main()
