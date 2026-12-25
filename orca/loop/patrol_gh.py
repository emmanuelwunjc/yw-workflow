#!/usr/bin/env python3
"""GitHub and Dev Loop checks for patrol_check.py (read-only)."""
import json, math, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import branch_name  # noqa: E402
import patrol_needs_you  # noqa: E402
import projects  # noqa: E402
import task_title  # noqa: E402
import taxonomy  # noqa: E402

PR_LIST_LIMIT = 200
OK_CI = {"SUCCESS", "SKIPPED", "NEUTRAL"}
FAIL_CI = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}
BLOCK_RE = re.compile(r"^\s*BLOCK\b")
PASS_RE = re.compile(r"^\s*PASS\b")

ISSUES_GQL = """query($owner: String!, $name: String!, $endCursor: String) {
  repository(owner: $owner, name: $name) {
    issues(states: OPEN, first: 100, after: $endCursor) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number
        labels(first: 30) { nodes { name } }
        subIssues { totalCount }
        blockedBy(first: 20) { nodes { state } }
        linkedBranches(first: 5) { nodes { ref { name } } }
        closedByPullRequestsReferences(first: 1, includeClosedPrs: false) { totalCount }
      } } } }"""


def _is_pass_review(rev):
    if not rev:
        return False
    body = rev.get("body") or ""
    return bool(PASS_RE.match(body)) or ((rev.get("state") or "").upper() == "APPROVED" and not BLOCK_RE.match(body))


def _is_block_review(rev):
    if not rev:
        return False
    return bool(BLOCK_RE.match(rev.get("body") or "")) or (rev.get("state") or "").upper() == "CHANGES_REQUESTED"


def _gh_compare(repo, path, jq_expr, timeout_secs, err_cls):
    try:
        proc = subprocess.run(["gh", "api", f"repos/{repo}/compare/{path}", "--jq", jq_expr],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_secs)
    except FileNotFoundError as exc:
        raise err_cls(f"missing binary gh: {exc}")
    except subprocess.TimeoutExpired:
        raise err_cls(f"timeout after {timeout_secs}s: gh api compare {path}")
    except OSError as exc:
        raise err_cls(f"failed to run gh api compare {path}: {exc}")
    if proc.returncode:
        raise err_cls(f"gh api compare {path} failed: {(proc.stderr or proc.stdout).strip()[:200]}")
    return proc.stdout.strip()


def _only_merges(repo, base_branch, base_sha, head_sha, timeout_secs, cache, err_cls):
    raw = _gh_compare(repo, f"{base_sha}...{head_sha}",
                      "[.commits[] | {sha, parents: [.parents[].sha]}]", timeout_secs, err_cls)
    try:
        commits = json.loads(raw)
    except ValueError as exc:
        raise err_cls(f"gh api compare returned invalid JSON: {exc}")
    by_sha = {c["sha"]: c.get("parents") or [] for c in commits}
    own, cur = [], head_sha
    while cur != base_sha and cur in by_sha:
        parents = by_sha[cur]
        if not parents:
            return False
        own.append(parents)
        cur = parents[0]
    if cur != base_sha:
        return False
    for parents in own:
        if len(parents) != 2:
            return False
        second = parents[1]
        if second not in cache:
            status = _gh_compare(repo, f"{second}...{base_branch}", ".status", timeout_secs, err_cls)
            cache[second] = status in ("ahead", "identical")
        if not cache[second]:
            return False
    return True


def _parse_idle_hours(proj):
    if "pr_idle_hours" not in proj:
        return 3
    v = proj["pr_idle_hours"]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
        raise ValueError(f"pr_idle_hours must be a positive finite number, got {v!r}")
    return v


def _fmt_hours(v):
    return str(int(v)) if float(v).is_integer() else str(v)


def _check_prs(prs, idx, repo, base_branch, excluded, now_ts, pr_idle_hours, parse_ts, timeout_secs, err_cls):
    findings, cache, memo = [], {}, {}
    for p in sorted(prs, key=lambda x: x["number"]):
        n = p["number"]
        if n in excluded:
            continue
        checks = p.get("statusCheckRollup") or []
        statuses = [((c.get("conclusion") or c.get("state") or "").upper()) for c in checks]
        ci_failed = any(s in FAIL_CI for s in statuses)
        ci_passed = bool(checks) and all(s in OK_CI for s in statuses)
        reviews = [r for r in (p.get("reviews") or []) if r.get("submittedAt")]
        newest = max(reviews, key=lambda r: r["submittedAt"]) if reviews else None
        last_oid = ((newest or {}).get("commit") or {}).get("oid") or ""
        head_oid = p.get("headRefOid") or ""
        at_head = bool(head_oid) and any(((r.get("commit") or {}).get("oid") or "") == head_oid for r in reviews)
        has_rev = n in idx["reviewing_prs"]
        has_worker = has_rev or (p.get("headRefName") in idx["working_branches"]) or (n in idx["working_prs"])

        def same_or_merge():
            if not last_oid:
                return False
            if last_oid == head_oid:
                return True
            key = (last_oid, head_oid)
            if key not in memo:
                memo[key] = _only_merges(repo, base_branch, last_oid, head_oid, timeout_secs, cache, err_cls)
            return memo[key]

        if (p.get("mergeable") or "").upper() == "CONFLICTING" and not has_worker:
            findings.append(f"PR_CONFLICT PR #{n}: merge conflict with no active worker")
        elif _is_block_review(newest) and not has_worker and same_or_merge():
            findings.append(f"PR_STALLED_BLOCK PR #{n}: BLOCK review with no active worker")
        elif ci_failed and not has_worker:
            findings.append(f"PR_CI_FAILED PR #{n}: failed CI check with no active worker")
        elif not p.get("isDraft") and ci_passed and _is_pass_review(newest) and same_or_merge():
            findings.append(f"PR_READY_TO_MERGE PR #{n}: passing CI and PASS review at {head_oid[:7]} unmerged")
        elif not p.get("isDraft") and ci_passed and not has_rev and reviews and not at_head and not same_or_merge():
            findings.append(f"PR_FIX_REVIEW PR #{n}: passing CI, unreviewed commits after {last_oid[:7]}, no active reviewer")
        elif not p.get("isDraft") and ci_passed and not has_rev and not reviews:
            findings.append(f"PR_NEEDS_REVIEW PR #{n}: passing CI, no review, no active reviewer")
        elif not p.get("isDraft") and not has_worker:
            updated_ts = parse_ts(p.get("updatedAt"))
            if updated_ts is not None and (now_ts - updated_ts) >= pr_idle_hours * 3600:
                age_h = (now_ts - updated_ts) / 3600.0
                age_val = round(age_h, 1)
                if age_val < pr_idle_hours:
                    age_val = round(age_h, 2)
                title = p.get("title") or "untitled"
                findings.append(
                    f"PR_IDLE: PR #{n} ({title}) idle for {_fmt_hours(age_val)}h (>= {_fmt_hours(pr_idle_hours)}h) with no active worker"
                )
    return findings


def _is_target_closed(kind, target_repo, num, open_prs, open_issues, default_repo, timeout_secs, run_json, err_cls):
    if target_repo == default_repo and ((kind == "pr" and num in open_prs) or (kind == "issue" and num in open_issues)):
        return False
    if kind == "pr":
        res = run_json(["gh", "pr", "view", str(num), "-R", target_repo, "--json", "state"], timeout_secs)
        return (res.get("state") or "").upper() in ("CLOSED", "MERGED")
    if kind == "issue":
        res = run_json(["gh", "issue", "view", str(num), "-R", target_repo, "--json", "state"], timeout_secs)
        return (res.get("state") or "").upper() == "CLOSED"
    try:
        proc = subprocess.run(["gh", "api", f"repos/{target_repo}/issues/{num}", "--jq", ".state"],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_secs)
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired) as exc:
        raise err_cls(f"gh api issue {num} failed: {exc}")
    if proc.returncode:
        raise err_cls(f"gh api issue {num} failed: {(proc.stderr or proc.stdout).strip()[:200]}")
    return proc.stdout.strip().upper() == "CLOSED"


def _check_items(items, idx, prs_by_num, issues_by_num, repo, proj_name, excluded, stall_mins, now_ts, timeout_secs, h):
    """Evaluate REVIEWER_STALLED, DEAD_WORKER (items), STALE_WAIT, and STALE_NEEDS_YOU."""
    findings, stalled_items, dead_issues = [], set(), set()
    for it in items:
        st, num = (it.get("status") or "").lower(), it.get("number")
        if st in ("done", "canceled") or h["is_snoozed"](it, now_ts):
            continue
        if st == "needs_you":
            stale = patrol_needs_you.check_stale_needs_you(
                it, idx, repo, proj_name, repo=repo, prs_by_num=prs_by_num, issues_by_num=issues_by_num,
                open_prs_truncated=len(prs_by_num) >= PR_LIST_LIMIT, excluded_prs=excluded, now_ts=now_ts,
                item_has_working_agent_fn=h["item_has_working_agent"], item_targets_fn=h["item_targets"])
            findings += [stale] if stale else []
            continue
        issues, prs, ambig = h["item_targets"](it, repo, proj_name)
        if st in ("waiting", "in_progress"):
            open_pr_refs = [prs_by_num[pn] for tr, pn, _ in prs if tr == repo and pn in prs_by_num and pn not in excluded]
            wait_txt = ((it.get("wait") or {}).get("text") or "") if isinstance(it.get("wait"), dict) else ""
            rev_dispatch = any(lk.get("kind") == "dispatch" and task_title.is_review(lk.get("title"))
                               for lk in (it.get("links") or []))
            idle_rev_prs = [p["number"] for p in open_pr_refs if p["number"] in idx["idle_reviewers_by_pr"]]
            if open_pr_refs and (re.search(r"\breview(?:er|ing)?\b", wait_txt, re.I) or rev_dispatch or idle_rev_prs):
                for p in open_pr_refs:
                    pnum, h_oid = p["number"], p.get("headRefOid") or ""
                    at_head = bool(h_oid) and any(
                        ((r.get("commit") or {}).get("oid") or "") == h_oid
                        for r in (p.get("reviews") or []) if r.get("submittedAt"))
                    if at_head or pnum in idx["reviewing_prs"]:
                        continue
                    item_since = (h["parse_ts"]((it.get("wait") or {}).get("at") if isinstance(it.get("wait"), dict) else None)
                                  or h["parse_ts"](it.get("lastActivityAt")) or h["parse_ts"](it.get("updatedAt")))
                    idle_ages = [ts for _, a in idx["idle_reviewers_by_pr"].get(pnum, [])
                                 for ts in (h["parse_ts"](a.get("stateStartedAt")),) if ts is not None]
                    agent_since = max(idle_ages) if idle_ages else None
                    since = max(x for x in (item_since, agent_since) if x is not None) if (item_since or agent_since) else None
                    if since is not None and (now_ts - since) >= stall_mins * 60:
                        mins = int((now_ts - since) // 60)
                        findings.append(f"REVIEWER_STALLED item #{num} PR #{pnum}: idle reviewer {mins}m (threshold {stall_mins}m), no review at head")
                        stalled_items.add(num)
                        break

        if st == "in_progress" and num not in stalled_items:
            targets_open_pr = (
                any(tr == repo and pn in prs_by_num and not prs_by_num[pn].get("isDraft") for tr, pn, _ in prs)
                or any(tr == repo and n in prs_by_num and not prs_by_num[n].get("isDraft") and n not in issues_by_num
                       for tr, n in ambig))
            if not targets_open_pr and not h["item_has_working_agent"](it, idx, repo, proj_name):
                findings.append(f"DEAD_WORKER item #{num}: {it.get('title') or 'untitled'} (zero working agents)")
                dead_issues.update(n for tr, n, _ in issues if tr == repo)

        if st == "waiting":
            targets = ([("pr", tr, pn, pobj, ("merged", "closed")) for tr, pn, pobj in prs if tr != repo or pn not in excluded]
                       + [("issue", tr, inum, iobj, ("closed",)) for tr, inum, iobj in issues]
                       + [("unknown", tr, anum, {}, ()) for tr, anum in ambig if anum not in excluded])
            for kind, tr, tnum, obj, closed_states in targets:
                cached = (obj.get("state") or "").lower() in closed_states
                if cached or _is_target_closed(kind, tr, tnum, prs_by_num, issues_by_num, repo, timeout_secs, h["run_json"], h["PrecheckError"]):
                    label = "PR" if kind == "pr" else ("issue" if kind == "issue" else "target")
                    findings.append(f"STALE_WAIT item #{num}: {label} #{tnum} closed")
                    break
    return findings, dead_issues


def run_dev_loop(args, items, idx, now_ts, timeout_secs, h):
    """Evaluate Dev Loop patrol anomaly classes and return finding lines."""
    err_cls, run_json = h["PrecheckError"], h["run_json"]
    try:
        proj_name, _ = projects.from_argv(["--project", args.project] if args.project else [])
        proj = projects.project(proj_name)
        raw_w, raw_p = projects.dig(proj, "worker_cap", f"project {proj_name}"), projects.dig(proj, "pr_cap", f"project {proj_name}")
        if isinstance(raw_w, bool) or isinstance(raw_p, bool):
            raise ValueError("cap must be an integer")
        worker_cap, pr_cap = int(raw_w), int(raw_p)
        pr_idle_hours = _parse_idle_hours(proj)
    except (SystemExit, TypeError, ValueError) as exc:
        raise err_cls(f"projects.json error: {exc}")
    repo = proj.get("repo") or ""
    if "/" not in repo:
        raise err_cls(f"project {proj_name!r} has invalid repo {repo!r}")
    base_branch = proj.get("base") or "main"
    excluded = {int(x) for x in (proj.get("parked_prs") or [])} | set(args.exclude_pr)
    stall_mins = (args.review_stall_mins if args.review_stall_mins is not None
                  else int(proj.get("review_stall_minutes", 30)))
    lbl = proj.get("labels") or {}
    skip_labels = set(lbl.get("skip") or []) | ({lbl["owner_wait"]} if lbl.get("owner_wait") else set())
    work_pfx = lbl.get("work")
    work_prefixes = (work_pfx,) if isinstance(work_pfx, str) else tuple(work_pfx or ())

    open_prs = run_json([
        "gh", "pr", "list", "-R", repo, "--state", "open", "--limit", str(PR_LIST_LIMIT),
        "--json", "number,title,headRefName,headRefOid,mergeable,updatedAt,statusCheckRollup,reviews,isDraft",
    ], timeout_secs)
    owner, name = repo.split("/", 1)
    pages = run_json(["gh", "api", "graphql", "--paginate", "--slurp",
                      "-F", f"owner={owner}", "-F", f"name={name}", "-f", "query=" + ISSUES_GQL], timeout_secs)
    gql_errors = [e for pg in pages for e in (pg.get("errors") or [])]
    if gql_errors:
        raise err_cls(f"gh api graphql error: {gql_errors[0]}")
    open_issues = [n for pg in pages for n in pg["data"]["repository"]["issues"]["nodes"]]
    old = branch_name.legacy_branches(run_json(["gh", "api", branch_name.legacy_refs_path(repo)], timeout_secs))
    prs_by_num = {p["number"]: p for p in open_prs}
    prs_by_branch = {p["headRefName"]: p for p in open_prs}
    issues_by_num = {i["number"]: i for i in open_issues}

    findings = _check_prs(open_prs, idx, repo, base_branch, excluded, now_ts, pr_idle_hours, h["parse_ts"], timeout_secs, err_cls)
    item_findings, dead_issues = _check_items(
        items, idx, prs_by_num, issues_by_num, repo, proj_name, excluded, stall_mins, now_ts, timeout_secs, h)
    findings.extend(item_findings)

    taken_held, taken_branches, free_ranked = 0, set(), []
    for iss in sorted(open_issues, key=lambda x: x["number"]):
        inum = iss["number"]
        ilabels = {l["name"] for l in (iss.get("labels") or {}).get("nodes") or []}
        is_skipped = taxonomy.is_skipped(ilabels, lbl, h["DEFAULT_HOLD_LABELS"])
        branches = [b["ref"]["name"] for b in (iss.get("linkedBranches") or {}).get("nodes") or [] if b.get("ref")]
        for b in [br for br in branches if br not in prs_by_branch]:
            taken_branches.add(b)
            if b in idx["working_branches"] or inum in idx["working_issues"]:
                taken_held += 1
            elif not is_skipped and inum not in dead_issues:
                findings.append(f"DEAD_WORKER ticket #{inum} branch {b}: zero working agents")
        if (is_skipped or (iss.get("subIssues") or {}).get("totalCount", 0) > 0 or branches or inum in old
                or (iss.get("closedByPullRequestsReferences") or {}).get("totalCount", 0) > 0
                or any((b.get("state") or "").upper() == "OPEN" for b in (iss.get("blockedBy") or {}).get("nodes") or [])):
            continue
        if work_prefixes and not any(l.startswith(work_prefixes) for l in ilabels):
            continue
        free_ranked.append((taxonomy.ticket_rank(ilabels, lbl), inum))
    if any(r[1] < 2 for r, _ in free_ranked):
        free_ranked = [f for f in free_ranked if f[0][1] < 2]
    free_tickets = [inum for _, inum in sorted(free_ranked)]

    ws_root = (proj.get("ws_root") or "").rstrip("/")
    live = sum(1 for w, b in idx["live_non_review"]
               if b not in taken_branches and (not ws_root or (w.get("path") or "").startswith(ws_root + "/")))
    slots = worker_cap - taken_held - live
    open_non_draft = sum(1 for p in open_prs if not p.get("isDraft"))

    free_set = set(free_tickets)
    planned = []
    for it in items:
        if ((it.get("status") or "").lower() != "planned" or h["is_snoozed"](it, now_ts)
                or h["item_has_hold_marker"](it, skip_labels) or h["item_has_working_agent"](it, idx, repo, proj_name)):
            continue
        issues, prs, ambig = h["item_targets"](it, repo, proj_name)
        if (any(inum not in issues_by_num or inum not in free_set for tr, inum, _ in issues if tr == repo)
                or any(pn in prs_by_num or pn in excluded for tr, pn, _ in prs if tr == repo)
                or any(n in prs_by_num or n in excluded or n not in issues_by_num or n not in free_set
                       for tr, n in ambig if tr == repo)):
            continue
        planned.append(it["number"])

    if slots > 0 and open_non_draft <= pr_cap and (free_tickets or planned):
        parts = []
        if free_tickets:
            parts.append("free tickets " + ", ".join(f"#{n}" for n in free_tickets[:5]))
        if planned:
            parts.append("planned items " + ", ".join(f"#{n}" for n in planned[:5]))
        findings.append(f"IDLE_QUEUE {'; '.join(parts)} (slots={slots}, open_prs={open_non_draft}/{pr_cap})")
    return findings
