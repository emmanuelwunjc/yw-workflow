#!/usr/bin/env python3
"""Self-test for the server-side Double Loop: the guards action and workflow (#708).

Reads the YAML as text (stdlib only), runs the event-name step script in bash, and
runs both check-pr commands outside a repository against a fake gh. No network.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
ACTION = (ROOT / ".github/actions/guards/action.yml").read_text(encoding="utf-8")
CI = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
GUARDS_PATH = ROOT / ".github/workflows/guards.yml"
GUARDS = GUARDS_PATH.read_text(encoding="utf-8") if GUARDS_PATH.exists() else ""
FAILS = []


def check(name, ok, detail=""):
    if not ok:
        FAILS.append("%s%s" % (name, ": " + detail[:300] if detail else ""))


def step(name):
    """The text of the composite action step called `name`, or ''."""
    return next((s for s in ACTION.split("\n    - name: ")[1:] if s.split("\n", 1)[0] == name), "")


def test_workflows():
    code = "".join(l + "\n" for l in GUARDS.splitlines() if not l.lstrip().startswith("#"))
    for text in (
        "  pull_request:\n    types: [opened, synchronize, reopened, edited, labeled, unlabeled]\n",
        "  pull_request_review:\n    types: [submitted, edited, dismissed]\n",
        "\npermissions:\n  contents: read\n  pull-requests: read\n  issues: read\n",
        "\nconcurrency:\n  group: guards-${{ github.event.pull_request.number }}\n  cancel-in-progress: true\n",
        "\njobs:\n  guards:\n",
        "- uses: actions/checkout@v7\n      - uses: ./.github/actions/guards\n",
    ):
        check("guards.yml holds %r" % text, text in code)
    check("guards.yml never runs on pull_request_target", "pull_request_target" not in code)
    check("guards.yml grants no write", not re.search(r":\s*write", code))
    check("guards.yml job has no `if:`", not re.search(r"^\s+if:", code, re.M))
    check("ci.yml has no pull_request_review", "pull_request_review" not in CI)
    check("ci.yml has no guards job", not re.search(r"^  guards:", CI, re.M))
    for job in ("check", "orca-loop-selftest"):
        check("ci.yml keeps job " + job, re.search(r"^  %s:" % job, CI, re.M) is not None)


def test_action():
    gate = step("loop1-gate")
    for text in (
        "PR: ${{ github.event.pull_request.number }}",
        "GH_TOKEN: ${{ github.token }}",
        "GH_REPO: ${{ github.repository }}",
        '"$YW_HOOKS/loop1-plan-guard.py" check-pr "$PR"',
    ):
        check("loop1-gate holds " + text, text in gate)
        if "check-pr" not in text:
            check("review-gate holds " + text, text in step("review-gate"))
    check("review-gate runs check-pr", '"$YW_HOOKS/require-code-review.py" check-pr "$PR"' in step("review-gate"))
    check("loop1-gate gets the bypass owner", "HUMAN_BYPASS_OWNER: ${{ inputs.human-bypass-owner }}" in gate)
    check("review-gate never sees the bypass owner", "HUMAN_BYPASS" not in step("review-gate"))
    check("bypass owner input defaults to empty", re.search(r"human-bypass-owner:[\s\S]*?default: \"\"", ACTION) is not None)
    check("action.yml has no vars context (a description is evaluated)", "vars." not in ACTION)
    check("guards.yml feeds the owner variable", "human-bypass-owner: ${{ vars.HUMAN_BYPASS_OWNER }}" in GUARDS)
    check("BASE_REF falls back to the event's base",
          "BASE_REF: ${{ github.base_ref || github.event.pull_request.base.ref }}" in step("module-size"))
    for label in ("loop1-gate", "review-gate"):
        check(label + " is never skipped", not re.search(r"^\s+(if|continue-on-error):", step(label), re.M))

    script = step("Require a pull_request event").partition("run: |\n")[2]
    for event, want in (("pull_request", 0), ("pull_request_review", 0), ("pull_request_target", 1),
                        ("pull_request_review_comment", 1), ("push", 1), ("", 1)):
        p = subprocess.run(["bash", "-c", script or "exit 99"], capture_output=True, text=True,
                           env=dict(os.environ, GITHUB_EVENT_NAME=event))
        check("event %r exits %d" % (event, want), p.returncode == want, "%s %s" % (p.returncode, p.stderr))


FAKE_GH = r'''
import json, os, sys
data = json.load(open(os.environ["FAKE_GH_DATA"]))
path = next((a for a in sys.argv[1:] if a.startswith("repos/")), None)
if sys.argv[1:2] != ["api"] or path not in data:
    sys.stderr.write("fake gh: HTTP 404: %s\n" % " ".join(sys.argv[1:]))
    sys.exit(1)
print(json.dumps([data[path]] if "--slurp" in sys.argv else data[path]))
'''
# Routes a `gh` subprocess to the fake on every OS, Windows included.
SHIM = r'''
import os, subprocess, sys
_init = subprocess.Popen.__init__
def _patched(self, args, *a, **k):
    if isinstance(args, list) and args[:1] == ["gh"]:
        args = [sys.executable, os.environ["FAKE_GH"]] + args[1:]
    _init(self, args, *a, **k)
subprocess.Popen.__init__ = _patched
'''


def test_cross_repo():
    """A consumer's job: the hooks live elsewhere, and only GH_REPO names the repo."""
    sys.path.insert(0, str(ROOT / "tools"))
    from review_verdict import REVIEWER_LOGIN as bot

    repo, pr, issue = "o/r", "repos/o/r/pulls/7", "repos/o/r/issues/5"
    passing = {
        pr: {"body": "Closes #5", "base": {"ref": "main"}, "head": {"sha": "h1"}, "changed_files": 1},
        pr + "/files": [{"filename": "a.py", "additions": 30, "deletions": 0, "changes": 30}],
        pr + "/reviews": [{"id": 1, "state": "COMMENTED", "body": "PASS", "commit_id": "h1",
                           "user": {"login": bot}}],
        "repos/o/r/issues/7/events": [],
        issue: {"labels": [], "state": "open"},
        issue + "/comments": [{"id": 1, "body": "PASS", "user": {"login": bot}}],
    }
    failing = dict(passing, **{pr + "/reviews": [], issue + "/comments": []})
    with tempfile.TemporaryDirectory(prefix="guards-loop-") as td:
        tmp = Path(td)
        (tmp / "fake_gh.py").write_text(FAKE_GH, encoding="utf-8")
        (tmp / "sitecustomize.py").write_text(SHIM, encoding="utf-8")
        env = dict(os.environ, FAKE_GH=str(tmp / "fake_gh.py"), FAKE_GH_DATA=str(tmp / "data.json"),
                   PYTHONPATH=str(tmp), PYTHONDONTWRITEBYTECODE="1", GH_REPO=repo,
                   GIT_CEILING_DIRECTORIES=str(tmp.parent))

        def run(argv, data, extra=None):
            (tmp / "data.json").write_text(json.dumps(data), encoding="utf-8")
            return subprocess.run([sys.executable] + argv, capture_output=True, text=True, cwd=tmp,
                                  env=dict(env, **(extra or {})), input="", timeout=90)

        for name in ("loop1-plan-guard.py", "require-code-review.py"):
            argv = [str(ROOT / "hooks" / name), "check-pr", "7"]
            for label, data, want in (("passes", passing, 0), ("blocks", failing, 1)):
                p = run(argv, data)
                check("%s check-pr %s outside a repo" % (name, label), p.returncode == want,
                      "exit %s %s%s" % (p.returncode, p.stdout, p.stderr))

        # The owner label skips Loop 1 only: with no reviewer PASS on the head, Loop 2 still fails.
        owned = dict(failing, **{"repos/o/r/issues/7/events": [
            {"id": 1, "event": "labeled", "label": {"name": "human_bypass"}, "actor": {"login": "boss"},
             "created_at": "2026-12-17T10:00:00Z"}]})
        for name, want in (("loop1-plan-guard.py", 0), ("require-code-review.py", 1)):
            p = run([str(ROOT / "hooks" / name), "check-pr", "7"], owned, {"HUMAN_BYPASS_OWNER": "boss"})
            check("%s check-pr with the owner label exits %d" % (name, want), p.returncode == want,
                  "exit %s %s%s" % (p.returncode, p.stdout, p.stderr))
        p = run([str(ROOT / "hooks" / "loop1-plan-guard.py"), "check-pr", "7"], owned)
        check("no owner configured: the label bypasses nothing", p.returncode == 1, p.stdout + p.stderr)

        body = {"PR_BODY": "Closes #5"}
        for labels, want in ((["needs-plan-review"], 1), ([], 0)):
            p = run([str(ROOT / "hooks" / "no-close-needs-owner.py")],
                    {issue: [*labels]}, body)
            check("no-close with labels %s exits %d" % (labels, want), p.returncode == want, p.stderr)


test_workflows()
test_action()
test_cross_repo()
if FAILS:
    print("FAIL: %d failures" % len(FAILS), file=sys.stderr)
    print("\n".join("  " + f for f in FAILS), file=sys.stderr)
    sys.exit(1)
print("ok: guards Double Loop")
