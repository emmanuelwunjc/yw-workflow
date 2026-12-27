#!/usr/bin/env python3
"""Self-tests for consistent local pull request size counts. No network."""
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
TMP = pathlib.Path(os.path.realpath(tempfile.mkdtemp(prefix="pr-size-count-")))
HOME_DIR = TMP / "home"
XDG_DIR = HOME_DIR / ".config"
HOME_DIR.mkdir()
(HOME_DIR / ".handrail.toml").write_text("[rules]\nloop1_plan_guard = true\n", encoding="utf-8")

guard = tk.load("loop1_size_count", HOOK)
PASSED = {"id": 1, "body": "PASS", "user": {"login": REVIEWER_LOGIN}, "created_at": "2026-01-01T00:00:00Z"}
API = {
    "repos/o/r/issues/5": {"labels": [], "state": "open"},
    "repos/o/r/issues/5/comments": [PASSED],
    "repos/o/r/issues/6": {"labels": [{"name": "needs-plan-review"}], "state": "open"},
    "repos/o/r/issues/6/comments": [],
}
STRIP_PREFIXES = ("GH_", "SKIP_", "HUMAN_", "YW_", "AGY_", "GIT_CONFIG", "GIT_EXTERNAL_DIFF")
FAILS = []


def base_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(STRIP_PREFIXES)}
    env.update(
        HOME=str(HOME_DIR), USERPROFILE=str(HOME_DIR),
        XDG_CONFIG_HOME=str(XDG_DIR),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GH_REPO="o/r",
        PYTHONDONTWRITEBYTECODE="1",
    )
    env.update(extra)
    return env


def git_run(repo, *args, extra_env=None):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True,
        capture_output=True,
        env=base_env(**(extra_env or {})),
    )


def write_files(repo, files):
    for rel, content in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")


def commit_all(repo, message):
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-qm", message, "--allow-empty")


def make_repo(name, base_files, branch_setup, config=None):
    repo = TMP / name
    repo.mkdir()
    git_run(repo, "init", "-q", "-b", "main", "--template=")
    write_files(repo, base_files)
    commit_all(repo, "base")
    git_run(repo, "switch", "-qc", "side")
    branch_setup(repo)
    for key, val in (config or ()):
        git_run(repo, "config", key, val)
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


def run_hook(command, cwd, extra_env=None):
    env = base_env(**(extra_env or {}))
    unset = tuple(({k for k in os.environ if k.startswith(STRIP_PREFIXES)} | {"SKIP_LOOP1_GATE"}) - set(env))
    with tk.patch_run(fake_gh_only):
        try:
            return tk.call(guard.hook, stdin=event(command, cwd), env=env, cwd=cwd, unset=unset)
        except Exception as err:
            return subprocess.CompletedProcess([], 1, "", "exception: %r" % err)


def expect(label, res, code, text=""):
    out = res.stdout + res.stderr
    if res.returncode != code or text.lower() not in out.lower():
        FAILS.append("%s: wanted exit %s (%r), got exit %s: %s"
                     % (label, code, text, res.returncode, out.strip()[-300:]))


def test_copy_and_rename_settings():
    code_200 = "".join("line_%03d = %d\n" % (i, i) for i in range(200))
    code_10 = "".join("item_%d = %d\n" % (i, i) for i in range(10))
    prose_30 = "".join("note line %d\n" % i for i in range(30))
    cmd_no = "gh pr create --base main --title t --body none"
    cmd_ok = "gh pr create --base main --title t --body 'Closes #5'"

    def edit_and_copy(repo):
        write_files(repo, {"big.py": code_200 + "orig_extra = 1\n", "big_copy.py": code_200 + "copy_extra = 1\n"})
        commit_all(repo, "edit and copy")

    for mode in ("copies", "copy"):
        repo = make_repo("copy-" + mode, {"big.py": code_200}, edit_and_copy, config=[("diff.renames", mode)])
        expect("local diff.renames=%s without ticket" % mode, run_hook(cmd_no, repo), 2, "Closes #")
        expect("local diff.renames=%s with ticket" % mode, run_hook(cmd_ok, repo), 0)

    r_env = make_repo("copy-env-sources", {"big.py": code_200}, edit_and_copy)
    gcfg = TMP / "global-gitconfig"
    gcfg.write_text("[diff]\n\trenames = copies\n", encoding="utf-8")
    expect("GIT_CONFIG_GLOBAL diff.renames=copies without ticket",
           run_hook(cmd_no, r_env, extra_env={"GIT_CONFIG_GLOBAL": str(gcfg)}), 2, "Closes #")
    expect("GIT_CONFIG_PARAMETERS diff.renames=copies without ticket",
           run_hook(cmd_no, r_env, extra_env={"GIT_CONFIG_PARAMETERS": "'diff.renames=copies'"}), 2, "Closes #")
    expect("GIT_CONFIG_COUNT diff.renames=copies without ticket",
           run_hook(cmd_no, r_env, extra_env={
               "GIT_CONFIG_COUNT": "1",
               "GIT_CONFIG_KEY_0": "diff.renames",
               "GIT_CONFIG_VALUE_0": "copies",
           }), 2, "Closes #")

    def move_file(src, dst, append_text=""):
        def setup(repo):
            (repo / dst).parent.mkdir(parents=True, exist_ok=True)
            git_run(repo, "mv", src, dst)
            if append_text:
                (repo / dst).write_text((repo / dst).read_text(encoding="utf-8") + append_text, encoding="utf-8")
            commit_all(repo, "move")
        return setup

    no_renames = [("diff.renames", "false")]
    r_mv_prose = make_repo("mv-code-prose", {"small.py": code_10}, move_file("small.py", "small.md"), config=no_renames)
    expect("diff.renames=false code to prose without ticket", run_hook(cmd_no, r_mv_prose), 2, "Closes #")
    expect("diff.renames=false code to prose with ticket", run_hook(cmd_ok, r_mv_prose), 0)

    r_mv_code = make_repo("mv-code-code", {"small.py": code_10}, move_file("small.py", "other.py"), config=no_renames)
    expect("diff.renames=false code to code without ticket", run_hook(cmd_no, r_mv_code), 2, "Closes #")

    r_mv_instr = make_repo("mv-prose-agents", {"docs/a.md": code_10}, move_file("docs/a.md", "agents/a.md"), config=no_renames)
    expect("diff.renames=false docs to agents without ticket", run_hook(cmd_no, r_mv_instr), 2, "Closes #")

    r_mv_docs = make_repo("mv-prose-prose", {"a.md": prose_30}, move_file("a.md", "b.md"), config=no_renames)
    expect("diff.renames=false prose to prose control", run_hook(cmd_no, r_mv_docs), 0)

    r_mv_edit = make_repo("mv-code-prose-edit", {"small.py": code_10},
                          move_file("small.py", "small.md", "extra = 1\n"), config=no_renames)
    expect("diff.renames=false small edited move control", run_hook(cmd_no, r_mv_edit), 0)


def test_relative_and_submodule_settings():
    code_30 = "".join("v_%d = %d\n" % (i, i) for i in range(30))
    code_23 = "".join("v_%d = %d\n" % (i, i) for i in range(23))
    code_10 = "".join("item_%d = %d\n" % (i, i) for i in range(10))
    guide_40 = "".join("rule line %d\n" % i for i in range(40))
    cmd_no = "gh pr create --base main --title t --body none"
    cmd_ok = "gh pr create --base main --title t --body 'Closes #5'"

    def edit_docs_and_src(repo):
        write_files(repo, {"docs/a.md": "doc\nmore\n", "src/app.py": code_30})
        commit_all(repo, "docs and src")

    r_rel_docs = make_repo("rel-docs", {"docs/a.md": "doc\n"}, edit_docs_and_src, config=[("diff.relative", "true")])
    expect("diff.relative=true from docs without ticket", run_hook(cmd_no, r_rel_docs / "docs"), 2, "Closes #")
    expect("diff.relative=true from docs with ticket", run_hook(cmd_ok, r_rel_docs / "docs"), 0)

    def edit_agents(repo):
        write_files(repo, {"agents/guide.md": guide_40})
        commit_all(repo, "edit agents guide")

    r_rel_agents = make_repo("rel-agents", {"agents/guide.md": "init\n"}, edit_agents, config=[("diff.relative", "true")])
    expect("diff.relative=true from agents without ticket", run_hook(cmd_no, r_rel_agents / "agents"), 2, "Closes #")

    def copy_root_to_docs(repo):
        shutil.copyfile(repo / "src.py", repo / "docs" / "note.md")
        commit_all(repo, "copy root code to docs")

    r_rel_copy = make_repo("rel-copy", {"src.py": code_10, "docs/a.md": "doc\n"}, copy_root_to_docs,
                           config=[("diff.relative", "true")])
    expect("diff.relative=true root copy to docs without ticket", run_hook(cmd_no, r_rel_copy / "docs"), 2, "Closes #")

    sub_origin = TMP / "sub-origin"
    sub_origin.mkdir()
    git_run(sub_origin, "init", "-q", "-b", "main", "--template=")
    write_files(sub_origin, {"lib.py": "a = 1\n"})
    commit_all(sub_origin, "sub base")

    r_sub = TMP / "with-sub"
    r_sub.mkdir()
    git_run(r_sub, "init", "-q", "-b", "main", "--template=")
    write_files(r_sub, {"README.md": "hi\n"})
    commit_all(r_sub, "base")
    git_run(r_sub, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub_origin), "sub")
    commit_all(r_sub, "add sub")
    git_run(r_sub, "switch", "-qc", "side")
    write_files(sub_origin, {"lib.py": "a = 2\n"})
    commit_all(sub_origin, "sub update")
    git_run(r_sub / "sub", "-c", "protocol.file.allow=always", "pull", "-q", "origin", "main")
    write_files(r_sub, {"app.py": code_23})
    commit_all(r_sub, "code and sub bump")
    git_run(r_sub, "config", "diff.ignoreSubmodules", "all")
    git_run(r_sub, "config", "diff.submodule", "log")
    expect("diff.ignoreSubmodules=all and diff.submodule=log without ticket", run_hook(cmd_no, r_sub), 2, "Closes #")


def test_algorithm_limit_threshold_attributes_and_orderfile():
    cmd_no = "gh pr create --base main --title t --body none"
    same_40 = "same = 1\n" * 40
    before_alg = "def f():\n" + same_40 + "    return 0\n"
    after_alg = "def f():\n    return 0\n" + same_40

    def move_return(repo):
        write_files(repo, {"alg.py": after_alg})
        commit_all(repo, "move return")

    for alg in ("patience", "histogram"):
        r_alg = make_repo("alg-" + alg, {"alg.py": before_alg}, move_return, config=[("diff.algorithm", alg)])
        expect("diff.algorithm=%s matches myers" % alg, run_hook(cmd_no, r_alg), 0)

    lines_a = "".join("a_%03d = %d\n" % (i, i) for i in range(100))
    lines_b = "".join("b_%03d = %d\n" % (i, i) for i in range(100))

    def rename_two(repo):
        git_run(repo, "mv", "a.py", "a2.py")
        git_run(repo, "mv", "b.py", "b2.py")
        write_files(repo, {"a2.py": lines_a + "x = 1\n", "b2.py": lines_b + "y = 1\n"})
        commit_all(repo, "rename two")

    r_lim_ren = make_repo("limit-renames", {"a.py": lines_a, "b.py": lines_b}, rename_two,
                          config=[("diff.renameLimit", "1")])
    expect("diff.renameLimit=1 edited renames stay small", run_hook(cmd_no, r_lim_ren), 0)

    def copy_to_prose_under_limit(repo):
        write_files(repo, {"a.py": lines_a + "x = 1\n", "b.py": lines_b + "y = 1\n",
                           "note.md": lines_a + "note = 1\n"})
        commit_all(repo, "edit two and copy to prose")

    r_lim_copy = make_repo("limit-copy", {"a.py": lines_a, "b.py": lines_b}, copy_to_prose_under_limit,
                           config=[("diff.renameLimit", "1")])
    expect("diff.renameLimit=1 edited copy to prose requires ticket", run_hook(cmd_no, r_lim_copy), 2, "Closes #")

    def tiny_edit(repo):
        write_files(repo, {"small.py": "alpha = 1\nbeta = 2\ngamma = 4\n"})
        commit_all(repo, "one line edit")

    r_big = make_repo("big-threshold", {"small.py": "alpha = 1\nbeta = 2\ngamma = 3\n"}, tiny_edit,
                      config=[("core.bigFileThreshold", "10")])
    expect("core.bigFileThreshold=10 keeps text count", run_hook(cmd_no, r_big), 0)

    def edit_bin(repo):
        write_files(repo, {"data.bin": b"head\n\x00two\n"})
        commit_all(repo, "update binary")

    attrs_file = TMP / "custom-attributes"
    attrs_file.write_text("*.bin diff\n", encoding="utf-8")
    r_attr_cfg = make_repo("attr-explicit", {"data.bin": b"head\n\x00one\n"}, edit_bin,
                           config=[("core.attributesFile", str(attrs_file))])
    expect("explicit core.attributesFile binary requires ticket", run_hook(cmd_no, r_attr_cfg), 2, "Closes #")

    r_attr_xdg = make_repo("attr-xdg", {"data.bin": b"head\n\x00one\n"}, edit_bin)
    xdg_attrs = XDG_DIR / "git" / "attributes"
    xdg_attrs.parent.mkdir(parents=True, exist_ok=True)
    xdg_attrs.write_text("*.bin diff\n", encoding="utf-8")
    try:
        expect("XDG attributes binary requires ticket", run_hook(cmd_no, r_attr_xdg), 2, "Closes #")
    finally:
        xdg_attrs.unlink(missing_ok=True)

    def edit_readme(repo):
        write_files(repo, {"README.md": "hello\nworld\n"})
        commit_all(repo, "edit readme")

    r_order = make_repo("orderfile", {"README.md": "hello\n"}, edit_readme,
                        config=[("diff.orderFile", str(TMP / "missing-order-file"))])
    expect("missing diff.orderFile still allows small prose edit", run_hook(cmd_no, r_order), 0)

    def edit_docs_only(repo):
        write_files(repo, {"docs/a.md": "doc\nline\n"})
        commit_all(repo, "docs only")

    r_sub_docs = make_repo("devnull-subfolder", {"docs/a.md": "doc\n"}, edit_docs_only)
    saved_devnull = guard.os.devnull
    guard.os.devnull = "nul"
    try:
        expect("subfolder diff with os.devnull=nul succeeds", run_hook(cmd_no, r_sub_docs / "docs"), 0)
    finally:
        guard.os.devnull = saved_devnull


if __name__ == "__main__":
    try:
        for suite in (
            test_copy_and_rename_settings,
            test_relative_and_submodule_settings,
            test_algorithm_limit_threshold_attributes_and_orderfile,
        ):
            suite()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n".join(["FAIL: %d failures" % len(FAILS)] + FAILS) if FAILS
          else "pr-size-count-selftest: all cases passed")
    sys.exit(1 if FAILS else 0)
