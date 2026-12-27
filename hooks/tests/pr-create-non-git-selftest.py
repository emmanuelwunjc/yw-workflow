#!/usr/bin/env python3
"""Self-tests for `gh pr create` from a non-git folder in hooks/loop1-plan-guard.py (#1052). No network."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
HOOK = ROOT / "hooks" / "loop1-plan-guard.py"
sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent), str(ROOT / "tools")]
import inprocess_hook_testkit as tk  # noqa: E402
from review_verdict import REVIEWER_LOGIN  # noqa: E402

sys.dont_write_bytecode = True
TMP = pathlib.Path(os.path.realpath(tempfile.mkdtemp(prefix="pr-create-non-git-")))
HOME_DIR = TMP / "home"
NON_GIT = TMP / "outside"
HOME_DIR.mkdir()
NON_GIT.mkdir()
(HOME_DIR / ".handrail.toml").write_text("[rules]\nloop1_plan_guard = true\n", encoding="utf-8")

guard = tk.load("loop1_non_git_create", HOOK)
PASSED = {"id": 1, "body": "PASS", "user": {"login": REVIEWER_LOGIN}, "created_at": "2026-01-01T00:00:00Z"}
API = {
    "repos/o/r/issues/5": {"labels": [], "state": "open"},
    "repos/o/r/issues/5/comments": [PASSED],
    "repos/o/r/issues/6": {"labels": [{"name": "needs-plan-review"}], "state": "open"},
    "repos/o/r/issues/6/comments": [],
}
FAILS = []


def base_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GH_", "SKIP_", "HUMAN_", "YW_", "AGY_"))}
    env.update(
        HOME=str(HOME_DIR), USERPROFILE=str(HOME_DIR),
        GIT_CONFIG_NOSYSTEM="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    env.update(extra)
    return env


def git_run(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True,
        capture_output=True,
        env=base_env(),
    )


def make_repo(name):
    repo = TMP / name
    repo.mkdir()
    git_run(repo, "init", "-q", "-b", "main", "--template=")
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-qm", "base")
    git_run(repo, "switch", "-qc", "side")
    (repo / "app.py").write_text("x = 1\n" * 30, encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-qm", "work")
    return repo


def event(command, cwd):
    return json.dumps({"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}})


def fake_gh(cmd, **kw):
    if cmd[:2] == ["gh", "api"]:
        path = cmd[2]
        if path not in API:
            return subprocess.CompletedProcess(cmd, 1, "", "HTTP 404")
        val = API[path]
        return subprocess.CompletedProcess(cmd, 0, json.dumps([val] if "--slurp" in cmd else val), "")
    if cmd[:1] == ["gh"]:
        return subprocess.CompletedProcess(cmd, 0, "", "")
    return None


def run_hook(command, cwd, runner=None, **env_extra):
    env = base_env(**env_extra)
    unset = tuple(k for k in os.environ if k.startswith(("GH_", "SKIP_", "HUMAN_", "YW_", "AGY_")) and k not in env_extra)
    with tk.patch_run(fake_gh if runner is None else runner):
        try:
            return tk.call(guard.hook, stdin=event(command, cwd), env=env, cwd=cwd, unset=unset)
        except Exception as err:
            return subprocess.CompletedProcess([], 1, "", "exception: %r" % err)


def expect(label, res, code, *must, absent=""):
    out = res.stdout + res.stderr
    missing = [text for text in must if text.lower() not in out.lower()]
    if res.returncode != code or missing or (absent and absent.lower() in out.lower()):
        FAILS.append("%s: wanted exit %s (missing %r, absent %r), got exit %s: %s"
                     % (label, code, missing, absent, res.returncode, out.strip()[-300:]))


def check_val(label, fn, want):
    try:
        got = fn()
    except Exception as err:
        FAILS.append("%s: unexpected %r" % (label, err))
        return
    if got != want:
        FAILS.append("%s: wanted %r, got %r" % (label, want, got))


def test_in_git_repo_helper():
    repo = make_repo("helper-repo")
    check_val("_in_git_repo: non-git folder is False", lambda: guard._in_git_repo(str(NON_GIT)), False)
    check_val("_in_git_repo: git repo is True", lambda: guard._in_git_repo(str(repo)), True)
    check_val("_in_git_repo: .git dir is False", lambda: guard._in_git_repo(str(repo / ".git")), False)

    def raise_oserror(cmd, **kw):
        if cmd[:1] == ["git"]:
            raise FileNotFoundError(2, "No such file or directory", "git")
        return None

    def raise_timeout(cmd, **kw):
        if cmd[:1] == ["git"]:
            raise subprocess.TimeoutExpired(cmd, 5)
        return None

    with tk.patch_run(raise_oserror):
        check_val("_in_git_repo: missing git is False", lambda: guard._in_git_repo(str(repo)), False)
    with tk.patch_run(raise_timeout):
        check_val("_in_git_repo: timeout is False", lambda: guard._in_git_repo(str(repo)), False)


def test_non_git_allows_reviewed_ticket():
    body_file = NON_GIT / "body.md"
    body_file.write_text("## ELI5\n\nFix hook.\n\nCloses #5\n", encoding="utf-8")

    expect("non-git -R with --body Closes #5",
           run_hook('gh pr create -R o/r --head feat/1 --base main --title t --body "Closes #5"', NON_GIT),
           0)
    expect("non-git -R with --body-file Closes #5",
           run_hook("gh pr create -R o/r --head feat/1 --base main --title t --body-file body.md", NON_GIT),
           0)
    expect("non-git with process env GH_REPO and Closes #5",
           run_hook('gh pr create --head feat/1 --base main --title t --body "Closes #5"', NON_GIT, GH_REPO="o/r"),
           0)
    expect("non-git with inline GH_REPO and Closes #5",
           run_hook('GH_REPO=o/r gh pr create --head feat/1 --base main --title t --body "Closes #5"', NON_GIT),
           0)

    repo = make_repo("cd-from-repo")
    expect("cd into non-git folder with -R and Closes #5",
           run_hook('cd %s && gh pr create -R o/r --head feat/1 --base main --title t --body "Closes #5"'
                    % NON_GIT.as_posix(), repo),
           0)

    direct = guard.pr_cmd_parser.PrWriteCall(
        kind="gh_pr_create", target_repo=None, effective_cwd=str(NON_GIT),
        body="Closes #5", base="main", env={"GH_REPO": "o/r"},
    )
    with tk.patch_run(fake_gh):
        check_val("pr_create_gate direct call falls back to call.env GH_REPO",
                  lambda: guard.pr_create_gate(direct), None)


def test_non_git_refuses_unreviewed_or_missing_repo():
    numstat = "cannot read `git diff --numstat`"
    expect("non-git -R without ticket closes",
           run_hook('gh pr create -R o/r --head feat/1 --base main --title t --body "no ticket"', NON_GIT),
           2, numstat, "Closes #")
    expect("non-git -R with unreviewed ticket #6",
           run_hook('gh pr create -R o/r --head feat/1 --base main --title t --body "Closes #6"', NON_GIT),
           2, numstat, "needs-plan-review")
    expect("non-git without -R and GH_REPO",
           run_hook('gh pr create --head feat/1 --base main --title t --body "Closes #5"', NON_GIT),
           2, numstat, "pass -R or set GH_REPO")
    expect("non-git with unreadable --body-file",
           run_hook("gh pr create -R o/r --head feat/1 --base main --title t --body-file missing.md", NON_GIT),
           2, numstat, "cannot read body file")

    def missing_git(cmd, **kw):
        if cmd[:1] == ["git"]:
            raise FileNotFoundError(2, "No such file or directory", "git")
        return fake_gh(cmd, **kw)

    expect("missing git with -R and reviewed ticket #5 allows",
           run_hook('gh pr create -R o/r --head feat/1 --base main --title t --body "Closes #5"',
                    NON_GIT, runner=missing_git),
           0)
    expect("missing git without reviewed ticket refuses with numstat and reason",
           run_hook('gh pr create -R o/r --head feat/1 --base main --title t --body "no ticket"',
                    NON_GIT, runner=missing_git),
           2, numstat, "Closes #")


def test_git_repo_unknown_base_still_fails_closed():
    repo = make_repo("unknown-base-repo")
    numstat = "cannot read `git diff --numstat`"
    expect("git repo -B nope with -R and Closes #5 fails closed",
           run_hook('gh pr create -R o/r -B nope --title t --body "Closes #5"', repo),
           2, numstat, "size is unknown")
    expect("git repo -B nope with GH_REPO and Closes #5 fails closed",
           run_hook('gh pr create -B nope --title t --body "Closes #5"', repo, GH_REPO="o/r"),
           2, numstat, "size is unknown")
    expect("cd into git repo with -B nope and Closes #5 fails closed",
           run_hook('cd %s && gh pr create -R o/r -B nope --title t --body "Closes #5"' % repo.as_posix(), NON_GIT),
           2, numstat, "size is unknown")


def test_real_subprocess_non_git():
    body_file = NON_GIT / "subproc-body.md"
    body_file.write_text("## ELI5\n\nOk.\n\nCloses #5\n", encoding="utf-8")
    shim_dir = TMP / "shim"
    shim_dir.mkdir()
    api_file = shim_dir / "api.json"
    api_file.write_text(json.dumps(API), encoding="utf-8")
    fake_gh_py = shim_dir / "fake_gh.py"
    fake_gh_py.write_text(
        "import json, os, sys\n"
        "args = sys.argv[1:]\n"
        "data = json.load(open(os.environ['FAKE_GH_DATA'], encoding='utf-8'))\n"
        "path = next((a for a in args if a.startswith('repos/')), None)\n"
        "if args[:1] != ['api'] or path not in data:\n"
        "    sys.stderr.write('HTTP 404\\n'); sys.exit(1)\n"
        "val = data[path]\n"
        "print(json.dumps([val] if '--slurp' in args else val))\n",
        encoding="utf-8",
    )
    (shim_dir / "sitecustomize.py").write_text(
        "import os, subprocess, sys\n"
        "_init = subprocess.Popen.__init__\n"
        "def _patched(self, args, *a, **k):\n"
        "    if isinstance(args, list) and args[:1] == ['gh']:\n"
        "        args = [sys.executable, os.environ['FAKE_GH']] + args[1:]\n"
        "    _init(self, args, *a, **k)\n"
        "subprocess.Popen.__init__ = _patched\n",
        encoding="utf-8",
    )
    env = base_env(FAKE_GH=str(fake_gh_py), FAKE_GH_DATA=str(api_file), PYTHONPATH=str(shim_dir))
    res = subprocess.run(
        [sys.executable, str(HOOK)],
        input=event("gh pr create -R o/r --head feat/1 --base main --title t --body-file subproc-body.md", NON_GIT),
        capture_output=True,
        text=True,
        env=env,
        cwd=str(NON_GIT),
        timeout=30,
    )
    expect("real subprocess: non-git -R with --body-file Closes #5", res, 0, absent="Traceback")


if __name__ == "__main__":
    try:
        for suite in (
            test_in_git_repo_helper,
            test_non_git_allows_reviewed_ticket,
            test_non_git_refuses_unreviewed_or_missing_repo,
            test_git_repo_unknown_base_still_fails_closed,
            test_real_subprocess_non_git,
        ):
            suite()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n".join(["FAIL: %d failures" % len(FAILS)] + FAILS) if FAILS
          else "pr-create-non-git-selftest: all cases passed")
    sys.exit(1 if FAILS else 0)
