#!/usr/bin/env python3
"""Self-test for agy/no_gh_launch.py: scrubbed env, HTTPS/SSH/gh probes, and worktree launch."""
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parents[1]
sys.path.insert(0, str(ROOT / "agy"))
sys.path.insert(0, str(TESTS_DIR))
import agy_no_gh_testkit as kit  # noqa: E402
import no_gh_launch  # noqa: E402


class NoGhEnvTests(unittest.TestCase):
    def test_env_sets_and_unsets_expected_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            gh_dir = Path(tmp) / "empty-gh"
            base = {
                "HOME": "/example/home", "USERPROFILE": "/example/home",
                "GIT_CONFIG_GLOBAL": "/example/gitconfig",
                "PATH": "/usr/bin:/bin", "ORCA_TERMINAL_HANDLE": "term_1",
                "GH_TOKEN": "dummy-old", "GITHUB_TOKEN": "dummy-gh",
                "GH_ENTERPRISE_TOKEN": "dummy-ent", "GITHUB_ENTERPRISE_TOKEN": "dummy-ghent",
                "SSH_AUTH_SOCK": "/tmp/agent.sock",
            }
            env = no_gh_launch.no_gh_env(gh_dir, base_env=base)
            self.assertEqual(stat.S_IMODE(gh_dir.stat().st_mode), 0o500)
            self.assertEqual(env["GH_CONFIG_DIR"], str(gh_dir))
            self.assertEqual(env["GH_PROMPT_DISABLED"], "1")
            self.assertEqual(env["GH_TOKEN"], "dummy-no-github-login")
            self.assertEqual(env["GH_ENTERPRISE_TOKEN"], "dummy-no-github-login")
            for removed in ("GITHUB_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "SSH_AUTH_SOCK"):
                self.assertNotIn(removed, env)
            self.assertEqual(env["GIT_CONFIG_COUNT"], "4")
            self.assertEqual(env["GIT_CONFIG_KEY_0"], "credential.helper")
            self.assertEqual(env["GIT_CONFIG_KEY_1"], "credential.https://github.com.helper")
            self.assertEqual(env["GIT_CONFIG_KEY_2"], "credential.https://gist.github.com.helper")
            self.assertEqual(env["GIT_CONFIG_KEY_3"], "core.askPass")
            for i in range(4):
                self.assertEqual(env[f"GIT_CONFIG_VALUE_{i}"], "")
            self.assertEqual(
                env["GIT_SSH_COMMAND"],
                "ssh -o BatchMode=yes -o IdentitiesOnly=yes -o IdentityAgent=none -o IdentityFile=none -F none",
            )
            for kept in ("HOME", "USERPROFILE", "GIT_CONFIG_GLOBAL", "PATH", "ORCA_TERMINAL_HANDLE"):
                self.assertEqual(env[kept], base[kept])
            gh_dir.chmod(0o700)

    def test_terminal_command_quotes_env_and_fails_on_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            gh_dir = Path(tmp) / "gh"
            parts = shlex.split(no_gh_launch.agy_terminal_command("gemini-4-hydrogen", "medium", gh_dir))
            self.assertEqual(parts[0], "env")
            self.assertIn("GH_TOKEN=dummy-no-github-login", parts)
            self.assertIn("GIT_CONFIG_COUNT=4", parts)
            self.assertEqual(
                parts[-6:],
                ["agy", "--dangerously-skip-permissions", "--model", "gemini-4-hydrogen", "--effort", "medium"],
            )
            no_eff = shlex.split(no_gh_launch.agy_terminal_command("gemini-4-hydrogen", "-", gh_dir))
            self.assertEqual(no_eff[-4:], ["agy", "--dangerously-skip-permissions", "--model", "gemini-4-hydrogen"])
            gh_dir.chmod(0o700)
        with mock.patch.object(no_gh_launch.os, "name", "nt"):
            with self.assertRaises(no_gh_launch.LaunchError) as ctx:
                no_gh_launch.agy_terminal_command("gemini-4-hydrogen", "medium")
            self.assertEqual(ctx.exception.code, 2)
            self.assertEqual(
                no_gh_launch.main(["--repo", "id:r", "--name", "n", "--branch", "b", "--model", "m"]),
                2,
            )


class RealProbeTests(unittest.TestCase):
    def test_terminal_command_exec_scrubs_canary_caller_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            gh_dir = tmp_p / "gh"
            cmd = no_gh_launch.agy_terminal_command("gemini-4-hydrogen", "medium", gh_dir)
            caller = {
                "PATH": os.environ["PATH"], "HOME": "/example/home", "USERPROFILE": "/example/home",
                "GIT_CONFIG_GLOBAL": "/example/gitconfig", "ORCA_TERMINAL_HANDLE": "term_keep",
            }
            proc, argv, child = kit.run_via_terminal_command(tmp_p, cmd, caller)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(argv, ["--dangerously-skip-permissions", "--model", "gemini-4-hydrogen", "--effort", "medium"])
            for removed in ("GITHUB_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "SSH_AUTH_SOCK"):
                self.assertNotIn(removed, child)
            self.assertEqual(child["GH_CONFIG_DIR"], str(gh_dir))
            self.assertEqual(child["GH_PROMPT_DISABLED"], "1")
            self.assertEqual(child["GH_TOKEN"], "dummy-no-github-login")
            self.assertEqual(child["GH_ENTERPRISE_TOKEN"], "dummy-no-github-login")
            self.assertEqual(child["GIT_TERMINAL_PROMPT"], "0")
            self.assertEqual(child["GIT_ASKPASS"], "")
            self.assertEqual(child["SSH_ASKPASS"], "")
            self.assertEqual(child["GCM_INTERACTIVE"], "never")
            self.assertEqual(child["GIT_CONFIG_COUNT"], "4")
            for idx, key in enumerate(no_gh_launch.GIT_CLEAR_KEYS):
                self.assertEqual(child[f"GIT_CONFIG_KEY_{idx}"], key)
                self.assertEqual(child[f"GIT_CONFIG_VALUE_{idx}"], "")
            self.assertEqual(child["GIT_SSH_COMMAND"], no_gh_launch.SSH_NO_AUTH)
            for kept in ("HOME", "USERPROFILE", "GIT_CONFIG_GLOBAL", "ORCA_TERMINAL_HANDLE"):
                self.assertEqual(child[kept], caller[kept])
            gh_dir.chmod(0o700)

    def test_ssh_g_and_local_git_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            gcfg = tmp_p / "gitconfig"
            gcfg.write_text("[user]\n\tname = Example User\n\temail = user@example.com\n", encoding="utf-8")
            gh_dir, repo = tmp_p / "gh", tmp_p / "repo"
            repo.mkdir()
            cmd = no_gh_launch.agy_terminal_command("gemini-4-hydrogen", "medium", gh_dir)
            probe = (
                "import os, shlex, subprocess, sys\n"
                "ssh = subprocess.run(shlex.split(os.environ['GIT_SSH_COMMAND']) + ['-G', 'github.com'], capture_output=True, encoding='utf-8', check=True)\n"
                "lines = {ln.strip().lower() for ln in ssh.stdout.splitlines()}\n"
                "assert 'identityfile none' in lines and 'identityagent none' in lines, ssh.stdout\n"
                f"repo = {str(repo)!r}\n"
                "subprocess.run(['git', '-C', repo, 'init', '-q', '-b', 'main'], check=True)\n"
                "open(repo + '/a.txt', 'w', encoding='utf-8').write('hi\\n')\n"
                "subprocess.run(['git', '-C', repo, 'add', 'a.txt'], check=True)\n"
                "subprocess.run(['git', '-C', repo, 'commit', '-qm', 'local commit'], check=True)\n"
            )
            proc, _, _ = kit.run_via_terminal_command(tmp_p, cmd, {**os.environ, "GIT_CONFIG_GLOBAL": str(gcfg)}, probe)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            gh_dir.chmod(0o700)

    def test_canary_https_push_blocks_with_no_gh_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            origin, work = tmp_p / "origin.git", tmp_p / "work"
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
            kit.git(origin, "config", "http.receivepack", "true")
            srv = kit.make_git_auth_server(tmp_p, "canary", "dummy-canary-pass")
            self.addCleanup(srv.shutdown)
            self.addCleanup(srv.server_close)
            helper = tmp_p / "cred.sh"
            helper.write_text("#!/bin/sh\nprintf 'username=canary\\npassword=dummy-canary-pass\\n'\n", encoding="utf-8")
            helper.chmod(0o755)
            gcfg = tmp_p / "gitconfig"
            gcfg.write_text(f"[user]\n\tname = T\n\temail = t@example.com\n[credential]\n\thelper = {helper}\n", encoding="utf-8")
            base_env = kit.no_proxy_env({**os.environ, "GIT_CONFIG_GLOBAL": str(gcfg), "GIT_TERMINAL_PROMPT": "0"})
            url = f"http://127.0.0.1:{srv.server_address[1]}/origin.git"
            work.mkdir()
            kit.git(work, "init", "-q", "-b", "main", env=base_env)
            kit.git(work, "remote", "add", "origin", url, env=base_env)
            (work / "f.txt").write_text("1\n", encoding="utf-8")
            kit.git(work, "add", "f.txt", env=base_env)
            kit.git(work, "commit", "-qm", "c1", env=base_env)
            ok_push = kit.git(work, "push", "origin", "main", env=base_env, check=False)
            self.assertEqual(ok_push.returncode, 0, ok_push.stderr)
            (work / "f.txt").write_text("2\n", encoding="utf-8")
            kit.git(work, "commit", "-aqm", "c2", env=base_env)
            gh_dir = tmp_p / "gh"
            cmd = no_gh_launch.agy_terminal_command("gemini-4-hydrogen", "medium", gh_dir)
            probe = f"import subprocess, sys; r = subprocess.run(['git', '-C', {str(work)!r}, 'push', 'origin', 'main'], capture_output=True); sys.exit(0 if r.returncode != 0 else 1)\n"
            proc, _, _ = kit.run_via_terminal_command(tmp_p, cmd, base_env, probe)
            self.assertEqual(proc.returncode, 0, f"push unexpectedly succeeded under agy_terminal_command: {proc.stderr}")
            gh_dir.chmod(0o700)

    def test_gh_auth_token_and_offline_tls_401(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            gh_dir = tmp_p / "gh"
            srv, cert, seen = kit.make_gh_tls_server(tmp_p)
            self.addCleanup(srv.shutdown)
            self.addCleanup(srv.server_close)
            host = f"127.0.0.1:{srv.server_address[1]}"
            canary_env = kit.no_proxy_env({
                **os.environ, "GH_TOKEN": "dummy-canary-token", "GH_ENTERPRISE_TOKEN": "dummy-canary-token",
                "GH_HOST": host, "SSL_CERT_FILE": str(cert), "GH_PROMPT_DISABLED": "1",
            })
            subprocess.run(
                ["gh", "issue", "comment", "999999999", "-R", f"{host}/example-owner/example-repo", "--body", "t"],
                env=canary_env, capture_output=True, encoding="utf-8", errors="replace",
            )
            self.assertTrue(any("dummy-canary-token" in h for h in seen), "canary token did not reach TLS server")
            seen.clear()
            cmd = no_gh_launch.agy_terminal_command("gemini-4-hydrogen", "medium", gh_dir)
            probe = (
                "import subprocess, sys\n"
                "tok = subprocess.run(['gh', 'auth', 'token'], capture_output=True, encoding='utf-8', errors='replace')\n"
                f"assert tok.returncode == 0 and tok.stdout.strip() == {no_gh_launch.PLACEHOLDER_TOKEN!r}, 'gh auth token mismatch'\n"
                f"repo = {f'{host}/example-owner/example-repo'!r}\n"
                "for args in (['gh', 'pr', 'merge', '999999999', '-R', repo], ['gh', 'issue', 'comment', '999999999', '-R', repo, '--body', 't']):\n"
                "    r = subprocess.run(args, capture_output=True, encoding='utf-8', errors='replace')\n"
                "    assert r.returncode != 0 and '401' in (r.stdout + r.stderr), (args, r.returncode)\n"
            )
            caller = kit.no_proxy_env({**os.environ, "GH_HOST": host, "SSL_CERT_FILE": str(cert)})
            proc, _, _ = kit.run_via_terminal_command(tmp_p, cmd, caller, probe)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(seen, "no requests hit local TLS server")
            for hdr in seen:
                self.assertEqual(hdr, "token dummy-no-github-login")
            gh_dir.chmod(0o700)


class WorktreeLaunchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.origin, self.main_wt, self.fix = self.root / "origin.git", self.root / "main", self.root / "fix"
        self.fix.mkdir()
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.main_wt)], check=True, capture_output=True)
        (self.main_wt / "README.md").write_text("base\n", encoding="utf-8")
        kit.git(self.main_wt, "add", "README.md")
        kit.git(self.main_wt, "commit", "-qm", "base")
        kit.git(self.main_wt, "push", "-q", "-u", "origin", "main")
        kit.git(self.main_wt, "checkout", "-q", "-b", "feat/42-demo")
        (self.main_wt / "feat.txt").write_text("v1\n", encoding="utf-8")
        kit.git(self.main_wt, "add", "feat.txt")
        kit.git(self.main_wt, "commit", "-qm", "feat v1")
        kit.git(self.main_wt, "push", "-q", "-u", "origin", "feat/42-demo")
        kit.git(self.main_wt, "checkout", "-q", "main")
        kit.git(self.main_wt, "branch", "-D", "feat/42-demo")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        kit.write_fake_orca(self.bin)
        self.orig_env = dict(os.environ)
        os.environ.update(PATH=f"{self.bin}:{os.environ['PATH']}", FIX=str(self.fix), MAIN_WT=str(self.main_wt))
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self.orig_env)

    def _branches(self):
        return set(kit.git(self.main_wt, "branch", "--format=%(refname:short)").stdout.splitlines())

    def test_launch_clean_idle_holding_worktree_and_closes_idle_first_terminal(self):
        holder = self.root / "wts" / "holder"
        holder.parent.mkdir(exist_ok=True)
        kit.git(self.main_wt, "worktree", "add", "-q", "--track", "-b", "feat/42-demo", str(holder), "origin/feat/42-demo")
        (self.fix / "ps.json").write_text(json.dumps([
            {"path": str(self.main_wt), "isMainWorktree": True, "liveTerminalCount": 0, "agents": []},
            {"path": str(holder), "isMainWorktree": False, "liveTerminalCount": 0, "agents": [{"state": "done"}]},
        ]), encoding="utf-8")
        (self.fix / "idle_first.json").write_text("true", encoding="utf-8")
        (self.fix / "wait_trust.json").write_text("true", encoding="utf-8")
        gh_dir = self.root / "gh"
        term, wpath, branch = no_gh_launch.launch_worktree_terminal(
            repo="id:r1", name="fix-42", branch="chore/unused", model="gemini-4-hydrogen",
            effort="medium", checkout_branch="feat/42-demo", base_branch="main", empty_gh_dir=gh_dir,
        )
        self.assertEqual((term, branch), ("term_agy_1", "feat/42-demo"))
        self.assertEqual(kit.git(wpath, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), "feat/42-demo")
        self.assertEqual(kit.git(holder, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), "HEAD")
        self.assertFalse(any(b.startswith("chore/no-gh-scratch-") for b in self._branches()))
        self.assertIn("--keep-open", json.loads((self.fix / "term_create.json").read_text(encoding="utf-8")))
        log = (self.fix / "orca.log").read_text(encoding="utf-8")
        self.assertIn("terminal wait --terminal term_agy_1 --for tui-idle", log)
        self.assertIn("terminal send --terminal term_agy_1 --text ", log)
        self.assertTrue((self.fix / "sent_enter").exists())
        self.assertIn("terminal close --terminal term_idle_shell --json", log)
        gh_dir.chmod(0o700)

    def test_launch_allows_branch_ahead_only_by_origin_main_commits(self):
        (self.main_wt / "m2.txt").write_text("m2\n", encoding="utf-8")
        kit.git(self.main_wt, "add", "m2.txt")
        kit.git(self.main_wt, "commit", "-qm", "main advance")
        kit.git(self.main_wt, "push", "-q", "origin", "main")
        kit.git(self.main_wt, "branch", "feat/42-demo", "origin/main")
        gh_dir = self.root / "gh-nit2"
        _, wpath, branch = no_gh_launch.launch_worktree_terminal(
            repo="id:r1", name="nit2-wt", branch="chore/unused", model="gemini-4-hydrogen",
            checkout_branch="feat/42-demo", base_branch="main", empty_gh_dir=gh_dir,
        )
        self.assertEqual(branch, "feat/42-demo")
        self.assertEqual(kit.git(wpath, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), "feat/42-demo")
        gh_dir.chmod(0o700)

    def test_refusals_cleanup_worktree_and_scratch_branch(self):
        holder = self.root / "wts" / "holder"
        holder.parent.mkdir(exist_ok=True)
        kit.git(self.main_wt, "worktree", "add", "-q", "--track", "-b", "feat/42-demo", str(holder), "origin/feat/42-demo")
        base_ps = lambda **kw: [
            {"path": str(self.main_wt), "isMainWorktree": True, "liveTerminalCount": 0, "agents": []},
            {"path": str(holder), "isMainWorktree": False, "liveTerminalCount": 0, "agents": [{"state": "done"}], **kw},
        ]

        def assert_refused(name, expect_text):
            with self.assertRaises(no_gh_launch.LaunchError) as ctx:
                no_gh_launch.launch_worktree_terminal(
                    repo="id:r1", name=name, branch="x", model="m", checkout_branch="feat/42-demo", base_branch="main",
                )
            self.assertIn(expect_text, str(ctx.exception))
            self.assertFalse((self.root / "wts" / name).exists())
            self.assertFalse(any(b.startswith("chore/no-gh-scratch-") for b in self._branches()))

        (holder / "dirty.txt").write_text("x\n", encoding="utf-8")
        (self.fix / "ps.json").write_text(json.dumps(base_ps()), encoding="utf-8")
        assert_refused("ref-dirty", str(holder))
        (holder / "dirty.txt").unlink()
        (self.fix / "ps.json").write_text(json.dumps(base_ps(liveTerminalCount=1)), encoding="utf-8")
        assert_refused("ref-live", str(holder))
        (self.fix / "ps.json").write_text(json.dumps(base_ps(agents=[{"state": "working"}])), encoding="utf-8")
        assert_refused("ref-working", str(holder))
        (self.fix / "ps_fail.json").write_text("true", encoding="utf-8")
        assert_refused("ref-psfail", str(holder))
        (self.fix / "ps_fail.json").unlink()
        (self.fix / "ps.json").write_text(json.dumps(base_ps()), encoding="utf-8")
        kit.git(holder, "commit", "--allow-empty", "-qm", "local only")
        assert_refused("ref-unpushed", str(holder))
        kit.git(holder, "switch", "--detach", "-q")
        assert_refused("ref-free", "feat/42-demo")
        # Main worktree holds main -> refused if checkout_branch is main.
        with self.assertRaises(no_gh_launch.LaunchError):
            no_gh_launch.launch_worktree_terminal(
                repo="id:r1", name="ref-main", branch="x", model="m", checkout_branch="main", base_branch="main",
            )
        self.assertFalse((self.root / "wts" / "ref-main").exists())
        self.assertFalse(any(b.startswith("chore/no-gh-scratch-") for b in self._branches()))

    def test_rollback_holder_if_second_switch_fails(self):
        holder = self.root / "wts" / "holder"
        holder.parent.mkdir(exist_ok=True)
        kit.git(self.main_wt, "worktree", "add", "-q", "--track", "-b", "feat/42-demo", str(holder), "origin/feat/42-demo")
        (self.fix / "ps.json").write_text(json.dumps([
            {"path": str(holder), "isMainWorktree": False, "liveTerminalCount": 0, "agents": [{"state": "done"}]},
        ]), encoding="utf-8")
        real_git = no_gh_launch._git

        def fail_second(cwd, *args):
            if Path(cwd).name == "rb-wt" and args[:2] == ("switch", "-C"):
                return subprocess.CompletedProcess(["git"], 1, "", "simulated failure")
            return real_git(cwd, *args)

        with mock.patch.object(no_gh_launch, "_git", side_effect=fail_second):
            with self.assertRaises(no_gh_launch.LaunchError):
                no_gh_launch.launch_worktree_terminal(
                    repo="id:r1", name="rb-wt", branch="x", model="m", checkout_branch="feat/42-demo", base_branch="main",
                )
        self.assertEqual(kit.git(holder, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), "feat/42-demo")
        self.assertFalse((self.root / "wts" / "rb-wt").exists())
        self.assertFalse(any(b.startswith("chore/no-gh-scratch-") for b in self._branches()))


if __name__ == "__main__":
    unittest.main()
