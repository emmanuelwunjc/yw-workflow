#!/usr/bin/env python3
"""Fakes and a temporary home for local-report-selftest.py, which holds the cases.

`World` owns one temporary folder: a HOME, a fake `gh` and `orca`, git clones
and the setting files. The hook runs in this process through
require_review_testkit.py. The other programs run as real processes.
"""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

from require_review_testkit import in_process

ROOT = pathlib.Path(__file__).resolve().parents[2]
HOOKS, TOOL = ROOT / "hooks", ROOT / "tools" / "local_review.py"
REPO, OTHER, SHA = "acme-org/lantern-kiln", "acme-org/paper-boat", "ab12" * 10

# FAKE_VIEW names the repo that `gh pr view` and `gh repo view` answer with ("" fails
# both). The diff is FAKE_FILE with one changed line, and the reviews hold a bot PASS.
FAKE_GH = r'''
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GH_LOG"], "a") as log:
    log.write(" ".join(args) + "\n")
view = os.environ.get("FAKE_VIEW", "")
if args[0] == "api":
    path = args[1]
    bot = {"id": 1, "state": "COMMENTED", "body": "PASS", "commit_id": "h1", "submitted_at": "t",
           "user": {"login": "yiming-reviewer[bot]"}}
    out = ([{"filename": os.environ.get("FAKE_FILE", "a.py"), "additions": int(os.environ.get("FAKE_LINES", "1")),
             "deletions": 0}] if path.endswith("/files") else
           [bot] if path.endswith("/reviews") else [] if path.endswith("/events") else {"base": {"ref": "main"}, "head": {"sha": "h1"}, "changed_files": 1})
    print(json.dumps([out] if "--slurp" in args else out))
elif "url" in args or "nameWithOwner" in args:
    if not view:
        sys.exit(1)
    print("https://github.com/%s/pull/24" % view if "url" in args else view)
'''

# Load agy/hook.py, let it select the guards, and run the review guard only.
AGY = r'''
import importlib.util, json, pathlib, sys
adapter, hooks, command, cwd = sys.argv[1:5]
spec = importlib.util.spec_from_file_location("agy_hook", adapter)
agy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agy)
p = {"hooks": pathlib.Path(hooks)}
payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd, "session_id": "c1"}
hc, policy = agy._load_policy(p, cwd=cwd)
on = agy._rule_enabled(hc, policy, "require_review")
found = [g for g in agy._global_pre_guards(p, payload, hc=hc, policy=policy) if g.name == "require-code-review.py"]
print(json.dumps([on, agy.run_guard(found[0], payload)[0] if found else "not run"]))
'''

ORCA = r'''#!/bin/bash
case "$1 $2" in
  "worktree create") echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "worktree ps") echo '{"result":{"worktrees":[],"truncated":false}}' ;;
  "orchestration worker-start") echo x >> "$STARTS"; echo "dispatchId=d1 workspace=id::/w/1" ;;
esac
'''

# `gh` for the shell scripts: it logs, and answers what review-spec.sh reads.
SHELL_GH = r'''#!/bin/bash
echo "$*" >> "$GH_LOG"
case "$*" in *headRefName*) echo topic ;; *headRefOid*) echo h1 ;; *body*) echo "A ticket body" ;; esac
'''


def script(path: pathlib.Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    path.chmod(0o755)


def find_bash():
    """Git Bash on Windows, where System32 holds a different `bash`."""
    if os.name != "nt":
        return shutil.which("bash")
    git = shutil.which("git")
    found = git and pathlib.Path(git).resolve().parents[1] / "bin" / "bash.exe"
    return str(found) if found and found.is_file() else None


class World:
    def __init__(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.home, self.bin, self.log = self.tmp / "home", self.tmp / "bin", self.tmp / "gh.log"
        self.reports = self.tmp / "review-reports"
        for d in (self.home, self.bin, self.tmp / "plain"):
            d.mkdir()
        script(self.bin / "gh", SHELL_GH)
        script(self.bin / "orca", ORCA)
        self.env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home), GH_LOG=str(self.log),
                        GH_CONFIG_DIR=str(self.tmp / "gh-config"), PYTHONUTF8="1",
                        PATH=str(self.bin) + os.pathsep + os.environ["PATH"])
        for name in ("GH_REPO", "GH_HOST", "GH_TOKEN", "GITHUB_TOKEN", "SKIP_REVIEW_GATE", "SKIP_HANDOFF_CHECK"):
            self.env.pop(name, None)
        self.hook_run = in_process(HOOKS / "require-code-review.py", FAKE_GH)
        self.listed_dir = self.clone("lantern", REPO)
        self.other_dir = self.clone("boat", OTHER)

    def clone(self, name: str, repo: str) -> pathlib.Path:
        path = self.tmp / name
        subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True, env=self.env)
        subprocess.run(["git", "-C", str(path), "remote", "add", "origin",
                        "https://github.com/%s.git" % repo], check=True, env=self.env)
        return path

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # --- the setting ---------------------------------------------------------
    def setting(self, toml=None, js=None) -> None:
        for name, text in ((".handrail.toml", toml), (".handrail.json", js)):
            path = self.home / name
            if path.is_dir():
                path.rmdir()
            elif path.exists():
                path.chmod(0o600)
                path.unlink()
            if text is not None:
                path.write_text(text, encoding="utf-8")

    def table(self, repo=REPO, folder=None, extra="") -> str:
        return extra + '[local_review]\n"%s" = "%s"\n' % (repo, folder or self.reports.as_posix())

    # --- the programs --------------------------------------------------------
    def logged(self) -> list:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.is_file() else []

    def hook(self, command: str, cwd=None, view=OTHER, argv=(), **env):
        """(exit code, stderr, gh calls) of the merge hook."""
        self.log.unlink(missing_ok=True)
        cwd = cwd or self.tmp / "plain"
        event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)})
        done = self.hook_run(event, str(cwd), dict(self.env, FAKE_VIEW=view, **env), argv)
        return done.returncode, done.stderr, self.logged()

    def run(self, argv: list, stdin="", env=None, cwd=None):
        self.log.unlink(missing_ok=True)
        return subprocess.run([str(a) for a in argv], input=stdin, capture_output=True, encoding="utf-8",
                              errors="replace", env=dict(self.env, **(env or {})),
                              cwd=str(cwd or self.tmp / "plain"), timeout=60)

    def tool(self, *args, **kwargs):
        return self.run([sys.executable, "-I", TOOL, *args], **kwargs)

    def write(self, body: bytes, sha=SHA, ticket="#24", verdict="PASS", repo=REPO):
        path = self.tmp / "body.md"
        path.write_bytes(body)
        return self.tool("write", repo, "--sha", sha, "--ticket", ticket, "--verdict", verdict,
                         "--file", path)

    def handoff(self, event: str, cwd) -> str:
        done = self.run([sys.executable, HOOKS / "handoff-freshness.py"],
                        stdin=json.dumps({"hook_event_name": event, "session_id": os.urandom(8).hex()}), cwd=cwd)
        return done.stdout

    def agy(self, hooks: pathlib.Path, command: str, cwd=None):
        """(rule value, refusal) of the review guard, as agy/hook.py selects and runs it.

        Only that guard runs: on Windows, agy starts the .sh guards with the WSL bash.
        """
        done = self.run([sys.executable, "-c", AGY, ROOT / "agy" / "hook.py", hooks, command,
                         cwd or self.tmp / "plain"], env={"FAKE_VIEW": ""})
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    def loop(self, name: str, *args, repo=REPO, check=True, root=ROOT, path=None):
        """Run one orca/loop script for project alpha, whose repo is `repo`."""
        bot = self.tmp / "bot"
        bot.mkdir(exist_ok=True)
        (bot / "projects.json").write_text(json.dumps({"projects": {"alpha": {
            "repo": repo, "orca_repo_id": "rid", "pr_cap": 1, "review_check": check,
            "git_dir": "~/code/alpha", "review_rules": "Block on a lost record."}}}), encoding="utf-8")
        (bot / "spec").write_text("fix #24\n", encoding="utf-8")
        args = [str(bot / "spec") if a == "SPEC" else a for a in args]
        extra = {"PATH": str(path) + os.pathsep + self.env["PATH"]} if path else {}
        return self.run([find_bash(), (root / "orca" / "loop" / name).as_posix(), *args], env={**extra,
            "BOT_HOME": bot.as_posix(), "PROJECTS_JSON": (bot / "projects.json").as_posix(),
            "STARTS": (bot / "starts").as_posix(), "SUBMIT_WAIT_SECS": "0", "CLOSE_POLL_SECS": "1",
            "MERGE_POLL_SECS": "0", "MERGE_HEAD_SECS": "0", "SKIP_LOOP1_GATE": "1", "DRY": ""})
