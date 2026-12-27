#!/usr/bin/env python3
"""Self-tests for --head branch, shell variables, and owner:branch rules in loop1-plan-guard. No network."""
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
TMP = pathlib.Path(os.path.realpath(tempfile.mkdtemp(prefix="pr-create-head-")))
HOME_DIR = TMP / "home"
HOME_DIR.mkdir()
(HOME_DIR / ".handrail.toml").write_text("[rules]\nloop1_plan_guard = true\n", encoding="utf-8")

guard = tk.load("loop1_pr_create_head", HOOK)
PASSED = {"id": 1, "body": "PASS", "user": {"login": REVIEWER_LOGIN}, "created_at": "2026-01-01T00:00:00Z"}
API = {
    "repos/me/lib/issues/5": {"labels": [], "state": "open"},
    "repos/me/lib/issues/5/comments": [PASSED],
    "repos/up/lib/issues/5": {"labels": [], "state": "open"},
    "repos/up/lib/issues/5/comments": [PASSED],
    "repos/up/lib/issues/6": {"labels": [{"name": "needs-plan-review"}], "state": "open"},
    "repos/up/lib/issues/6/comments": [],
}
STRIP_PREFIXES = ("GH_", "SKIP_", "HUMAN_", "YW_", "AGY_", "GIT_")
BIG_CODE = "".join("line_%02d = %d\n" % (i, i) for i in range(41))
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


def init_bare(name):
    bare = TMP / (name + ".git")
    bare.mkdir()
    git_run(bare, "init", "-q", "--bare", "-b", "main", "--template=")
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


def test_head_branch_resolution_order():
    bare = init_bare("order-origin")
    repo = TMP / "order-work"
    repo.mkdir()
    git_run(repo, "init", "-q", "-b", "main", "--template=")
    commit_file(repo, "base.py", "base = 0\n", "base")
    git_run(repo, "remote", "add", "origin", str(bare))
    git_run(repo, "push", "-qu", "origin", "main")

    # Push 41-line remote feat branch, then reset local feat to a stale 1-line commit.
    git_run(repo, "switch", "-qc", "feat")
    commit_file(repo, "big.py", BIG_CODE, "big remote feat")
    git_run(repo, "push", "-qu", "origin", "feat")
    git_run(repo, "reset", "--hard", "-q", "main")
    commit_file(repo, "tiny.py", "tiny = 1\n", "stale local feat")
    # Tag named origin/feat points to the 1-line commit; refs/remotes/origin/feat must still win.
    git_run(repo, "tag", "origin/feat")

    git_run(repo, "switch", "-qc", "small-docs", "main")
    commit_file(repo, "note.py", "note = 1\n", "small local")

    git_run(repo, "switch", "-qc", "big-local", "main")
    commit_file(repo, "local_big.py", BIG_CODE, "big local")

    # Pushed 1-line branch with newer local 41-line commit extending remote.
    git_run(repo, "switch", "-qc", "ahead", "main")
    commit_file(repo, "ahead_base.py", "a = 1\n", "small remote ahead")
    git_run(repo, "push", "-qu", "origin", "ahead")
    commit_file(repo, "ahead_local.py", BIG_CODE, "newer local commits")

    # Pushed 41-line branch where local branch is behind remote (ancestor of remote).
    git_run(repo, "switch", "-qc", "behind", "main")
    commit_file(repo, "behind_base.py", "b = 1\n", "small base")
    commit_file(repo, "behind_big.py", BIG_CODE, "big remote")
    git_run(repo, "push", "-qu", "origin", "behind")
    git_run(repo, "reset", "--hard", "-q", "HEAD~1")

    # Pushed 1-line branch rewritten locally to 41 lines via amend (diverged from remote).
    git_run(repo, "switch", "-qc", "amended", "main")
    commit_file(repo, "am.py", "a = 1\n", "small remote amended")
    git_run(repo, "push", "-qu", "origin", "amended")
    (repo / "am.py").write_text(BIG_CODE, encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "--amend", "-qm", "amended local 41L")

    # Pushed 41-line branch trimmed by a newer local commit to 1 line.
    git_run(repo, "switch", "-qc", "trimmed", "main")
    commit_file(repo, "trim.py", BIG_CODE, "big remote trimmed")
    git_run(repo, "push", "-qu", "origin", "trimmed")
    commit_file(repo, "trim.py", "t = 1\n", "local trim to 1L")

    git_run(repo, "remote", "set-url", "origin", "https://github.com/me/lib.git")

    git_run(repo, "switch", "-q", "main")
    expect("origin/feat 41L from main refuses without ticket",
           run_hook("gh pr create --base main --head feat --title t --body none", repo), 2, "Closes #")
    expect("origin/feat 41L from main passes with reviewed ticket",
           run_hook("gh pr create --base main --head feat --title t --body 'Closes #5'", repo), 0)

    git_run(repo, "switch", "-q", "feat")
    expect("origin/feat 41L checked out on stale local feat refuses without ticket",
           run_hook("gh pr create --base main --head feat --title t --body none", repo), 2, "Closes #")
    expect("origin/feat 41L checked out on stale local feat passes with ticket",
           run_hook("gh pr create --base main --head feat --title t --body 'Closes #5'", repo), 0)

    git_run(repo, "switch", "-q", "main")
    expect("local-only -H small-docs passes",
           run_hook("gh pr create --base main -H small-docs --title t --body none", repo), 0)
    expect("local-only --head big-local refuses without ticket",
           run_hook("gh pr create --base main --head big-local --title t --body none", repo), 2, "Closes #")
    expect("local-only --head big-local passes with reviewed ticket",
           run_hook("gh pr create --base main --head big-local --title t --body 'Closes #5'", repo), 0)

    git_run(repo, "switch", "-q", "small-docs")
    expect("literal --head HEAD on small branch passes",
           run_hook("gh pr create --base main --head HEAD --title t --body none", repo), 0)
    git_run(repo, "switch", "-q", "big-local")
    expect("literal --head HEAD on large branch refuses without ticket",
           run_hook("gh pr create --base main --head HEAD --title t --body none", repo), 2, "Closes #")
    expect("literal --head HEAD on large branch passes with ticket",
           run_hook("gh pr create --base main --head HEAD --title t --body 'Closes #5'", repo), 0)

    git_run(repo, "switch", "-q", "main")
    expect("pushed branch with newer local commits --head refuses without ticket",
           run_hook("gh pr create --base main --head ahead --title t --body none", repo), 2, "Closes #")
    expect("pushed branch with newer local commits -H refuses without ticket",
           run_hook("gh pr create --base main -H ahead --title t --body none", repo), 2, "Closes #")
    expect("pushed branch with newer local commits --head passes with ticket",
           run_hook("gh pr create --base main --head ahead --title t --body 'Closes #5'", repo), 0)
    expect("pushed branch with newer local commits -H passes with ticket",
           run_hook("gh pr create --base main -H ahead --title t --body 'Closes #5'", repo), 0)
    expect("chained push and pr create with newer local commits refuses without ticket",
           run_hook("git push origin ahead && gh pr create --base main --head ahead --title t --body none", repo),
           2, "Closes #")
    expect("chained push and pr create with newer local commits passes with ticket",
           run_hook("git push origin ahead && gh pr create --base main --head ahead --title t --body 'Closes #5'", repo),
           0)
    expect("owner:branch me:ahead with newer local commits refuses without ticket",
           run_hook("gh pr create --base main --head me:ahead --title t --body none", repo), 2, "Closes #")
    expect("owner:branch me:ahead with newer local commits passes with ticket",
           run_hook("gh pr create --base main --head me:ahead --title t --body 'Closes #5'", repo), 0)

    expect("stale local branch behind remote refuses without ticket",
           run_hook("gh pr create --base main --head behind --title t --body none", repo), 2, "Closes #")
    expect("stale local branch behind remote passes with ticket",
           run_hook("gh pr create --base main --head behind --title t --body 'Closes #5'", repo), 0)
    git_run(repo, "switch", "-q", "behind")
    expect("checked out stale local branch still measures remote",
           run_hook("gh pr create --base main --head behind --title t --body none", repo), 2, "Closes #")

    git_run(repo, "switch", "-q", "main")
    expect("amended local branch force-push chain refuses without ticket",
           run_hook("git push -f origin amended && gh pr create --base main --head amended --title t --body none", repo),
           2, "Closes #")
    expect("amended local branch force-push chain passes with ticket",
           run_hook("git push -f origin amended && gh pr create --base main --head amended --title t --body 'Closes #5'",
                    repo), 0)
    expect("amended local branch me:amended refuses without ticket",
           run_hook("gh pr create --base main --head me:amended --title t --body none", repo), 2, "Closes #")
    expect("amended local branch me:amended passes with ticket",
           run_hook("gh pr create --base main --head me:amended --title t --body 'Closes #5'", repo), 0)

    expect("large remote with trimmed local branch refuses without ticket",
           run_hook("gh pr create --base main --head trimmed --title t --body none", repo), 2, "Closes #")
    expect("large remote with trimmed local branch passes with ticket",
           run_hook("gh pr create --base main --head trimmed --title t --body 'Closes #5'", repo), 0)
    expect("large remote with trimmed local me:trimmed refuses without ticket",
           run_hook("gh pr create --base main --head me:trimmed --title t --body none", repo), 2, "Closes #")


def test_head_vars_owner_branch_and_unresolved():
    bare_origin = init_bare("vars-origin")
    bare_up = init_bare("vars-upstream")
    bare_mate = init_bare("vars-mate")
    repo = TMP / "vars-work"
    repo.mkdir()
    git_run(repo, "init", "-q", "-b", "main", "--template=")
    commit_file(repo, "base.py", "base = 0\n", "base")
    for name, bare in (("origin", bare_origin), ("upstream", bare_up), ("mate", bare_mate)):
        git_run(repo, "remote", "add", name, str(bare))
        git_run(repo, "push", "-qu", name, "main")

    git_run(repo, "switch", "-qc", "docs", "main")
    commit_file(repo, "docs_note.py", "a = 1\n", "docs")
    git_run(repo, "push", "-qu", "origin", "docs")

    git_run(repo, "switch", "-qc", "typo", "main")
    commit_file(repo, "typo.py", "t = 1\n", "typo")
    git_run(repo, "push", "-qu", "origin", "typo")

    # origin/big is 41L while local big is stale 1L.
    git_run(repo, "switch", "-qc", "big", "main")
    commit_file(repo, "big.py", BIG_CODE, "big remote")
    git_run(repo, "push", "-qu", "origin", "big")
    git_run(repo, "reset", "--hard", "-q", "main")
    commit_file(repo, "small.py", "s = 1\n", "stale local big")

    # Local-only branches for origin fallback and non-origin mate check.
    git_run(repo, "switch", "-qc", "local-typo", "main")
    commit_file(repo, "local_typo.py", "lt = 1\n", "local typo")

    git_run(repo, "switch", "-qc", "feat", "main")
    commit_file(repo, "feat_local.py", "f = 1\n", "local feat")

    git_run(repo, "switch", "-qc", "small-docs", "main")
    commit_file(repo, "sd.py", "sd = 1\n", "small docs")

    git_run(repo, "remote", "set-url", "origin", "https://github.com/me/lib.git")
    git_run(repo, "remote", "set-url", "upstream", "https://github.com/up/lib.git")
    git_run(repo, "remote", "set-url", "mate", "https://github.com/mate/lib.git")

    git_run(repo, "switch", "-q", "main")
    expect("BRANCH=docs $BRANCH passes",
           run_hook('BRANCH=docs; gh pr create --base main --head "$BRANCH" --title t --body none', repo), 0)
    expect("BRANCH=docs ${BRANCH} passes",
           run_hook('BRANCH=docs; gh pr create --base main -H "${BRANCH}" --title t --body none', repo), 0)
    expect("BRANCH=big $BRANCH refuses without ticket",
           run_hook('BRANCH=big; gh pr create --base main --head "$BRANCH" --title t --body none', repo), 2, "Closes #")
    expect("BRANCH=big ${BRANCH} passes with reviewed ticket",
           run_hook('BRANCH=big; gh pr create --base main -H "${BRANCH}" --title t --body "Closes #5"', repo), 0)

    git_run(repo, "switch", "-q", "local-typo")
    expect("quoted command sub in --head refuses without ticket",
           run_hook('gh pr create --base main --head "$(git branch --show-current)" --title t --body none', repo),
           2, "Closes #")
    expect("quoted command sub in --head passes with reviewed ticket",
           run_hook('gh pr create --base main --head "$(git branch --show-current)" --title t --body "Closes #5"', repo),
           0)
    expect("unquoted command sub in --head measures HEAD and passes on small branch",
           run_hook("gh pr create --base main --head $(git branch --show-current) --title t --body none", repo), 0)

    expect("unset $UNSET_HEAD refuses without ticket",
           run_hook('gh pr create --base main --head "$UNSET_HEAD" --title t --body none', repo), 2, "Closes #")
    expect("unset $UNSET_HEAD passes with reviewed ticket",
           run_hook('gh pr create --base main --head "$UNSET_HEAD" --title t --body "Closes #5"', repo), 0)

    git_run(repo, "switch", "-q", "main")
    expect("owner:branch me:typo remote-first passes",
           run_hook("gh pr create -R up/lib --base main --head me:typo --title t --body none", repo), 0)
    expect("owner:branch Me:typo case-insensitive passes",
           run_hook("gh pr create -R up/lib --base main --head Me:typo --title t --body none", repo), 0)
    expect("owner:branch me:big remote-first refuses without ticket",
           run_hook("gh pr create -R up/lib --base main --head me:big --title t --body none", repo), 2, "Closes #")
    expect("owner:branch me:big passes with reviewed ticket",
           run_hook("gh pr create -R up/lib --base main --head me:big --title t --body 'Closes #5'", repo), 0)

    expect("unfetched non-origin mate:feat refuses without ticket despite local feat",
           run_hook("gh pr create -R up/lib --base main --head mate:feat --title t --body none", repo), 2, "Closes #")
    expect("unfetched non-origin mate:feat passes with reviewed ticket",
           run_hook("gh pr create -R up/lib --base main --head mate:feat --title t --body 'Closes #5'", repo), 0)

    expect("origin me:local-typo local fallback passes",
           run_hook("gh pr create -R up/lib --base main --head me:local-typo --title t --body none", repo), 0)

    expect("unknown owner fork:small-docs refuses without ticket",
           run_hook("gh pr create -R up/lib --base main --head fork:small-docs --title t --body none", repo),
           2, "Closes #")
    expect("unknown owner fork:small-docs passes with reviewed ticket",
           run_hook("gh pr create -R up/lib --base main --head fork:small-docs --title t --body 'Closes #5'", repo), 0)

    expect("missing remote-only refuses without ticket",
           run_hook("gh pr create --base main --head remote-only --title t --body none", repo), 2, "Closes #")
    expect("missing remote-only passes with reviewed ticket",
           run_hook("gh pr create --base main --head remote-only --title t --body 'Closes #5'", repo), 0)


if __name__ == "__main__":
    try:
        test_head_branch_resolution_order()
        test_head_vars_owner_branch_and_unresolved()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n".join(["FAIL: %d failures" % len(FAILS)] + FAILS) if FAILS
          else "pr-create-head-selftest: all cases passed")
    sys.exit(1 if FAILS else 0)
