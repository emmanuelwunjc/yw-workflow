#!/usr/bin/env python3
"""Self-tests for fork remotes, partial clones, and target repo rules in loop1-plan-guard. No network."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
HOOK = ROOT / "hooks" / "loop1-plan-guard.py"
sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent), str(ROOT / "hooks"), str(ROOT / "tools")]
import inprocess_hook_testkit as tk  # noqa: E402
import pr_cmd_parser  # noqa: E402
from review_verdict import REVIEWER_LOGIN  # noqa: E402

sys.dont_write_bytecode = True
TMP = pathlib.Path(os.path.realpath(tempfile.mkdtemp(prefix="pr-create-target-")))
HOME_DIR = TMP / "home"
NON_GIT = TMP / "outside"
HOME_DIR.mkdir()
NON_GIT.mkdir()
(HOME_DIR / ".handrail.toml").write_text("[rules]\nloop1_plan_guard = true\n", encoding="utf-8")

guard = tk.load("loop1_pr_create_target", HOOK)
PASSED = {"id": 1, "body": "PASS", "user": {"login": REVIEWER_LOGIN}, "created_at": "2026-01-01T00:00:00Z"}
API = {
    "repos/me/lib/issues/5": {"labels": [], "state": "open"},
    "repos/me/lib/issues/5/comments": [PASSED],
    "repos/up/lib/issues/5": {"labels": [], "state": "open"},
    "repos/up/lib/issues/5/comments": [PASSED],
    "repos/other/repo/issues/5": {"labels": [], "state": "open"},
    "repos/other/repo/issues/5/comments": [PASSED],
    "repos/o/r/issues/5": {"labels": [], "state": "open"},
    "repos/o/r/issues/5/comments": [PASSED],
}
STRIP_PREFIXES = ("GH_", "SKIP_", "HUMAN_", "YW_", "AGY_", "GIT_")
BIG_CODE = "".join("item_%02d = %d\n" % (i, i) for i in range(40))
FAILS = []


def base_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(STRIP_PREFIXES)}
    env.update(
        HOME=str(HOME_DIR), USERPROFILE=str(HOME_DIR),
        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
        PYTHONDONTWRITEBYTECODE="1",
    )
    env.update(extra)
    return env


def git_run(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True, capture_output=True, encoding="utf-8", errors="replace", env=base_env(),
    )


def commit_file(repo, rel, text, msg="commit"):
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-qm", msg)


def init_bare(name, branch="main"):
    bare = TMP / (name + ".git")
    bare.mkdir()
    git_run(bare, "init", "-q", "--bare", "-b", branch, "--template=")
    return bare


def event(command, cwd):
    return json.dumps({"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}})


def fake_gh(cmd, **kw):
    if cmd[:2] == ["gh", "api"]:
        path = cmd[2]
        if path not in API:
            return subprocess.CompletedProcess(cmd, 1, "", "HTTP 404")
        val = API[path]
        return subprocess.CompletedProcess(cmd, 0, json.dumps([val] if "--slurp" in cmd else val), "")
    return subprocess.CompletedProcess(cmd, 0, "", "") if cmd[:1] == ["gh"] else None


def run_hook(command, cwd, **extra_env):
    env = base_env(**extra_env)
    unset = tuple(({k for k in os.environ if k.startswith(STRIP_PREFIXES)} | {"SKIP_LOOP1_GATE"}) - set(env))
    with tk.patch_run(fake_gh):
        try:
            return tk.call(guard.hook, stdin=event(command, cwd), env=env, cwd=cwd, unset=unset)
        except Exception as err:
            return subprocess.CompletedProcess([], 1, "", "exception: %r" % err)


def expect(label, res, code, text="", absent=""):
    out = res.stdout + res.stderr
    if res.returncode != code or text.lower() not in out.lower() or (absent and absent.lower() in out.lower()):
        FAILS.append("%s: wanted exit %s (%r, absent %r), got exit %s: %s"
                     % (label, code, text, absent, res.returncode, out.strip()[-300:]))


def make_fork_repo(name):
    """Fork where upstream/main is 40L ahead of origin/main and HEAD is 1L ahead of upstream/main."""
    bare_origin = init_bare(name + "-origin")
    bare_up = init_bare(name + "-up")
    repo = TMP / name
    repo.mkdir()
    git_run(repo, "init", "-q", "-b", "main", "--template=")
    commit_file(repo, "base.py", "base = 0\n", "base")
    git_run(repo, "remote", "add", "origin", str(bare_origin))
    git_run(repo, "remote", "add", "upstream", str(bare_up))
    git_run(repo, "push", "-qu", "origin", "main")
    commit_file(repo, "upstream_only.py", BIG_CODE, "upstream advance")
    git_run(repo, "push", "-qu", "upstream", "main")
    git_run(repo, "switch", "-qc", "small-fix", "upstream/main")
    commit_file(repo, "fix.py", "fix = 1\n", "small fix")
    git_run(repo, "remote", "set-url", "origin", "https://github.com/me/lib.git")
    git_run(repo, "remote", "set-url", "upstream", "https://github.com/up/lib.git")
    return repo


def test_fork_remote_and_default_base_fallback():
    repo = make_fork_repo("fork-main")
    expect("fork -R up/lib small fix passes",
           run_hook("gh pr create -R up/lib --base main --title t --body none", repo), 0)
    expect("fork GH_REPO=up/lib small fix passes",
           run_hook("GH_REPO=up/lib gh pr create --base main --title t --body none", repo), 0)
    expect("fork -R HTTPS URL passes",
           run_hook("gh pr create -R https://github.com/up/lib.git --base main --title t --body none", repo), 0)
    expect("fork -R github.com/UP/LIB passes",
           run_hook("gh pr create -R github.com/UP/LIB --base main --title t --body none", repo), 0)

    # upstream/HEAD points to trunk (40L ahead of upstream/main) so omitting --base must use upstream/HEAD.
    trunk_repo = make_fork_repo("fork-trunk-head")
    git_run(trunk_repo, "update-ref", "refs/remotes/upstream/trunk", "refs/remotes/upstream/main")
    git_run(trunk_repo, "update-ref", "refs/remotes/upstream/main", "refs/remotes/origin/main")
    git_run(trunk_repo, "symbolic-ref", "refs/remotes/upstream/HEAD", "refs/remotes/upstream/trunk")
    expect("fork uses upstream/HEAD default base",
           run_hook("gh pr create -R up/lib --title t --body none", trunk_repo), 0)

    expect("unmatched -R other/repo refuses without ticket",
           run_hook("gh pr create -R other/repo --title t --body none", repo), 2, "Closes #")
    expect("unmatched -R other/repo passes with reviewed ticket",
           run_hook("gh pr create -R other/repo --title t --body 'Closes #5'", repo), 0)
    expect("unmatched GH_REPO=other/repo refuses without ticket",
           run_hook("GH_REPO=other/repo gh pr create --title t --body none", repo), 2, "Closes #")
    expect("unmatched GH_REPO=other/repo passes with reviewed ticket",
           run_hook("GH_REPO=other/repo gh pr create --title t --body 'Closes #5'", repo), 0)

    # Large fork PR prints git fetch upstream hint.
    git_run(repo, "switch", "-qc", "big-fork", "upstream/main")
    commit_file(repo, "big_fork.py", BIG_CODE, "big fork")
    expect("large fork PR suggests git fetch upstream",
           run_hook("gh pr create -R up/lib --base main --title t --body none", repo), 2, "git fetch upstream")

    # Unfetched non-origin --base release applies ticket rule directly.
    expect("unfetched non-origin --base release passes with ticket",
           run_hook("gh pr create -R up/lib --base release --title t --body 'Closes #5'", repo), 0)
    expect("unfetched non-origin --base release refuses without ticket",
           run_hook("gh pr create -R up/lib --base release --title t --body none", repo), 2, "Closes #")

    # develop-branch fork: unset upstream/HEAD falls back to origin/HEAD when upstream/develop exists.
    dev_repo = make_fork_repo("fork-develop")
    git_run(dev_repo, "update-ref", "refs/remotes/origin/develop", "refs/remotes/origin/main")
    git_run(dev_repo, "update-ref", "refs/remotes/upstream/develop", "refs/remotes/upstream/main")
    git_run(dev_repo, "update-ref", "refs/remotes/upstream/main", "refs/remotes/origin/main")
    git_run(dev_repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
    expect("develop fallback with unset upstream/HEAD passes without ticket",
           run_hook("gh pr create -R up/lib --title t --body none", dev_repo), 0)
    expect("develop fallback with unset upstream/HEAD passes with ticket",
           run_hook("gh pr create -R up/lib --title t --body 'Closes #5'", dev_repo), 0)

    # origin/HEAD -> dev, unset upstream/HEAD, upstream has main only (no upstream/dev).
    no_dev = make_fork_repo("fork-no-upstream-dev")
    git_run(no_dev, "switch", "-qc", "dev", "upstream/main")
    commit_file(no_dev, "fork_only.py", BIG_CODE, "40 fork-only lines on dev")
    git_run(no_dev, "update-ref", "refs/remotes/origin/dev", "HEAD")
    git_run(no_dev, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/dev")
    git_run(no_dev, "switch", "-qc", "dev-fix", "dev")
    commit_file(no_dev, "dev_fix.py", "d = 1\n", "1-line commit off dev")
    expect("no upstream/dev: 1-line branch off 40-line local dev refuses without ticket",
           run_hook("gh pr create -R up/lib --title t --body none", no_dev), 2, "Closes #")
    expect("no upstream/dev: 1-line branch off 40-line local dev passes with ticket",
           run_hook("gh pr create -R up/lib --title t --body 'Closes #5'", no_dev), 0)
    git_run(no_dev, "switch", "-q", "small-fix")
    git_run(no_dev, "branch", "-D", "dev-fix")
    git_run(no_dev, "branch", "-D", "dev")
    expect("no upstream/dev and no local dev: 1-line PR against upstream/main passes",
           run_hook("gh pr create -R up/lib --title t --body none", no_dev), 0)

    # Fork with origin and an unfetched upstream remote: local main is 40L ahead of origin/main
    # and HEAD is a 1-line branch off local main; both explicit --base main and omitted --base apply pr_gate.
    unfetched = TMP / "fork-unfetched-upstream"
    unfetched.mkdir()
    bare_uf_origin = init_bare("fork-uf-origin")
    git_run(unfetched, "init", "-q", "-b", "main", "--template=")
    commit_file(unfetched, "base.py", "base = 0\n", "base")
    git_run(unfetched, "remote", "add", "origin", str(bare_uf_origin))
    git_run(unfetched, "push", "-qu", "origin", "main")
    commit_file(unfetched, "local_main.py", BIG_CODE, "local main advance")
    git_run(unfetched, "switch", "-qc", "local-fix", "main")
    commit_file(unfetched, "local_fix.py", "lf = 1\n", "small branch off local main")
    git_run(unfetched, "remote", "set-url", "origin", "https://github.com/me/lib.git")
    git_run(unfetched, "remote", "add", "upstream", "https://github.com/up/lib.git")
    expect("unfetched upstream --base main refuses without ticket",
           run_hook("gh pr create -R up/lib --base main --title t --body none", unfetched), 2, "Closes #")
    expect("unfetched upstream --base main passes with ticket",
           run_hook("gh pr create -R up/lib --base main --title t --body 'Closes #5'", unfetched), 0)
    expect("unfetched upstream omitted --base refuses without ticket",
           run_hook("gh pr create -R up/lib --title t --body none", unfetched), 2, "Closes #")
    expect("unfetched upstream omitted --base passes with ticket",
           run_hook("gh pr create -R up/lib --title t --body 'Closes #5'", unfetched), 0)


def test_partial_clone_remotes():
    repo = make_fork_repo("partial-fork")
    git_run(repo, "switch", "-qc", "typo", "upstream/main")
    commit_file(repo, "typo.py", "typo = 1\n", "typo")
    git_run(repo, "update-ref", "refs/remotes/origin/typo", "HEAD")
    git_run(repo, "config", "remote.origin.promisor", "true")
    git_run(repo, "config", "remote.origin.partialclonefilter", "blob:none")
    remote_out = git_run(repo, "remote", "-v").stdout
    if "[blob:none]" not in remote_out:
        FAILS.append("partial clone fixture missing [blob:none] in git remote -v: %r" % remote_out)

    # Row 1: -R me/lib using its own fixture branched from origin/main.
    origin_br = make_fork_repo("partial-origin-branch")
    git_run(origin_br, "switch", "-qc", "origin-fix", "origin/main")
    commit_file(origin_br, "ofix.py", "ofix = 1\n", "origin fix")
    git_run(origin_br, "config", "remote.origin.promisor", "true")
    git_run(origin_br, "config", "remote.origin.partialclonefilter", "blob:none")
    if "[blob:none]" not in git_run(origin_br, "remote", "-v").stdout:
        FAILS.append("partial origin-branch fixture missing [blob:none]")
    expect("partial clone row 1: -R me/lib branched from origin/main passes",
           run_hook("gh pr create -R me/lib --base main --title t --body none", origin_br), 0)

    # Row 2: -R up/lib --head me:typo on partial fork clone.
    expect("partial clone row 2: -R up/lib --head me:typo passes",
           run_hook("gh pr create -R up/lib --base main --head me:typo --title t --body none", repo), 0)

    # Row 3: origin-only partial clone with --head me:typo.
    solo = TMP / "partial-solo"
    solo.mkdir()
    bare_solo = init_bare("partial-solo-origin")
    git_run(solo, "init", "-q", "-b", "main", "--template=")
    commit_file(solo, "base.py", "base = 0\n", "base")
    git_run(solo, "remote", "add", "origin", str(bare_solo))
    git_run(solo, "push", "-qu", "origin", "main")
    git_run(solo, "switch", "-qc", "typo", "main")
    commit_file(solo, "typo.py", "t = 1\n", "typo")
    git_run(solo, "push", "-qu", "origin", "typo")
    git_run(solo, "switch", "-q", "main")
    git_run(solo, "remote", "set-url", "origin", "https://github.com/me/lib.git")
    git_run(solo, "config", "remote.origin.promisor", "true")
    git_run(solo, "config", "remote.origin.partialclonefilter", "blob:none")
    if "[blob:none]" not in git_run(solo, "remote", "-v").stdout:
        FAILS.append("partial solo fixture missing [blob:none]")
    expect("partial clone row 3: origin-only --head me:typo passes",
           run_hook("gh pr create --base main --head me:typo --title t --body none", solo), 0)


def test_repo_flag_parsing_vars_and_refusals():
    repo = make_fork_repo("vars-and-flags")
    expect("REPO=up/lib -R $REPO passes",
           run_hook('REPO=up/lib; gh pr create -R "$REPO" --base main --title t --body none', repo), 0)
    expect("export REPO=up/lib --repo=${REPO} passes",
           run_hook('export REPO=up/lib; gh pr create --repo="${REPO}" --base main --title t --body none', repo), 0)
    expect("REPO=up/lib GH_REPO=$REPO passes",
           run_hook('REPO=up/lib; GH_REPO="$REPO" gh pr create --base main --title t --body none', repo), 0)

    cmd_body = "gh pr create -R up/lib --base main --title t --body '-Remove old note'"
    expect("--body '-Remove old note' passes", run_hook(cmd_body, repo), 0)
    parsed = pr_cmd_parser.parse_pr_writes(cmd_body, str(repo), env_vars={})
    got = (parsed[0].body, getattr(parsed[0], "repo_error", "<missing>")) if len(parsed) == 1 else None
    if got != ("-Remove old note", None):
        FAILS.append("parser --body '-Remove old note': got %r" % (got,))

    expect("--title '-Refactor docs' passes",
           run_hook("gh pr create -R up/lib --base main --title '-Refactor docs' --body none", repo), 0)
    expect("global gh -R up/lib pr create --body '-Remove old note' passes",
           run_hook("gh -R up/lib pr create --base main --title t --body '-Remove old note'", repo), 0)

    expect("unreadable -R refuses with direct advice",
           run_hook("gh pr create -R bad/repo/extra --title t --body 'Closes #5'", repo),
           2, "Pass a literal owner/repo", absent="Get a PASS")
    expect("unset -R $UNSET_REPO refuses with direct advice",
           run_hook('gh pr create -R "$UNSET_REPO" --title t --body "Closes #5"', repo),
           2, "Pass a literal owner/repo", absent="Get a PASS")
    expect("unreadable GH_REPO refuses with direct advice",
           run_hook("GH_REPO=not_valid gh pr create --title t --body 'Closes #5'", repo),
           2, "Pass a literal owner/repo", absent="Get a PASS")
    expect("dangling -R refuses with direct advice",
           run_hook("gh pr create --title t --body 'Closes #5' -R", repo),
           2, "missing value for -R/--repo", absent="Get a PASS")
    expect("non-git Closes o/r#5 without -R or GH_REPO refuses with direct advice",
           run_hook("gh pr create --title t --body 'Closes o/r#5'", NON_GIT),
           2, "pass -R or set GH_REPO", absent="Get a PASS")

    # Real subprocess smoke checks.
    res_ok = subprocess.run(
        [sys.executable, str(HOOK)],
        input=event("gh pr create -R up/lib --base main --title t --body none", repo),
        capture_output=True, encoding="utf-8", errors="replace", env=base_env(), cwd=str(repo), timeout=30,
    )
    expect("real subprocess: small fork PR passes", res_ok, 0, absent="Traceback")
    res_bad = subprocess.run(
        [sys.executable, str(HOOK)],
        input=event("gh pr create -R bad/repo/extra --title t --body 'Closes #5'", repo),
        capture_output=True, encoding="utf-8", errors="replace", env=base_env(), cwd=str(repo), timeout=30,
    )
    expect("real subprocess: unreadable -R refuses cleanly",
           res_bad, 2, "Pass a literal owner/repo", absent="Get a PASS")
    if "Traceback" in (res_bad.stdout + res_bad.stderr):
        FAILS.append("real subprocess unreadable -R printed Traceback")


if __name__ == "__main__":
    try:
        test_fork_remote_and_default_base_fallback()
        test_partial_clone_remotes()
        test_repo_flag_parsing_vars_and_refusals()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n".join(["FAIL: %d failures" % len(FAILS)] + FAILS) if FAILS
          else "pr-create-target-selftest: all cases passed")
    sys.exit(1 if FAILS else 0)
