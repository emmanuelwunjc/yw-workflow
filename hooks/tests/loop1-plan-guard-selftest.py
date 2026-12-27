#!/usr/bin/env python3
"""Self-test for tools/loop1_verdict.py and hooks/loop1-plan-guard.py.

A fake gh answers from a JSON file (one key per API path; a missing path fails
like an API error). The bulk cases call main(), hook() and ci() in this process
with subprocess.run patched, so `gh` goes to the fake and every other command (e.g. real
git) runs for real. review_verdict and the hook share the one subprocess module, so one
patch covers `api()` however loop1_verdict bound it. A few real command-line runs per
entry point use a sitecustomize shim to route `gh` to the same fake. No network.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
VERDICT, HOOK = ROOT / "tools" / "loop1_verdict.py", ROOT / "hooks" / "loop1-plan-guard.py"
sys.path.insert(0, str(ROOT / "hooks"))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import handrail_config  # noqa: E402
import inprocess_hook_testkit as tk  # noqa: E402
from review_verdict import REVIEWER_LOGIN as BOT  # noqa: E402

guard = tk.load("loop1_plan_guard", HOOK)
lv = tk.load("loop1_verdict", VERDICT)

REPO = "o/r"
FAKE_GH = r'''
import json, os, sys
args = sys.argv[1:]
data = json.load(open(os.environ["FAKE_GH_DATA"]))
path = next((a for a in args if a.startswith("repos/")), None)
if args[:1] != ["api"] or path not in data:
    sys.stderr.write("fake gh: HTTP 404: %s\n" % " ".join(args))
    sys.exit(1)
if "--slurp" in args and path + "#pages" in data:
    print(json.dumps(data[path + "#pages"]))
elif path + "#raw" in data:
    print(data[path + "#raw"])
else:
    print(json.dumps([data[path]] if "--slurp" in args else data[path]))
'''
SHIM = r'''
import os, subprocess, sys
_init = subprocess.Popen.__init__
def _patched(self, args, *a, **k):
    if isinstance(args, list) and args[:1] == ["gh"]:
        args = [sys.executable, os.environ["FAKE_GH"]] + args[1:]
    _init(self, args, *a, **k)
subprocess.Popen.__init__ = _patched
'''
TMP = Path(tempfile.mkdtemp(prefix="loop1-selftest-"))
(TMP / "fake_gh.py").write_text(FAKE_GH, encoding="utf-8")
(TMP / "sitecustomize.py").write_text(SHIM, encoding="utf-8")
FAILS = []


def comment(cid, body, login=BOT, url=True):
    c = {"id": cid, "body": body, "user": {"login": login}, "created_at": "2026-12-01T10:%02d:00Z" % cid}
    if url:
        c["html_url"] = "https://example.test/c%d" % cid
    return c


def issue(n, comments, labels=(), pr=False):
    meta = {"labels": [{"name": l} for l in labels], "state": "open"}
    if pr:
        meta["pull_request"] = {}
    return {"repos/%s/issues/%s" % (REPO, n): meta, "repos/%s/issues/%s/comments" % (REPO, n): comments}


PASS5, HOLD6 = comment(1, "PASS\n\nplan ok"), comment(1, "PASS")
BASE = {}
BASE.update(issue(5, [PASS5]))
BASE.update(issue(6, [HOLD6], labels=["needs-plan-review"]))


FAKE_CODE = compile(FAKE_GH, "fake_gh", "exec")


def fake_gh(cmd, **kw):
    """subprocess.run stand-in: `gh` runs the fake script in memory, anything else returns None (runs for real)."""
    if cmd[:1] != ["gh"]:
        return None
    return tk.call(lambda: exec(FAKE_CODE, {"__name__": "fake_gh"}), argv=cmd[1:])


def run(fn, data, stdin="", cwd=None, **env_extra):
    (TMP / "data.json").write_text(json.dumps(data), encoding="utf-8")
    env = {"GH_REPO": REPO, "FAKE_GH_DATA": str(TMP / "data.json"), **env_extra}
    with tk.patch_run(fake_gh):
        return tk.call(fn, stdin=stdin, env=env, cwd=cwd, unset=("SKIP_LOOP1_GATE",))


def real(script, argv, data, stdin="", cwd=None):
    """One real process with `gh` routed to the fake by the sitecustomize shim."""
    (TMP / "data.json").write_text(json.dumps(data), encoding="utf-8")
    env = dict(FAKE_GH=str(TMP / "fake_gh.py"), FAKE_GH_DATA=str(TMP / "data.json"), PYTHONPATH=str(TMP),
               GH_REPO=REPO, SKIP_LOOP1_GATE="")
    return tk.smoke(script, stdin, argv, env, cwd)


def expect(name, got, want, out="", must=""):
    if got != want or must not in out:
        FAILS.append("%s: exit %s (want %s), output %r (want %r)" % (name, got, want, out[:200], must))


def verdict(name, data, want, must="", args=("5", "-R", REPO)):
    p = run(lambda: lv.main(list(args)), data)
    expect("verdict: " + name, p.returncode, want, p.stdout + p.stderr, must)


def hook(name, cmd, want, data=BASE, cwd=None, must="", **env_extra):
    payload = json.dumps({"tool_name": "Bash", "cwd": str(cwd or ROOT), "tool_input": {"command": cmd}})
    p = run(guard.hook, data, stdin=payload, cwd=cwd, **env_extra)
    expect("hook: " + name, p.returncode, want, p.stdout + p.stderr, must)


def test_verdict():
    verdict("PASS from the bot", BASE, 0, "https://example.test/c1")
    verdict("PASS without html_url prints the id", issue(5, [comment(7, "PASS", url=False)]), 0, "7")
    pages = issue(5, [])
    pages["repos/%s/issues/5/comments#pages" % REPO] = [[comment(1, "PASS")], [comment(2, "nice", "dev")]]
    verdict("PASS then a comment on page two", pages, 0, "c1")
    pages["repos/%s/issues/5/comments#pages" % REPO] = [[comment(1, "PASS")], [comment(2, "BLOCK 1")]]
    verdict("BLOCK on page two", pages, 1, "BLOCK")
    verdict("newer non-bot PASS keeps the bot PASS", issue(5, [comment(1, "PASS"), comment(2, "PASS", "dev")]), 0, "c1")
    verdict("sole non-bot PASS", issue(5, [comment(1, "PASS", "dev")]), 1, "no PASS")
    verdict("newer BLOCK", issue(5, [comment(1, "PASS"), comment(2, "BLOCK 2", "dev")]), 1, "BLOCK")
    verdict("newer bare REVIEW", issue(5, [comment(1, "PASS"), comment(2, "REVIEW", "dev")]), 1, "REVIEW")
    verdict("needs-plan-review label", issue(5, [comment(1, "PASS")], labels=["needs-plan-review"]), 1, "needs-plan-review")
    verdict("a pull request", issue(5, [comment(1, "PASS")], pr=True), 1, "pull request")
    verdict("no comments", issue(5, []), 1, "no PASS")
    verdict("API error", {}, 1)
    raw = issue(5, [])
    raw["repos/%s/issues/5/comments#raw" % REPO] = "{not json"
    verdict("malformed JSON", raw, 1)
    verdict("bad issue", BASE, 2, args=("x", "-R", REPO))
    verdict("no repo", BASE, 2, args=("5",))


def test_branches():
    hook("develop reviewed", "gh issue develop 5 -R o/r", 0)
    hook("develop unreviewed", "gh issue develop 6 -R o/r", 2, must="needs-plan-review")
    hook("develop via GH_REPO", "gh issue develop 6", 2)
    hook("develop via URL", "gh issue develop https://github.com/o/r/issues/6", 2, GH_REPO="x/y")
    for flag in ("--list", "-l", "--help", "-h"):
        hook("develop " + flag, "gh issue develop 6 %s" % flag, 0)
    hook("checkout -b reviewed", "git checkout -b feat/5-x", 0)
    hook("checkout -B", "git checkout -B feat/6-x", 2)
    hook("switch -C", "git switch -C feat/6-x", 2)
    hook("switch --create", "git switch --create feat/6-x", 2)
    hook("switch --force-create=", "git switch --force-create=feat/6-x", 2)
    hook("worktree add -B", "git worktree add ../w -B feat/6-x", 2)
    hook("worktree add -b", "git -C . worktree add -b feat/6-x ../w", 2)
    hook("issue- prefix", "git checkout -b feat/issue-6-x", 2)
    hook("trailing number", "git checkout -b feat/x-6", 2)
    hook("orca loop name", "orca worktree create --name loop-pr701-1765740000-4821", 0, cwd=TMP)
    hook("orca grill name, ticket branch", "orca worktree create --name grill-706-slug --branch feat/6-slug", 2, cwd=TMP)
    hook("orca unreviewed branch", "orca worktree create --name w --branch feat/6-slug", 2, cwd=TMP)
    hook("orca issue- name", "orca worktree create --name issue-6-w", 2, cwd=TMP)
    hook("orca reviewed branch", "orca worktree create --name w --branch feat/5-slug", 0, cwd=TMP)
    for name in ("fix/v2-parser", "fix/2026-12-14-sync", "docs/handoff-2026-12-14", "chore/123-review-pr", "plan-9"):
        hook("not a ticket: " + name, "git checkout -b %s" % name, 0)
    hook("skip prefix", "SKIP_LOOP1_GATE=1 git checkout -b feat/6-x", 0, must="SKIP_LOOP1_GATE")
    hook("skip env arg", "env SKIP_LOOP1_GATE=1 gh issue develop 6", 0)
    hook("skip export", "export SKIP_LOOP1_GATE=1; git checkout -b feat/6-x", 0)
    hook("skip hook env", "git checkout -b feat/6-x", 0, SKIP_LOOP1_GATE="1")
    hook("other command", "ls -la", 0)
    hook("rule is on by default", "git checkout -b feat/6-x", 2 if handrail_config.DEFAULTS.get("loop1_plan_guard") else 0)


def make_repo(files):
    path = TMP / ("repo%d" % len(list(TMP.glob("repo*"))))
    path.mkdir()
    git = ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.test"]
    subprocess.run(git[:3] + ["init", "-q", "-b", "main"], check=True)
    (path / "README.md").write_text("x\n", encoding="utf-8")
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-qm", "init"], check=True)
    for name, n in files.items():
        (path / name).write_text("x\n" * n, encoding="utf-8")
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-qm", "work"], check=True)
    subprocess.run(git[:3] + ["checkout", "-q", "-b", "side"], check=True)
    subprocess.run(git[:3] + ["reset", "-q", "--hard", "HEAD"], check=True)
    subprocess.run(git[:3] + ["branch", "-q", "-f", "main", "HEAD~1"], check=True)
    return path


def test_pr_create():
    big = make_repo({"a.TSX": 13, "b.CSS": 13})
    small = make_repo({"a.py": 10})
    docs = make_repo({"a.md": 90})
    (big / "body.md").write_text("## ELI5\n\nok\n\nCloses #5\n", encoding="utf-8")
    pr = "gh pr create --title t --body '%s'"
    hook("docs only", pr % "none", 0, cwd=docs)
    hook("trivial", pr % "none", 0, cwd=small)
    hook("uppercase suffixes, no issue", pr % "none", 2, cwd=big, must="Closes #")
    hook("uppercase suffixes, reviewed issue", pr % "Closes #5", 0, cwd=big)
    hook("unreviewed issue", pr % "Closes #6", 2, cwd=big, must="needs-plan-review")
    hook("one unreviewed of two", pr % "Closes #5 and fixes #6", 2, cwd=big)
    hook("draft", (pr % "none") + " --draft", 2, cwd=big)
    hook("base flag", (pr % "Closes #5") + " --base main", 0, cwd=big)
    hook("unknown base fails closed", (pr % "Closes #5") + " -B nope", 2, cwd=big)
    hook("fill has no body", "gh pr create --fill", 2, cwd=big)
    hook("body file", "gh pr create --title t --body-file body.md", 0, cwd=big)
    hook("unreadable body file", "gh pr create --title t --body-file nope.md", 2, cwd=big)
    hook("cd into the repo", "cd %s && %s" % (big.as_posix(), pr % "Closes #5"), 0, cwd=ROOT)
    hook("skip", "SKIP_LOOP1_GATE=1 " + pr % "none", 0, cwd=big)


def base_repo(local, origin=None, base="main"):
    """A docs branch on top of 40 merged code lines. `local` and `origin` name where
    <base> and origin/<base> point: before those lines ("seed") or after them ("tip")."""
    path = TMP / ("repo%d" % len(list(TMP.glob("repo*"))))
    path.mkdir()

    def git(*args):
        p = subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.test", *args],
                           check=True, capture_output=True, text=True)
        return p.stdout.strip()

    def commit(name, n):
        (path / name).write_text("x\n" * n, encoding="utf-8")
        git("add", "-A")
        git("commit", "-qm", name)
        return git("rev-parse", "HEAD")

    git("init", "-q", "-b", "work")
    at = {"seed": commit("seed.md", 1), "tip": commit("lib.py", 40)}
    commit("note.md", 3)
    git("branch", "-f", base, at[local])
    if origin:
        git("update-ref", "refs/remotes/origin/" + base, at[origin])
        git("tag", "origin/" + base, at[local])  # a short name must not win over the remote ref
    return path


def test_base_ref():
    """The count is against origin/<base>, which GitHub compares with (#879)."""
    pr = "gh pr create --title t --body none"
    hint = "if the count looks too high, run git fetch origin and try again"
    hook("stale local main, docs only", pr, 0, cwd=base_repo("seed", "tip"))
    hook("local main ahead of origin", pr, 2, cwd=base_repo("tip", "seed"), must=hint)
    hook("no remote, docs only", pr, 0, cwd=base_repo("tip"))
    hook("no remote, code", pr, 2, cwd=base_repo("seed"), must=hint)
    hook("stale local release, --base", pr + " --base release", 0, cwd=base_repo("seed", "tip", "release"))
    hook("stacked branch, stale local parent", pr + " --base feat/low", 0, cwd=base_repo("seed", "tip", "feat/low"))


def ci(name, data, want, argv=("9",), **env_extra):
    p = run(lambda: guard.ci(list(argv)), data, **env_extra)
    expect("check-pr: " + name, p.returncode, want, p.stdout + p.stderr)


def pull(body, files, pages=None):
    d = dict(BASE)
    d["repos/%s/pulls/9" % REPO] = {"body": body}
    d["repos/%s/pulls/9/files" % REPO] = files
    if pages:
        d["repos/%s/pulls/9/files#pages" % REPO] = pages
    return d


def test_check_pr():
    code = lambda n, name="a.py": {"filename": name, "additions": n, "deletions": 0}  # noqa: E731
    ci("docs only", pull("none", [{"filename": "a.md", "additions": 99, "deletions": 0}]), 0)
    ci("trivial", pull("none", [code(24)]), 0)
    ci("big, no issue", pull("none", [code(25)]), 1)
    ci("big, reviewed issue", pull("Closes #5", [code(25)]), 0)
    ci("big, unreviewed issue", pull("Closes #6", [code(25)]), 1)
    ci("uppercase suffixes", pull("none", [code(13, "A.TSX"), code(12, "B.CSS")]), 1)
    ci("paginated files", pull("none", [], pages=[[code(13)], [code(13, "b.go")]]), 1)
    ci("paginated files, reviewed", pull("Closes #5", [], pages=[[code(13)], [code(13, "b.go")]]), 0)
    ci("zero files", pull("Closes #5", []), 1)
    ci("API error", {}, 1)
    ci("skip is ignored", pull("none", [code(25)]), 1, SKIP_LOOP1_GATE="1")
    ci("no pr number", BASE, 2, argv=())


def labeled(n, event, login, label="human_bypass"):
    return {"id": n, "event": event, "label": {"name": label}, "actor": {"login": login},
            "created_at": "2026-12-17T10:%02d:00Z" % n}


def test_human_bypass():
    """The owner-only human_bypass label skips the Loop 1 rule and nothing else."""
    big = pull("none", [{"filename": "a.py", "additions": 40, "deletions": 0}])
    key = "repos/%s/issues/9/events" % REPO

    def case(name, events, want, must="", owner="boss", pages=None):
        d = dict(big, **({key: events} if events is not None else {}))
        if pages:
            d.setdefault(key, [])
            d[key + "#pages"] = pages
        p = run(lambda: guard.ci(["9"]), d, **({"HUMAN_BYPASS_OWNER": owner} if owner else {}))
        expect("bypass: " + name, p.returncode, want, p.stdout + p.stderr, must)

    case("owner label passes", [labeled(1, "labeled", "boss")], 0, "Loop 1 bypass used by boss")
    case("owner label output holds the time", [labeled(1, "labeled", "boss")], 0, "2026-12-17T10:01:00Z")
    case("non-owner output holds the time", [labeled(1, "labeled", "eve")], 1, "2026-12-17T10:01:00Z")
    case("labeled on page 1, unlabeled on page 2 fails", None, 1,
         pages=[[labeled(1, "labeled", "boss")], [labeled(2, "unlabeled", "eve")]])
    case("labeled on page 2 passes", None, 0, pages=[[labeled(1, "labeled", "boss")], [labeled(2, "unlabeled", "boss"),
                                                                                       labeled(3, "labeled", "boss")]])
    case("events out of array order: the latest created_at decides",
         [labeled(3, "unlabeled", "boss"), labeled(1, "labeled", "boss")], 1)
    case("bot actor fails", [labeled(1, "labeled", "github-actions[bot]")], 1, "applied by github-actions[bot]")
    case("empty actor fails", [{"id": 1, "event": "labeled", "label": {"name": "human_bypass"}, "actor": None,
                                "created_at": "2026-12-17T10:01:00Z"}], 1, "applied by unknown")
    case("empty actor and empty owner fails", [{"id": 1, "event": "labeled", "label": {"name": "human_bypass"},
                                                "actor": {"login": ""}, "created_at": "2026-12-17T10:01:00Z"}], 1, owner="")
    case("label name is case exact", [labeled(1, "labeled", "boss", label="Human_Bypass")], 1)
    case("label name with a dash fails", [labeled(1, "labeled", "boss", label="human-bypass")], 1)
    case("label name with a space fails", [labeled(1, "labeled", "boss", label="human bypass")], 1)
    case("owner login case is ignored", [labeled(1, "labeled", "Boss")], 0, "Loop 1 bypass used")
    case("non-owner label fails", [labeled(1, "labeled", "eve")], 1, "applied by eve")
    case("longer prefix actor fails", [labeled(1, "labeled", "boss2")], 1, "applied by boss2")
    case("shorter prefix actor fails", [labeled(1, "labeled", "bos")], 1, "applied by bos")
    case("removed label fails", [labeled(1, "labeled", "boss"), labeled(2, "unlabeled", "boss")], 1)
    case("re-added label passes", [labeled(1, "labeled", "boss"), labeled(2, "unlabeled", "boss"),
                                   labeled(3, "labeled", "boss")], 0)
    case("other actor re-labels after removal fails", [labeled(1, "labeled", "boss"),
                                                       labeled(2, "unlabeled", "boss"),
                                                       labeled(3, "labeled", "eve")], 1, "applied by eve")
    case("other label name fails", [labeled(1, "labeled", "boss", label="human_bypass2")], 1)
    case("no owner configured fails", [labeled(1, "labeled", "boss")], 1, "no owner is configured", owner="")
    case("events unreadable fails", None, 1)
    case("no label events fails", [], 1)


def test_real_processes():
    """Real command lines: allow and block exit codes, stdin and stderr for all three entry points."""
    p = real(VERDICT, ["5", "-R", REPO], BASE)
    expect("real verdict allow", p.returncode, 0, p.stdout, "https://example.test/c1")
    p = real(VERDICT, ["6", "-R", REPO], BASE)
    expect("real verdict block", p.returncode, 1, p.stdout, "needs-plan-review")
    for cmd, want, must in (("git checkout -b feat/5-x", 0, ""), ("git checkout -b feat/6-x", 2, "needs-plan-review")):
        payload = json.dumps({"tool_name": "Bash", "cwd": str(ROOT), "tool_input": {"command": cmd}})
        p = real(HOOK, [], BASE, stdin=payload)
        expect("real hook " + cmd, p.returncode, want, p.stdout + p.stderr, must)
    d = pull("none", [{"filename": "a.py", "additions": 24, "deletions": 0}])
    expect("real check-pr allow", real(HOOK, ["check-pr", "9"], d).returncode, 0)
    d = pull("none", [{"filename": "a.py", "additions": 25, "deletions": 0}])
    p = real(HOOK, ["check-pr", "9"], d)
    expect("real check-pr block", p.returncode, 1, p.stdout, "Blocked")


if __name__ == "__main__":
    for suite in (test_verdict, test_branches, test_pr_create, test_base_ref, test_check_pr, test_human_bypass, test_real_processes):
        suite()
    print("\n".join(FAILS) if FAILS else "loop1-plan-guard-selftest: all cases passed")
    sys.exit(1 if FAILS else 0)
