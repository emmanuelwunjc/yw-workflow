#!/usr/bin/env python3
"""PreToolUse(Bash) hook: build only on a ticket that passed Loop 1 plan review (#706).

Hook mode blocks (exit 2) a command that starts work on a ticket whose newest plan
verdict is not a PASS from the Reviewer app, as tools/loop1_verdict.py decides:
  - gh issue develop <n>                       (--list and --help are read-only)
  - git checkout -b/-B, git switch -c/-C, git worktree add -b/-B, orca worktree create
    when the branch or worktree name carries a ticket number
  - gh pr create with 25+ changed lines outside prose, or with a changed file that has
    no line number (tools/pr_files.py), which must close a passing ticket
Docs and review branches (docs/handoff-*, chore/*-plan*, plan-*, grill-* ...) are exempt.
`check-pr <pr> [-R owner/repo]` runs the pull request rule in CI, and fails closed.
The PR label `human_bypass` skips this rule (never Loop 2) when HUMAN_BYPASS_OWNER names
the account that applied it, as the PR's label events say. No owner set means no bypass.
Switch: `[rules] loop1_plan_guard`. Escape: SKIP_LOOP1_GATE=1, never in CI mode.
Test: python3 hooks/tests/loop1-plan-guard-selftest.py
"""
import fnmatch
import importlib.util
import json
import os
import re
import subprocess
import sys
from functools import partial
from pathlib import Path

HERE, VERDICT = Path(__file__).resolve().parent, Path(__file__).resolve().parent.parent / "tools" / "loop1_verdict.py"
sys.path.insert(0, str(HERE))
import hook_io  # noqa: E402
import handrail_config  # noqa: E402
import pr_cmd_parser  # noqa: E402
from gh_shell_lib import iter_gh_commands, join_cwd, normalize_repo, origin_repo, take_flag  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


lv = _load("loop1_verdict", VERDICT)
no_close = _load("no_close_needs_owner", HERE / "no-close-needs-owner.py")

MIN_LINES = 25
LARGE = "%d or more changed lines outside prose, or a changed file with no line number," % MIN_LINES
EXEMPT = ("docs/handoff-*", "chore/*-plan*", "chore/*-review*", "chore/*-audit*", "chore/*-grill*",
          "review-*", "plan-*", "audit-*", "grill-*")
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
TYPED = re.compile(r"^[A-Za-z]+/(?:issue-)?(\d+)(?:-|$)")
ISSUE = re.compile(r"(?:^|[-/])issue-(\d+)(?:-|$)")
TRAILING = re.compile(r"-(\d{1,5})$")
YEAR = re.compile(r"20\d\d")
ISSUE_REF = re.compile(r"^(?:(\d+)|https?://[^/]+/([^/]+/[^/]+)/issues/(\d+))$")
READ_ONLY = {"--list", "-l", "--help", "-h"}
HINT = re.compile(r"\b(?:gh|git|orca)\b")


def exempt(name):
    return any(fnmatch.fnmatchcase(name, g) for g in EXEMPT)


def ticket_of(name, trailing=True):
    """The ticket number a branch or worktree name points at, or None."""
    s = DATE.sub("", name)
    m = TYPED.search(s) or ISSUE.search(s)
    if not m and trailing and (m := TRAILING.search(s)) and YEAR.fullmatch(m.group(1)):
        m = None
    return int(m.group(1)) if m else None


def verify(repo, n):
    """None when ticket n passes Loop 1, else the reason it does not."""
    if not repo:
        return "cannot tell which repository ticket #%s belongs to (pass -R or set GH_REPO)" % n
    try:
        lv.check(repo, str(n))
        return None
    except lv.Refuse as e:
        return "ticket #%s in %s did not pass Loop 1 plan review: %s" % (n, repo, e)
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        return "ticket #%s in %s: GitHub sent data the check cannot read: %r" % (n, repo, e)


class NoSizeRule(Exception):
    """tools/pr_files.py cannot be loaded or used. No label clears this in CI."""


def small(use, pass_through=()):
    """True when use(rule), a count of the rule in tools/pr_files.py, is below the limit.
    The file is loaded here, so a fault in it stops the size checks and no other rule."""
    try:
        rule = _load("pr_files", VERDICT.parent / "pr_files.py")
    except Exception as e:
        raise NoSizeRule("the size rule in tools/pr_files.py cannot be used (%r). Repair the plugin install" % e)
    try:
        count = use(rule)
    except pass_through:
        raise
    except Exception as e:
        raise NoSizeRule("the size rule in tools/pr_files.py cannot be used (%r). Repair the plugin install" % e)
    return isinstance(count, int) and not isinstance(count, bool) and count < MIN_LINES


def _git_diff(cwd, args):
    try:
        return subprocess.run([
            "git", "-C", cwd, "-c", "diff.relative=false", "-c", "diff.renames=true", "-c", "diff.renameLimit=7000",
            "-c", "core.bigFileThreshold=512m", "-c", "core.attributesFile=" + os.devnull, "diff",
            "--diff-algorithm=myers", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none", "-O/dev/null", *args,
        ], capture_output=True, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None


def _parse_numstat(stdout):
    fields, rows = iter(stdout.split("\0")), []
    for field in fields:
        if len(r := field.split("\t", 2)) == 3:
            if r[2]:
                names = (r[2],)
            else:
                old, new = next(fields, None), next(fields, None)
                if not old or not new:
                    return None
                names = (old, new)
            rows.append((names, int(r[0]) + int(r[1]) if r[0].isdigit() and r[1].isdigit() else 0))
    return rows


def _parse_copy_pairs(stdout):
    """(old, new) copy pairs from `git diff --name-status -z -C -C`, or None when malformed."""
    if not stdout:
        return []
    parts = stdout.split("\0")
    if parts and parts[-1] == "":
        parts.pop()
    pairs, i = [], 0
    while i < len(parts):
        status = parts[i]
        if not status:
            return None
        if status[0] in ("R", "C"):
            if i + 2 >= len(parts) or not parts[i + 1] or not parts[i + 2]:
                return None
            if status[0] == "C":
                pairs.append((parts[i + 1], parts[i + 2]))
            i += 3
        else:
            if i + 1 >= len(parts) or not parts[i + 1]:
                return None
            i += 2
    return pairs


def _diff_parts(cwd, base):
    """(numstat rows, copy pairs) of `git diff <base>...HEAD`, or None when git cannot say."""
    for ref in ("refs/remotes/origin/" + base, base):
        p = _git_diff(cwd, ["--numstat", "-z", "-M", ref + "...HEAD"])
        if p is None:
            return None
        if p.returncode == 0:
            rows = _parse_numstat(p.stdout)
            ns = _git_diff(cwd, ["--name-status", "-z", "-C", "-C", ref + "...HEAD"])
            if rows is None or ns is None or ns.returncode != 0:
                return None
            pairs = _parse_copy_pairs(ns.stdout)
            return None if pairs is None else (rows, pairs)
    return None


def diff_rows(cwd, base):
    """(names, changed lines) per file of `git diff <base>...HEAD`, or None when git cannot say.
    Counts against origin/<base> first, then the local <base>. The hook does not fetch, so
    origin/<base> can be older than GitHub's base: a branch made from the newer commits counts
    too many lines, and one that deletes or rewrites them can count too few."""
    parts = _diff_parts(cwd, base)
    return None if parts is None else parts[0]


def default_base(cwd):
    try:
        p = subprocess.run(["git", "-C", cwd, "symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
                           capture_output=True, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return "main"
    return p.stdout.strip().removeprefix("origin/") if p.returncode == 0 and p.stdout.strip() else "main"


def _in_git_repo(cwd):
    try:
        p = subprocess.run(["git", "-C", cwd, "rev-parse", "--is-inside-work-tree"],
                           capture_output=True, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return False
    return p.returncode == 0 and p.stdout.strip() == "true"


def _local_review_lines(rule, rows, copies):
    is_prose = rule.is_prose
    extra = [((old, new), 0) for old, new in copies if not is_prose(old) and is_prose(new)]
    return rule.review_lines(rows + extra)


def pr_gate(repo, body, error):
    """The reason a PR of 25+ changed lines outside prose, or with a changed file that
    has no line number, may not open, or None."""
    if error or not (body or "").strip():
        return "a PR with %s needs a readable body that closes a reviewed ticket (%s)" % (
            LARGE, error or "the body is empty")
    refs = no_close.find_close_refs(body, repo or "")
    if not refs:
        return "a PR with %s must close a ticket (e.g. `Closes #5`) that passed Loop 1" % LARGE
    return next((m for m in (verify(r, n) for r, n in refs) if m), None)


def pr_create_gate(call):
    cwd = call.effective_cwd
    repo = normalize_repo(call.target_repo) or normalize_repo(call.env.get("GH_REPO"))
    parts = _diff_parts(cwd, call.base or default_base(cwd))
    if parts is None:
        unknown = "cannot read `git diff --numstat` for the PR in %s, so its size is unknown" % cwd
        if _in_git_repo(cwd):
            return unknown
        why = pr_gate(repo or origin_repo(cwd), call.body, call.error)
        return None if why is None else "%s: %s" % (unknown, why)
    rows, copies = parts
    try:
        if small(lambda rule: _local_review_lines(rule, rows, copies)) and rows:
            return None
    except NoSizeRule as e:
        return str(e)
    why = pr_gate(repo or origin_repo(cwd), call.body, call.error)
    return why and why + " (if the count looks too high, run git fetch origin and try again)"


def ci_check(pr, repo):
    """The reason PR `pr` fails the rule, or None. Reads GitHub only. Raises NoSizeRule."""
    try:
        pull = lv.api("repos/%s/pulls/%s" % (repo, pr)) or {}
        body = pull.get("body")
        changed_files = pull.get("changed_files")
        files = [f for page in lv.api("repos/%s/pulls/%s/files" % (repo, pr), paginate=True) for f in page]
        if not files:
            return "PR %s lists 0 files, so its size is unknown" % pr
        size_is_small = small(
            lambda rule: rule.api_review_lines(files, changed_files=changed_files),
            pass_through=(ValueError,),
        )
    except (lv.Refuse, KeyError, TypeError, ValueError, AttributeError) as e:
        return "cannot read PR %s: %s" % (pr, e)
    return None if size_is_small else pr_gate(repo, body, None)


def branch_names(args, cwd):
    """(names a git command creates, its cwd) for checkout/switch/worktree add."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        cwd = join_cwd(cwd, args[i + 1]) if args[i] == "-C" and i + 1 < len(args) else cwd
        i += 2 if args[i] in ("-C", "-c") else 1
    sub, rest = (args[i], args[i + 1:]) if i < len(args) else ("", [])
    if sub == "worktree" and rest[:1] == ["add"] or sub == "checkout":
        specs = (("-b", ""), ("-B", ""))
    elif sub == "switch":
        specs = (("-c", "--create"), ("-C", "--force-create"))
    else:
        return [], cwd
    names, j = [], 0
    while j < len(rest):
        hit = next((v for s, l in specs if (v := take_flag(rest, j, s, l))[0] is not None), None)
        names, j = (names + [hit[0]], hit[1]) if hit else (names, j + 1)
    return names, cwd


def orca_path(selector, cwd):
    try:
        res = subprocess.run(["orca", "repo", "show", "--repo", selector, "--json"], capture_output=True,
                             encoding="utf-8", errors="replace", timeout=5, cwd=cwd if os.path.isdir(cwd) else None)
        return json.loads(res.stdout)["result"]["repo"]["path"]
    except Exception:
        return ""


def flag(args, short, long_):
    for i in range(len(args)):
        if (v := take_flag(args, i, short, long_))[0] is not None:
            return v[0]
    return None


def ticket_job(repo, n, env):
    return env, partial(verify, repo, n)


def collect(command, cwd):
    """[(env, check)] for every gated command in `command`; check() gives a reason or None."""
    jobs = []
    for args, env, c, *_ in iter_gh_commands(command, cwd):
        if args[:2] != ["issue", "develop"] or READ_ONLY & set(args):
            continue
        repo = flag(args, "-R", "--repo")
        for a in args[2:]:
            if (m := ISSUE_REF.match(a)):
                repo = repo or (m.group(2) if m.group(3) else None)
                repo = normalize_repo(repo) or normalize_repo(env.get("GH_REPO")) or origin_repo(c)
                jobs.append(ticket_job(repo, m.group(1) or m.group(3), env))
                break
    for args, env, c, *_ in iter_gh_commands(command, cwd, want="git"):
        names, c = branch_names(args, c)
        for name in (n for n in names if not exempt(n) and ticket_of(n)):
            jobs.append(ticket_job(normalize_repo(env.get("GH_REPO")) or origin_repo(c), ticket_of(name), env))
    for args, env, c, *_ in iter_gh_commands(command, cwd, want="orca"):
        if args[:2] != ["worktree", "create"]:
            continue
        name, branch, sel = (flag(args, "", "--name") or ""), (flag(args, "", "--branch") or ""), flag(args, "", "--repo")
        if exempt(name) or exempt(branch):
            continue
        found = {t for t in (ticket_of(branch), ticket_of(name, trailing=False)) if t}
        path = sel[5:] if sel and sel.startswith("path:") else (orca_path(sel, c) if sel else c)
        repo = (origin_repo(path) if path else None) or normalize_repo(env.get("GH_REPO")) or origin_repo(c)
        jobs.extend(ticket_job(repo, t, env) for t in sorted(found))
    for call in pr_cmd_parser.parse_pr_writes(command, cwd):
        if call.kind == "gh_pr_create":
            jobs.append((call.env, partial(pr_create_gate, call)))
    return jobs


def hook():
    payload = hook_io.event_or_exit(__file__)
    command = str((payload.get("tool_input") or {}).get("command") or "")
    if payload.get("tool_name") != "Bash" or not HINT.search(command):
        return 0
    cwd = payload.get("cwd") or os.getcwd()
    jobs = collect(command, cwd)
    live = [check for env, check in jobs if env.get("SKIP_LOOP1_GATE") != "1"]
    if len(live) < len(jobs):
        print("loop1-plan-guard: SKIP_LOOP1_GATE=1 skips the Loop 1 plan-review check", file=sys.stderr)
    if not live:
        return 0
    try:
        if not handrail_config.load(cwd=cwd).enabled("loop1_plan_guard"):
            return 0
    except Exception as exc:
        print("Blocked: handrail config error (%s)" % handrail_config.safe_error(exc), file=sys.stderr)
        return 2
    for check in live:
        if (why := check()):
            print("Blocked: %s. Get a PASS from plan review (Loop 1) on the ticket first." % why, file=sys.stderr)
            return 2
    return 0


BYPASS_LABEL = "human_bypass"


def bypass(pr, repo, owner):
    """(True, note) when the owner's human_bypass label is live on the PR, else (False, why it is ignored)."""
    try:
        events = [e for page in lv.api("repos/%s/issues/%s/events" % (repo, pr), paginate=True) for e in page]
    except (lv.Refuse, TypeError, ValueError) as e:
        return False, "cannot read label events of PR %s: %s" % (pr, e)
    marks = [e for e in events if isinstance(e, dict) and e.get("event") in ("labeled", "unlabeled")
             and (e.get("label") or {}).get("name") == BYPASS_LABEL]
    if not marks:
        return False, ""
    last = max(marks, key=lambda e: (e.get("created_at") or "", e.get("id") or 0))
    if last["event"] != "labeled":
        return False, ""
    actor = (last.get("actor") or {}).get("login") or "unknown"
    if not owner:
        return False, "label %s ignored: applied by %s, and no owner is configured (HUMAN_BYPASS_OWNER)" % (BYPASS_LABEL, actor)
    if actor.casefold() != owner.casefold():
        return False, "label %s ignored: applied by %s at %s, who is not the configured owner" % (
            BYPASS_LABEL, actor, last.get("created_at"))
    return True, "Loop 1 bypass used by %s through the %s label applied at %s" % (actor, BYPASS_LABEL, last.get("created_at"))


def ci(argv):
    if len(argv) not in (1, 3) or not argv[0].isdigit() or argv[1:2] not in ([], ["-R"]):
        print("usage: loop1-plan-guard.py check-pr <pr> [-R <owner/repo>]", file=sys.stderr)
        return 2
    repo = normalize_repo(argv[2] if len(argv) == 3 else os.environ.get("GH_REPO")) or origin_repo(os.getcwd())
    try:
        why = ci_check(argv[0], repo) if repo else "cannot tell which repository to check (pass -R or set GH_REPO)"
    except NoSizeRule as e:  # before the bypass: the label clears a result of the rule, not a lost rule
        print("Blocked: %s" % e)
        return 1
    if why and repo:
        ok, note = bypass(argv[0], repo, os.environ.get("HUMAN_BYPASS_OWNER", "").strip())
        if note:
            print(note)
        why = None if ok else why
    if why:
        print("Blocked: %s" % why)
    return 1 if why else 0


if __name__ == "__main__":
    sys.exit(ci(sys.argv[2:]) if sys.argv[1:2] == ["check-pr"] else hook())
