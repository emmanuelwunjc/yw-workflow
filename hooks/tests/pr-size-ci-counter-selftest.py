#!/usr/bin/env python3
"""Unit and integration tests for shared PR file-list counting (#1046). No network."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent), str(ROOT / "tools")]
import inprocess_hook_testkit as tk  # noqa: E402
import pr_files  # noqa: E402
from review_verdict import REVIEWER_LOGIN  # noqa: E402

sys.dont_write_bytecode = True
TMP = pathlib.Path(os.path.realpath(tempfile.mkdtemp(prefix="pr-ci-counter-")))
FAILS = []

gate = tk.load("gate_ci_counter", ROOT / "hooks" / "require-code-review.py")
plan = tk.load("plan_ci_counter", ROOT / "hooks" / "loop1-plan-guard.py")
PASSED = {"id": 1, "body": "PASS", "user": {"login": REVIEWER_LOGIN}, "created_at": "2026-01-01T00:00:00Z"}
TICKETS = {"repos/o/r/issues/5": {"labels": [], "state": "open"}, "repos/o/r/issues/5/comments": [PASSED]}


def check(label, cond, detail=""):
    if not cond:
        FAILS.append("%s%s" % (label, ": " + detail if detail else ""))


def expect_eq(label, got, want):
    if got != want or type(got) is not type(want):
        FAILS.append("%s: wanted %r, got %r" % (label, want, got))


def expect_raises(label, fn, exc_type):
    try:
        got = fn()
    except exc_type:
        return
    except Exception as err:
        FAILS.append("%s: wanted %s, got %r" % (label, exc_type.__name__, err))
        return
    FAILS.append("%s: wanted %s, got return %r" % (label, exc_type.__name__, got))


def row(name, add=0, dele=0, **extra):
    out = {"filename": name, "additions": add, "deletions": dele}
    out.update(extra)
    return out


def test_exports_and_size_phrase():
    check("api_review_lines exported", callable(getattr(pr_files, "api_review_lines", None)))
    check("size_phrase exported", callable(getattr(pr_files, "size_phrase", None)))
    if not callable(getattr(pr_files, "size_phrase", None)):
        return
    expect_eq("size_phrase incomplete", pr_files.size_phrase(pr_files.INCOMPLETE),
              "has a file list that is not complete")
    expect_eq("size_phrase uncounted", pr_files.size_phrase(pr_files.UNCOUNTED),
              "changes a file with no line number")
    expect_eq("size_phrase int", pr_files.size_phrase(25), "changes 25 lines outside prose")
    expect_eq("size_phrase zero", pr_files.size_phrase(0), "changes 0 lines outside prose")
    check("require-code-review imports size_phrase", getattr(gate, "size_phrase", None) is not None)
    check("refusal uses size_phrase incomplete",
          "has a file list that is not complete" in gate.refusal("PR #7", pr_files.INCOMPLETE, "no"))
    check("refusal uses size_phrase uncounted",
          "changes a file with no line number" in gate.refusal("PR #7", pr_files.UNCOUNTED, "no"))
    check("refusal uses size_phrase int",
          "changes 30 lines outside prose" in gate.refusal("PR #7", 30, "no"))


def test_api_review_lines_valid():
    fn = getattr(pr_files, "api_review_lines", None)
    if not callable(fn):
        return
    expect_eq("sum additions and deletions", fn([row("a.py", 10, 14)]), 24)
    expect_eq("tuple sequence accepted", fn((row("a.py", 12, 13),)), 25)
    expect_eq("prose only", fn([row("README.md", 90, 10)]), 0)
    expect_eq("ignores changes field", fn([row("a.py", 20, 10, changes=5)]), 30)
    expect_eq("uncounted ignores changes field", fn([row("a.bin", 0, 0, changes=5)]), pr_files.UNCOUNTED)
    expect_eq("rename from code to prose",
              fn([row("a.md", 20, 5, previous_filename="a.py")]), 25)
    expect_eq("previous_filename None ok",
              fn([row("a.md", 20, 5, previous_filename=None)]), 0)
    expect_eq("empty list with changed_files None", fn([]), 0)
    expect_eq("matching changed_files", fn([row("a.py", 5, 5)], changed_files=1), 10)
    expect_eq("mismatched changed_files higher", fn([row("a.md", 1, 0)], changed_files=2), pr_files.INCOMPLETE)
    expect_eq("mismatched changed_files lower",
              fn([row("a.md", 1, 0), row("b.md", 1, 0)], changed_files=1), pr_files.INCOMPLETE)
    expect_eq("negative changed_files is incomplete", fn([row("a.md", 1, 0)], changed_files=-1), pr_files.INCOMPLETE)
    many = [row("docs/%d.md" % i, 1, 0) for i in range(pr_files.MAX_PR_FILES)]
    expect_eq("3000 files without changed_files", fn(many), pr_files.INCOMPLETE)
    expect_eq("3000 files matching changed_files", fn(many, changed_files=pr_files.MAX_PR_FILES), pr_files.INCOMPLETE)
    expect_eq("2999 prose files matching changed_files",
              fn(many[:-1], changed_files=pr_files.MAX_PR_FILES - 1), 0)


def test_api_review_lines_invalid():
    fn = getattr(pr_files, "api_review_lines", None)
    if not callable(fn):
        return
    for label, bad in (
        ("files None", None),
        ("files int", 5),
        ("files dict", {"filename": "a.py", "additions": 1, "deletions": 0}),
        ("files str", "abc"),
        ("files empty str", ""),
        ("files bytes", b"abc"),
        ("files bytearray", bytearray(b"abc")),
        ("files set", {"a.py"}),
    ):
        expect_raises(label, lambda b=bad: fn(b), ValueError)

    for label, bad_cf in (
        ("changed_files True", True),
        ("changed_files False", False),
        ("changed_files str", "1"),
        ("changed_files float", 1.0),
        ("changed_files list", [1]),
    ):
        expect_raises(label, lambda c=bad_cf: fn([row("a.py", 1, 0)], changed_files=c), ValueError)

    bad_rows = (
        ("row None", None),
        ("row str", "a.py"),
        ("row int", 1),
        ("row list", []),
        ("missing filename", {"additions": 1, "deletions": 0}),
        ("filename None", {"filename": None, "additions": 1, "deletions": 0}),
        ("filename empty", {"filename": "", "additions": 1, "deletions": 0}),
        ("filename int", {"filename": 123, "additions": 1, "deletions": 0}),
        ("previous_filename empty", row("a.py", 1, 0, previous_filename="")),
        ("previous_filename int", row("a.py", 1, 0, previous_filename=7)),
        ("previous_filename bool", row("a.py", 1, 0, previous_filename=False)),
        ("changes only no additions/deletions", {"filename": "a.py", "changes": 10}),
        ("missing additions", {"filename": "a.py", "deletions": 1}),
        ("missing deletions", {"filename": "a.py", "additions": 1}),
        ("additions bool True", {"filename": "a.py", "additions": True, "deletions": 0}),
        ("deletions bool False", {"filename": "a.py", "additions": 0, "deletions": False}),
        ("additions str", {"filename": "a.py", "additions": "1", "deletions": "2"}),
        ("additions float", {"filename": "a.py", "additions": 1.5, "deletions": 0}),
        ("deletions None", {"filename": "a.py", "additions": 1, "deletions": None}),
        ("negative additions", {"filename": "a.py", "additions": -1, "deletions": 5}),
        ("negative deletions", {"filename": "a.py", "additions": 30, "deletions": -20}),
    )
    for label, bad_row in bad_rows:
        expect_raises(label, lambda r=bad_row: fn([r]), ValueError)


def test_code_lines_changed():
    calls = []

    def make_run(code, payload, pull=None):
        def fake_run(argv, target):
            calls.append(argv)
            if argv[2].endswith("/files"):
                return code, payload
            rows = sum(len(page) for page in json.loads(payload))
            return pull or (0, json.dumps({"changed_files": rows}))
        return fake_run

    expect_eq("code_lines_changed valid",
              pr_files.code_lines_changed("o/r", "7", {}, make_run(0, json.dumps([[row("a.py", 12, 8)]]))), 20)
    expect_eq("code_lines_changed reads the list, then the pull request",
              [c[2] for c in calls], ["repos/o/r/pulls/7/files", "repos/o/r/pulls/7"])
    expect_eq("code_lines_changed ignores changes",
              pr_files.code_lines_changed("o/r", "7", {}, make_run(0, json.dumps([[row("a.py", 20, 10, changes=1)]]))),
              30)
    expect_eq("code_lines_changed bad row -> None",
              pr_files.code_lines_changed("o/r", "7", {}, make_run(0, json.dumps([[None]]))), None)
    expect_eq("code_lines_changed str additions -> None",
              pr_files.code_lines_changed("o/r", "7", {}, make_run(
                  0, json.dumps([[{"filename": "a.py", "additions": "1", "deletions": "2"}]]))), None)
    expect_eq("code_lines_changed negative -> None",
              pr_files.code_lines_changed("o/r", "7", {}, make_run(
                  0, json.dumps([[{"filename": "a.py", "additions": 30, "deletions": -20}]]))), None)
    expect_eq("code_lines_changed empty -> None",
              pr_files.code_lines_changed("o/r", "7", {}, make_run(0, json.dumps([[]]))), None)
    expect_eq("code_lines_changed error code -> None",
              pr_files.code_lines_changed("o/r", "7", {}, make_run(1, "")), None)
    expect_eq("code_lines_changed timeout -> INCOMPLETE",
              pr_files.code_lines_changed("o/r", "7", {}, make_run(None, "")), pr_files.INCOMPLETE)
    many = [row("docs/%d.md" % i, 1, 0) for i in range(pr_files.MAX_PR_FILES)]
    del calls[:]
    expect_eq("code_lines_changed 3000 -> INCOMPLETE",
              pr_files.code_lines_changed("o/r", "7", {}, make_run(0, json.dumps([many]))), pr_files.INCOMPLETE)
    expect_eq("code_lines_changed 3000 needs no second read", len(calls), 1)

    one = json.dumps([[row("a.py", 1, 0)]])
    for label, pull, want in (
        ("longer pull request", (0, '{"changed_files": 40}'), pr_files.INCOMPLETE),
        ("shorter pull request", (0, '{"changed_files": 0}'), pr_files.INCOMPLETE),
        ("pull read fails", (1, '{"changed_files": 1}'), None),
        ("pull read has no exit code", (None, ""), pr_files.INCOMPLETE),
        ("no changed_files", (0, "{}"), None),
        ("changed_files null", (0, '{"changed_files": null}'), None),
        ("changed_files str", (0, '{"changed_files": "1"}'), None),
        ("changed_files bool", (0, '{"changed_files": true}'), None),
        ("answer is a list", (0, "[]"), None),
        ("answer is not JSON", (0, "x"), None),
    ):
        expect_eq("code_lines_changed " + label,
                  pr_files.code_lines_changed("o/r", "7", {}, make_run(0, one, pull)), want)


def run_ci_check(mod, pull_obj, files, env=None):
    api = dict(TICKETS, **{"repos/o/r/pulls/7": pull_obj, "repos/o/r/pulls/7/files": files,
                           "repos/o/r/issues/7/events": []})

    def fake(cmd, **kw):
        done = subprocess.CompletedProcess
        if cmd[:2] == ["gh", "api"] and cmd[2] in api:
            val = api[cmd[2]]
            return done(cmd, 0, json.dumps([val] if "--slurp" in cmd else val), "")
        return done(cmd, 1, "", "HTTP 404")

    with tk.patch_run(fake):
        return tk.call(lambda: mod.ci(["7"]), env=dict({"GH_REPO": "o/r"}, **(env or {})), cwd=TMP)


def test_loop1_ci_check():
    p = run_ci_check(plan, {"body": "none", "changed_files": 1}, [])
    check("ci_check empty files refused", p.returncode == 1 and "lists 0 files" in (p.stdout + p.stderr),
          p.stdout + p.stderr)

    p = run_ci_check(plan, {"body": "none", "changed_files": 3}, [row("a.md", 1, 0)])
    check("ci_check changed_files mismatch blocks without ticket",
          p.returncode == 1 and "Closes #" in (p.stdout + p.stderr), p.stdout + p.stderr)

    p = run_ci_check(plan, {"body": "Closes #5", "changed_files": 3}, [row("a.md", 1, 0)])
    check("ci_check changed_files mismatch passes with reviewed ticket", p.returncode == 0, p.stdout + p.stderr)

    many = [row("docs/%d.md" % i, 1, 0) for i in range(pr_files.MAX_PR_FILES)]
    p = run_ci_check(plan, {"body": "none"}, many)
    check("ci_check 3000 prose files blocks without ticket", p.returncode == 1, p.stdout + p.stderr)
    p = run_ci_check(plan, {"body": "Closes #5"}, many)
    check("ci_check 3000 prose files passes with reviewed ticket", p.returncode == 0, p.stdout + p.stderr)

    for label, pull_obj, bad_files in (
        ("bad changed_files bool", {"body": "none", "changed_files": True}, [row("a.md", 1, 0)]),
        ("bad changed_files str", {"body": "none", "changed_files": "1"}, [row("a.md", 1, 0)]),
        ("row None", {"body": "none"}, [None]),
        ("row str additions", {"body": "none"}, [{"filename": "a.py", "additions": "1", "deletions": "2"}]),
        ("row negative deletions", {"body": "none"}, [{"filename": "a.py", "additions": 30, "deletions": -20}]),
        ("row changes only", {"body": "none"}, [{"filename": "a.py", "changes": 10}]),
        ("row empty previous_filename", {"body": "none"}, [row("a.py", 1, 0, previous_filename="")]),
    ):
        p = run_ci_check(plan, pull_obj, bad_files)
        out = p.stdout + p.stderr
        check("ci_check " + label + " cannot read PR (not NoSizeRule)",
              p.returncode == 1 and "cannot read PR 7:" in out and "tools/pr_files.py" not in out, out)


def make_plugin_copy(name, pr_files_text):
    plugin = TMP / name
    for part in ("hooks", "tools"):
        shutil.copytree(ROOT / part, plugin / part,
                        ignore=shutil.ignore_patterns("tests", "__pycache__", "pr_files.py"))
    if pr_files_text is not None:
        (plugin / "tools" / "pr_files.py").write_text(pr_files_text, encoding="utf-8")
    return plugin


def test_broken_pr_files_handling():
    # ValueError raised while importing tools/pr_files.py stays NoSizeRule, never "cannot read PR".
    broken_import = make_plugin_copy("import-value-error", "raise ValueError('broken module')\n")
    broken_plan = tk.load("plan_import_valerr", broken_import / "hooks" / "loop1-plan-guard.py")
    events = [{"id": 1, "event": "labeled", "label": {"name": "human_bypass"},
               "actor": {"login": "boss"}, "created_at": "2026-01-01T00:00:00Z"}]
    api = dict(TICKETS, **{"repos/o/r/pulls/7": {"body": "none"},
                           "repos/o/r/pulls/7/files": [row("a.md", 1, 0)],
                           "repos/o/r/issues/7/events": events})

    def fake(cmd, **kw):
        done = subprocess.CompletedProcess
        if cmd[:2] == ["gh", "api"] and cmd[2] in api:
            val = api[cmd[2]]
            return done(cmd, 0, json.dumps([val] if "--slurp" in cmd else val), "")
        return done(cmd, 1, "", "HTTP 404")

    with tk.patch_run(fake):
        p = tk.call(lambda: broken_plan.ci(["7"]), env={"GH_REPO": "o/r", "HUMAN_BYPASS_OWNER": "boss"}, cwd=TMP)
    out = p.stdout + p.stderr
    check("import-time ValueError stays NoSizeRule and ignores human_bypass",
          p.returncode == 1 and "tools/pr_files.py" in out and "cannot read PR" not in out, out)

    # require-code-review.py check-pr 7 prints a clean refusal (no NameError traceback) when pr_files is missing/broken.
    for label, text in (("missing", None), ("syntax error", "def (\n")):
        plugin = make_plugin_copy("rcr-" + label.replace(" ", "-"), text)
        p = subprocess.run([sys.executable, str(plugin / "hooks" / "require-code-review.py"), "check-pr", "7"],
                           capture_output=True, encoding="utf-8", cwd=TMP,
                           env=dict(os.environ, GH_REPO="o/r"))
        check("check-pr %s exits 1 without NameError" % label,
              p.returncode == 1 and "BLOCKED:" in p.stderr and "pr_files" in p.stderr
              and "NameError" not in p.stderr and "Traceback" not in p.stderr,
              "rc=%s stdout=%r stderr=%r" % (p.returncode, p.stdout, p.stderr))


if __name__ == "__main__":
    try:
        test_exports_and_size_phrase()
        test_api_review_lines_valid()
        test_api_review_lines_invalid()
        test_code_lines_changed()
        test_loop1_ci_check()
        test_broken_pr_files_handling()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n".join(["FAIL: %d failures" % len(FAILS)] + FAILS) if FAILS
          else "pr-size-ci-counter-selftest: all cases passed")
    sys.exit(1 if FAILS else 0)
