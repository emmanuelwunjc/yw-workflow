#!/usr/bin/env python3
"""Read-only detector for Claude Code and Antigravity third-party usage-limit stops (patrol_check.py and slots.py).

A worker that hits the limit sits at a prompt, so Orca lists it as idle or done and patrol sees a dead
worker. This finds those terminals. Fast path: look for a limit phrase in the ps preview, the last
assistant message and the wait text, and read nothing when none shows. On a hit, one bounded
`orca terminal read --screen` (or `--limit 40` for an exited terminal) must show a real banner in its last
lines. Diffs, code, test output and quoted text never count. Any read error falls back to the preview and
never raises: the caller keeps running.
Env: PATROL_READ_SECS (per read, default 5), PATROL_READ_BUDGET (all reads, default 20),
PATROL_READ_MAX (reads per run, default 6). Python 3.9 stdlib only.
"""
import json
import os
import re
import subprocess
import time

LOOSE_RE = re.compile(
    r"usage limit|hit your .{0,16}limit|out of (?:extra )?usage|(?:5-hour|weekly|session) limit|limit (?:reached|will reset)|third-party quota|model quota|quota (?:limit )?(?:reached|exhausted)|out of (?:agy )?quota|reached your .{0,16}quota",
    re.I,
)
BANNER_RE = re.compile(
    r"(?:hit your (?:[\w-]+ )?limit|(?:5-hour|weekly|session) limit reached|out of extra usage|usage limit reached)"
    r".{0,60}?(?:\bresets?\b|\bwill reset\b|\blimit to reset\b|\u276f\s*1\.)",
    re.I,
)
AGY_THIRD_PARTY_BANNER_RE = re.compile(
    r"third-party quota reached.{0,200}?(?:\bresets?\b|\bwill reset\b|\btry again\b)",
    re.I,
)
AGY_QUOTA_BANNER_RE = re.compile(
    r"(?:model quota|quota (?:limit )?(?:reached|exhausted)|out of (?:agy )?quota|you(?:'ve| have) reached your (?:daily |weekly |model )?quota)"
    r".{0,200}?(?:\bresets?\b|\bwill reset\b|\btry again\b)",
    re.I,
)
NOISE_RE = re.compile(
    r"^\s*(?:[+@#/|*>$-]|\d+\s*[:|\u2192\t]|\d+\s{2,}|(?:diff|index|ok|not ok|PASS|FAIL|assert|def|class|import)\b)"
    r"|[\"`{};=]|\.(?:py|sh|md|json|ts|js|txt|log)\b|\bgrep\b|\btest_\w+")
REVIEW_RE = re.compile(r"^(review of pr|fix round)|adversarial review|\breviewer\b", re.I)
REVIEW_PR_RE = re.compile(r"\b(?:review(?: of)?|fix round of) pr #?(\d+)\b", re.I)
FRAME = "\u2502\u2503\u2551\u2570\u256f\u256d\u256e\u2500 "
TAIL_LINES = 20


def _strings(value):
    if isinstance(value, str):
        yield from value.splitlines()
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)


def _text(value):
    if value is None:
        return ""
    return value if isinstance(value, str) else "\n".join(_strings(value))


def tail_lines(value):
    out = [s.strip(FRAME) for s in _strings(value)]
    return [r for r in out if r][-TAIL_LINES:]


def is_banner(lines, banner_re=BANNER_RE):
    """True when consecutive non-noise lines of a screen tail match banner_re."""
    for i, line in enumerate(lines):
        if NOISE_RE.search(line):
            continue
        if banner_re.search(" ".join(x for x in lines[i:i + 4] if not NOISE_RE.search(x))):
            return True
    return False


def _read(handle, args, timeout_secs):
    try:
        proc = subprocess.run(["orca", "terminal", "read", "--terminal", handle] + args + ["--json"],
                              capture_output=True, text=True, timeout=timeout_secs)
        term = (json.loads(proc.stdout).get("result") or {}).get("terminal")
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        return None
    return term if proc.returncode == 0 and isinstance(term, dict) else None


def confirm(handle, timeout_secs, banner_re=BANNER_RE):
    """True or False from the terminal text, or None when no read worked."""
    term = _read(handle, ["--screen"], timeout_secs)
    if term and (term.get("source") == "screen-unavailable" or term.get("status") == "exited"):
        term = _read(handle, ["--limit", "40"], timeout_secs) or term
    return None if term is None else is_banner(tail_lines(term.get("tail")), banner_re)


def _agents(agent):
    yield agent
    for child in agent.get("children") or []:
        yield from _agents(child)


def _issues(w, agent):
    found = [li["number"] for li in w.get("linkedItems") or []
             if isinstance(li, dict) and li.get("type") == "issue" and isinstance(li.get("number"), int)]
    if isinstance(w.get("linkedIssue"), int):
        found.append(w["linkedIssue"])
    txt = "\n".join(x for x in (_text(agent.get("taskTitle")), _text(agent.get("prompt"))) if x)
    found += [int(n) for n in re.findall(r"(?<!\w)#(\d+)\b", txt)]
    return found[:1]


def _pr_num(w):
    if isinstance(w.get("linkedPR"), dict) and isinstance(w["linkedPR"].get("number"), int):
        return w["linkedPR"]["number"]
    return next((li["number"] for li in w.get("linkedItems") or []
                 if isinstance(li, dict) and li.get("type") == "pr" and isinstance(li.get("number"), int)), None)


def scan(worktrees, timeout_secs=None):
    """One dict per terminal stopped at a usage limit: path, branch, term, agent, quota, issue, dispatch, title, pr, review."""
    per_read = float(os.environ.get("PATROL_READ_SECS") or min(timeout_secs or 5, 5))
    budget = time.monotonic() + float(os.environ.get("PATROL_READ_BUDGET") or 20)
    reads_left, stops, seen = int(os.environ.get("PATROL_READ_MAX") or 6), [], set()
    for w in worktrees:
        ws_agents = [x for top in w.get("agents") or [] for x in _agents(top)]
        if any(a.get("state") == "working" for a in ws_agents):
            continue
        for a in ws_agents:
            handle = a.get("address") or w.get("terminalHandle") or ""
            pane = a.get("paneKey") or ""
            seen_key = handle or pane or f"{w.get('path', '')}:{len(stops)}"
            agent_type = a.get("agentType")
            if agent_type not in ("claude", "antigravity") or a.get("state") == "working" or seen_key in seen:
                continue
            seen.add(seen_key)
            hot = "\n".join(s for src in (w.get("preview"), a.get("lastAssistantMessage"), a.get("agentWait"))
                            for s in _strings(src))
            if not LOOSE_RE.search(hot):
                continue
            if agent_type == "antigravity":
                banner_re = AGY_THIRD_PARTY_BANNER_RE
                matched_quota = "third-party"
            else:
                banner_re = BANNER_RE
                matched_quota = "anthropic"
            verdict = None
            if handle.startswith("term_") and reads_left > 0 and time.monotonic() < budget:
                reads_left -= 1
                verdict = confirm(handle, per_read, banner_re)
                if not verdict and agent_type == "antigravity":
                    agy_verdict = confirm(handle, per_read, AGY_QUOTA_BANNER_RE)
                    if agy_verdict:
                        verdict = True
                        matched_quota = "agy"
            if verdict is None:
                verdict = (
                    is_banner(tail_lines(w.get("preview")), banner_re)
                    or is_banner(tail_lines(a.get("agentWait")), banner_re)
                    or is_banner(tail_lines(a.get("lastAssistantMessage")), banner_re)
                )
                if not verdict and agent_type == "antigravity":
                    verdict = (
                        is_banner(tail_lines(w.get("preview")), AGY_QUOTA_BANNER_RE)
                        or is_banner(tail_lines(a.get("agentWait")), AGY_QUOTA_BANNER_RE)
                        or is_banner(tail_lines(a.get("lastAssistantMessage")), AGY_QUOTA_BANNER_RE)
                    )
                    if verdict:
                        matched_quota = "agy"
            if verdict:
                disp = w.get("displayName") or ""
                branch = (w.get("branch") or "").replace("refs/heads/", "", 1)
                title = _text(a.get("taskTitle")) or _text(a.get("prompt"))
                is_review = bool(re.match(r"review\b", disp, re.I)
                                 or branch.split("/")[-1].startswith("review")
                                 or REVIEW_RE.search(title))
                pr_num = _pr_num(w)
                if pr_num is None and is_review:
                    m_pr = REVIEW_PR_RE.search(f"{disp}\n{title}")
                    if m_pr:
                        pr_num = int(m_pr.group(1))
                stops.append({
                    "path": w.get("path") or "",
                    "branch": branch,
                    "term": handle or pane,
                    "agent": agent_type,
                    "quota": matched_quota,
                    "issue": (_issues(w, a) or [None])[0],
                    "dispatch": a.get("dispatchId") or "",
                    "title": title.strip().splitlines()[0] if title.strip() else "",
                    "pr": pr_num,
                    "review": is_review,
                })
    return stops


def _match_item(s, items):
    for it in items:
        for lk in it.get("links") or []:
            if lk.get("kind") == "dispatch" and (
                (s["dispatch"] and s["dispatch"] in (lk.get("ref"), lk.get("latest")))
                or (s["title"] and (lk.get("title") or "").strip() == s["title"])
            ):
                return it.get("number")
    for it in items:
        for lk in it.get("links") or []:
            if s["pr"] and lk.get("kind") == "pr":
                pr_num = (lk.get("pr") or {}).get("number") if isinstance(lk.get("pr"), dict) else None
                if pr_num == s["pr"] or (lk.get("ref") or "").endswith(f"#{s['pr']}"):
                    return it.get("number")
            if s["issue"] and lk.get("kind") == "url" and re.search(
                rf"/issues/{re.escape(str(s['issue']))}(?!\d)", lk.get("url") or lk.get("ref") or ""
            ):
                return it.get("number")
    return None


def claim(stops, items, idx):
    """Mark each worker stop as held in idx (so patrol raises no DEAD_WORKER for it). Returns QUOTA_LIMIT lines."""
    lines = []
    for s in stops:
        item = _match_item(s, items)
        if not s["review"]:
            if item is not None:
                idx.setdefault("quota_items", set()).add(item)
            idx["working_branches"].update(x for x in (s["branch"],) if x)
            idx["working_dispatches"].update(x for x in (s["dispatch"],) if x)
            idx["working_texts"].extend(x for x in (s["title"],) if x)
            idx["working_issues"].update(n for n in (s["issue"],) if n)
            idx["working_prs"].update(n for n in (s["pr"],) if n)
        elif s["pr"]:
            idx.setdefault("reviewing_prs", set()).add(s["pr"])
        who = "".join(f"{k} #{v} " for k, v in (("item", item), ("ticket", s["issue"])) if v)
        role = "reviewer " if s["review"] else ""
        lines.append(
            f"QUOTA_LIMIT {role}{who}branch {s['branch'] or '-'} path {s['path']} term {s['term'] or '-'} "
            f"agent {s.get('agent') or '-'} quota {s.get('quota') or '-'}"
            + (f" title {s['title'][:70]!r}" if s["title"] else "")
        )
    return lines
