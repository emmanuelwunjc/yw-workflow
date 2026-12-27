#!/usr/bin/env python3
"""The merge check reads the kind of each answer from the fixed form of the answer.

Each row runs the hook and CI mode against the real tools/review_verdict.py and a
fake `gh`. Both CI refusals exit 1, so the test reads the message too.
"""
import contextlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from require_review_testkit import in_process, load  # noqa: E402

HOOK = pathlib.Path(__file__).resolve().parent.parent / "require-code-review.py"
BOT = "yiming-reviewer[bot]"
PULL = "repos/own/repo/pulls/7"

# A dict or list is the API answer. {"raw"} is printed as is, {"fail"} is a gh
# error, and {"raise"} is a gh whose output or start is broken.
FAKE_GH = r"""#!/usr/bin/env python3
import json, os, subprocess, sys
a = sys.argv[1:]
body = json.load(open(os.environ["FAKE_GH_FIXTURES"])).get(a[1], {"fail": "HTTP 404"})
if a[1].endswith("/files") and "per_page=100" not in a:
    sys.exit("the file list is asked with the default page size")
how = body if isinstance(body, dict) else {}
if "fail" in how:
    sys.stderr.write(how["fail"] + "\n")
    sys.exit(1)
if how.get("raise") == "decode":
    raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "cannot read")
if how.get("raise") == "missing":
    raise FileNotFoundError("gh")
if how.get("raise") == "timeout":
    raise subprocess.TimeoutExpired("gh", 1)
print(how["raw"] if "raw" in how else json.dumps([body] if "--slurp" in a else body))
"""


def review(first, login=BOT, commit="h1"):
    return {"id": 1, "state": "COMMENTED", "body": first, "commit_id": commit,
            "submitted_at": "2026-01-01T00:00:00Z", "user": {"login": login}}


def world(reviews, **extra):
    api = {PULL: {"base": {"ref": "main"}, "head": {"sha": "h1"}},
           PULL + "/files": [{"filename": "src/app.py", "additions": 30, "deletions": 6}],
           PULL + "/reviews": reviews,
           "repos/own/repo/issues/7/events": []}
    api.update(extra)
    if isinstance(api[PULL + "/files"], list) and api[PULL]:
        api[PULL] = dict(api[PULL], changed_files=len(api[PULL + "/files"]))
    return api


def moved(*old_files):
    """A PASS at an older commit, so the tool compares the two changes."""
    new = {"filename": "src/app.py", "status": "modified", "sha": "by", "patch": "@@ -1 +1 @@\n+y"}
    return world([review("PASS", commit="h0")], **{
        "repos/own/repo/compare/main...h0": answer(*old_files),
        "repos/own/repo/compare/main...h1": answer(new)})


def answer(*files):
    return {"merge_base_commit": {"sha": "m"}, "files": list(files)}


OLD = {"filename": "src/app.py", "status": "modified", "sha": "bx", "patch": "@@ -1 +1 @@\n+x"}

def listed(count, reviews):
    """A file list of `count` rows, none of them code."""
    rows = [{"filename": "docs/%d.md" % n, "additions": 1, "deletions": 0} for n in range(count)]
    return world(reviews, **{PULL + "/files": rows})


def unlisted(how, reviews):
    """A file list call that gives no list."""
    return world(reviews, **{PULL + "/files": how})


def uncompared(old):
    """A PASS at an older commit, with `old` as the answer for its comparison."""
    api = moved(OLD)
    api["repos/own/repo/compare/main...h0"] = old
    return api


ROWS = {
    "ok": [
        ("PASS at the head", world([review("PASS")])),
        ("2999 files", listed(2999, [])),
        ("3000 files, PASS at the head", listed(3000, [review("PASS")])),
        ("file list at the time limit, PASS at the head",
         unlisted({"raise": "timeout"}, [review("PASS")])),
        ("older PASS, the same change",
         uncompared(answer(dict(OLD, sha="by", patch="@@ -1 +1 @@\n+y")))),
    ],
    "incomplete": [
        ("3000 files", listed(3000, [])),
        ("file list at the time limit", unlisted({"raise": "timeout"}, [])),
    ],
    "unreviewed": [
        ("no verdict", world([])),
        ("BLOCK", world([review("BLOCK 1 the check is wrong")])),
        ("BLOCK, row 2", world([review("BLOCK 1 the test cannot read it")])),
        ("BLOCK, row 3", world([review("BLOCK 1 gh api x failed")])),
        ("REVIEW", world([review("REVIEW cannot read", login="someone")])),
        ("BLOCK, row 4",
         world([review("BLOCK 1\rnot mergeable: gh api x failed")])),
        ("the change moved", moved(OLD)),
        ("the file list may be cut short", moved(*[OLD] * 300)),
        ("no patch", moved({"filename": "a\ncannot read"})),
        ("no patch, row 2", moved({"filename": "a\nnot mergeable: gh api x failed"})),
        ("comparison 404", world([review("PASS", commit="h0")])),
        ("comparison 502", uncompared({"fail": "HTTP 502"})),
        ("comparison with no file list", uncompared({})),
        ("not UTF-8", world({"raise": "decode"})),
    ],
    "unknown": [
        ("gh api failed", world({"fail": "HTTP 502"})),
        ("gh api failed, row 2", world({"fail": "HTTP 502\ncannot read\nretry"})),
        ("a key is missing", world([review("PASS", commit="h0")], **{PULL: {}})),
        ("not JSON", world({"raw": "<html>"})),
        ("gh cannot start", world({"raise": "missing"})),
        ("time limit", world({"raise": "timeout"})),
        ("file list call failed", unlisted({"fail": "HTTP 502"}, [])),
    ],
}
# kind: (hook exit, CI exit, text in the hook message, text in the CI message)
WANT = {
    "ok": (0, 0, "", ""),
    "unreviewed": (2, 1, "review check refuses it", "review check refuses it"),
    "incomplete": (2, 1, "has a file list that is not complete",
                   "has a file list that is not complete"),
    "unknown": (0, 1, "review gate warning", "whether it was reviewed is unknown"),
}
MERGE = json.dumps({"tool_name": "Bash", "tool_input": {"command": "gh pr merge 7 -R own/repo"}})

failures = []


def expect(label, code, text, want_code, want_text):
    if code != want_code or want_text not in text:
        failures.append("  %s: wanted exit %d with %r, got exit %s: %s"
                        % (label, want_code, want_text, code, text.strip()[:200]))


tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp(prefix="rcr-answer-")))
try:
    gh = tmp / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    fixture = tmp / "fx.json"
    env = dict(os.environ, PATH=str(tmp) + os.pathsep + os.environ["PATH"],
               FAKE_GH_FIXTURES=str(fixture))
    for key in ("GH_REPO", "GH_HOST", "SKIP_REVIEW_GATE"):
        env.pop(key, None)
    ci_env = dict(env, GH_REPO="own/repo")
    here = in_process(HOOK, FAKE_GH)

    def real(stdin, cwd, child_env, argv=()):
        return subprocess.run([sys.executable, str(HOOK), *argv], input=stdin, cwd=cwd,
                              env=child_env, capture_output=True, text=True, timeout=60)

    def judge(label, kind, api, run):
        fixture.write_text(json.dumps(api))
        hook_code, ci_code, hook_text, ci_text = WANT[kind]
        out = run(MERGE, tmp, env)
        expect(label + " (hook)", out.returncode, out.stderr, hook_code, hook_text)
        out = run("", tmp, ci_env, ("check-pr", "7"))
        expect(label + " (check-pr)", out.returncode, out.stderr, ci_code, ci_text)

    for kind, rows in ROWS.items():
        for label, api in rows:
            judge(label, kind, api, here)

    # Real processes and pipes, so the forms of the tool and of the hook agree.
    for kind, row in (("unreviewed", ROWS["unreviewed"][2]), ("unknown", ROWS["unknown"][0])):
        judge("real CLI, " + row[0], kind, row[1], real)

    # The hook loads tools/pr_files.py from its own plugin. Without it, no merge passes.
    skip = shutil.ignore_patterns("tests", "__pycache__")
    for label, damage in (
            ("pr_files missing", pathlib.Path.unlink),
            ("pr_files broken",
             lambda f: f.write_text("raise ImportError('broken')\n", encoding="utf-8"))):
        plugin = tmp / label
        for part in ("hooks", "tools"):
            shutil.copytree(HOOK.parent.parent / part, plugin / part, ignore=skip)
        damage(plugin / "tools" / "pr_files.py")
        fixture.write_text(json.dumps(world([review("PASS")])), encoding="utf-8")
        for argv, stdin, child_env, want_code, want_text in (
                ((), MERGE, env, 2, "cannot be loaded"), (("check-pr", "7"), "", ci_env, 1, "")):
            out = subprocess.run([sys.executable, str(plugin / "hooks" / HOOK.name), *argv],
                                 input=stdin, cwd=tmp, env=child_env, capture_output=True,
                                 encoding="utf-8", timeout=60)
            expect(label + " " + " ".join(argv), out.returncode, out.stderr, want_code, want_text)

    # The hook never gives the tool bad arguments, so exit 2 is stood in for.
    gate = load("gate_usage", HOOK)
    with mock.patch.object(gate, "code_lines_changed", return_value=36), \
            mock.patch.object(gate, "_run", return_value=(2, "")), \
            mock.patch.dict(os.environ, {"GH_REPO": "own/repo"}), \
            contextlib.redirect_stderr(io.StringIO()):
        got = gate.review_status(gate._target(pr="7", repo="own/repo"))[0]
        if got != "unknown" or gate.check_pr("7") != 1:
            failures.append("  usage error: wanted unknown, got %s" % got)

    # A tool that did not run is not a tool that refused. The real run() reads
    # each stand-in for the tool process.
    def gives(code, out):
        return lambda argv, **kw: subprocess.CompletedProcess(argv, code, out, "")

    def stops(error):
        def raises(argv, **kw):
            raise error
        return raises

    for label, tool, kind in (
            ("PASS", gives(0, "h1"), "ok"),
            ("no PASS", gives(1, "not mergeable: no PASS"), "unreviewed"),
            ("GitHub failed", gives(1, "not mergeable: gh api x failed: HTTP 502"), "unknown"),
            ("bad arguments", gives(2, ""), "unknown"),
            ("refused with no text", gives(1, ""), "unreviewed"),
            ("time limit", stops(subprocess.TimeoutExpired("tool", 90)), "unknown"),
            ("cannot start", stops(OSError("no program")), "unknown")):
        hook_code, ci_code, hook_text, ci_text = WANT[kind]
        with mock.patch.object(gate, "code_lines_changed", return_value=36), \
                mock.patch.object(gate, "gh", return_value=""), \
                mock.patch("subprocess.run", tool), \
                mock.patch.dict(os.environ, {"GH_REPO": "own/repo"}):
            text = io.StringIO()
            with contextlib.redirect_stderr(text):
                try:
                    gate.check_merge(gate._target(pr="7", repo="own/repo"))
                    code = 0
                except SystemExit as stop:
                    code = stop.code
            expect(label + " (hook)", code, text.getvalue(), hook_code, hook_text)
            text = io.StringIO()
            with contextlib.redirect_stderr(text):
                code = gate.check_pr("7")
            expect(label + " (check-pr)", code, text.getvalue(), ci_code, ci_text)
            if label == "refused with no text" and "gave no reason" not in text.getvalue():
                failures.append("  refused with no text: the refusal has no reason")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

if failures:
    print("FAIL: %d failures" % len(failures), file=sys.stderr)
    print("\n".join(failures), file=sys.stderr)
    sys.exit(1)
print("ok: fixed form of the answer")
