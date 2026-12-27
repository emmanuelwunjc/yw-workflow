#!/usr/bin/env python3
"""Self-test for the strict Loop 2 rule in require-code-review.py (#707).

A non-trivial PR (25+ changed code lines) merges only when `tools/review_verdict.py`
finds a `COMMENTED` `PASS` from the reviewer bot whose reviewed diff still equals
the head's diff. This runs the real hook, in hook mode and in `check-pr` mode,
against a fake `gh` that serves `gh api` JSON, and pins what must NOT pass:
CHANGES_REQUESTED, BLOCK, REVIEW, a PASS from anyone else, a stale head diff, and
frontend files spelled in capitals. It also pins how the repo and PR are found.

Run: ./hooks/tests/require-code-review-strict-selftest.py
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from require_review_testkit import in_process  # noqa: E402

HOOK = pathlib.Path(__file__).resolve().parent.parent / "require-code-review.py"
BOT = "yiming-reviewer[bot]"
API = "repos/own/repo/pulls/7"

# Serves the fixture's `api` map by path (wrapped in one page for --slurp), answers
# `gh pr view --json url` only in the fixture's directory, and shows no checks.
FAKE_GH = r"""#!/usr/bin/env python3
import json, os, sys
fx = json.load(open(os.environ["FAKE_GH_FIXTURES"]))
a = sys.argv[1:]
if a[0] == "api":
    body = fx["api"].get(a[1])
    if body is None:
        sys.stderr.write("HTTP 404\n")
        sys.exit(1)
    print(json.dumps([body] if "--slurp" in a else body))
elif a[:2] == ["pr", "view"] and os.path.realpath(os.getcwd()) == fx["cwd"]:
    print("https://github.com/own/repo/pull/" + a[2])
elif a[:2] != ["pr", "checks"]:
    sys.exit(1)
"""


def files(*specs):
    return [{"filename": n, "additions": a, "deletions": d} for n, a, d in specs]


def review(body, state="COMMENTED", login=BOT, commit="h1", rid=1):
    return {"id": rid, "state": state, "body": body, "commit_id": commit,
            "submitted_at": "2026-01-0%dT00:00:00Z" % rid, "user": {"login": login}}


def compare(sha, line):
    patch = {"filename": "src/app.py", "status": "modified", "sha": "blob" + line,
             "patch": "@@ -1 +1 @@\n" + line}
    return {"repos/own/repo/compare/main...%s" % sha: {"merge_base_commit": {"sha": "m"}, "files": [patch]}}


def world(changed, reviews, **extra):
    api = {API: {"base": {"ref": "main"}, "head": {"sha": "h1"}, "changed_files": len(changed)},
           API + "/files": changed, API + "/reviews": reviews,
           "repos/own/repo/issues/7/events": []}
    api.update(extra)
    return api


BIG = files(("src/app.py", 30, 6))                       # 36 code lines
UPPER = files(("WEB/App.TSX", 60, 0), ("WEB/Site.CSS", 40, 0))
PASS = review("PASS\n\nAll good.")
STALE = review("PASS", commit="h0")
SAME = dict(compare("h0", "+x"), **compare("h1", "+x"))
MOVED = dict(compare("h0", "+x"), **compare("h1", "+y"))

# (label, fixture api map, may it merge)
CASES = [
    ("bot PASS at the head", world(BIG, [PASS]), True),
    ("no review at all", world(BIG, []), False),
    ("CHANGES_REQUESTED", world(BIG, [review("PASS", state="CHANGES_REQUESTED")]), False),
    ("APPROVED", world(BIG, [review("PASS", state="APPROVED")]), False),
    ("BLOCK from the bot", world(BIG, [review("BLOCK 2\n\nTwo defects.")]), False),
    ("REVIEW from the bot", world(BIG, [review("REVIEW 1\n\nA person decides.")]), False),
    ("PASS from the PR author", world(BIG, [review("PASS", login="pr-author")]), False),
    ("loose approval prose", world(BIG, [review("Verdict: approve")]), False),
    ("a newer BLOCK beats an older PASS", world(BIG, [PASS, review("BLOCK 1", rid=2)]), False),
    ("stale head, the change moved", world(BIG, [STALE], **MOVED), False),
    ("stale head, the same change", world(BIG, [STALE], **SAME), True),
    ("uppercase .TSX and .CSS, no review", world(UPPER, []), False),
    ("uppercase .TSX and .CSS, bot PASS", world(UPPER, [PASS]), True),
    ("trivial code diff", world(files(("a.py", 3, 1)), []), True),
    ("docs only, uppercase suffix", world(files(("README.MD", 900, 900)), []), True),
]
# The question cannot be answered: no PR files, no review list, or an empty list.
UNKNOWN = [
    ("files API fails", {API: world(BIG, [])[API]}),
    ("files API is empty", world([], [PASS])),
    ("reviews API fails", {k: v for k, v in world(BIG, []).items() if not k.endswith("reviews")}),
]

try:
    tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp(prefix="rcr-strict-")))
    (tmp / "bin").mkdir()
    (tmp / "work").mkdir()
    (tmp / "other").mkdir()
    gh = tmp / "bin" / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    failures = []
    hook_here = in_process(HOOK, FAKE_GH)


    def run(api, argv, event=None, real=False, **env_extra):
        """One hook run, in this process. `real` starts the command line instead."""
        (tmp / "fx.json").write_text(json.dumps({"api": api, "cwd": str(tmp / "work")}))
        env = dict(os.environ, PATH=str(tmp / "bin") + os.pathsep + os.environ["PATH"],
                   FAKE_GH_FIXTURES=str(tmp / "fx.json"))
        for key in ("GH_REPO", "GH_HOST", "SKIP_REVIEW_GATE"):
            env.pop(key, None)
        env.update(env_extra)
        stdin = json.dumps(event) if event else ""
        if not real:
            return hook_here(stdin, tmp, env, argv)
        return subprocess.run([sys.executable, str(HOOK)] + argv, capture_output=True, text=True,
                              input=stdin, env=env, cwd=tmp, timeout=90)


    def merge(command, **event):
        return {"tool_name": "Bash", "tool_input": {"command": command}, **event}


    def expect(label, out, code, *texts):
        miss = [t for t in texts if t not in out.stderr]
        if out.returncode != code or miss:
            failures.append("  %s: wanted exit %d with %s, got exit %d: %s"
                            % (label, code, texts, out.returncode, out.stderr.strip()[:200]))


    def judge(label, api, ok):
        """Both modes. Blocked means exit 2 in the hook, exit 1 in CI, and the message
        names the one login that counts."""
        ci = run(api, ["check-pr", "7"], GH_REPO="own/repo")
        hook = run(api, [], merge("gh pr merge 7 -R own/repo --squash"))
        if ok:
            expect(label + " (check-pr)", ci, 0)
            expect(label + " (hook)", hook, 0)
        else:
            expect(label + " (check-pr)", ci, 1, BOT)
            expect(label + " (hook)", hook, 2, BOT)


    for label, api, ok in CASES:
        judge(label, api, ok)

    # The refusal reason from review_verdict.py is shown, not swallowed.
    out = run(CASES[8][1], [], merge("gh pr merge 7 -R own/repo"))
    expect("refusal detail is shown", out, 2, "newest verdict", "BLOCK 1")
    out = run(CASES[9][1], [], merge("gh pr merge 7 -R own/repo"))
    expect("a moved diff says so", out, 2, "changed since")

    # unknown: CI fails closed, the local hook warns and lets the merge through.
    for label, api in UNKNOWN:
        expect("unknown, " + label + " (check-pr)", run(api, ["check-pr", "7"], GH_REPO="own/repo"),
               1, "unknown")
        expect("unknown, " + label + " (hook)", run(api, [], merge("gh pr merge 7 -R own/repo")),
               0, "unknown")

    # Where the repo and the PR number come from. The PR is unreviewed, so a lookup
    # that lands in the wrong place finds nothing and the hook would let it through.
    blocked = world(BIG, [])
    other = str(tmp / "other")
    work = (tmp / "work").as_posix()
    for label, command, env in [
        ("PR URL", "gh pr merge https://github.com/own/repo/pull/7", {}),
        ("-R as a URL", "gh pr merge 7 -R https://github.com/own/repo", {}),
        ("GH_REPO prefix", "GH_REPO=own/repo gh pr merge 7", {}),
        ("GH_REPO in the hook's environment", "gh pr merge 7", {"GH_REPO": "own/repo"}),
        ("cd only", "cd %s && gh pr merge 7" % work, {}),
    ]:
        expect("resolution: " + label, run(blocked, [], merge(command, cwd=other), **env), 2, BOT)
    expect("resolution: nothing names the repo", run(blocked, [], merge("gh pr merge 7", cwd=other)),
           0, "unknown")

    # SKIP_REVIEW_GATE=1: the hook honors it out loud, CI never does.
    out = run(blocked, [], merge("export SKIP_REVIEW_GATE=1; gh pr merge 7 -R own/repo"))
    expect("override in hook mode", out, 0, "review gate skipped")
    expect("override ignored by check-pr", run(blocked, ["check-pr", "7"], GH_REPO="own/repo",
                                               SKIP_REVIEW_GATE="1"), 1, BOT)

    # Real command lines: the shebang, argv and stdin wiring, allow and block, both modes.
    for label, argv, event, env, code in [
        ("check-pr allow", ["check-pr", "7"], None, {"GH_REPO": "own/repo"}, 0),
        ("check-pr block", ["check-pr", "7"], None, {"GH_REPO": "own/repo"}, 1),
        ("hook allow", [], merge("gh pr merge 7 -R own/repo --squash"), {}, 0),
        ("hook block", [], merge("gh pr merge 7 -R own/repo --squash"), {}, 2),
    ]:
        api = CASES[0][1] if code == 0 else CASES[1][1]
        expect("real CLI, " + label, run(api, argv, event, real=True, **env), code,
               *([BOT] if code else []))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

if failures:
    print("FAIL: %d failures" % len(failures), file=sys.stderr)
    print("\n".join(failures), file=sys.stderr)
    sys.exit(1)
print("ok: strict Loop 2 review gate")
