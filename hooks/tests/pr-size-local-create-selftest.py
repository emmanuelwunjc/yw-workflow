#!/usr/bin/env python3
"""Self-tests for local pull request size checks in hooks/loop1-plan-guard.py (#1047). No network."""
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
TMP = pathlib.Path(os.path.realpath(tempfile.mkdtemp(prefix="pr-size-local-")))
HOME_DIR = TMP / "home"
HOME_DIR.mkdir()
(HOME_DIR / ".handrail.toml").write_text("[rules]\nloop1_plan_guard = true\n", encoding="utf-8")

guard = tk.load("loop1_local_create", HOOK)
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
        GH_REPO="o/r",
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


def make_repo(name, base_files, branch_setup):
    repo = TMP / name
    repo.mkdir()
    git_run(repo, "init", "-q", "-b", "main", "--template=")
    for rel, text in base_files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-qm", "base", "--allow-empty")
    git_run(repo, "switch", "-qc", "side")
    branch_setup(repo)
    return repo


def event(command, cwd):
    return json.dumps({"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}})


def fake_gh_only(cmd, **kw):
    if cmd[:2] == ["gh", "api"]:
        path = cmd[2]
        if path not in API:
            return subprocess.CompletedProcess(cmd, 1, "", "HTTP 404")
        val = API[path]
        return subprocess.CompletedProcess(cmd, 0, json.dumps([val] if "--slurp" in cmd else val), "")
    if cmd[:1] == ["gh"]:
        return subprocess.CompletedProcess(cmd, 0, "", "")
    return None


def run_hook(command, cwd, mod=None, runner=None):
    target = guard if mod is None else mod
    env = base_env()
    with tk.patch_run(fake_gh_only if runner is None else runner):
        try:
            return tk.call(target.hook, stdin=event(command, cwd), env=env, cwd=cwd, unset=("SKIP_LOOP1_GATE",))
        except Exception as err:
            return subprocess.CompletedProcess([], 1, "", "exception: %r" % err)


def expect(label, res, code, text="", absent=""):
    out = res.stdout + res.stderr
    if res.returncode != code or text.lower() not in out.lower() or (absent and absent.lower() in out.lower()):
        FAILS.append("%s: wanted exit %s (%r, absent %r), got exit %s: %s"
                     % (label, code, text, absent, res.returncode, out.strip()[-300:]))


def check_call(label, fn, want):
    try:
        got = fn()
    except Exception as err:
        FAILS.append("%s: unexpected %r" % (label, err))
        return
    if got != want:
        FAILS.append("%s: wanted %r, got %r" % (label, want, got))


def test_case_1_empty_diff():
    def empty_commit(repo):
        git_run(repo, "commit", "-qm", "empty", "--allow-empty")

    repo = make_repo("empty-diff", {"README.md": "hello\n"}, empty_commit)
    expect("case 1a: empty diff without ticket",
           run_hook("gh pr create --base main --title t --body none", repo), 2, "Closes #")
    expect("case 1a: empty diff with unreviewed ticket",
           run_hook("gh pr create --base main --title t --body 'Closes #6'", repo), 2, "did not pass")
    expect("case 1a: empty diff with reviewed ticket",
           run_hook("gh pr create --base main --title t --body 'Closes #5'", repo), 0)

    def side_commit(repo):
        (repo / "feature.py").write_text("".join("value_%d = %d\n" % (i, i) for i in range(30)), encoding="utf-8")
        git_run(repo, "add", "-A")
        git_run(repo, "commit", "-qm", "add feature")
        git_run(repo, "switch", "-q", "main")

    from_main = make_repo("head-from-main", {"README.md": "hello\n"}, side_commit)
    expect("case 1b: head branch from main without ticket",
           run_hook("gh pr create --base main --head side --title t --body none", from_main), 2, "Closes #")
    expect("case 1b: head branch from main with reviewed ticket",
           run_hook("gh pr create --base main --head side --title t --body 'Closes #5'", from_main), 0)


def test_case_2_copied_files():
    code_30 = "".join("val_%d = %d\n" % (i, i) for i in range(30))
    code_10 = "".join("item_%d = %d\n" % (i, i) for i in range(10))
    code_200 = "".join("line_%03d = %d\n" % (i, i) for i in range(200))
    prose_30 = "".join("note line %d\n" % i for i in range(30))

    def copy_to_prose(repo):
        shutil.copyfile(repo / "src.py", repo / "notes.md")
        git_run(repo, "add", "-A")
        git_run(repo, "commit", "-qm", "copy to prose")

    r_copy_prose = make_repo("copy-code-to-prose", {"src.py": code_30}, copy_to_prose)
    expect("case 2a: unedited code copy to prose without ticket",
           run_hook("gh pr create --base main --title t --body none", r_copy_prose), 2, "Closes #")
    expect("case 2a: unedited code copy to prose with reviewed ticket",
           run_hook("gh pr create --base main --title t --body 'Closes #5'", r_copy_prose), 0)

    def copy_small_to_prose(repo):
        shutil.copyfile(repo / "small.py", repo / "summary.md")
        git_run(repo, "add", "-A")
        git_run(repo, "commit", "-qm", "copy small code to prose")

    r_small_prose = make_repo("copy-small-to-prose", {"small.py": code_10}, copy_small_to_prose)
    expect("case 2b: small unedited code copy to prose without ticket",
           run_hook("gh pr create --base main --title t --body none", r_small_prose), 2, "Closes #")

    def copy_edited_to_prose(repo):
        (repo / "edited.md").write_text(code_30 + "note = 1\n", encoding="utf-8")
        git_run(repo, "add", "-A")
        git_run(repo, "commit", "-qm", "edited copy to prose")

    r_edit_prose = make_repo("copy-edited-to-prose", {"src.py": code_30}, copy_edited_to_prose)
    expect("case 2b2: edited code copy to prose without ticket",
           run_hook("gh pr create --base main --title t --body none", r_edit_prose), 2, "Closes #")

    def copy_instr_to_prose(repo):
        (repo / "docs").mkdir(exist_ok=True)
        shutil.copyfile(repo / "skills" / "demo" / "SKILL.md", repo / "docs" / "demo.md")
        git_run(repo, "add", "-A")
        git_run(repo, "commit", "-qm", "copy instruction file to prose")

    r_instr = make_repo("copy-instr-to-prose", {"skills/demo/SKILL.md": code_10}, copy_instr_to_prose)
    expect("case 2c: instruction file copy to prose without ticket",
           run_hook("gh pr create --base main --title t --body none", r_instr), 2, "Closes #")

    def copy_prose_to_prose(repo):
        shutil.copyfile(repo / "guide.md", repo / "guide2.md")
        git_run(repo, "add", "-A")
        git_run(repo, "commit", "-qm", "copy prose to prose")

    r_prose = make_repo("copy-prose-to-prose", {"guide.md": prose_30}, copy_prose_to_prose)
    expect("case 2d: prose copy to prose stays small",
           run_hook("gh pr create --base main --title t --body none", r_prose), 0)

    def copy_200_edited(repo):
        lines = (repo / "big.py").read_text(encoding="utf-8").splitlines(keepends=True)
        for idx in range(4):
            lines[idx] = "edited_%03d = %d\n" % (idx, idx + 1000)
        lines.append("extra_line = 1\n")
        (repo / "big_copy.py").write_text("".join(lines), encoding="utf-8")
        git_run(repo, "add", "-A")
        git_run(repo, "commit", "-qm", "copy and edit code file")

    r_big = make_repo("copy-200-edited", {"big.py": code_200}, copy_200_edited)
    rows = guard.diff_rows(str(r_big), "main")
    total = sum(n for _, n in (rows or []))
    check_call("case 2e: edited code copy preserves full numstat line count", lambda: total, 201)
    expect("case 2e: edited 200-line code copy blocked without ticket",
           run_hook("gh pr create --base main --title t --body none", r_big), 2, "Closes #")
    expect("case 2e: edited 200-line code copy allowed with reviewed ticket",
           run_hook("gh pr create --base main --title t --body 'Closes #5'", r_big), 0)


def test_case_2_helper_failures():
    def make_runner(mode):
        def runner(cmd, **kw):
            if cmd[:1] == ["git"] and "rev-parse" in cmd:
                return subprocess.CompletedProcess(cmd, 128, "", "")
            if cmd[:1] == ["git"] and "diff" in cmd:
                if "--numstat" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, "1\t0\ta.md\0", "")
                if "--name-status" in cmd:
                    if mode == "nonzero":
                        return subprocess.CompletedProcess(cmd, 128, "", "fatal: bad diff")
                    if mode == "timeout":
                        raise subprocess.TimeoutExpired(cmd, 5)
                    if mode == "oserror":
                        raise OSError("git helper failed")
                    if mode == "malformed":
                        return subprocess.CompletedProcess(cmd, 0, "C100\0only_one\0", "")
            return fake_gh_only(cmd, **kw)
        return runner

    for mode in ("nonzero", "timeout", "oserror", "malformed"):
        with tk.patch_run(make_runner(mode)):
            check_call("helper failure (%s): diff_rows returns None" % mode,
                       lambda: guard.diff_rows(str(TMP), "main"), None)
        expect("helper failure (%s): hook refuses cleanly" % mode,
               run_hook("gh pr create --base main --title t --body none", TMP, runner=make_runner(mode)),
               2, "size is unknown")


def test_case_3_missing_git():
    def missing_git(cmd, **kw):
        if cmd[:1] == ["git"]:
            raise FileNotFoundError(2, "No such file or directory", "git")
        return fake_gh_only(cmd, **kw)

    with tk.patch_run(missing_git):
        check_call("missing git: default_base falls back to main", lambda: guard.default_base(str(TMP)), "main")
        check_call("missing git: diff_rows returns None", lambda: guard.diff_rows(str(TMP), "main"), None)
    expect("missing git in-process: hook refuses cleanly",
           run_hook("gh pr create --title t --body none", TMP, runner=missing_git),
           2, "size is unknown")

    empty_bin = TMP / "empty-bin"
    empty_bin.mkdir()
    env = base_env(PATH=str(empty_bin))
    for label, cmd in (
        ("missing git subprocess (default base)", "gh pr create --title t --body none"),
        ("missing git subprocess (explicit base)", "gh pr create --base main --title t --body none"),
    ):
        res = subprocess.run(
            [sys.executable, str(HOOK)],
            input=event(cmd, TMP),
            capture_output=True,
            text=True,
            env=env,
            cwd=str(TMP),
            timeout=30,
        )
        expect(label, res, 2, "Blocked:", absent="Traceback")


def test_damaged_size_rule():
    def add_prose(repo):
        (repo / "a.md").write_text("hi\n", encoding="utf-8")
        git_run(repo, "add", "-A")
        git_run(repo, "commit", "-qm", "prose")

    repo = make_repo("prose-repo", {"README.md": "base\n"}, add_prose)

    def empty_commit(empty):
        git_run(empty, "commit", "-qm", "empty", "--allow-empty")

    empty_repo = make_repo("empty-damaged-repo", {"README.md": "base\n"}, empty_commit)
    src_text = (ROOT / "tools" / "pr_files.py").read_text(encoding="utf-8")
    variants = {
        "missing": None,
        "syntax": "def (\n",
        "no-is-prose": src_text.replace("def is_prose(", "def other_prose("),
    }
    for name, content in variants.items():
        copy = TMP / ("plugin-" + name)
        for part in ("hooks", "tools"):
            shutil.copytree(ROOT / part, copy / part, ignore=shutil.ignore_patterns("tests", "__pycache__", "pr_files.py"))
        if content is not None:
            (copy / "tools" / "pr_files.py").write_text(content, encoding="utf-8")
        broken = tk.load("plan_damaged_" + name.replace("-", "_"), copy / "hooks" / "loop1-plan-guard.py")
        expect("damaged pr_files (%s): pr create refuses" % name,
               run_hook("gh pr create --base main --title t --body none", repo, mod=broken),
               2, "tools/pr_files.py")
        expect("damaged pr_files (%s): empty diff with reviewed ticket refuses" % name,
               run_hook("gh pr create --base main --title t --body 'Closes #5'", empty_repo, mod=broken),
               2, "tools/pr_files.py")
        expect("damaged pr_files (%s): non-size rule still runs" % name,
               run_hook("gh issue develop 5", repo, mod=broken), 0)


if __name__ == "__main__":
    try:
        for suite in (
            test_case_1_empty_diff,
            test_case_2_copied_files,
            test_case_2_helper_failures,
            test_case_3_missing_git,
            test_damaged_size_rule,
        ):
            suite()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n".join(["FAIL: %d failures" % len(FAILS)] + FAILS) if FAILS
          else "pr-size-local-create-selftest: all cases passed")
    sys.exit(1 if FAILS else 0)
