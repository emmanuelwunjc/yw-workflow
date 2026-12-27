#!/usr/bin/env python3
"""Self-tests for git attribute isolation in hooks/loop1_diff_lib.py. No network."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
HOOK = ROOT / "hooks" / "loop1-plan-guard.py"
sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent), str(ROOT / "hooks"), str(ROOT / "tools")]
import inprocess_hook_testkit as tk  # noqa: E402
import loop1_diff_lib as diff_lib  # noqa: E402
from review_verdict import REVIEWER_LOGIN  # noqa: E402

sys.dont_write_bytecode = True
TMP = pathlib.Path(os.path.realpath(tempfile.mkdtemp(prefix="loop1-diff-attr-")))
HOME_DIR = TMP / "home"
XDG_DIR = HOME_DIR / ".config"
HOME_DIR.mkdir()
(HOME_DIR / ".handrail.toml").write_text("[rules]\nloop1_plan_guard = true\n", encoding="utf-8")

guard = tk.load("loop1_diff_attr_guard", HOOK)
PASSED = {"id": 1, "body": "PASS", "user": {"login": REVIEWER_LOGIN}, "created_at": "2026-01-01T00:00:00Z"}
API = {
    "repos/o/r/issues/5": {"labels": [], "state": "open"},
    "repos/o/r/issues/5/comments": [PASSED],
    "repos/o/r/issues/6": {"labels": [{"name": "needs-plan-review"}], "state": "open"},
    "repos/o/r/issues/6/comments": [],
}
STRIP_PREFIXES = ("GH_", "SKIP_", "HUMAN_", "YW_", "AGY_", "GIT_")
SHA1_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
SHA256_EMPTY_TREE = "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321"
CMD_NO = "gh pr create --base main --title t --body none"
CMD_OK = "gh pr create --base main --title t --body 'Closes #5'"
FAILS = []


def base_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(STRIP_PREFIXES)}
    env.update(
        HOME=str(HOME_DIR), USERPROFILE=str(HOME_DIR), XDG_CONFIG_HOME=str(XDG_DIR),
        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GH_REPO="o/r", PYTHONDONTWRITEBYTECODE="1",
    )
    env.update(extra)
    return env


def git_version():
    res = subprocess.run(["git", "--version"], capture_output=True, encoding="utf-8", errors="replace", env=base_env())
    match = re.search(r"\b(\d+)\.(\d+)", res.stdout or "")
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)


HAS_ATTR_TREE = git_version() >= (2, 43)


def git_run(repo, *args, extra_env=None):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True, capture_output=True, env=base_env(**(extra_env or {})),
    )


def write_files(repo, files):
    for rel, content in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content) if isinstance(content, bytes) else target.write_text(content, encoding="utf-8")


def commit_all(repo, message):
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-qm", message, "--allow-empty")


def make_repo(name, base_files, side_files, fmt="sha1"):
    repo = TMP / name
    repo.mkdir()
    git_run(repo, "init", "-q", "-b", "main", "--template=", "--object-format=" + fmt)
    write_files(repo, base_files)
    commit_all(repo, "base")
    git_run(repo, "switch", "-qc", "side")
    write_files(repo, side_files)
    commit_all(repo, "side")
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
    return subprocess.CompletedProcess(cmd, 0, "", "") if cmd[:1] == ["gh"] else None


def with_clean_env(fn, **extra):
    saved = dict(os.environ)
    try:
        for k in list(os.environ):
            if k.startswith(STRIP_PREFIXES) or k == "SKIP_LOOP1_GATE":
                os.environ.pop(k, None)
        os.environ.update(base_env(**extra))
        return fn()
    finally:
        os.environ.clear()
        os.environ.update(saved)


def run_hook(command, cwd, extra_env=None, runner=None):
    env = base_env(**(extra_env or {}))
    unset = tuple(({k for k in os.environ if k.startswith(STRIP_PREFIXES)} | {"SKIP_LOOP1_GATE"}) - set(env))
    with tk.patch_run(fake_gh_only if runner is None else runner):
        try:
            return tk.call(guard.hook, stdin=event(command, cwd), env=env, cwd=cwd, unset=unset)
        except Exception as err:
            return subprocess.CompletedProcess([], 1, "", "exception: %r" % err)


def check(label, ok, detail=""):
    if not ok:
        FAILS.append("%s%s" % (label, (": " + detail) if detail else ""))


def expect(label, res, code, text="", absent=""):
    out = res.stdout + res.stderr
    if res.returncode != code or text.lower() not in out.lower() or (absent and absent.lower() in out.lower()):
        FAILS.append("%s: wanted exit %s (%r, absent %r), got exit %s: %s"
                     % (label, code, text, absent, res.returncode, out.strip()[-300:]))


def test_empty_tree_hash_and_fail_closed():
    helper = getattr(diff_lib, "_empty_tree_hash", None)
    check("_empty_tree_hash exists", callable(helper))
    if not callable(helper):
        return

    for fmt, want in (("sha1", SHA1_EMPTY_TREE), ("sha256", SHA256_EMPTY_TREE)):
        repo = make_repo("oid-" + fmt, {"sub/a.py": "x = 1\n"}, {"sub/a.py": "x = 2\n"}, fmt=fmt)
        wt = TMP / ("wt-" + fmt)
        git_run(repo, "worktree", "add", "-q", "-b", "wt-side", str(wt))
        for place, path in (("root", repo), ("subdir", repo / "sub"), ("worktree", wt)):
            oid = with_clean_env(lambda p=path: helper(str(p)))
            check("%s empty tree from %s" % (fmt, place), oid == want, "got %r" % (oid,))

    check("missing dir returns None", with_clean_env(lambda: helper(str(TMP / "does-not-exist"))) is None)

    for label, make_res in (
        ("nonzero exit", lambda cmd: subprocess.CompletedProcess(cmd, 128, "", "fatal")),
        ("empty stdout", lambda cmd: subprocess.CompletedProcess(cmd, 0, "\n", "")),
        ("non-hex stdout", lambda cmd: subprocess.CompletedProcess(cmd, 0, "z" * 40 + "\n", "")),
        ("short stdout", lambda cmd: subprocess.CompletedProcess(cmd, 0, "deadbeef\n", "")),
        ("oserror", lambda cmd: (_ for _ in ()).throw(FileNotFoundError(2, "missing", "git"))),
        ("timeout", lambda cmd: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd, 5))),
    ):
        def fake_hash(cmd, _fn=make_res, **kw):
            return _fn(cmd) if cmd[:1] == ["git"] and "hash-object" in cmd else fake_gh_only(cmd, **kw)

        with tk.patch_run(fake_hash):
            check("hash failure (%s): _empty_tree_hash is None" % label, helper(str(TMP)) is None)
            check("hash failure (%s): _git_diff is None" % label,
                  diff_lib._git_diff(str(TMP), ["--numstat", "main...HEAD"]) is None)
            check("hash failure (%s): _diff_parts is None" % label, diff_lib._diff_parts(str(TMP), "main") is None)
        expect("hash failure (%s): hook fails closed" % label,
               run_hook(CMD_NO, TMP, runner=fake_hash), 2, "size is unknown")

    check("invalid explicit empty_tree returns None",
          diff_lib._git_diff(str(TMP), ["--numstat", "main...HEAD"], empty_tree="not-a-hash") is None)


def test_env_and_command_flags():
    recorded = []

    def spy(cmd, **kw):
        if cmd[:1] == ["git"] and "diff" in cmd:
            recorded.append((list(cmd), kw.get("env")))
        return fake_gh_only(cmd, **kw)

    repo = make_repo("env-spy", {"app.py": "a = 1\n"}, {"app.py": "a = 2\n"}, fmt="sha256")
    res = run_hook(CMD_NO, repo, extra_env={"GIT_ATTR_NOSYSTEM": "0", "GIT_ATTR_SOURCE": "HEAD"}, runner=spy)
    expect("env spy small edit passes", res, 0)
    check("env spy captured diff calls", len(recorded) >= 2, "got %d" % len(recorded))
    for idx, (cmd, env) in enumerate(recorded):
        check("diff call %d passes explicit env dict" % idx, isinstance(env, dict))
        check("diff call %d sets GIT_ATTR_NOSYSTEM=1" % idx,
              isinstance(env, dict) and env.get("GIT_ATTR_NOSYSTEM") == "1")
        check("diff call %d clears GIT_ATTR_SOURCE" % idx,
              isinstance(env, dict) and "GIT_ATTR_SOURCE" not in env)
        check("diff call %d sets attr.tree to sha256 empty tree" % idx,
              ("attr.tree=" + SHA256_EMPTY_TREE) in cmd, "cmd=%r" % (cmd,))
        check("diff call %d sets core.attributesFile to os.devnull" % idx,
              ("core.attributesFile=" + os.devnull) in cmd)


def test_repo_and_user_attributes_sha1_and_sha256():
    custom_attrs = TMP / "custom-user-attrs"
    custom_attrs.write_text("*.bin diff\n*.py -diff\n", encoding="utf-8")
    gcfg = TMP / "global-gitconfig"
    gcfg.write_text("[core]\n\tattributesFile = %s\n[attr]\n\ttree = HEAD\n" % custom_attrs.as_posix(),
                    encoding="utf-8")
    base_bin, side_bin = {"data.bin": b"head\n\x00one\n"}, {"data.bin": b"head\n\x00two\n"}
    base_txt = {"app.py": "a = 1\nb = 2\n", "sub/mod.py": "c = 3\nd = 4\n"}
    side_txt = {"app.py": "a = 10\nb = 2\n", "sub/mod.py": "c = 10\nd = 4\n"}

    for fmt in ("sha1", "sha256"):
        r_user_bin = make_repo("user-bin-" + fmt, base_bin, side_bin, fmt=fmt)
        r_user_txt = make_repo("user-txt-" + fmt, base_txt, side_txt, fmt=fmt)
        xdg_attrs = XDG_DIR / "git" / "attributes"
        xdg_attrs.parent.mkdir(parents=True, exist_ok=True)
        xdg_attrs.write_text("*.bin diff\n*.py -diff\n", encoding="utf-8")
        try:
            expect("%s global/XDG attrs keep binary detection" % fmt,
                   run_hook(CMD_NO, r_user_bin, extra_env={"GIT_CONFIG_GLOBAL": str(gcfg)}), 2, "Closes #")
            expect("%s global/XDG attrs keep small text edit allowed" % fmt,
                   run_hook(CMD_NO, r_user_txt, extra_env={"GIT_CONFIG_GLOBAL": str(gcfg)}), 0)
        finally:
            xdg_attrs.unlink(missing_ok=True)

        if not HAS_ATTR_TREE:
            continue

        r_wt_bin = make_repo("wt-bin-" + fmt, base_bin, side_bin, fmt=fmt)
        (r_wt_bin / ".gitattributes").write_text("*.bin diff\n", encoding="utf-8")
        expect("%s uncommitted .gitattributes binary requires ticket" % fmt, run_hook(CMD_NO, r_wt_bin), 2, "Closes #")
        expect("%s uncommitted .gitattributes binary allows reviewed ticket" % fmt, run_hook(CMD_OK, r_wt_bin), 0)

        r_wt_txt = make_repo("wt-txt-" + fmt, base_txt, side_txt, fmt=fmt)
        (r_wt_txt / ".gitattributes").write_text("*.py -diff\n", encoding="utf-8")
        expect("%s uncommitted .gitattributes small text edit allowed" % fmt, run_hook(CMD_NO, r_wt_txt), 0)

        r_cm_bin = make_repo("cm-bin-" + fmt, base_bin,
                             {**side_bin, ".gitattributes": "*.bin diff\n", "sub/.gitattributes": "*.py binary\n"},
                             fmt=fmt)
        expect("%s committed .gitattributes binary requires ticket" % fmt, run_hook(CMD_NO, r_cm_bin), 2, "Closes #")
        expect("%s committed .gitattributes with GIT_ATTR_SOURCE=HEAD requires ticket" % fmt,
               run_hook(CMD_NO, r_cm_bin, extra_env={"GIT_ATTR_SOURCE": "HEAD"}), 2, "Closes #")
        expect("%s committed .gitattributes with GIT_CONFIG_PARAMETERS requires ticket" % fmt,
               run_hook(CMD_NO, r_cm_bin, extra_env={"GIT_CONFIG_PARAMETERS": "'attr.tree=HEAD'"}), 2, "Closes #")
        expect("%s committed .gitattributes with GIT_CONFIG_COUNT requires ticket" % fmt,
               run_hook(CMD_NO, r_cm_bin, extra_env={
                   "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "attr.tree", "GIT_CONFIG_VALUE_0": "HEAD",
               }), 2, "Closes #")

        r_cm_txt = make_repo("cm-txt-" + fmt, base_txt,
                             {**side_txt, ".gitattributes": "*.py -diff\n", "sub/.gitattributes": "*.py binary\n"},
                             fmt=fmt)
        expect("%s committed root+nested .gitattributes keeps small text edit allowed" % fmt,
               run_hook(CMD_NO, r_cm_txt), 0)

    if not HAS_ATTR_TREE:
        print("loop1-diff-reproducible-selftest: skipped attr.tree cases (git < 2.43)")


def test_real_subprocess_sha256():
    repo = make_repo("subproc-sha256", {"data.bin": b"head\n\x00one\n"}, {"data.bin": b"head\n\x00two\n"},
                     fmt="sha256")
    extra_env = {}
    if HAS_ATTR_TREE:
        (repo / ".gitattributes").write_text("*.bin diff\n", encoding="utf-8")
    else:
        custom = TMP / "subproc-attrs"
        custom.write_text("*.bin diff\n", encoding="utf-8")
        gcfg = TMP / "subproc-gitconfig"
        gcfg.write_text("[core]\n\tattributesFile = %s\n" % custom.as_posix(), encoding="utf-8")
        extra_env["GIT_CONFIG_GLOBAL"] = str(gcfg)
    res = subprocess.run(
        [sys.executable, str(HOOK)], input=event(CMD_NO, repo), capture_output=True,
        encoding="utf-8", errors="replace", env=base_env(**extra_env), cwd=str(repo), timeout=30,
    )
    expect("real subprocess sha256 attribute isolation", res, 2, "Closes #", absent="Traceback")


if __name__ == "__main__":
    try:
        for suite in (
            test_empty_tree_hash_and_fail_closed,
            test_env_and_command_flags,
            test_repo_and_user_attributes_sha1_and_sha256,
            test_real_subprocess_sha256,
        ):
            suite()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n".join(["FAIL: %d failures" % len(FAILS)] + FAILS) if FAILS
          else "loop1-diff-reproducible-selftest: all cases passed")
    sys.exit(1 if FAILS else 0)
