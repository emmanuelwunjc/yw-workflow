#!/usr/bin/env python3
"""Read-only patrol precheck for Orca Dev Loop and Core Bot Kit automations.

Prints HEALTHY and exits 1 when zero actionable anomalies exist (so Orca skips
the scheduled run). Prints one condition-prefixed line per finding and exits 0
when action is needed. Fails open on any subprocess, timeout, config, or JSON
parse error: prints `PRECHECK ERROR: <reason>` and exits 0.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import patrol_gh, patrol_needs_you, patrol_quota, task_title  # noqa: E402

DEFAULT_HOLD_LABELS = {"on-hold", "deferred", "needs-owner", "needs-plan-review", "blocked"}
REVIEW_PR_RE = re.compile(r"\b(?:review(?: of)?|fix round of) pr #?(\d+)\b", re.I)
PR_TEXT_RE = re.compile(r"\bPR\s*#?(\d+)\b", re.I)
GH_URL_RE = re.compile(r"github\.com/([^/]+/[^/]+)/(issues|pull)/(\d+)")
PR_REF_RE = re.compile(r"(?:pr:)?(?:([^#\s:]+)#|#?)(\d+)$")


class PrecheckError(Exception):
    """Raised when a precheck dependency fails so caller can fail open."""


def parse_ts(val):
    """Parse an epoch int/float (seconds or ms) or ISO-8601 string into UTC seconds."""
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return float(val) / 1000.0 if val > 1e11 else float(val)
    if not isinstance(val, str):
        raise PrecheckError(f"invalid timestamp value: {val!r}")
    s = val.strip()
    if not s:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return float(s) / 1000.0 if float(s) > 1e11 else float(s)
    s = re.sub(r"\.(\d+)", lambda m: "." + (m.group(1) + "000000")[:6], s.replace("Z", "+00:00").replace(" ", "T"), count=1)
    dt = datetime.datetime.fromisoformat(s)
    return (dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)).timestamp()


def run_json(cmd, timeout_secs, check_orca=False):
    """Execute cmd with timeout and parse JSON output, raising PrecheckError on failure."""
    label = " ".join(cmd[:3])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_secs)
    except FileNotFoundError as exc:
        raise PrecheckError(f"missing binary {cmd[0]}: {exc}")
    except subprocess.TimeoutExpired:
        raise PrecheckError(f"timeout after {timeout_secs}s: {label}")
    except OSError as exc:
        raise PrecheckError(f"failed to run {label}: {exc}")
    if proc.returncode:
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        raise PrecheckError(f"{label} failed: {detail[-1][:200] if detail else f'exit {proc.returncode}'}")
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        raise PrecheckError(f"{label} returned invalid JSON: {exc}")
    if check_orca and isinstance(data, dict) and data.get("ok") is False:
        err = data.get("error")
        raise PrecheckError(f"{label} error: {err.get('message') if isinstance(err, dict) else str(err or 'ok=false')}")
    return data


def read_worktrees(timeout_secs):
    ps = run_json(["orca", "worktree", "ps", "--json", "--agent-wait", "--limit", "100000"], timeout_secs, check_orca=True).get("result")
    if not isinstance(ps, dict) or "worktrees" not in ps:
        raise PrecheckError("orca worktree ps missing result.worktrees")
    raw = ps.get("worktrees") or []
    if ps.get("truncated") and len(raw) < ps.get("totalCount", float("inf")):
        raise PrecheckError("orca worktree ps output is truncated")
    return [w for w in raw if not w.get("isArchived")]


def read_bot_items(bot_name, timeout_secs):
    items, cursor, seen = [], None, set()
    while True:
        cmd = ["orca", "bot", "item", "list"] + (["--bot", bot_name] if bot_name else []) + ["--json", "--limit", "100"] + (["--cursor", cursor] if cursor else [])
        res = run_json(cmd, timeout_secs, check_orca=True).get("result") or {}
        items.extend(res.get("items") or [])
        cursor = res.get("nextCursor")
        if not cursor:
            return items
        if cursor in seen:
            raise PrecheckError("orca bot item list cursor loop")
        seen.add(cursor)


def iter_agents(agent):
    yield agent
    for child in agent.get("children") or []:
        yield from iter_agents(child)


def _rev_prs(agent, disp):
    return {int(m) for src in (agent.get("prompt") or "", agent.get("taskTitle") or "", disp)
            for m in REVIEW_PR_RE.findall(src)}


def index_worktrees(worktrees):
    """Build working and idle-reviewer lookup indices from orca worktree ps rows."""
    idx = {"working_branches": set(), "working_dispatches": set(), "working_issues": set(),
           "working_prs": set(), "reviewing_prs": set(), "working_texts": [],
           "idle_reviewers_by_pr": {}, "live_non_review": []}
    for w in worktrees:
        branch = (w.get("branch") or "").removeprefix("refs/heads/")
        disp = w.get("displayName") or ""
        agents = [a for top in (w.get("agents") or []) for a in iter_agents(top)]
        working = [a for a in agents if a.get("state") == "working"]
        linked_pr = (w.get("linkedPR") or {}).get("number") if isinstance(w.get("linkedPR"), dict) else None
        is_rev_ws = bool(re.match(r"review\b", disp, re.I) or branch.split("/")[-1].startswith("review"))
        if working:
            if branch:
                idx["working_branches"].add(branch)
            for li in w.get("linkedItems") or []:
                if isinstance(li, dict) and li.get("number") is not None and li.get("provider") in (None, "github") and li.get("type") in ("pr", "issue"):
                    idx[f"working_{li['type']}s"].add(li["number"])
            if isinstance(w.get("linkedIssue"), int):
                idx["working_issues"].add(w["linkedIssue"])
            if linked_pr is not None:
                idx["working_prs"].add(linked_pr)
                if is_rev_ws:
                    idx["reviewing_prs"].add(linked_pr)
            for a in working:
                if a.get("dispatchId"):
                    idx["working_dispatches"].add(a["dispatchId"])
                txt = a.get("taskTitle") or a.get("prompt") or ""
                idx["working_texts"].append(f"{disp}\n{a.get('taskTitle') or ''}\n{a.get('prompt') or ''}")
                idx["working_issues"].update(int(m) for m in re.findall(r"(?<!\w)#(\d+)\b", txt))
                idx["working_prs"].update(int(m) for m in PR_TEXT_RE.findall(txt))
                rps = _rev_prs(a, disp)
                idx["reviewing_prs"].update(rps)
                idx["working_prs"].update(rps)
            if not is_rev_ws and any(not task_title.is_review(a.get("taskTitle") or a.get("prompt")) for a in working):
                idx["live_non_review"].append((w, branch))
            continue
        for a in (x for x in agents if x.get("state") in ("idle", "done")):
            matched = _rev_prs(a, disp)
            if linked_pr is not None and (is_rev_ws or task_title.is_review(a.get("taskTitle") or a.get("prompt"))):
                matched.add(linked_pr)
            for pnum in matched:
                idx["idle_reviewers_by_pr"].setdefault(pnum, []).append((w, a))
    return idx


def is_snoozed(item, now_ts):
    until = parse_ts(item.get("snoozedUntil"))
    return bool(item.get("snoozed") is True or (until is not None and until > now_ts))


def item_targets(item, default_repo="", project_name=""):
    """Extract linked GitHub issues, PRs, and ambiguous title refs from an item."""
    issues, prs, ambig = [], [], []
    for lk in item.get("links") or []:
        kind = lk.get("kind")
        if kind == "pr":
            pr_obj = lk.get("pr") if isinstance(lk.get("pr"), dict) else {}
            ref_s, url_s = (lk.get("ref") or "").strip(), (pr_obj.get("url") or lk.get("url") or "").strip()
            m_ref, m_url = PR_REF_RE.match(ref_s), GH_URL_RE.search(url_s) or GH_URL_RE.search(ref_s)
            repo = (m_ref.group(1) if m_ref and m_ref.group(1) else None) or (m_url.group(1) if m_url else default_repo)
            num = pr_obj.get("number")
            num = num if num is not None else (int(m_ref.group(2)) if m_ref else (int(m_url.group(3)) if m_url and m_url.group(2) == "pull" else None))
            if num is not None:
                prs.append((repo, int(num), pr_obj))
        elif kind == "dispatch" and lk.get("pr") is not None:
            pr_val = lk.get("pr")
            if isinstance(pr_val, dict) and pr_val.get("number") is not None:
                m = GH_URL_RE.search(pr_val.get("url") or "")
                prs.append((m.group(1) if m else default_repo, int(pr_val["number"]), pr_val))
            elif isinstance(pr_val, int):
                prs.append((default_repo, pr_val, {}))
        elif kind == "url":
            m = GH_URL_RE.search(lk.get("url") or lk.get("ref") or "")
            if m and m.group(2) == "pull":
                prs.append((m.group(1), int(m.group(3)), {}))
            elif m:
                iss_obj = lk.get("issue") if isinstance(lk.get("issue"), dict) else {}
                issues.append((m.group(1), int(m.group(3)), iss_obj))
    if not issues and not prs and default_repo:
        title = item.get("title") or ""
        prs.extend((default_repo, int(m), {}) for m in PR_TEXT_RE.findall(title))
        mt = project_name and re.match(rf"^{re.escape(project_name)}\s+#(\d+)\b", title)
        if mt:
            ambig.append((default_repo, int(mt.group(1))))
    return issues, prs, ambig


def item_has_working_agent(item, idx, default_repo="", project_name=""):
    issues, prs, ambig = item_targets(item, default_repo, project_name)
    if (item.get("number") in idx.get("quota_items", ())
            or any(n in idx["working_issues"] for tr, n, _ in issues if not default_repo or tr == default_repo)
            or any(n in idx["working_prs"] for tr, n, _ in prs if not default_repo or tr == default_repo)
            or any(n in idx["working_issues"] or n in idx["working_prs"] for _, n in ambig)):
        return True
    return any(lk.get("kind") == "dispatch" and lk.get("state") == "working" and (
        lk.get("ref") in idx["working_dispatches"] or lk.get("latest") in idx["working_dispatches"]
        or ((lk.get("title") or "").strip() and any((lk.get("title") or "").strip() in t for t in idx["working_texts"]))
    ) for lk in (item.get("links") or []))


def item_has_hold_marker(item, skip_labels):
    labels = {((l.get("name") if isinstance(l, dict) else l) or "") for l in (item.get("labels") or [])}
    return bool(labels & skip_labels or {x.lower() for x in labels} & DEFAULT_HOLD_LABELS
                or any((b.get("state") or "").upper() == "OPEN" for b in (item.get("blockedBy") or [])))


def run_core_bot(args, items, idx, now_ts):
    """Evaluate Core Bot Kit checks (--no-github): DEAD_WORKER, STALE_WAIT, STALE_NEEDS_YOU, IDLE_QUEUE."""
    findings, excluded, planned = [], set(args.exclude_pr), []
    for it in items:
        st, num = (it.get("status") or "").lower(), it.get("number")
        if st in ("done", "canceled") or is_snoozed(it, now_ts):
            continue
        if st == "needs_you":
            stale = patrol_needs_you.check_stale_needs_you(
                it, idx, "", "", excluded_prs=excluded, now_ts=now_ts,
                item_has_working_agent_fn=item_has_working_agent, item_targets_fn=item_targets)
            findings += [stale] if stale else []
            continue
        if st == "in_progress" and not item_has_working_agent(it, idx):
            findings.append(f"DEAD_WORKER item #{num}: {it.get('title') or 'untitled'} (zero working agents)")
        elif st == "waiting":
            issues, prs, _ = item_targets(it)
            autos = [lk for lk in (it.get("links") or []) if lk.get("kind") == "automation"]
            why = next((f"PR #{pn} {pobj.get('state').lower()}" for _, pn, pobj in prs
                        if pn not in excluded and (pobj.get("state") or "").lower() in ("merged", "closed")), None)
            why = why or next((f"issue #{inum} closed" for _, inum, iobj in issues
                               if (iobj.get("state") or "").lower() == "closed"), None)
            if not why and autos and all(lk.get("active") is False for lk in autos):
                why = "linked automation inactive"
            if why:
                findings.append(f"STALE_WAIT item #{num}: {why}")
        elif st == "planned" and not item_has_hold_marker(it, set()) and not item_has_working_agent(it, idx):
            planned.append(num)
    cap = args.worker_cap if args.worker_cap is not None else 4
    working = len(idx["live_non_review"])
    if working < cap and planned:
        findings.append(f"IDLE_QUEUE planned items {', '.join(f'#{n}' for n in planned[:5])} (working={working}/{cap})")
    return findings


def parse_args(argv):
    p = argparse.ArgumentParser(description="Read-only patrol precheck for Orca bots.")
    for opt in ("--project", "--bot", "--bot-home", "--projects-json", "--now"):
        p.add_argument(opt, default="")
    p.add_argument("--no-github", action="store_true")
    p.add_argument("--exclude-pr", type=int, action="append", default=[])
    p.add_argument("--review-stall-mins", type=int, default=None)
    p.add_argument("--worker-cap", type=int, default=None)
    return p.parse_args(argv)


def resolve_bot_name(bot_arg):
    if bot_arg or not os.environ.get("BOT_HOME"):
        return bot_arg
    bot_json = os.path.join(os.environ["BOT_HOME"], "bot.json")
    if not os.path.exists(bot_json):
        return ""
    try:
        with open(bot_json, encoding="utf-8") as f:
            return json.load(f).get("name") or ""
    except (OSError, ValueError) as exc:
        raise PrecheckError(f"cannot read {bot_json}: {exc}")


def main(argv):
    try:
        args = parse_args(argv)
    except SystemExit as exc:
        if exc.code != 0:
            print(f"PRECHECK ERROR: invalid arguments (exit {exc.code})")
        return 0
    try:
        for attr, env in (("bot_home", "BOT_HOME"), ("projects_json", "PROJECTS_JSON")):
            if getattr(args, attr):
                os.environ[env] = getattr(args, attr)
        now_ts = parse_ts(args.now or os.environ.get("PATROL_NOW")) or time.time()
        timeout_secs = int(os.environ.get("PATROL_CALL_SECS") or os.environ.get("LOOP_CALL_SECS") or "20")
        worktrees = read_worktrees(timeout_secs)
        idx, items = index_worktrees(worktrees), read_bot_items(resolve_bot_name(args.bot), timeout_secs)
        idx["ps_only"] = index_worktrees(worktrees)  # claim() below adds stopped workers to idx
        findings = patrol_quota.claim(patrol_quota.scan(worktrees, timeout_secs), items, idx)
        findings += run_core_bot(args, items, idx, now_ts) if args.no_github else patrol_gh.run_dev_loop(
            args, items, idx, now_ts, timeout_secs, globals())
    except PrecheckError as exc:
        print(f"PRECHECK ERROR: {exc}")
        return 0
    except Exception as exc:  # noqa: BLE001 - fail open on any unexpected precheck failure
        print(f"PRECHECK ERROR: {type(exc).__name__}: {exc}")
        return 0
    print("HEALTHY" if not findings else "\n".join(findings))
    return 1 if not findings else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    sys.exit(main(sys.argv[1:]))
