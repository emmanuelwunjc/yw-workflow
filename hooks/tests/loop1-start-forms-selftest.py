#!/usr/bin/env python3
"""Self-test: each way to start work or open a pull request meets the Loop 1 gate (#1091).

Runs hooks/loop1-plan-guard.py in this process. `gh` is a fake that knows two
tickets in acme/demo: #5 has a PASS from the Reviewer app, #6 does not. Each ticket
in acme/passing has one. git runs for real in temporary repositories. No network.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "hooks"))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import inprocess_hook_testkit as tk  # noqa: E402
from review_verdict import REVIEWER_LOGIN as BOT  # noqa: E402

guard = tk.load("loop1_start_forms", ROOT / "hooks" / "loop1-plan-guard.py")
names = tk.load("branch_name_start_forms", ROOT / "hooks" / "branch-name-guard.py")
TMP = Path(tempfile.mkdtemp(prefix="loop1-start-forms-"))
(TMP / ".handrail.toml").write_text("[rules]\nloop1_plan_guard = true\n", encoding="utf-8")
FAILS = []
CHECKS = []


def answer(cmd, **kw):
    """subprocess.run stand-in for `gh api`; every other program runs for real (None)."""
    if cmd[:1] != ["gh"]:
        return None
    path = next((a for a in cmd if a.startswith(("repos/acme/demo/issues/", "repos/acme/passing/issues/"))), "")
    number = path.split("/")[4] if path else ""
    if number and "acme/passing" in path:
        number = "5"
    if number not in ("5", "6"):
        return subprocess.CompletedProcess(cmd, 1, "", "fake gh: HTTP 404")
    if path.endswith("/comments"):
        data = [{"id": 1, "body": "PASS", "user": {"login": BOT}, "created_at": "2026-12-01T10:00:00Z"}]
    else:
        data = {"labels": [{"name": "needs-plan-review"}] if number == "6" else [], "state": "open"}
    return subprocess.CompletedProcess(cmd, 0, json.dumps([data] if "--slurp" in cmd else data), "")


def hook(name, cmd, want, cwd, must=""):
    payload = json.dumps({"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": cmd}})
    with tk.patch_run(answer):
        p = tk.call(guard.hook, stdin=payload, cwd=cwd, env={"HOME": str(TMP), "USERPROFILE": str(TMP)},
                    unset=("SKIP_LOOP1_GATE", "GH_REPO"))
    out = p.stdout + p.stderr
    CHECKS.append(name)
    if p.returncode != want or must not in out:
        FAILS.append("%s: exit %s (want %s), output %r (want %r): %s" % (name, p.returncode, want, out[:300], must, cmd))


def make_repo(folder, lines):
    """A repository on branch `side`, `lines` lines of code ahead of `main`."""
    path = TMP / folder
    path.mkdir()

    def git(*args):
        subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.test", *args],
                       check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "init")
    git("remote", "add", "origin", "https://github.com/acme/demo.git")
    git("checkout", "-q", "-b", "side")
    (path / "work.py").write_text("x\n" * lines, encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "work")
    return path


# `{n}` is the ticket. Each form must block for ticket 6 and pass for ticket 5.
FORMS = (
    "gh -R acme/demo issue develop {n}",
    "gh --repo=acme/demo issue develop {n}",
    "gh issue -R acme/demo develop {n}",
    "git checkout -qb feat/{n}-x",
    "git switch -qc feat/{n}-x",
    "git branch feat/{n}-x",
    "git branch -m old feat/{n}-x",
    "git checkout --orphan feat/{n}-x",
    "git switch --orphan feat/{n}-x",
    "git --git-dir .git checkout -b feat/{n}-x",
    "git --work-tree . switch -c feat/{n}-x",
    "git -C. branch feat/{n}-x",
    "git checkout -b one -b feat/{n}-x",
    "git worktree add --orphan -b feat/{n}-x ../w",
    "orca worktree create --name review-x --branch feat/{n}-code",
)

# (command, the branch name both guards read, or None)
NAMES = (
    ("git checkout -b feat/5-x", "feat/5-x"),
    ("git checkout -qb feat/5-x main", "feat/5-x"),
    ("git checkout -Bfeat/5-x", "feat/5-x"),
    ("git checkout --orphan=feat/5-x", "feat/5-x"),
    ("git checkout -b one -b feat/5-x", "feat/5-x"),
    ("git switch --create feat/5-x", "feat/5-x"),
    ("git switch --force-create=feat/5-x", "feat/5-x"),
    ("git branch feat/5-x main", "feat/5-x"),
    ("git branch -c old feat/5-x", "feat/5-x"),
    ("git worktree add -b feat/5-x ../w", "feat/5-x"),
    ("git worktree add --orphan -b feat/5-x ../w", "feat/5-x"),
    ("git -c a.b=c --git-dir .git branch feat/5-x", "feat/5-x"),
    ("git branch", None),
    ("git branch --list 'feat/6-*'", None),
    ("git branch -a", None),
    ("git branch -d feat/6-x", None),
    ("git branch -D feat/6-x", None),
    ("git branch --delete feat/6-x", None),
    ("git branch --show-current", None),
    ("git branch --contains HEAD", None),
    ("git branch -u origin/feat/6-x", None),
    ("git checkout feat/6-x", None),
    ("git switch feat/6-x", None),
    ("git worktree add ../w feat/6-x", None),
    ("git push -u origin feat/6-x", None),
    ("git log -c", None),
    ("git worktree add --orphan ../w-5", "w-5"),
    ("git worktree add --orphan -q ../w-5", "w-5"),
    ("git worktree add --orphan --lock --reason why ../w-5/", "w-5"),
    ("git worktree add --orphan", None),
)


def test_forms(big):
    for form in FORMS:
        hook("ticket with no PASS", form.format(n=6), 2, big, "needs-plan-review")
        hook("ticket with a PASS", form.format(n=5), 0, big)


def test_shared_reader(big):
    """branch-name-guard.py and loop1-plan-guard.py read the same name."""
    for cmd, want in NAMES:
        args = names._tokenize(cmd)[1:]
        for label, module in (("branch-name-guard", names), ("loop1-plan-guard", guard)):
            read = getattr(module, "created_branch", None)
            got = read(args)[0] if read else "no created_branch"
            CHECKS.append(label)
            if got != want:
                FAILS.append("%s reads %r from %r (want %r)" % (label, got, cmd, want))
    hook("listing and deleting start nothing", "git branch --list 'feat/6-*' && git branch -D feat/6-x", 0, big)


def test_issue_develop(big):
    url = "https://github.com/acme/demo/issues/6"
    hook("issue URL wins over GH_REPO", "GH_REPO=x/y gh issue develop %s" % url, 2, big, "needs-plan-review")
    hook("-R after the verb wins over the URL", "gh issue develop %s -R x/y" % url, 2, big, "in x/y")
    hook("-R before the verb wins over the URL", "gh -R x/y issue develop %s" % url, 2, big, "in x/y")
    hook("-R from a variable", "R=acme/demo; gh -R \"$R\" issue develop 6", 2, big, "needs-plan-review")
    for cmd in ("gh -R \"$NOPE_1091\" issue develop 5", "gh issue develop 5 -R \"$NOPE_1091\"",
                "GH_REPO=nonsense gh issue develop 5"):
        hook("unreadable repository is refused", cmd, 2, big, "cannot read")
    hook("list stays read-only", "gh -R acme/demo issue develop --list 6", 0, big)


def test_api_create(big, small):
    api = "gh api repos/acme/demo/pulls -X POST -f title=t "
    hook("big, no ticket", api + "-f head=side -f base=main -f body='no ref'", 2, big, "Closes #")
    hook("big, POST implied", "gh api repos/acme/demo/pulls -f head=side -f body='no ref'", 2, big, "Closes #")
    hook("big, reviewed ticket", api + "-f head=side -f body='Closes #5'", 0, big)
    hook("big, unreviewed ticket", api + "-f head=side -f body='Closes #6'", 2, big, "needs-plan-review")
    hook("small, head field", api + "-f head=side -f base=main -f body=x", 0, small)
    hook("small, typed head", api + "-F head=side --field base=main -f body=x", 0, small)
    (small / "pr.json").write_text(json.dumps({"head": "side", "base": "main", "body": "x"}), encoding="utf-8")
    hook("small, head in --input", "gh api repos/acme/demo/pulls --input pr.json", 0, small)
    hook("small, head on stdin", "echo '{\"head\":\"side\",\"body\":\"x\"}' | gh api repos/acme/demo/pulls --input -", 0, small)
    hook("small, unknown base", api + "-f head=side -f base=nope -f body=x", 2, small, "cannot read")
    for label, extra in (("no head", ""), ("unset variable", "-f head=\"$NOPE_1091\" "),
                         ("command output", "-f head=\"$(git branch --show-current)\" "),
                         ("unknown branch", "-f head=gone "), ("missing file", "-F head=@nope.txt ")):
        hook("unreadable head: " + label, api + extra + "-f body=x", 2, small, "Closes #")
        hook("unreadable head, reviewed ticket: " + label, api + extra + "-f body='Closes #5'", 0, small)
    (small / "bare.json").write_text(json.dumps({"body": "x"}), encoding="utf-8")
    # gh sends a field flag in the query string when --input is given, so it sets no head.
    hook("--input with no head", "gh api repos/acme/demo/pulls --input bare.json -f head=side", 2, small, "Closes #")
    hook("unreadable --input", "gh api repos/acme/demo/pulls --input nope.json", 2, small)
    hook("unreadable target", "gh api repos/$NOPE_1091/pulls -f head=side -f body=x", 2, small, "target repository")
    hook("unreadable owner", "gh api repos/$NOPE_1091/demo/pulls -f head=side -f body=x", 2, small, "target repository")
    hook("target from variables", "R=acme/demo; gh api repos/$R/pulls -f head=side -f body=x", 0, small)
    hook("reading is free", "gh api repos/acme/demo/pulls", 0, big)


def test_flag_values(both):
    """A flag value is never read as a flag. Branch `big` is large, branch `small` is not."""
    (both / "small.json").write_text(json.dumps({"head": "small", "base": "main", "body": "x"}), encoding="utf-8")
    api = "gh api repos/acme/demo/pulls -X POST -f title=t -f head=big -f base=main -f body='no ref' "
    hook("the small branch alone is free", api.replace("head=big", "head=small"), 0, both)
    for extra in ("-t -fhead=small", "-t --input=small.json", "--template --input=small.json", "-q -fhead=small",
                  "--jq -fhead=small", "-H -fhead=small", "--header -fhead=small", "-p -fhead=small",
                  "--preview -fhead=small", "--hostname -fhead=small", "--cache -fhead=small",
                  "-iq -fhead=small", "-- -f head=small"):
        hook("flag value: " + extra, api + extra, 2, both, "Closes #")
    hook("bundled field flag is read", "gh api repos/acme/demo/pulls -X POST -f body=x -if head=small", 0, both)


def test_input_body(both):
    """With --input, gh sends field flags in the query string, so the file holds the body."""
    for name, data in (("big.json", {"title": "t", "head": "big", "base": "main", "body": "no ref"}),
                       ("nobody.json", {"head": "big"}), ("closes.json", {"head": "big", "body": "Closes #5"})):
        (both / name).write_text(json.dumps(data), encoding="utf-8")
    api = "gh api repos/acme/demo/pulls "
    for extra in ("--input big.json -f body='Closes #5'", "--input big.json -F body='Closes #5'",
                  "-f body='Closes #5' --input big.json", "--input=nobody.json -f body='Closes #5'"):
        hook("field body with --input: " + extra, api + extra, 2, both, "Blocked: a PR")
    hook("body from the file", api + "--input closes.json -f body='no ref'", 0, both)


def test_field_body(both):
    """The body comes from the field flags as gh reads them: not from a flag value, not after --."""
    (both / "closes.md").write_text("Closes #5\n", encoding="utf-8")
    api = "gh api repos/acme/demo/pulls -X POST -f title=t -f head=big -f base=main -f body='no ref' "
    for extra in ("-it -fbody='Closes #5'", "-iq -fbody='Closes #5'", "-iH -fbody='Closes #5'",
                  "-ip -fbody='Closes #5'", "-it --input=closes.json", "-- -f body='Closes #5'"):
        hook("not the body: " + extra, api + extra, 2, both, "Closes #")
    post = "gh api repos/acme/demo/pulls -X POST -f head=big "
    for extra in ("-if body='Closes #5'", "-F body=@closes.md", "--field=body=@closes.md",
                  "-f body='no ref' -F body='Closes #5'"):
        hook("field body: " + extra, post + extra, 0, both)
    hook("field body on stdin", "printf 'Closes #5' | " + post + "-F body=@-", 0, both)
    for extra in ("-F body=@missing.md", "-F body=@-", "-F body=@missing.md -f body='Closes #5'",
                  "--input missing.json -f body='Closes #5'"):
        hook("body that cannot be read: " + extra, post + extra, 2, both, "cannot read")


def test_develop_flags(big):
    develop = "gh issue develop "
    hook("last -R wins", develop + "6 -R acme/passing -R acme/demo", 2, big, "in acme/demo")
    hook("last -R wins across the verb", "gh -R acme/passing issue develop 6 --repo=acme/demo", 2, big, "in acme/demo")
    hook("last -R can pass", develop + "6 -R acme/demo -R acme/passing", 0, big)
    hook("unreadable last -R", develop + "5 -R acme/demo -R \"$NOPE_1091\"", 2, big, "cannot read")
    for flag in ("-b", "--base", "-n", "--name", "--branch-repo", "--worktree", "-cb"):
        hook("number after " + flag, develop + "%s 5 6" % flag, 2, big, "ticket #6")
        hook("ticket after %s value" % flag, develop + "%s 6 5" % flag, 0, big)
    for extra in ("--name -Racme/passing", "-- -R acme/passing", "--base --list", "--base -h", "--list=false"):
        hook("still a start: " + extra, develop + "6 " + extra, 2, big, "ticket #6")
    for flag in ("-R", "--repo"):
        hook("bare trailing " + flag, develop + "5 " + flag, 2, big, "missing value")
    for flag in ("-cl", "--list=true"):
        hook("read-only " + flag, develop + flag + " 6", 0, big)
    # A repeated boolean flag is last-wins, and --list and --help are two flags.
    for flags in ("--list --list=false", "-l --list=false", "--help --help=false", "--list=true --list=false",
                  "--list --list=0", "--list --list=f"):
        hook("read-only cleared: " + flags, develop + flags + " 6", 2, big, "ticket #6")
    for flags in ("--list --help=false", "--help --list=false", "--list=false --list"):
        hook("still read-only: " + flags, develop + flags + " 6", 0, big)


def test_orca(big):
    make = "orca worktree create "
    hook("exempt --branch", make + "--name w-6 --branch review-6-x", 0, big)
    hook("exempt --name alone", make + "--name review-x-6", 0, big)
    hook("exempt --name, ticket --branch", make + "--name grill-706 --branch feat/6-code", 2, big, "needs-plan-review")


if __name__ == "__main__":
    BIG, SMALL = make_repo("big", 40), make_repo("small", 3)
    BOTH = make_repo("both", 3)
    git = ["git", "-C", str(BOTH), "-c", "user.name=t", "-c", "user.email=t@example.test"]
    subprocess.run(git + ["branch", "small"], check=True, capture_output=True)
    (BOTH / "more.py").write_text("x\n" * 40, encoding="utf-8")
    for args in (["add", "more.py"], ["commit", "-qm", "more"], ["branch", "big"]):
        subprocess.run(git + args, check=True, capture_output=True)
    test_forms(BIG)
    test_shared_reader(BIG)
    test_issue_develop(BIG)
    test_api_create(BIG, SMALL)
    test_orca(BIG)
    test_flag_values(BOTH)
    test_input_body(BOTH)
    test_field_body(BOTH)
    test_develop_flags(BIG)
    print("\n".join(FAILS + ["%d of %d checks failed" % (len(FAILS), len(CHECKS))]) if FAILS
          else "loop1-start-forms-selftest: all %d checks passed" % len(CHECKS))
    sys.exit(1 if FAILS else 0)
