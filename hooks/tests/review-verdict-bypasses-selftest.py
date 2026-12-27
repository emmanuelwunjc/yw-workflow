#!/usr/bin/env python3
"""Self-test for three bypasses of tools/review_verdict.py (#1084).

1. A CHANGES_REQUESTED review after a PASS.
2. An identical edit that moves to another method after a PASS.
3. A change of the base branch after a PASS.

The compare answers come from a real temporary git repo, in the shape of
GitHub's compare API. A fake `gh` serves them. No network.

Run: ./hooks/tests/review-verdict-bypasses-selftest.py
"""
import contextlib
import copy
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import review_verdict  # noqa: E402
import size_exemption  # noqa: E402

BOT = review_verdict.REVIEWER_LOGIN
PULL = "repos/o/r/pulls/7"
REVIEWS, EVENTS = PULL + "/reviews", "repos/o/r/issues/7/events"
PASS_AT, BEFORE, AFTER = "2026-01-02T00:00:00Z", "2026-01-01T00:00:00Z", "2026-01-03T00:00:00Z"

FAKE_GH = r'''
import json, os, sys
a = sys.argv[1:]
data = json.load(open(os.environ["FAKE_GH_DATA"]))
path = next((x for x in a if x.startswith("repos/")), None)
if a[:1] != ["api"] or path not in data:
    sys.stderr.write("fake gh: HTTP 404: %s\n" % " ".join(a))
    sys.exit(1)
if path.endswith("/events") and ("--paginate" not in a or "--slurp" not in a):
    sys.exit("fake gh: the events are read without --paginate --slurp")
print(json.dumps([data[path]] if "--slurp" in a else data[path]))
'''


def method(name):
    return ["    def %s(self, x):" % name, "        p = 1", "        q = 2", "        r = 3", "        w = x",
            "        s = 4", "        u = 5", "        return w + s + u", ""]


BASE = ["class C:"] + method("a") + method("b")
FAR = BASE + ["", "", "def far():", "    return 0", ""]


class Repo:
    """A temporary git repo that answers like GitHub's compare API."""

    def __init__(self, path):
        self.path = path
        path.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "T")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.path), *args], capture_output=True, text=True,
                              encoding="utf-8", check=True).stdout

    def commit(self, parent=None, **files):
        """A commit on top of `parent` that holds these files. A name is <stem>_py."""
        if parent:
            self.git("checkout", "-q", "--detach", parent)
        for name, lines in files.items():
            (self.path / name.replace("_", ".")).write_bytes("\n".join(lines).encode("utf-8") + b"\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "x", "--allow-empty")
        return self.git("rev-parse", "HEAD").strip()

    def merge(self, head, base):
        """The update-branch merge of `base` into `head`."""
        self.git("checkout", "-q", "--detach", head)
        self.git("merge", "-q", "--no-ff", "-m", "m", base)
        return self.git("rev-parse", "HEAD").strip()

    def compare(self, base, head):
        mb = self.git("merge-base", base, head).strip()
        files = []
        for row in self.git("diff", "--name-status", mb, head).splitlines():
            status, name = row.split("\t")[0], row.split("\t")[-1]
            text = self.git("diff", mb, head, "--", name)
            at = head if status != "D" else mb
            files.append({"filename": name, "status": {"A": "added", "M": "modified", "D": "removed"}[status],
                          "sha": self.git("rev-parse", "%s:%s" % (at, name)).strip(),
                          "patch": text[text.index("\n@@ ") + 1:].rstrip("\n")})
        behind = int(self.git("rev-list", "--count", "%s..%s" % (head, base)))
        return {"merge_base_commit": {"sha": mb}, "status": "diverged" if behind else "ahead",
                "behind_by": behind, "files": files}


def review(body="PASS", sha="r1", rid=1, state="COMMENTED", login=BOT, at=PASS_AT):
    return {"id": rid, "state": state, "body": body, "commit_id": sha, "user": {"login": login},
            "submitted_at": at}


def event(kind="base_ref_changed", at=AFTER):
    return {"id": 1, "event": kind, "created_at": at}


def edit(lines, old, new, nth=0):
    """A copy of `lines` with the nth line that equals `old` replaced by `new`."""
    out = list(lines)
    out[[i for i, line in enumerate(out) if line == old][nth]] = new
    return out


def scenarios(repo):
    """Return {name: (base_sha, head_sha, reviewed_sha)}. Each PR edits `def a` of class C."""
    old, new = "        w = x", "        w = x + 1"
    mb = repo.commit(c_py=FAR, other_py=["o = 1"], gone_py=["g = 1"])
    r1 = repo.commit(mb, c_py=edit(FAR, old, new))
    moved = repo.commit(r1, c_py=edit(FAR, old, new, 1))
    # The base adds four lines above the class.
    top = ["import a", "import b", "import c", "import d"]
    shifted = repo.commit(mb, c_py=top + FAR)
    # The base edits far below the PR hunk.
    below = repo.commit(mb, c_py=edit(FAR, "    return 0", "    return 1"))
    # The base inserts a line directly above the first context line of the PR hunk.
    at = FAR.index(old) - 3
    near = repo.commit(mb, c_py=FAR[:at] + ["        n = 0"] + FAR[at:])
    elsewhere = repo.commit(mb, other_py=["o = 2"])
    added = repo.commit(mb, new_py=["n = 1"])
    repo.git("checkout", "-q", "--detach", mb)
    (repo.path / "gone.py").unlink()
    removed = repo.commit()
    return {
        "same head": (mb, r1, r1),
        "relocated": (mb, moved, r1),
        "relocated, base moved": (shifted, repo.merge(moved, shifted), r1),
        "update, +4 lines": (shifted, repo.merge(r1, shifted), r1),
        "update, edit below": (below, repo.merge(r1, below), r1),
        "update, edit near": (near, repo.merge(r1, near), r1),
        "update, other file": (elsewhere, repo.merge(r1, elsewhere), r1),
        "update, added file": (elsewhere, repo.merge(added, elsewhere), added),
        "update, removed file": (elsewhere, repo.merge(removed, elsewhere), removed),
        "added file changed": (mb, repo.commit(added, new_py=["n = 2"]), added),
    }


def world(repo, shas, reviews=None, events=()):
    base, head, reviewed = shas
    data = {PULL: {"base": {"ref": "main"}, "head": {"sha": head}},
            REVIEWS: [dict(r, commit_id=reviewed) for r in (reviews or [review()])], EVENTS: list(events)}
    for sha in (reviewed, head):
        data["repos/o/r/compare/main...%s" % sha] = repo.compare(base, sha)
    mbs = [data["repos/o/r/compare/main...%s" % s]["merge_base_commit"]["sha"] for s in (reviewed, head)]
    data["repos/o/r/compare/%s...%s" % tuple(mbs)] = repo.compare(*mbs)
    return data


def changed(data, change, head=True):
    """A copy of `data` after `change(answer)` on one compare answer: the head's, or the base's."""
    out = copy.deepcopy(data)
    keys = [k for k in out if "/compare/" in k]
    base_key = next(k for k in keys if "/compare/main..." not in k)
    key = "repos/o/r/compare/main...%s" % out[PULL]["head"]["sha"] if head else base_key
    change(out[key])
    return out


def without(data, key):
    return {k: v for k, v in data.items() if k != key}


def cases(repo, s):
    """Rows of (name, data, expected exit, text the output must hold, extra arguments)."""
    def w(name, **kw):
        return world(repo, s[name], **kw)

    same, update = w("same head"), w("update, +4 lines")
    head, reviewed = s["update, +4 lines"][1:]
    rows = []

    def row(name, data, code, text="", *extra):
        rows.append((name, data, code, text, list(extra)))

    # 1. CHANGES_REQUESTED.
    for body, login in (("BLOCK 1\nfix", "person"), ("REVIEW", "person"), ("please fix", "person"),
                        ("", "person"), ("PASS", "person"), ("PASS", BOT)):
        cr = review(body, rid=2, state="CHANGES_REQUESTED", login=login, at=AFTER)
        row("repro 1: PASS, then CHANGES_REQUESTED %r from %s" % (body, login),
            w("same head", reviews=[review(), cr]), 1, "CHANGES_REQUESTED")
    row("a CHANGES_REQUESTED PASS alone",
        w("same head", reviews=[review(state="CHANGES_REQUESTED")]), 1, "CHANGES_REQUESTED")
    row("CHANGES_REQUESTED, then a newer bot PASS",
        w("same head", reviews=[review("no", state="CHANGES_REQUESTED", login="person", at=BEFORE),
                                review(rid=2)]), 0)
    row("a DISMISSED review is no verdict",
        w("same head", reviews=[review(), review("no", rid=2, state="DISMISSED", at=AFTER)]), 0)

    # 2. The diff with its positions.
    row("repro 2: the edit moves to another method", w("relocated"), 1, "changed since")
    row("the edit moves and the base moves", w("relocated, base moved"), 1, "changed since")
    for name in ("update, +4 lines", "update, edit below", "update, edit near", "update, other file",
                 "update, added file", "update, removed file"):
        row(name, w(name), 0)
    row("an added file changes", w("added file changed"), 1, "changed since")

    def overlap(answer):
        answer["files"][0]["patch"] = "@@ -7,1 +7,1 @@\n-        r = 3\n+        r = 33"

    def put(key, value):
        return lambda answer: answer.__setitem__(key, value)

    def on_file(key, value=None):
        def change(answer):
            if value is None:
                del answer["files"][0][key]
            else:
                answer["files"][0][key] = value
        return change

    # The head positions do not move here, so only the overlap can refuse.
    row("a base edit inside the PR hunk", changed(w("update, edit below"), overlap, head=False),
        1, "changed since")
    row("no blob sha", changed(update, on_file("sha")), 1, "no blob sha")
    row("no merge base", changed(update, lambda a: a.pop("merge_base_commit")), 1, "merge base")
    row("a base comparison of 300 files",
        changed(update, lambda a: a.__setitem__("files", a["files"] * 300), head=False), 1, "cut short")
    row("a base comparison that is behind", changed(update, put("behind_by", 1), head=False), 1, "ahead")
    row("a base comparison that diverged", changed(update, put("status", "diverged"), head=False), 1, "ahead")
    row("a base file with no patch", changed(update, on_file("patch"), head=False), 1, "no patch")
    row("a base comparison that leaves the file out", changed(update, put("files", []), head=False),
        1, "changed since")
    row("a base comparison that fails",
        without(update, next(k for k in update if "/compare/" in k and "main..." not in k)), 1, "gh api")
    moved = w("relocated")
    old_file = moved["repos/o/r/compare/main...%s" % s["relocated"][2]]["files"][0]
    row("a new blob on the same merge base", changed(moved, on_file("patch", old_file["patch"])),
        1, "changed since")
    # The head blob equals the reviewed one, and the merge base moved: the place is still checked.
    old_file = update["repos/o/r/compare/main...%s" % reviewed]["files"][0]
    wrong = changed(changed(update, on_file("sha", old_file["sha"])), on_file("patch", old_file["patch"]))
    row("an equal blob on another merge base, in the wrong place", wrong, 1, "changed since")

    # 3. A new base branch.
    for kind, label in (("base_ref_changed", "3a"), ("automatic_base_change_succeeded", "3b")):
        row("repro %s: %s after the PASS" % (label, kind), w("same head", events=[event(kind)]), 1, "base")
        row("%s after the PASS, head moved" % kind, w("update, +4 lines", events=[event(kind)]), 1, "base")
        row("%s in the same second" % kind, w("same head", events=[event(kind, PASS_AT)]), 1, "base")
        row("%s before the PASS" % kind, w("same head", events=[event(kind, BEFORE)]), 0)
    row("a time with an offset, before the PASS",
        w("same head", events=[event(at="2026-01-02T00:30:00+01:00")]), 0)
    row("another event after the PASS", w("same head", events=[event("labeled")]), 0)
    row("the events read fails", without(same, EVENTS), 1, "gh api")
    for name, value in (("an object", {}), ("a row that is no object", ["x"]),
                        ("a row with no event", [{"id": 1}])):
        row("events: " + name, dict(same, **{EVENTS: value}), 1, "events")
    for name, at in (("no time", None), ("a bad time", "soon"), ("a time with no zone", "2026-01-01T00:00:00")):
        row("a retarget with " + name, w("same head", events=[event(at=at)]), 1, "time")
    row("a retarget, and a PASS with no time",
        w("same head", reviews=[review(at="")], events=[event(at=BEFORE)]), 1, "time")
    row("3000 events", w("same head", events=[event("labeled")] * 3000), 1, "cut short")
    row("2999 events", w("same head", events=[event("labeled")] * 2999), 0)
    row("a changed diff wins over a failed events read", without(w("relocated"), EVENTS), 1, "changed since")

    # --passed.
    passed = ["--head", head, "--passed", reviewed]
    none = without(update, REVIEWS)
    row("--passed, no retarget: no review is read", none, 0, reviewed, *passed)
    row("--passed, a retarget and no PASS", dict(update, **{REVIEWS: [], EVENTS: [event()]}),
        1, "no PASS", *passed)
    row("--passed, a retarget after the PASS", dict(update, **{EVENTS: [event()]}), 1, "base", *passed)
    row("--passed, a retarget before a PASS", dict(update, **{EVENTS: [event(at=BEFORE)]}), 0, reviewed, *passed)
    row("--passed, the events read fails", without(none, EVENTS), 1, "gh api", *passed)
    row("--passed, a moved edit", without(w("relocated"), REVIEWS), 1, "gh api",
        "--head", s["relocated"][1], "--passed", s["relocated"][2])
    return rows


def fake_gh(real_run):
    """subprocess.run, with each `gh` call answered by FAKE_GH in this process."""
    code = compile(FAKE_GH, "gh", "exec")

    def run(argv, *args, **kwargs):
        if argv[0] != "gh":
            return real_run(argv, *args, **kwargs)
        out, err, rc = io.StringIO(), io.StringIO(), 0
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            try:
                exec(code, {})
            except SystemExit as stop:
                rc = stop.code if isinstance(stop.code, int) else 1
        return subprocess.CompletedProcess(argv, rc, out.getvalue(), err.getvalue())

    return run


def exempted(state):
    """The paths that size_exemption accepts from one `PASS` review in this state."""
    line = "size-exemption: a.py | reason"
    pages = {PULL: {"head": {"sha": "h1"}, "body": line},
             REVIEWS: [[review("PASS\n\n" + line, "h1", state=state)]]}
    with mock.patch.object(review_verdict, "api", lambda path, paginate=False: pages[path]):
        return size_exemption.exempt_paths("o/r", "7", "h1")


def main():
    failed = []

    def check(name, ok, detail=""):
        if not ok:
            failed.append(name)
            print("FAIL %s: %s" % (name, detail.strip()[-300:]))

    with tempfile.TemporaryDirectory() as t:
        tmp = pathlib.Path(t)
        repo = Repo(tmp / "repo")
        rows = cases(repo, scenarios(repo))
        fixture = tmp / "data.json"
        stand_in = fake_gh(subprocess.run)
        for name, data, want, text, extra in rows:
            fixture.write_text(json.dumps(data), encoding="utf-8")
            out = io.StringIO()
            with mock.patch.dict(os.environ, {"FAKE_GH_DATA": str(fixture)}), \
                    mock.patch.object(subprocess, "run", stand_in), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = review_verdict.main(["7", "-R", "o/r", *extra])
            check(name, code == want and text in out.getvalue(), "exit %s: %s" % (code, out.getvalue()))
    check("size exemption from a COMMENTED PASS", exempted("COMMENTED") == {"a.py": "reason"})
    check("size exemption from a CHANGES_REQUESTED PASS", exempted("CHANGES_REQUESTED") == {})
    total = len(rows) + 2
    print("%s: %d of %d cases failed" % ("FAIL" if failed else "ok", len(failed), total))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
