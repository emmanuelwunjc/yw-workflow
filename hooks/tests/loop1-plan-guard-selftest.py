#!/usr/bin/env python3
"""Self-test for tools/loop1_verdict.py and hooks/loop1-plan-guard.py.

A fake gh answers from a JSON file (one key per API path; a missing path fails
like an API error), and a sitecustomize shim routes `gh` to it on every OS. No network.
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
import handrail_config  # noqa: E402
from review_verdict import REVIEWER_LOGIN as BOT  # noqa: E402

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
    meta = {"labels": [{"name": l} for l in labels]}
    if pr:
        meta["pull_request"] = {}
    return {"repos/%s/issues/%s" % (REPO, n): meta, "repos/%s/issues/%s/comments" % (REPO, n): comments}


PASS5, HOLD6 = comment(1, "PASS\n\nplan ok"), comment(1, "PASS")
BASE = {}
BASE.update(issue(5, [PASS5]))
BASE.update(issue(6, [HOLD6], labels=["needs-plan-review"]))


def run(argv, data, stdin=None, cwd=None, **env_extra):
    (TMP / "data.json").write_text(json.dumps(data), encoding="utf-8")
    env = dict(os.environ, FAKE_GH=str(TMP / "fake_gh.py"), FAKE_GH_DATA=str(TMP / "data.json"),
               PYTHONPATH=str(TMP), PYTHONDONTWRITEBYTECODE="1", GH_REPO=REPO)
    env.pop("SKIP_LOOP1_GATE", None)
    env.update(env_extra)
    return subprocess.run([sys.executable] + argv, input=stdin, capture_output=True, text=True,
                          env=env, cwd=str(cwd) if cwd else None)


def expect(name, got, want, out="", must=""):
    if got != want or must not in out:
        FAILS.append("%s: exit %s (want %s), output %r (want %r)" % (name, got, want, out[:200], must))


def verdict(name, data, want, must="", n="5"):
    p = run([str(VERDICT), n, "-R", REPO], data)
    expect("verdict: " + name, p.returncode, want, p.stdout + p.stderr, must)


def hook(name, cmd, want, data=BASE, cwd=None, must="", **env_extra):
    payload = json.dumps({"tool_name": "Bash", "cwd": str(cwd or ROOT), "tool_input": {"command": cmd}})
    p = run([str(HOOK)], data, stdin=payload, cwd=cwd, **env_extra)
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
    p = run([str(VERDICT), "x", "-R", REPO], BASE)
    expect("verdict: bad issue", p.returncode, 2)
    p = run([str(VERDICT), "5"], BASE)
    expect("verdict: no repo", p.returncode, 2)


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
    hook("orca grill exempts the branch", "orca worktree create --name grill-706-slug --branch feat/6-slug", 0, cwd=TMP)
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


def ci(name, data, want, **env_extra):
    p = run([str(HOOK), "check-pr", "9"], data, **env_extra)
    expect("check-pr: " + name, p.returncode, want, p.stdout + p.stderr)


def pull(body, files, pages=None):
    d = dict(BASE)
    d["repos/%s/pulls/9" % REPO] = {"body": body}
    d["repos/%s/pulls/9/files" % REPO] = files
    if pages:
        d["repos/%s/pulls/9/files#pages" % REPO] = pages
    return d


def test_check_pr():
    code = lambda n, name="a.py": {"filename": name, "changes": n}  # noqa: E731
    ci("docs only", pull("none", [{"filename": "a.md", "changes": 99}]), 0)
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
    p = run([str(HOOK), "check-pr"], BASE)
    expect("check-pr: no pr number", p.returncode, 2)


if __name__ == "__main__":
    for suite in (test_verdict, test_branches, test_pr_create, test_check_pr):
        suite()
    print("\n".join(FAILS) if FAILS else "loop1-plan-guard-selftest: all cases passed")
    sys.exit(1 if FAILS else 0)
