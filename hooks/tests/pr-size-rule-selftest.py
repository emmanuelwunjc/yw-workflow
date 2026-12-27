#!/usr/bin/env python3
"""The size rule of tools/pr_files.py, as the merge check and the plan check use it.

Part one runs the same file lists through the merge check, its CI mode, the plan
check of `gh pr create` and the plan check in CI. Part two damages
tools/pr_files.py in copies of the plugin, and runs both checks there, also
through agy/hook.py. A stand-in answers for `gh`. No network.
"""
import compileall
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent), str(ROOT / "tools")]
import inprocess_hook_testkit as tk  # noqa: E402
from review_verdict import REVIEWER_LOGIN  # noqa: E402

sys.dont_write_bytecode = True
TMP = pathlib.Path(os.path.realpath(tempfile.mkdtemp(prefix="pr-size-")))
for key in [k for k in os.environ if k.startswith(("GH_", "SKIP_", "HUMAN_", "YW_", "AGY_"))]:
    del os.environ[key]
os.environ.update(HOME=str(TMP), USERPROFILE=str(TMP), GH_REPO="o/r", PYTHONDONTWRITEBYTECODE="1",
                  PATH=str(TMP / "bin") + os.pathsep + os.environ["PATH"])
# Two guards that agy also starts for a shell call. They are not under test.
(TMP / ".handrail.toml").write_text("[rules]\nai_attribution = false\ngit_safety = false\n", encoding="utf-8")
# Work in other threads keeps these: a case changes subprocess.run and os.environ for a short time.
ENV, RUN = dict(os.environ), subprocess.run

REVIEW, PLAN = "require-code-review.py", "loop1-plan-guard.py"
gate = tk.load("gate", ROOT / "hooks" / REVIEW)
plan = tk.load("plan", ROOT / "hooks" / PLAN)
FAILS = []

MERGE = "gh pr merge 7 -R o/r"
CREATE = "gh pr create -R o/r --base main --title t --body none"
PASSED = {"id": 1, "body": "PASS", "user": {"login": REVIEWER_LOGIN}, "created_at": "2026-01-01T00:00:00Z"}
TICKETS = {"repos/o/r/issues/5": {"labels": [], "state": "open"}, "repos/o/r/issues/5/comments": [PASSED],
           "repos/o/r/issues/6": {"labels": [{"name": "needs-plan-review"}], "state": "open"}}


def expect(label, got, code, text=""):
    out = got.stdout + got.stderr
    if got.returncode != code or text.lower() not in out.lower():
        FAILS.append("%s: wanted exit %s with %r, got exit %s: %s"
                     % (label, code, text, got.returncode, out.strip()[-300:]))


def event(command, cwd=TMP):
    return json.dumps({"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}})


def changed(name, lines, old=None, status="modified"):
    """One row of GitHub's file list."""
    row = {"filename": name, "status": status, "additions": lines, "deletions": 0, "changes": lines}
    if old:
        row.update(previous_filename=old, status="renamed" if status == "modified" else status)
    return row


def numstat(rows):
    """The same list as `git diff --numstat -z` writes it. No line number is `-`, or 0 for a rename."""
    out = []
    for row in rows:
        old, lines = row.get("previous_filename"), row.get("additions", 0)
        counts = "%d\t0" % lines if lines or old else "-\t-"
        out.append("%s\t%s\0" % (counts, "\0%s\0%s" % (old, row["filename"]) if old else row["filename"]))
    return "".join(out)


def name_status(rows):
    """The same list as `git diff --name-status -z -C -C` writes it."""
    codes = {"added": "A", "removed": "D", "renamed": "R100", "copied": "C100"}
    out = []
    for row in rows:
        old, code = row.get("previous_filename"), codes.get(row.get("status"), "M")
        name = row.get("filename", "")
        if old and code[0] in ("R", "C"):
            out.append("%s\0%s\0%s\0" % (code, old, name))
        else:
            out.append("%s\0%s\0" % (code if code[0] not in ("R", "C") else "M", name))
    return "".join(out)


def in_process(call, files, stdin="", env=None, git_fails=False):
    """call() with a stand-in for gh, git diff and the verdict tool. files None: no list."""
    api = dict(TICKETS, **{"repos/o/r/pulls/7": {"body": "none"}, "repos/o/r/issues/7/events": []})
    if files is not None:
        api["repos/o/r/pulls/7/files"] = files
        api["repos/o/r/pulls/7"]["changed_files"] = len(files)

    def fake(cmd, **kw):
        done = subprocess.CompletedProcess
        if cmd[:2] == ["gh", "api"]:
            if cmd[2] not in api:
                return done(cmd, 1, "", "HTTP 404")
            value = api[cmd[2]]
            return done(cmd, 0, json.dumps([value] if "--slurp" in cmd else value), "")
        if cmd[0] == "gh":
            return done(cmd, 0, "", "")
        if str(gate.VERDICT_TOOL) in cmd:
            return done(cmd, 1, "not mergeable: no PASS", "")
        if cmd[0] == "git" and "rev-parse" in cmd:  # the config reader looks for a repo
            return done(cmd, 128, "", "")
        if cmd[0] == "git" and "diff" in cmd:
            if "--name-status" in cmd:
                return done(cmd, 128 if git_fails else 0, "" if files is None else name_status(files), "")
            return done(cmd, 128 if git_fails else 0, "" if files is None else numstat(files), "")
        return None

    with tk.patch_run(fake):
        try:
            return tk.call(call, stdin=stdin, env=env, cwd=TMP)
        except Exception as err:  # a real process would end with exit 1
            return subprocess.CompletedProcess([], 1, "", "crash: %r" % err)


# --- repos for real git, and copies of the plugin with a damaged rule --------
# They are made while the cases of part one run.


def git_repo(name, base, work):
    """A repo whose branch differs from main by `work`: the git calls that follow the base commit."""
    path = TMP / name
    path.mkdir()
    for file, text in base.items():
        (path / file).write_text(text, encoding="utf-8")
    for args in (("init", "-q", "-b", "main", "--template="), ("add", "-A"),
                 ("commit", "-qm", "base", "--allow-empty"), ("switch", "-qc", "side"), *work,
                 ("add", "-A"), ("commit", "-qm", "work")):
        if args[0] == "write":  # not git: a binary file
            (path / args[1]).write_bytes(b"\0\1\2")
        else:
            RUN(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                check=True, capture_output=True, env=ENV)
    return path


def renamed(text):
    if "def review_lines(" not in text:  # else the damage below damages nothing
        FAILS.append("tools/pr_files.py has no review_lines, the function that gives the number")
    return text.replace("def review_lines(", "def other_name(")


DAMAGE = {
    "missing": None,
    "syntax error": lambda text: "def (\n",
    "no function": renamed,
    "the function raises": lambda text: renamed(text) + "\ndef review_lines(rows):\n    raise RuntimeError\n",
}


def template():
    """The two checks and their helpers, compiled one time: each copy then starts faster."""
    path = TMP / "template"
    for part in ("hooks", "tools"):
        shutil.copytree(ROOT / part, path / part, ignore=shutil.ignore_patterns("tests", "__pycache__", "pr_files.py"))
    for guard in (path / "hooks").glob("*-*.py"):  # agy would start each of these
        if guard.name not in (REVIEW, PLAN, "no-close-needs-owner.py"):
            guard.unlink()
    compileall.compile_dir(str(path), quiet=2)
    return path


def plugin_copy(label, source):
    plugin = TMP / label.replace(" ", "-")
    shutil.copytree(source.result(), plugin)
    if DAMAGE[label] is not None:
        text = (ROOT / "tools" / "pr_files.py").read_text(encoding="utf-8")
        (plugin / "tools" / "pr_files.py").write_text(DAMAGE[label](text), encoding="utf-8")
    return plugin


# The form that git itself writes, for a binary file and for a rename.
REPOS = (("real git: a binary file", 2, "binary", {}, [("write", "x.bin")]),
         ("real git: code renamed to a prose name", 2, "moved", {"gate.py": "x\n" * 30},
          [("mv", "gate.py", "gate.md")]),
         ("real git: a prose file renamed", 0, "prose", {"a.md": "x\n" * 30}, [("mv", "a.md", "b.md")]))
setup = ThreadPoolExecutor(os.cpu_count() or 4)
repos_made = [setup.submit(git_repo, *row[2:]) for row in REPOS]
source = setup.submit(template)
copied = {label: setup.submit(plugin_copy, label, source) for label in DAMAGE}

# --- part one: the same file lists, four checks ------------------------------


def four_checks(label, files, merge, ci, create, plan_ci, text="", plan_text=""):
    """Exit codes of the merge check, its CI mode, the plan check of gh pr create and the plan check in CI."""
    expect(label + ": merge check", in_process(gate.main, files, event(MERGE)), merge, text)
    expect(label + ": merge check in CI", in_process(lambda: gate.check_pr("7"), files), ci, text)
    expect(label + ": gh pr create", in_process(plan.hook, files, event(CREATE)), create, plan_text)
    expect(label + ": plan check in CI", in_process(lambda: plan.ci(["7"]), files), plan_ci, plan_text)


# What the rule counts: a number of lines, or None for a counted file with no line number.
CASES = [
    ("an unknown ending", [changed("data.xyz", 30)], 30),
    ("no ending", [changed("Dockerfile", 30)], 30),
    ("Java", [changed("src/Main.java", 30)], 30),
    ("a lock file and a text file", [changed("poetry.lock", 20), changed("requirements.txt", 10)], 30),
    ("a folder gives no exemption", [changed("docs/tool.py", 15), changed("tests/x.py", 15)], 30),
    ("a prose file", [changed("README.md", 900)], 0),
    ("a prose ending in capital letters", [changed("NOTES.MD", 900)], 0),
    ("24 lines and much prose", [changed("a.java", 24), changed("a.md", 900)], 24),
    ("25 lines in two files", [changed("a.java", 12), changed("b", 13)], 25),
    ("rename from a prose name", [changed("gate.py", 30, "gate.md")], 30),
    ("rename to a prose name", [changed("gate.md", 30, "gate.py")], 30),
    ("copy from a prose name", [changed("b.py", 30, "a.md", "copied")], 30),
    ("copy to a prose name", [changed("b.md", 30, "a.py", "copied")], 30),
    ("rename between prose names, no edit", [changed("new.md", 0, "old.md")], 0),
    ("rename of code, no edit", [changed("b.py", 0, "a.py")], None),
    ("rename to a prose name, no edit", [changed("a.md", 0, "a.py")], None),
    ("24 lines in a skill file", [changed("skills/a/SKILL.md", 24)], 24),
    ("25 lines in a skill file", [changed("skills/a/SKILL.md", 25)], 25),
    ("rename into agents/", [changed("agents/a.md", 30, "docs/a.md")], 30),
    ("rename out of agents/", [changed("docs/a.md", 30, "agents/a.md")], 30),
    ("rename into agents/, no edit", [changed("agents/a.md", 0, "docs/a.md")], None),
    ("no line number beside 5 lines", [changed("logo.png", 0, status="added"), changed("a.py", 5)], None),
    ("no line number beside prose", [changed("logo.png", 0), changed("a.md", 5)], None),
    ("no line number beside 40 lines", [changed("lib.jar", 0), changed("a.py", 40)], None),
    ("a new empty file", [changed("pkg/__init__.py", 0, status="added")], None),
    ("a deleted binary file", [changed("lib.jar", 0, status="removed")], None),
]
for label, files, count in CASES:
    large = count is None or count >= 25
    said = "" if not large else ("changes a file with no line number" if count is None
                                 else "changes %d lines outside prose" % count)
    four_checks(label, files, 2 * large, int(large), 2 * large, int(large), said,
                "no line number" if large else "")

# A list that is not complete, or that cannot be read, keeps the result of each caller.
four_checks("3000 files", [changed("docs/%d.md" % n, 1) for n in range(3000)], 2, 1, 0, 1,
            "file list that is not complete")
for label, files in (("no file list", None), ("a row with no name", [{"additions": 30, "deletions": 0}])):
    expect(label + ": merge check", in_process(gate.main, files, event(MERGE)), 0, "review gate warning")
    expect(label + ": merge check in CI", in_process(lambda: gate.check_pr("7"), files), 1, "unknown")
    expect(label + ": plan check in CI", in_process(lambda: plan.ci(["7"]), files), 1, "cannot read PR 7")
expect("git cannot say: gh pr create", in_process(plan.hook, None, event(CREATE), git_fails=True),
       2, "cannot read `git diff --numstat`")

repos = [done.result() for done in repos_made]
for (label, code, *_), repo in zip(REPOS, repos):
    expect(label, tk.call(plan.hook, stdin=event(CREATE, repo), cwd=repo), code)

# --- part two: tools/pr_files.py cannot be used ------------------------------

(TMP / "bin").mkdir()
answers = dict(TICKETS, **{"repos/o/r/pulls/7/files": [changed("a.md", 1)],
                           "repos/o/r/pulls/7": {"changed_files": 1}})
branches = []
for n, (path, value) in enumerate(answers.items()):
    (TMP / "bin" / str(n)).write_text(json.dumps([value] if path.endswith(("comments", "files")) else value),
                                      encoding="utf-8")
    branches.append('  *" %s"|*" %s "*) cat "%s" ;;' % (path, path, (TMP / "bin" / str(n)).as_posix()))
(TMP / "bin" / "gh").write_text(
    '#!/bin/sh\ncase "$*" in\n  "pr "*) ;;\n%s\n  *) echo "HTTP 404" >&2; exit 1 ;;\nesac\n' % "\n".join(branches),
    encoding="utf-8", newline="\n")
(TMP / "bin" / "gh").chmod(0o755)

agy = tk.load("agy_hook", ROOT / "agy" / "hook.py")
assert not agy.MODULE_FAULT, agy.MODULE_FAULT
CALL = threading.local()  # agy reads its guard folder from load_config, one folder for each thread
agy.load_config = lambda: {"hooks": CALL.hooks}


def real(plugin, hook, stdin="", argv=()):
    return subprocess.run([sys.executable, str(plugin / "hooks" / hook), *argv], input=stdin, cwd=repos[0],
                          capture_output=True, encoding="utf-8", timeout=60)


def through_agy(plugin, command):
    """The deny reason of agy/hook.py with the guards of `plugin`, or "" when it lets the call run."""
    CALL.hooks = plugin / "hooks"
    answer = agy.pre({"conversationId": "t", "cwd": str(repos[0]), "toolCall": {
        "name": "run_command", "args": {"CommandLine": command, "Cwd": str(repos[0])}}})
    return (answer or {}).get("reason", "")


# Each of these runs. agy/hook.py refuses a call when a guard ends with a code that is not 0 or 2, so a
# call that passes here ended both checks with 0.
USUAL = ("gh pr view 7 && gh pr list && gh issue view 5 && gh pr checks 7 && "
         "gh issue develop 5 && git checkout -b feat/5-add-a-thing")
# command: (exit code of the plan check, text in its message). The same with a good file.
TICKET_RULE = {
    "gh issue develop 5": (0, ""), "gh issue develop 6": (2, "needs-plan-review"),
    "git checkout -b feat/5-add-a-thing": (0, ""), "git checkout -b feat/6-add-a-thing": (2, "needs-plan-review"),
}
AGY_CALLS = (MERGE, CREATE, USUAL, "gh issue develop 6", "git checkout -b feat/6-add-a-thing")

plugins = {label: done.result() for label, done in copied.items()}
setup.shutdown()
with ThreadPoolExecutor(os.cpu_count() or 4) as pool:
    runs = {}
    for label, plugin in plugins.items():
        runs[label] = (
            pool.submit(real, plugin, REVIEW, event(MERGE, repos[0])),
            pool.submit(real, plugin, REVIEW, "", ("check-pr", "7")),
            # agy gets the three damages of a file that cannot give the number at all.
            {command: pool.submit(through_agy, plugin, command)
             for command in AGY_CALLS if label != "the function raises"},
        )

for label, (merge, ci, agy_runs) in runs.items():
    expect(label + ": merge check", merge.result(), 2, "blocked: ")
    expect(label + ": merge check in CI", ci.result(), 1)
    for command, done in agy_runs.items():
        reason = done.result()
        if command in (MERGE, CREATE):  # the refusal of the check, not of a guard that ended with 1
            ok = "blocked: " in reason.lower() and "pr_files" in reason and "adapter" not in reason
        else:
            code, text = TICKET_RULE.get(command, (0, ""))
            ok = text in reason if code else not reason
        if not ok:
            FAILS.append("%s: agy, %s: got %r" % (label, command, reason[-300:]))

    broken = tk.load("plan_" + plugins[label].name, plugins[label] / "hooks" / PLAN)
    small = [changed("a.md", 1)]
    expect(label + ": gh pr create", in_process(broken.hook, small, event(CREATE)), 2, "tools/pr_files.py")
    expect(label + ": plan check in CI", in_process(lambda: broken.ci(["7"]), small), 1, "tools/pr_files.py")
    for command, (code, text) in TICKET_RULE.items():
        expect("%s: %s" % (label, command), in_process(broken.hook, small, event(command)), code, text)

# The owner's label clears a size refusal in CI, and never a rule that cannot be used.
TICKETS.update({
    "repos/o/r/issues/8/events": [{"id": 1, "event": "labeled", "label": {"name": "human_bypass"},
                                   "actor": {"login": "boss"}, "created_at": "2026-01-01T00:00:00Z"}],
    "repos/o/r/pulls/8": {"body": "none", "changed_files": 1}, "repos/o/r/pulls/8/files": [changed("a.java", 30)]})
OWNER = {"HUMAN_BYPASS_OWNER": "boss"}
expect("label: a large change", in_process(lambda: plan.ci(["8"]), [], env=OWNER), 0, "bypass used")
for label, plugin in plugins.items():
    broken = tk.load("bypass_" + plugin.name, plugin / "hooks" / PLAN)
    expect(label + ": label", in_process(lambda: broken.ci(["8"]), [], env=OWNER), 1, "tools/pr_files.py")

shutil.rmtree(TMP, ignore_errors=True)
print("\n".join(["FAIL: %d failures" % len(FAILS)] + FAILS) if FAILS
      else "pr-size-rule-selftest: all cases passed")
sys.exit(1 if FAILS else 0)
