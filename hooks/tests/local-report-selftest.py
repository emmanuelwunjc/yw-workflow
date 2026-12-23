#!/usr/bin/env python3
"""Self-test for tools/local_review.py and each place that calls it (#886).

A repo in the `[local_review]` table of the user setting file keeps its review
reports in a local folder. This pins the report form, the merge refusals, the
damaged setting, the handoff and loop stops, and the skill text.

Run: python3 hooks/tests/local-report-selftest.py
"""

import json
import os
import pathlib
import shutil
import subprocess
import sys

from local_report_testkit import HOOKS, OTHER, REPO, ROOT, SHA, TOOL, World, find_bash, script

REFUSAL = "BLOCKED: %s is merged only with its own tool." % REPO
UNREADABLE = "BLOCKED: the local_review setting in"
BASH = find_bash()
failures = []


def check(name, ok, detail=""):
    if not ok:
        failures.append(name)
        print("FAIL %s  %s" % (name, str(detail)[:600]))


def refused(w, name, command, **kwargs):
    code, err, calls = w.hook(command, **kwargs)
    bad = [c for c in calls if "/reviews" in c or c.startswith("pr merge") or c.startswith("pr checks")]
    check(name, code == 2 and REFUSAL.lower() in err.lower() and "SKIP_REVIEW_GATE" not in err and not bad, (code, err, calls))


def merge_cases(w):
    w.setting(w.table())
    at = dict(cwd=w.listed_dir, view=REPO)
    refused(w, "number", "gh pr merge 24 --squash", **at)
    check("report written", w.write(b"Looks right.\n").returncode == 0)
    refused(w, "with a PASS report and a GitHub PASS", "gh pr merge 24 --squash", **at)
    refused(w, "-R from another folder", "gh pr merge 24 -R %s" % REPO, cwd=w.other_dir, view="")
    refused(w, "URL", "gh pr merge https://github.com/%s/pull/24" % REPO, view="")
    refused(w, "GH_REPO", "GH_REPO=%s gh pr merge 24" % REPO, view="")
    for command in ("gh pr -R %s merge 24" % REPO, "gh pr --repo=%s merge --squash" % REPO,
                    'gh pr --repo "%s" merge my-branch' % REPO):
        refused(w, "another word order: " + command, command, cwd=w.other_dir, view="")
    refused(w, "letter case", "gh pr merge 24 -R Acme-Org/Lantern-Kiln", view="")
    refused(w, "fork head", "gh pr merge 24", cwd=w.clone("fork", "octo/lantern-kiln"), view=REPO)
    refused(w, "old name in -R, new name from gh", "gh pr merge 24 -R acme-org/old-name", view=REPO)
    for command in ("gh pr merge --squash", "gh pr merge my-branch --squash", "gh pr merge"):
        refused(w, "no number: " + command, command, **at)
        refused(w, "no number, no gh answer: " + command, command, cwd=w.listed_dir, view="")
        refused(w, "cd: " + command, "cd %s && %s" % (w.listed_dir.as_posix(), command), view="")
    refused(w, "branch with -R from another folder", "gh pr merge my-branch -R %s" % REPO,
            cwd=w.other_dir, view="")
    refused(w, "bash -c", "bash -c 'gh pr merge --squash'", **at)
    refused(w, "a variable as the folder", 'cd "$D" && gh pr merge --squash', **at)
    refused(w, "skip in the command", "SKIP_REVIEW_GATE=1 gh pr merge 24", **at)
    refused(w, "export skip", "export SKIP_REVIEW_GATE=1; gh pr merge --squash", **at)
    refused(w, "skip in the environment", "gh pr merge 24", SKIP_REVIEW_GATE="1", **at)
    w.setting(w.table(extra="[rules]\nrequire_review = false\n"))
    refused(w, "require_review = false", "gh pr merge 24", **at)
    w.setting(w.table())
    refused(w, "docs-only diff", "gh pr merge 24", FAKE_FILE="README.md", **at)
    refused(w, "one-line diff", "gh pr merge 24", FAKE_LINES="1", **at)
    for command in ("cd %s && gh pr merge --squash" % w.other_dir.as_posix(), "gh pr merge -R %s" % OTHER):
        code, err, _ = w.hook(command, cwd=w.listed_dir, view=OTHER)
        check("another repo from a listed folder: " + command, code == 0, err)


def known_limit(w):
    w.setting(w.table())
    tool = w.tmp / "tool.sh"
    tool.write_bytes(b"gh pr merge 24 --squash\n")
    code, err, _ = w.hook("bash %s" % tool.as_posix(), cwd=w.listed_dir)
    check("known limit: a script passes the hook", code == 0, err)
    if BASH:
        w.run([BASH, tool.as_posix()])
        check("known limit: the script merges", w.logged() == ["pr merge 24 --squash"], w.logged())


def report_cases(w):
    w.setting(w.table())
    shutil.rmtree(w.reports, ignore_errors=True)
    first = w.write(b"A test change.\r\nSecond line \xc3\xa9.\r\n")
    path = w.reports / (SHA + ".txt")
    check("write makes the folder and the file", first.returncode == 0 and path.is_file(), first.stderr)
    check("no write call to gh", w.logged() == [], w.logged())
    want = ("PASS\n%s\n#24\nA test change.\nSecond line \u00e9.\n" % SHA).encode("utf-8")
    check("report form, UTF-8 and line feeds", path.is_file() and path.read_bytes() == want,
          path.is_file() and path.read_bytes())
    w.write(b"two\n", verdict="BLOCK 1: a lost record")
    w.write(b"three\n", verdict="BLOCK 2")
    names = sorted(p.name for p in w.reports.iterdir())
    check("second and third names", names == [SHA + "-2.txt", SHA + "-3.txt", SHA + ".txt"], names)
    check("the first file keeps its bytes", path.read_bytes() == want)
    (w.reports / (SHA + "-2.txt")).unlink()
    w.write(b"four\n")
    check("one above the highest number", (w.reports / (SHA + "-4.txt")).is_file())
    bad = [("short ID", {"sha": SHA[:12]}), ("first line", {"verdict": "OK"}),
           ("two-line verdict", {"verdict": "PASS\nnow"}), ("lower case", {"verdict": "pass"}),
           ("empty ticket", {"ticket": " "}), ("verdict with a line end", {"verdict": "BLOCK 1\n"}),
           ("ticket that is not text", {"ticket": "#\udcff"}), ("empty line", {"body": b"\ntext\n"}),
           ("heading", {"body": b"# Report\ntext\n"}), ("underline heading", {"body": b"Report\n===\n"}),
           ("empty body", {"body": b""}), ("not UTF-8", {"body": b"\xff\xfe\x00x"}),
           ("repo not listed", {"repo": OTHER})]
    before = len(list(w.reports.iterdir()))
    for name, kwargs in bad:
        done = w.write(kwargs.pop("body", b"text\n"), **kwargs)
        check("write refuses: " + name, done.returncode != 0 and len(list(w.reports.iterdir())) == before,
              (done.returncode, done.stderr))
    shutil.rmtree(w.reports)
    two = []
    for i in range(2):
        body = w.tmp / ("race%d.md" % i)
        body.write_bytes(b"writer %d\n" % i)
        two.append(subprocess.Popen([sys.executable, "-I", str(TOOL), "write", REPO, "--sha", SHA, "--ticket",
                                     "#24", "--verdict", "PASS", "--file", str(body)], env=w.env,
                                    stdout=subprocess.DEVNULL))
    codes = [p.wait(timeout=60) for p in two]
    bodies = sorted(p.read_text(encoding="utf-8").splitlines()[3] for p in w.reports.iterdir())
    check("two writers leave two files", codes == [0, 0] and bodies == ["writer 0", "writer 1"], (codes, bodies))
    shutil.rmtree(w.reports)
    w.reports.write_text("a file, so no folder", encoding="utf-8")
    done = w.write(b"text\n")
    check("write fails when it cannot write", done.returncode != 0 and done.stderr.strip(), done.stderr)
    w.reports.unlink()


# A command per path through the hook, for "the same as with no setting file".
SAME = ("gh pr merge 24", "gh pr merge --squash", "gh pr merge my-branch",
        "SKIP_REVIEW_GATE=1 gh pr merge 24 -R %s" % REPO)


def results(w):
    out = []
    for command in SAME:
        code, _, calls = w.hook(command, cwd=w.listed_dir, view=REPO, FAKE_LINES="40")
        out.append((code, calls))
    return out


def handoff_warns(w):
    return "HANDOFF SHAPE" in w.handoff("SessionStart", w.listed_dir)


def setting_cases(w):
    docs = w.listed_dir / "docs"
    docs.mkdir(exist_ok=True)
    (docs / "HANDOFF.md").write_text("# Old handoff\n", encoding="utf-8")
    w.setting()
    base = results(w)
    check("baseline", [c for c, _ in base] == [0, 0, 0, 0] and base[1][1] == base[2][1] == base[3][1] == []
          and any("/reviews" in c for c in base[0][1]), base)
    same = [("an empty table", "[local_review]\n"), ("no table", "[rules]\nem_dash = true\n"),
            ("broken, without the text", "[rules\n")]
    for name, text in same:
        w.setting(text)
        check("same as no file: " + name, results(w) == base, results(w))
        check("listed exits 1: " + name, w.tool("listed", REPO).returncode == 1)
    w.setting(js="{broken")
    check("same as no file: broken JSON without the text", results(w) == base)
    w.setting()
    (w.listed_dir / ".handrail.toml").write_text(w.table(), encoding="utf-8")
    check("a repo config table changes nothing", results(w) == base
          and w.tool("listed", REPO, cwd=w.listed_dir).returncode == 1)
    (w.listed_dir / ".handrail.toml").unlink()
    w.setting(w.table(repo="acme-org/other-one"))
    other = results(w)
    check("a table with a different repo: the same results", [c for c, _ in other] == [c for c, _ in base], other)
    def rest(calls):
        return [c for c in calls if "url" not in c.split() and "nameWithOwner" not in c]

    check("the only new calls read the repo name",
          all(rest(new) == rest(old) for (_, old), (_, new) in zip(base, other)), other)
    check("a failed name read refuses nothing", w.hook("gh pr merge", cwd=w.other_dir, view="")[0] == 0)

    pr = ("check-pr", "7")
    w.setting()
    free = w.hook("", argv=pr, GH_REPO=REPO, FAKE_LINES="40")
    w.setting(w.table())
    check("check-pr ignores the setting", w.hook("", argv=pr, GH_REPO=REPO, FAKE_LINES="40") == free, free)


def damaged_cases(w):
    good = w.table()
    cases = [("broken TOML", dict(toml=good + "[rules\n")),
             ("broken JSON", dict(js='{"local_review": ')),
             ("wrong type", dict(toml='local_review = "x"\n')),
             ("two files", dict(toml=good, js='{"local_review": {}}'))]
    for name, files in cases:
        w.setting(**files)
        damaged(w, name)
    w.setting()
    (w.home / ".handrail.toml").mkdir()
    damaged(w, "a file that cannot be opened")
    if os.name != "nt" and os.geteuid():
        w.setting(good)
        (w.home / ".handrail.toml").chmod(0)
        damaged(w, "no read permission")
    w.setting(w.table(folder="relative/reports"))
    check("bad folder: listed exits 2", w.tool("listed", REPO).returncode == 2)
    check("bad folder: named exits 0", w.tool("named", REPO).returncode == 0)
    refused(w, "bad folder: the merge is refused", "gh pr merge 24", cwd=w.listed_dir, view=REPO)
    check("bad folder: handoff stays on", handoff_warns(w))
    for name, table in (("bad key", '[local_review]\n"lantern" = "~/r"\n'),
                        ("bad value elsewhere", w.table(folder="x", repo=OTHER))):
        w.setting(table)
        check(name + ": listed exits 2", w.tool("listed", REPO).returncode == 2)


def damaged(w, name):
    check(name + ": listed exits 2", w.tool("listed", REPO).returncode == 2)
    done = w.tool("named", OTHER)
    check(name + ": named exits 2", done.returncode == 2 and UNREADABLE in done.stderr, done.stderr)
    code, err, calls = w.hook("gh pr merge 24", cwd=w.other_dir, view=OTHER)
    check(name + ": the hook refuses a one-line diff", code == 2 and UNREADABLE in err and "Repair the file." in err
          and not calls, (code, err))
    check(name + ": the handoff hook warns", handoff_warns(w))
    if BASH:
        done = w.loop("merge.sh", "24", "1", repo=OTHER)
        check(name + ": merge.sh refuses", done.returncode == 1 and UNREADABLE in done.stderr and not w.logged(),
              (done.returncode, done.stderr, w.logged()))


def command_cases(w):
    w.setting(w.table())
    for names, want in (((REPO,), 0), (("octo/fork", "Acme-Org/Lantern-Kiln"), 0),
                        (("https://github.com/%s.git" % REPO,), 0), ((OTHER, ""), 1)):
        done = w.tool("listed", *names)
        check("listed %s" % (names,), done.returncode == want, done.stderr)
        check("listed prints the folder %s" % (names,), want or done.stdout.strip() == str(w.reports))
    w.setting(w.table(folder="~/review-reports/lantern-kiln"))
    out = w.tool("listed", REPO).stdout.strip()
    check("~ is the home folder", os.path.normpath(out) == str(w.home / "review-reports" / "lantern-kiln"), out)
    check("named", [w.tool("named", r).returncode for r in (REPO, OTHER)] == [0, 1])


def handoff_cases(w):
    w.setting(w.table())
    for event in ("SessionStart", "Stop"):
        check("handoff is silent in a listed repo: " + event, w.handoff(event, w.listed_dir) == "")
    w.setting()
    for event in ("SessionStart", "Stop"):
        check("handoff warns with no setting: " + event, "HANDOFF SHAPE" in w.handoff(event, w.listed_dir))


def loop_cases(w):
    if not BASH or (os.name == "nt" and not shutil.which("python3")):
        print("SKIPPED the shell cases: no bash or python3")
        return
    w.setting(w.table())
    check("report for the merge.sh cases", w.write(b"Looks right.\n").returncode == 0)
    for name, args, check_on in (("merge.sh", ("24", "1"), True), ("review_check off", ("24", "1"), False),
                                 ("--bg", ("--bg", "24", "1"), True)):
        done = w.loop("merge.sh", *args, check=check_on)
        check("merge.sh refuses: " + name, done.returncode == 1 and REFUSAL in done.stderr and not w.logged()
              and not (w.tmp / "bot" / "logs").exists(), (done.returncode, done.stderr, w.logged()))
    done = w.loop("merge.sh", "24", "1", repo=OTHER)
    check("merge.sh goes on for another repo", w.logged() and REFUSAL not in done.stderr, done.stderr)
    starts = w.tmp / "bot" / "starts"
    for name, table in (("listed", w.table()), ("bad folder", w.table(folder="x"))):
        w.setting(table)
        done = w.loop("start.sh", "7", "SPEC", "24", "24")
        check("start.sh starts no worker: " + name, done.returncode == 1 and not starts.exists()
              and "no worker started" in done.stdout, (done.returncode, done.stdout, done.stderr))
        out = w.tmp / "spec-out"
        done = w.loop("review-spec.sh", "24", "24", out.as_posix())
        check("review-spec.sh writes no spec: " + name, done.returncode == 1 and not out.exists() and not w.logged(),
              (done.returncode, done.stdout, done.stderr))
    w.setting()
    done = w.loop("review-spec.sh", "24", "24", (w.tmp / "spec-ok").as_posix())
    check("review-spec.sh writes a spec with no setting", (w.tmp / "spec-ok" / "adversarial.txt").is_file(),
          done.stderr)


def agy_cases(w):
    off = "[rules]\nrequire_review = false\n"
    w.setting(w.table(extra=off))
    on, refusal = w.agy(HOOKS, "gh pr merge 24", cwd=w.listed_dir)
    check("agy, rule off: a listed repo is refused", not on and REFUSAL in (refusal or ""), refusal)
    got = w.agy(HOOKS, "gh pr merge 24 -R %s" % OTHER)
    check("agy, rule off: another repo has no review gate", got == [False, None]
          and not any("/reviews" in c or "/files" in c for c in w.logged()), got)
    w.setting(off)
    got = w.agy(HOOKS, "gh pr merge 24 -R %s" % REPO)
    check("agy, rule off, no table: the hook does not run", got == [False, "not run"], got)


def import_cases(w):
    """A copy of the plugin whose tools/local_review.py cannot be imported."""
    broken = w.tmp / "broken"
    shutil.copytree(HOOKS, broken / "hooks", ignore=shutil.ignore_patterns("tests", "__pycache__"))
    shutil.copytree(ROOT / "tools", broken / "tools", ignore=shutil.ignore_patterns("__pycache__"))
    (broken / "tools" / "local_review.py").write_text("raise ImportError('broken')\n", encoding="utf-8")
    w.setting("[rules]\nrequire_review = false\n")
    hook = [sys.executable, broken / "hooks" / "require-code-review.py"]
    for command, want in (("gh pr merge 24", 2), ("gh pr merge --squash", 2), ("git merge main", 0)):
        done = w.run(hook, stdin=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}))
        check("broken import, hook: " + command, done.returncode == want, (done.returncode, done.stderr))
    done = w.run(hook, stdin=json.dumps({"tool_name": "Bash", "tool_input": {
        "command": "gh pr -R %s merge 24" % REPO}}))
    check("broken import, hook: another word order", done.returncode == 2, done.stderr)
    on, refusal = w.agy(broken / "hooks", "gh pr merge 24")
    check("broken import, agy keeps the default rules", on and "local_review.py cannot be loaded" in (refusal or ""),
          (on, refusal))


def reader_cases(w):
    """The three loop scripts go on only when the reader says `not listed`."""
    if not BASH:
        return
    w.setting(w.table())
    cases = []
    for name, rel in (("local_review cannot load", "tools/local_review.py"),
                      ("handrail_config cannot load", "hooks/handrail_config.py")):
        root = w.tmp / name.split()[0]
        for part in ("hooks", "tools", "orca"):
            shutil.copytree(ROOT / part, root / part, ignore=shutil.ignore_patterns("tests", "__pycache__"))
        (root / rel).write_text("raise ImportError('broken')\n", encoding="utf-8")
        cases.append((name, {"root": root}))
    absent = w.tmp / "absent"
    absent.mkdir()
    script(absent / "python3", '#!/bin/bash\ncase "$*" in *local_review.py*) exit 127 ;; esac\n'
           'exec "%s" "$@"\n' % pathlib.Path(sys.executable).as_posix())
    cases.append(("no python3 for the reader", {"path": absent}))
    starts, out = w.tmp / "bot" / "starts", w.tmp / "spec-broken"
    for name, how in cases:
        starts.unlink(missing_ok=True)
        shutil.rmtree(out, ignore_errors=True)
        done = w.loop("merge.sh", "24", "1", check=False, **how)
        check("merge.sh refuses: " + name, done.returncode != 0 and not w.logged(), (done.returncode, w.logged()))
        done = w.loop("review-spec.sh", "24", "24", out.as_posix(), **how)
        check("review-spec.sh writes no spec: " + name, done.returncode != 0 and not out.exists()
              and not w.logged(), (done.returncode, done.stdout))
        done = w.loop("start.sh", "7", "SPEC", "24", "24", **how)
        check("start.sh starts no worker: " + name, done.returncode != 0 and not starts.exists()
              and not w.logged(), (done.returncode, done.stdout, w.logged()))


def text_cases(w):
    for path in ("skills/fresh-eye/SKILL.md", "skills/ship-loop/SKILL.md"):
        text = (ROOT / path).read_text(encoding="utf-8")
        check(path + " says where the report goes", "local_review.py" in text and "local_review.py write" in text
              and "nothing about the review goes to GitHub" in text)
        check(path + " goes on only on the answer", "`not listed` with exit 1" in text)
    for path in ("skills/pm/SKILL.md", "agents/fixer.md"):
        text = (ROOT / path).read_text(encoding="utf-8")
        check(path + " posts nothing", "local_review" in text and "nothing about a review goes to GitHub" in text)
        check(path + " goes on only on the answer", "`not listed` with exit 1" in text)


def main():
    world = World()
    try:
        for cases in (merge_cases, known_limit, report_cases, setting_cases, damaged_cases, command_cases,
                      handoff_cases, loop_cases, agy_cases, import_cases, reader_cases, text_cases):
            try:
                cases(world)
            except Exception as exc:
                check(cases.__name__ + " ran", False, repr(exc))
    finally:
        world.setting()
        world.close()
    print("%d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
