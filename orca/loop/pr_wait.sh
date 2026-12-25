#!/bin/bash
# usage: pr_wait.sh [--project <name>]   (read-only: gh pr list, orca worktree ps, gh api compare per fix-review and merge)
# The open PR check of the sweep (retro of 2026-11-24: 6 PRs sat open and waited on nobody).
# Prints one line per open PR of the project's repo that waits on nobody, the first reason that holds:
#   WAIT <pr> conflict          GitHub says the PR conflicts with main
#   WAIT <pr> fix-review <sha>  CI passes, the PR has a review but none at its head, and a commit
#                               after <sha> (the commit the last review read) is no merge
#   WAIT <pr> no-reviewer       CI passes, and the PR has no review
#   WAIT <pr> stalled-block     the last review starts with BLOCK, no working agent is on the PR (its branch,
#                               or "FIX ROUND of PR <n>" or "Review PR <n>"), and since that review there was no push
#                               except merges of main. CI may pass or fail. A later push that is no merge is fix-review
#                               (CI passes) or not stalled-block (CI fails or runs). A BLOCKed PR quiet past pr_idle_hours gives this line, never idle.
#                               The newest review counts, also one that is DISMISSED or that anyone else wrote.
#   WAIT <pr> idle              no PR activity past pr_idle_hours (default 3), and no working agent on its branch
# A draft gets no fix-review or no-reviewer line. Neither does a PR with a working reviewer: an agent
# whose prompt, task title or workspace name says "Review (of) PR <n>" or "FIX ROUND of PR <n>", any case
# (review-spec.sh writes it first, because orca worktree ps cuts a prompt to 200 characters).
# CI passes when no check failed and no check still runs. A push of only merges of main (gh pr update-branch)
# needs no new review, also a merge that resolved a conflict (by design). A merge of any other branch needs
# a review. A PENDING (unsent) review counts as no review. All lines print at the end: on any failure it prints no WAIT
# line and exits 1. PR_WAIT_NOW=<ISO time> sets the clock, for tests. Test: bash test-pr-wait.sh
# One run per project at a time (run-lock.sh): a second run prints one BUSY line and exits 3. A gh or
# orca call over LOOP_CALL_SECS (default 300) is cut: a TIMEOUT line, and the run fails.
set -u
LOOP=$(cd "$(dirname "$0")" && pwd); . "$LOOP/project.sh" "$@"; set -- ${ARGS[@]+"${ARGS[@]}"}
[ "$ALL_PROJECTS" = 0 ] && [ $# = 0 ] || { sed -n '2p' "$0" >&2; exit 2; }
R=$(pget repo) || exit 2
if IDLE_OUT=$(pget pr_idle_hours 2>&1); then
  IDLE_HOURS=$(python3 -I - "$LOOP" "$PROJECT" <<'PY'
import math, sys
sys.path.insert(0, sys.argv[1])
import projects
v = projects.project(sys.argv[2]).get("pr_idle_hours")
if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
    sys.exit(f"pr_wait: pr_idle_hours must be a positive finite number, got {v!r}")
print(float(v))
PY
  ) || exit 2
elif printf '%s\n' "$IDLE_OUT" | grep -q "no key 'pr_idle_hours'"; then
  IDLE_HOURS=3
else
  printf '%s\n' "$IDLE_OUT" >&2; exit 2
fi
# One run per project at a time, and a time limit on each gh and orca call (#354).
. "$LOOP/run-lock.sh"; run_lock
T=$(mktemp -d); trap 'rm -rf "$T"; run_unlock' EXIT
gh pr list -R $R --state open --limit 100 \
  --json number,headRefName,headRefOid,mergeable,updatedAt,statusCheckRollup,reviews,isDraft > "$T/prs" \
  || { echo "pr_wait: gh pr list failed" >&2; exit 1; }
orca worktree ps --since 1d --json > "$T/ps" || { echo "pr_wait: orca worktree ps failed" >&2; exit 1; }
python3 -I - "$T/prs" "$T/ps" "${PR_WAIT_NOW:-}" "$R" "$IDLE_HOURS" <<'PY'
import json, os, re, subprocess, sys, datetime
prs, ps, now, repo = json.load(open(sys.argv[1], "rb")), json.load(open(sys.argv[2], "rb")), sys.argv[3], sys.argv[4]
sys.stdout.reconfigure(encoding="utf-8", errors=sys.stdout.errors)
t = lambda s: datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
now = t(now) if now else datetime.datetime.now(datetime.timezone.utc)
IDLE = datetime.timedelta(hours=float(sys.argv[5]))
working = [(w, a) for w in ps["result"]["worktrees"] for a in (w.get("agents") or []) if a.get("state") == "working"]
on_branch = {re.sub(r"^refs/heads/", "", w.get("branch") or "") for w, a in working}
# Orca names a reviewer workspace from line 1 of its spec, e.g. "Review pr 793" or "Review pr 805 fix".
MARK = re.compile(r"\b(?:review(?: of)?|fix round of) pr (\d+)\b", re.I)
reviewing = {m for w, a in working
             for text in (a.get("prompt"), a.get("taskTitle"), w.get("displayName")) for m in MARK.findall(text or "")}

BLOCK = re.compile(r"\s*BLOCK\b")  # a review starts with its decision word: PASS, BLOCK n or REVIEW

def gh(path, jq):
    secs = int(os.environ["LOOP_CALL_SECS"])  # run-lock.sh sets it, default 300
    try:
        out = subprocess.run(["gh", "api", f"repos/{repo}/compare/{path}", "--jq", jq], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=secs)
    except subprocess.TimeoutExpired:
        sys.exit(f"TIMEOUT after {secs}s: gh api compare {path}")
    if out.returncode:
        sys.exit(f"pr_wait: gh api compare {path} failed")
    return out.stdout.strip()

def on_main(sha):
    # main is "ahead" of an ancestor of main, or "identical" to it. A branch tip that is not on main
    # gives "diverged".
    return gh(f"{sha}...main", ".status") in ("ahead", "identical")

def only_merges(base, head):
    # Compare lists every commit after base, also the commits a merge brought in.
    # Walk the first-parent line from head back to base: those are the PR's own commits.
    # It is only merges of main when each of them has 2 parents and its second parent is on main
    # (a merge of ticket-650 brings in new code). A line that does not reach base (a force push)
    # needs a review.
    by = {c["sha"]: c["parents"] for c in json.loads(gh(f"{base}...{head}", "[.commits[] | {sha, parents: [.parents[].sha]}]"))}
    own, cur = [], head
    while cur != base and cur in by:
        own.append(by[cur]); cur = by[cur][0]
    return cur == base and all(len(ps) == 2 and on_main(ps[1]) for ps in own)

OK = {"SUCCESS", "SKIPPED", "NEUTRAL"}
lines = []
for p in sorted(prs, key=lambda p: p["number"]):
    # A PENDING review is unsent: it has no submittedAt, and it counts as no review.
    checks, n = p["statusCheckRollup"], p["number"]
    reviews = [r for r in p["reviews"] if r.get("submittedAt")]
    ci = bool(checks) and all((c.get("conclusion") or c.get("state")) in OK for c in checks)
    at_head = any((r.get("commit") or {}).get("oid") == p["headRefOid"] for r in reviews)
    wants_review = ci and not p.get("isDraft") and str(n) not in reviewing
    newest = max(reviews, key=lambda r: r["submittedAt"]) if reviews else {}
    last = (newest.get("commit") or {}).get("oid")
    blocked = bool(BLOCK.match(newest.get("body") or ""))
    fix = wants_review and not at_head and last and not only_merges(last, p["headRefOid"])
    if p["mergeable"] == "CONFLICTING": why = "conflict"
    elif fix: why = f"fix-review {last}"
    elif wants_review and not reviews: why = "no-reviewer"
    elif str(n) in reviewing: continue
    elif blocked and p["headRefName"] not in on_branch and last and (last == p["headRefOid"] or only_merges(last, p["headRefOid"])): why = "stalled-block"
    elif now - t(p["updatedAt"]) > IDLE and p["headRefName"] not in on_branch: why = "idle"
    else: continue
    lines.append(f"WAIT {n} {why}")
print("\n".join(lines)) if lines else None
PY
