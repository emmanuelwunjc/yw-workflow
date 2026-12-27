#!/usr/bin/env python3
"""Test tools/review_verdict.py against a fake gh. No network.

Usage: python3 tools/test_review_verdict.py. Exit 1 when a case fails.
Each case writes the answers of the fake gh to a JSON file: one key per API
path, e.g. "repos/o/r/pulls/7/reviews". A missing path makes the fake gh fail
like an API error.
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
TOOL = HERE / "review_verdict.py"
sys.path.insert(0, str(HERE))
import review_verdict  # noqa: E402
from review_verdict import REVIEWER_LOGIN  # noqa: E402
REPO = "o/r"
PR = "7"

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
data = json.load(open(os.environ["FAKE_GH_DATA"]))
path = next((a for a in args if a.startswith("repos/")), None)
if args[:1] != ["api"] or path not in data:
    sys.stderr.write("fake gh: HTTP 404: %s\n" % " ".join(args))
    sys.exit(1)
value = data[path]
# Raw UTF-8 bytes, as gh writes them: \u escapes or the locale encoding would hide a decode fault.
out = json.dumps([value] if "--slurp" in args else value, ensure_ascii=False)
# A lone surrogate goes as the JSON escape that it came from.
sys.stdout.buffer.write(out.encode("utf-8", "backslashreplace"))
'''


def review(body, sha, rid, state="COMMENTED", login=REVIEWER_LOGIN):
    return {"id": rid, "state": state, "body": body, "commit_id": sha, "user": {"login": login},
            "submitted_at": "2026-11-25T10:%02d:00Z" % rid}


def patch(start, lines):
    return "@@ -%d,2 +%d,2 @@ def f():\n" % (start, start) + lines


SAME = " a\n-b\n+c\n"


def gh_data(reviews, head="h1", files_at=None):
    """files_at maps a commit to its file list against the base. A file that starts
    at line 14 sits on a base that added four lines above line 10."""
    files_at = files_at or {}
    data = {
        "repos/%s/pulls/%s/reviews" % (REPO, PR): reviews,
        "repos/%s/pulls/%s" % (REPO, PR): {"head": {"sha": head}, "base": {"ref": "main"}},
        "repos/%s/issues/%s/events" % (REPO, PR): [],
    }
    for sha, files in files_at.items():
        base = "m2" if files and "@@ -14," in files[0].get("patch", "") else "m1"
        data["repos/%s/compare/main...%s" % (REPO, sha)] = {"merge_base_commit": {"sha": base}, "files": files}
    above = {"filename": "a.py", "status": "modified", "patch": "@@ -0,0 +1,4 @@\n+w\n+x\n+y\n+z"}
    data["repos/%s/compare/m1...m2" % REPO] = {"status": "ahead", "behind_by": 0, "files": [above]}
    return data


def one_file(start, lines=SAME, name="a.py"):
    return [{"filename": name, "status": "modified", "sha": "blob %d %s" % (start, lines),
             "patch": patch(start, lines)}]


CASES = [
    # name, data, expected exit, text the output must hold
    ("PASS at head", gh_data([review("PASS\n\n## Executive TL;DR", "h1", 1)],
                             files_at={"h1": one_file(10)}), 0, "h1"),
    ("PASS at an older commit, head is only an update-branch merge",
     gh_data([review("PASS", "r1", 1)], head="h2",
             files_at={"r1": one_file(10), "h2": one_file(14)}), 0, "r1"),
    ("PASS, then a commit that changes the PR's diff",
     gh_data([review("PASS", "r1", 1)], head="h2",
             files_at={"r1": one_file(10), "h2": one_file(10, " a\n-b\n+d\n")}), 1,
     "changed since"),
    ("PASS, then a commit that adds a file",
     gh_data([review("PASS", "r1", 1)], head="h2",
             files_at={"r1": one_file(10), "h2": one_file(10) + one_file(1, name="b.py")}), 1,
     "changed since"),
    ("PASS, then a commit that only changes a context line",
     gh_data([review("PASS", "r1", 1)], head="h2",
             files_at={"r1": one_file(10), "h2": one_file(10, " z\n-b\n+c\n")}), 1,
     "changed since"),
    ("PASS, then a commit that renames a different file to the same name",
     gh_data([review("PASS", "r1", 1)], head="h2",
             files_at={"r1": [dict(one_file(10, name="b.py")[0], status="renamed", previous_filename="x.py")],
                       "h2": [dict(one_file(10, name="b.py")[0], status="renamed", previous_filename="y.py")]}),
     1, "changed since"),
    ("PASS, then a commit that deletes the file it emptied (same patch, other status)",
     gh_data([review("PASS", "r1", 1)], head="h2",
             files_at={"r1": one_file(10, "-x\n"),
                       "h2": [dict(one_file(10, "-x\n")[0], status="removed")]}), 1, "changed since"),
    ("a PASS from another login, e.g. the PR author",
     gh_data([review("PASS", "h1", 1, login="emmanuelwunjc")], files_at={"h1": one_file(10)}),
     1, "counts only from"),
    *[("a PASS from the near-miss login %r" % login,
       gh_data([review("PASS", "h1", 1, login=login)], files_at={"h1": one_file(10)}),
       1, "counts only from")
      for login in ("github-actions[bot]", REVIEWER_LOGIN.replace("[bot]", ""),
                    REVIEWER_LOGIN + "x", REVIEWER_LOGIN.split("-")[0], None)],
    ("a bot PASS, then a newer BLOCK 1 from another login",
     gh_data([review("PASS", "h1", 1), review("BLOCK 1", "h1", 2, login="emmanuelwunjc")],
             files_at={"h1": one_file(10)}), 1, "BLOCK 1"),
    ("a bot PASS, then a newer PASS from another login",
     gh_data([review("PASS", "h1", 1), review("PASS", "h2", 2, login="emmanuelwunjc")],
             files_at={"h1": one_file(10)}), 0, "h1"),
    ("PASS at an older commit, a compare of 300 files",
     gh_data([review("PASS", "r1", 1)], head="h2",
             files_at={"r1": one_file(10) * 300, "h2": one_file(10) * 300}), 1, "300 files"),
    ("a cut list asks for a new PASS",
     gh_data([review("PASS", "r1", 1)], head="h2",
             files_at={"r1": one_file(10) * 300, "h2": one_file(10) * 300}), 1,
     "with head h2. Post a new PASS review at the head"),
    ("a comparison with no file list",
     dict(gh_data([review("PASS", "r1", 1)], head="h2", files_at={"h2": []}),
          **{"repos/%s/compare/main...r1" % REPO: {}}), 1, "has no file list"),
    ("PASS, then a newer comment that starts with PASS but is not a verdict",
     gh_data([review("PASS", "h1", 1), review("PASS with two nits", "h1", 2)],
             files_at={"h1": one_file(10)}), 0, "h1"),
    ("--head names the head", gh_data([review("PASS", "h1", 1)], files_at={"h1": one_file(10)}),
     0, "h1", ["--head", "h1"]),
    ("--head names another commit: the head moved",
     gh_data([review("PASS", "h1", 1)], files_at={"h1": one_file(10)}), 1, "expects h0",
     ["--head", "h0"]),
    ("--passed with no verdict, same diff",
     gh_data([], head="h2", files_at={"r1": one_file(10), "h2": one_file(14)}), 0, "r1",
     ["--head", "h2", "--passed", "r1"]),
    ("--passed with no verdict, changed diff",
     gh_data([], head="h2", files_at={"r1": one_file(10), "h2": one_file(10, " a\n-b\n+d\n")}),
     1, "no PASS", ["--head", "h2", "--passed", "r1"]),
    ("--passed with no verdict, compare API error",
     gh_data([], head="h2", files_at={"r1": one_file(10)}), 1, "gh api",
     ["--head", "h2", "--passed", "r1"]),
    ("--passed with no verdict, no-patch file",
     gh_data([], head="h2",
             files_at={"r1": [{"filename": "big.bin", "status": "modified"}],
                       "h2": [{"filename": "big.bin", "status": "modified"}]}),
     1, "no patch", ["--head", "h2", "--passed", "r1"]),
    ("GitHub sends data with a key missing",
     gh_data([{"id": 1, "state": "COMMENTED", "body": "PASS", "user": {"login": REVIEWER_LOGIN}}],
             head="h2"), 1, "cannot read"),
    ("PASS, then a newer BLOCK 1",
     gh_data([review("PASS", "h1", 1), review("BLOCK 1\n...", "h1", 2)],
             files_at={"h1": one_file(10)}), 1, "BLOCK 1"),
    ("BLOCK 2, then a newer PASS",
     gh_data([review("BLOCK 2", "r1", 1), review("PASS", "h1", 2)],
             files_at={"h1": one_file(10)}), 0, "h1"),
    ("PASS, then a newer bare REVIEW with no count",
     gh_data([review("PASS", "h1", 1), review("REVIEW\n...", "h1", 2)],
             files_at={"h1": one_file(10)}), 1, "REVIEW"),
    ("REVIEW 1", gh_data([review("REVIEW 1", "h1", 1)], files_at={"h1": one_file(10)}),
     1, "REVIEW 1"),
    ("no verdict: only other comments and a PASS that is not a comment review",
     gh_data([review("looks fine", "h1", 1), review("PASS", "h1", 2, state="APPROVED"),
              review("PASS 3", "h1", 3), review(" PASS", "h1", 4)],
             files_at={"h1": one_file(10)}), 1, "no PASS"),
    ("API error on the reviews", {}, 1, "gh api"),
    ("API error on the compare", gh_data([review("PASS", "r1", 1)], head="h2",
                                         files_at={"r1": one_file(10)}), 1, "gh api"),
    ("a failed comparison starts with no PASS",
     gh_data([review("PASS", "r1", 1)], head="h2", files_at={"r1": one_file(10)}), 1,
     "not mergeable: no PASS: "),
    ("a failed comparison says to try again",
     gh_data([review("PASS", "r1", 1)], head="h2", files_at={"r1": one_file(10)}), 1,
     "Try again, or post a new PASS review at the head"),
    ("a patch GitHub left out",
     gh_data([review("PASS", "r1", 1)], head="h2",
             files_at={"r1": [{"filename": "big.bin", "status": "modified"}],
                       "h2": [{"filename": "big.bin", "status": "modified"}]}), 1, "no patch"),
    ("a patch GitHub left out asks for a new PASS",
     gh_data([review("PASS", "r1", 1)], head="h2",
             files_at={"r1": [{"filename": "big.bin", "status": "modified"}], "h2": []}), 1,
     "with head h2. Post a new PASS review at the head"),
]


# A locale that cannot decode UTF-8, with the two Python ways around it off (#931).
C_LOCALE = {"LC_ALL": "C", "PYTHONCOERCECLOCALE": "0", "PYTHONUTF8": "0"}


def run(data, extra=(), env_extra=()):
    with tempfile.TemporaryDirectory() as t:
        gh = pathlib.Path(t) / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(0o755)
        (pathlib.Path(t) / "data.json").write_text(json.dumps(data))
        env = dict(os.environ, PATH=t + os.pathsep + os.environ["PATH"],
                   FAKE_GH_DATA=str(pathlib.Path(t) / "data.json"))
        env.update(env_extra)
        p = subprocess.run([sys.executable, str(TOOL), PR, "-R", REPO, *extra],
                           capture_output=True, encoding="utf-8", errors="replace", env=env)
        return p.returncode, p.stdout + p.stderr


# An output encoding of the computer that is not UTF-8.
NOT_UTF8 = {"PYTHONIOENCODING": "cp936", "PYTHONUTF8": "0"}


def output_cases():
    """(name, data, exit, text the output must hold, extra arguments, extra variables)."""
    def no_patch(name):
        files = [{"filename": name, "status": "modified"}]
        return gh_data([review("PASS", "r1", 1)], head="h2", files_at={"r1": files, "h2": files})

    return [
        ("the reason is UTF-8", no_patch("\u4e2d.bin"), 1, "no patch for \u4e2d.bin", (), NOT_UTF8),
        ("a symbol that the encoding lacks", no_patch("\u2705.bin"), 1, "no patch for \u2705.bin", (), NOT_UTF8),
        ("a line that cannot be written shows an escape", no_patch("a\ud800"), 1, "no patch for a\\ud800", (), {}),
        ("the error message is UTF-8", no_patch("\u4e2d.bin"), 1, "no patch for \u4e2d.bin",
         ("--head", "h2", "--passed", "r1"), NOT_UTF8),
        ("gh cannot start", gh_data([]), 1, "/reviews failed", (), {"PATH": os.devnull}),
    ]


def unreadable_cases():
    """gh output that is not UTF-8, as subprocess.run reports it: it raises on Linux
    and macOS, and on Windows leaves the stream that failed as None."""
    def raises(cmd, **kw):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    def gives(rc, out, err):
        return lambda cmd, **kw: subprocess.CompletedProcess(cmd, rc, out, err)

    return [("a decode error", raises), ("stdout of None", gives(0, None, "")),
            ("stderr of None", gives(1, "", None))]


def slow_gh_problem():
    """What is wrong when gh does not answer in time, or "" when api() ends the call."""
    real, limit = subprocess.run, getattr(review_verdict, "API_SECONDS", None)
    subprocess.run = lambda cmd, **kw: real([sys.executable, "-c", "import time; time.sleep(5)"], **kw)
    review_verdict.API_SECONDS = 0.2
    try:
        review_verdict.api("repos/o/r")
    except review_verdict.CallFailed as e:
        return "" if "gh api repos/o/r failed: no answer in 0.2 seconds" in str(e) else str(e)
    except Exception as e:  # any other exception is the fault under test
        return "raised %r" % e
    finally:
        subprocess.run, review_verdict.API_SECONDS = real, limit
    return "no exception"


def refusal(stand_in):
    real = subprocess.run
    subprocess.run = stand_in
    try:
        review_verdict.api("repos/o/r")
    except review_verdict.Refuse as e:
        return str(e)
    except Exception as e:  # any other exception is the fault under test
        return "raised %r" % e
    finally:
        subprocess.run = real
    return "no exception"


def main():
    fail = 0
    for name, data, want_rc, want_text, *extra in CASES:
        rc, out = run(data, *extra)
        ok = rc == want_rc and want_text in out
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else " (exit %d): %s" % (rc, out.strip())))
        fail |= not ok
    rc, out = run(gh_data([review("PASS\n\n\u25a0 \u4e2d\u6587", "h1", 1)],
                          files_at={"h1": one_file(10)}), env_extra=C_LOCALE)
    ok = rc == 0 and "h1" in out
    print(("ok   " if ok else "FAIL ") + "non-ASCII PASS in the C locale" +
          ("" if ok else " (exit %d): %s" % (rc, out.strip())))
    fail |= not ok
    for name, data, want_rc, want_text, extra, variables in output_cases():
        rc, out = run(data, extra, variables)
        ok = rc == want_rc and want_text in out and "Traceback" not in out
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else " (exit %d): %r" % (rc, out[-300:])))
        fail |= not ok
    for name, stand_in in unreadable_cases():
        got = refusal(stand_in)
        ok = "not UTF-8" in got
        print(("ok   " if ok else "FAIL ") + "%s: api refuses" % name + ("" if ok else ": %s" % got))
        fail |= not ok
    for name, problem in (("a gh that does not answer: api ends the call", slow_gh_problem()),
                          ("one gh call gets 60 seconds", "" if getattr(review_verdict, "API_SECONDS", None) == 60
                           else "no such limit")):
        print(("FAIL %s: %s" % (name, problem)) if problem else "ok   " + name)
        fail |= bool(problem)
    # Bad arguments: a usage line and exit 2.
    for args in ([], [PR, "-R", REPO, "--head", ""], [PR, "-R", REPO, "--hed", "h0"],
                 [PR, "-R", REPO, "--head"], ["-R", REPO, PR]):
        p = subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True)
        ok = p.returncode == 2 and "usage" in p.stderr
        print(("ok   " if ok else "FAIL ") + "arguments %r: usage, exit 2" % args)
        fail |= not ok
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
