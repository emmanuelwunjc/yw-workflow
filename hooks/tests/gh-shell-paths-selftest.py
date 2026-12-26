#!/usr/bin/env python3
"""Self-test for gh_shell_lib path joining and cd/pushd/popd flag handling."""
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
sys.path.insert(0, str(HOOKS_DIR))
sys.path.insert(0, str(TESTS_DIR))

import gh_shell_lib  # noqa: E402
import inprocess_hook_testkit as tk  # noqa: E402

STRIP_PREFIXES = ("GIT_", "GH_", "SKIP_", "HUMAN_", "YW_", "AGY_")


def _first_gh(command, cwd):
    rows = list(gh_shell_lib.iter_gh_commands(command, cwd))
    if not rows:
        raise AssertionError(f"no gh command yielded for {command!r}")
    return rows[0]


def _payload(command, cwd):
    return json.dumps(
        {"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}}
    )


def _init_repo(path):
    subprocess.run(
        ["git", "init", "-q", str(path)],
        check=True,
        encoding="utf-8",
        errors="replace",
    )


class GhShellPathsTests(unittest.TestCase):
    def setUp(self):
        self._saved_env = dict(os.environ)
        for key in list(os.environ):
            if key.startswith(STRIP_PREFIXES):
                os.environ.pop(key, None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._saved_env)

    def test_cd_flags_and_invalid_forms(self):
        start = "/work/start"
        target = "/work/repo"
        cases = (
            (f"cd -P {target} && gh pr list", target),
            (f"cd -L {target} && gh pr list", target),
            (f"cd -e {target} && gh pr list", target),
            (f"cd -@ {target} && gh pr list", target),
            (f"cd -P -e {target} && gh pr list", target),
            (f"cd -Pe {target} && gh pr list", target),
            (f"cd -- {target} && gh pr list", target),
            (f"cd -P -- {target} && gh pr list", target),
            ("cd -- -weird && gh pr list", "/work/start/-weird"),
            ("cd -P && gh pr list", start),
            ("cd -- && gh pr list", start),
            # Known limit: OLDPWD is not tracked, so cd - keeps the current folder.
            ("cd - && gh pr list", start),
            (f"cd -n {target} && gh pr list", start),
            ("cd -n && gh pr list", start),
            (f"cd -Px {target} && gh pr list", start),
            ("cd -Px && gh pr list", start),
        )
        for cmd, want in cases:
            _, _, cwd, _, _, _ = _first_gh(cmd, start)
            self.assertEqual(cwd, want, cmd)

    def test_pushd_and_popd_flags(self):
        start = "/work/start"
        other = "/work/other"
        third = "/work/third"
        cases = (
            (f"pushd -n {other} && gh pr list", start),
            (f"pushd -n -- {other} && gh pr list", start),
            (f"pushd -n {other} && popd && gh pr list", other),
            (f"pushd {other} && gh pr list", other),
            (f"pushd -- {other} && gh pr list", other),
            ("pushd -- -n && gh pr list", "/work/start/-n"),
            (f"pushd {other} && popd -n && gh pr list", other),
            (f"pushd {other} && popd && gh pr list", start),
            (f"pushd {other} && popd +0 && gh pr list", start),
            (f"pushd {other} && popd -0 && gh pr list", other),
            (f"pushd {other}; pushd {third}; popd +1; popd; gh pr list", start),
            (f"pushd {other}; pushd {third}; popd -0; popd; gh pr list", other),
            (f"pushd {other}; pushd {third}; popd -1; popd; gh pr list", start),
            (f"pushd {other}; pushd {third}; popd -2; gh pr list", other),
            (f"pushd {other} && popd >/dev/null 2>&1 && gh pr list", start),
            (f"pushd {other} && popd 2>/dev/null && gh pr list", start),
            (f"pushd {other} && popd &>/dev/null && gh pr list", start),
            (f"pushd {other} && popd >&2 && gh pr list", start),
            (f"pushd {other} >/dev/null 2>&1; popd >/dev/null 2>&1; gh pr list", start),
            (f"pushd {other}; popd\ngit add -A && gh pr list", start),
            (f"pushd {other}; popd\ngit status --short && gh pr list", start),
            (f"pushd {other}; popd\ngit push -u && gh pr list", start),
            (f"pushd {other}; popd -n\ngit add -A && gh pr list", other),
            (f"pushd {other}; pushd {third}; popd +1\ngit add -A && popd && gh pr list", start),
            (f"pushd -P {other} && gh pr list", start),
            # Known limit: pushd stack rotation (+N/-N) is not simulated and keeps the current folder.
            ("pushd +1 && gh pr list", start),
            (f"pushd {other} && pushd +1 && gh pr list", other),
            (f"pushd {other} && popd +1 && gh pr list", other),
        )
        for cmd, want in cases:
            _, _, cwd, _, _, _ = _first_gh(cmd, start)
            self.assertEqual(cwd, want, cmd)

    def test_windows_env_iter_and_heredoc_lookup(self):
        os.environ["YW_HOOK_WINDOWS"] = "1"
        start = "/c/work/start"
        norm_start = "C:/work/start"
        cases = (
            ("cd /c/Users/repo && gh pr list", "C:/Users/repo"),
            ("cd -P /c/Users/repo && gh pr list", "C:/Users/repo"),
            ("cd -- /C && gh pr list", "C:/"),
            ("cd /d/proj/sub && gh pr list", "D:/proj/sub"),
            ("env -C /c/Users/repo gh pr list", "C:/Users/repo"),
            ("env --chdir=/d/work gh pr list", "D:/work"),
            ("pushd -n /c/Users/other && gh pr list", norm_start),
            ("pushd -n /c/Users/other && popd && gh pr list", "C:/Users/other"),
        )
        for cmd, want in cases:
            _, _, cwd, _, _, _ = _first_gh(cmd, start)
            self.assertEqual(cwd, want, cmd)

        heredoc_cmd = (
            "cat <<'EOF' > /c/Users/repo/body.md && gh pr create -F C:/Users/repo/body.md\n"
            "## ELI5\n"
            "Path matching test body.\n"
            "EOF\n"
        )
        _, cmd_env, cmd_cwd, _, hfiles, stdin_txt = _first_gh(heredoc_cmd, start)
        body, err = gh_shell_lib.read_body(
            "C:/Users/repo/body.md", cmd_env, cmd_cwd, hfiles, stdin_txt
        )
        self.assertIsNone(err)
        self.assertEqual(body, "## ELI5\nPath matching test body.")

    def test_join_cwd_windows_and_posix_matrix(self):
        win_cases = (
            ("/work", "/c", "C:/"),
            ("/work", "/c/", "C:/"),
            ("/work", "/C", "C:/"),
            ("/work", "/C/", "C:/"),
            ("/work", "/c/Users/alice/repo", "C:/Users/alice/repo"),
            ("/work", "/C/Users/alice/repo", "C:/Users/alice/repo"),
            ("/work", "/d/proj", "D:/proj"),
            ("/work", "/c//Users//repo", "C:/Users/repo"),
            (r"D:\work", "sub/file.md", "D:/work/sub/file.md"),
            ("/c/Users/alice", "repo/sub", "C:/Users/alice/repo/sub"),
            ("/work", "/cd/repo", "/cd/repo"),
            ("/work", "/code/repo", "/code/repo"),
            ("/work", "//server/share", "//server/share/"),
            ("/work", "//server/share/dir", "//server/share/dir"),
            ("/work", "//c/share", "//c/share/"),
            ("/work", r"\\server\share\dir", "//server/share/dir"),
            ("/work", "C:/already/win", "C:/already/win"),
            ("/work", r"D:\already\win", "D:/already/win"),
            ("/work", "rel/path", "/work/rel/path"),
            ("/work", "c/Users/repo", "/work/c/Users/repo"),
        )
        for base, raw, want in win_cases:
            got = gh_shell_lib.join_cwd(base, raw, windows=True)
            self.assertEqual(got, want, f"windows=True base={base!r} raw={raw!r}")

        posix_cases = (
            ("/work", "/c", "/c"),
            ("/work", "/c/", "/c"),
            ("/work", "/c/Users/repo", "/c/Users/repo"),
            ("/work", "/C/Users/repo", "/C/Users/repo"),
            ("/work", "/d/proj", "/d/proj"),
            ("/work", "/cd/repo", "/cd/repo"),
        )
        for base, raw, want in posix_cases:
            got = gh_shell_lib.join_cwd(base, raw, windows=False)
            self.assertEqual(got, want, f"windows=False base={base!r} raw={raw!r}")

    def test_unknown_user_tilde_does_not_crash(self):
        for win in (False, True):
            got = gh_shell_lib.join_cwd("/work", "~unknownuser/repo", windows=win)
            self.assertIn("unknownuser", got)
            if os.name != "nt":
                self.assertEqual(got, "/work/~unknownuser/repo")

        with patch.object(os.path, "expanduser", side_effect=RuntimeError("no home")):
            got_posix = gh_shell_lib.join_cwd("/work", "~unknownuser/repo", windows=False)
            got_win = gh_shell_lib.join_cwd("/work", "~unknownuser/repo", windows=True)
        self.assertIn("unknownuser", got_posix)
        self.assertIn("unknownuser", got_win)

    @unittest.skipIf(sys.version_info < (3, 10), "pr/issue cmd parsers require Python 3.10+")
    def test_inprocess_guards_track_cd_and_pushd_flags(self):
        pr_guard = tk.load("pr_template_guard_paths", HOOKS_DIR / "pr-template-guard.py")
        issue_guard = tk.load("issue_template_guard_paths", HOOKS_DIR / "issue-template-guard.py")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            _init_repo(repo)
            nonrepo = root / "nonrepo"
            nonrepo.mkdir()
            home = root / "home"
            home.mkdir()

            pr_tmpl_dir = repo / ".github"
            pr_tmpl_dir.mkdir(parents=True, exist_ok=True)
            (pr_tmpl_dir / "pull_request_template.md").write_text(
                "## ELI5\n\n## Summary\n",
                encoding="utf-8",
            )
            issue_tmpl_dir = pr_tmpl_dir / "ISSUE_TEMPLATE"
            issue_tmpl_dir.mkdir(parents=True, exist_ok=True)
            (issue_tmpl_dir / "bug.md").write_text(
                "---\nname: Bug\nlabels: bug\n---\n## ELI5\n\n## Impact\n",
                encoding="utf-8",
            )

            env = {
                "HOME": str(home), "USERPROFILE": str(home),
                "YW_PR_TEMPLATE_NO_REMOTE": "1",
                "YW_ISSUE_TEMPLATE_NO_REMOTE": "1",
            }
            repo_arg = repo.as_posix()
            nonrepo_arg = nonrepo.as_posix()

            pr_missing = f'cd -P "{repo_arg}" && gh pr create -t "Fix" -b "## ELI5\nOnly eli5."'
            pr_complete = f'cd -P "{repo_arg}" && gh pr create -t "Fix" -b "## ELI5\nOk.\n## Summary\nDone."'
            res_pr_missing = tk.call(
                pr_guard.main, stdin=_payload(pr_missing, nonrepo), env=env, cwd=nonrepo
            )
            res_pr_complete = tk.call(
                pr_guard.main, stdin=_payload(pr_complete, nonrepo), env=env, cwd=nonrepo
            )
            self.assertEqual(res_pr_missing.returncode, 2, res_pr_missing.stderr)
            self.assertEqual(res_pr_complete.returncode, 0, res_pr_complete.stderr)

            issue_missing = f'pushd -n "{nonrepo_arg}" && gh issue create -l bug -t "Fix" -b "## ELI5\nOnly eli5."'
            issue_complete = f'pushd -n "{nonrepo_arg}" && gh issue create -l bug -t "Fix" -b "## ELI5\nOk.\n## Impact\nLow."'
            res_issue_missing = tk.call(
                issue_guard.main, stdin=_payload(issue_missing, repo), env=env, cwd=repo
            )
            res_issue_complete = tk.call(
                issue_guard.main, stdin=_payload(issue_complete, repo), env=env, cwd=repo
            )
            self.assertEqual(res_issue_missing.returncode, 2, res_issue_missing.stderr)
            self.assertEqual(res_issue_complete.returncode, 0, res_issue_complete.stderr)

            redir_prefix = f'pushd "{nonrepo_arg}" >/dev/null 2>&1; popd >/dev/null 2>&1; '
            pr_redir_missing = redir_prefix + 'gh pr create -t "Fix" -b "## ELI5\nOnly eli5."'
            issue_redir_missing = redir_prefix + 'gh issue create -l bug -t "Fix" -b "## ELI5\nOnly eli5."'
            res_pr_redir = tk.call(
                pr_guard.main, stdin=_payload(pr_redir_missing, repo), env=env, cwd=repo
            )
            res_issue_redir = tk.call(
                issue_guard.main, stdin=_payload(issue_redir_missing, repo), env=env, cwd=repo
            )
            self.assertEqual(res_pr_redir.returncode, 2, res_pr_redir.stderr)
            self.assertEqual(res_issue_redir.returncode, 2, res_issue_redir.stderr)

            nl_prefix = f'pushd "{nonrepo_arg}" >/dev/null 2>&1; popd\ngit add -A && '
            pr_nl_missing = nl_prefix + 'gh pr create -t "Fix" -b "## ELI5\nOnly eli5."'
            issue_nl_missing = nl_prefix + 'gh issue create -l bug -t "Fix" -b "## ELI5\nOnly eli5."'
            res_pr_nl = tk.call(
                pr_guard.main, stdin=_payload(pr_nl_missing, repo), env=env, cwd=repo
            )
            res_issue_nl = tk.call(
                issue_guard.main, stdin=_payload(issue_nl_missing, repo), env=env, cwd=repo
            )
            self.assertEqual(res_pr_nl.returncode, 2, res_pr_nl.stderr)
            self.assertEqual(res_issue_nl.returncode, 2, res_issue_nl.stderr)


if __name__ == "__main__":
    unittest.main()
