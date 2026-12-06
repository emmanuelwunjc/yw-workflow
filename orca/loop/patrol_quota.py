#!/usr/bin/env python3
"""Read-only detector for Claude Code usage-limit stops (patrol_check.py and slots.py).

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
    r"usage limit|hit your .{0,16}limit|out of (?:extra )?usage|(?:5-hour|weekly|session) limit|limit (?:reached|will reset)",
    re.I,
)
BANNER_RE = re.compile(
    r"(?:hit your (?:[\w-]+ )?limit|(?:5-hour|weekly|session) limit reached|out of extra usage|usage limit reached)"
    r".{0,60}?(?:\bresets?\b|\bwill reset\b|\blimit to reset\b|\u276f\s*1\.)",
    re.I,
)
NOISE_RE = re.compile(
    r"^\s*(?:[+@#/|*>$-]|\d+\s*[:|\u2192\t]|\d+\s{2,}|(?:diff|index|ok|not ok|PASS|FAIL|assert|def|class|import)\b)"
    r"|[\"`{};=]|\.(?:py|sh|md|json|ts|js|txt|log)\b|\bgrep\b|\btest_\w+")
REVIEW_RE = re.compile(r"^(review of pr|fix round)|adversarial review|\breviewer\b", re.I)
FRAME = "\u2502\u2503\u2551\u2570\u256f\u256d\u256e\u2500 "
TAIL_LINES = 20


def _text(value):
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value)


def tail_lines(value):
    rows = value if isinstance(value, list) else _text(value).splitlines()
    out = [_text(r.get("text") if isinstance(r, dict) else r).strip(FRAME) for r in rows]
    return [r for r in out if r][-TAIL_LINES:]


def is_banner(lines):
    """True when a line of a screen tail is a usage-limit banner. Noise lines are skipped one by one."""
    for i, line in enumerate(lines):
        if NOISE_RE.search(line):
            continue
        if BANNER_RE.search(" ".join(x for x in lines[i:i + 2] if not NOISE_RE.search(x))):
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


def confirm(handle, timeout_secs):
    """True or False from the terminal text, or None when no read worked."""
    term = _read(handle, ["--screen"], timeout_secs)
    if term and (term.get("source") == "screen-unavailable" or term.get("status") == "exited"):
        term = _read(handle, ["--limit", "40"], timeout_secs) or term
    return None if term is None else is_banner(tail_lines(term.get("tail")))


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
    """One dict per Claude terminal stopped at a usage limit: path, branch, term, issue, dispatch, title, review."""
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
            if a.get("agentType") != "claude" or a.get("state") == "working" or seen_key in seen:
                continue
            seen.add(seen_key)
            hot = _text(w.get("preview")) + _text(a.get("lastAssistantMessage")) + _text(a.get("agentWait"))
            if not LOOSE_RE.search(hot):
                continue
            verdict = None
            if handle.startswith("term_") and reads_left > 0 and time.monotonic() < budget:
                reads_left -= 1
                verdict = confirm(handle, per_read)
            if verdict is None:
                verdict = is_banner(tail_lines(w.get("preview"))) or is_banner(tail_lines(a.get("agentWait")))
            if verdict:
                disp = w.get("displayName") or ""
                branch = (w.get("branch") or "").replace("refs/heads/", "", 1)
                title = _text(a.get("taskTitle")) or _text(a.get("prompt"))
                stops.append({
                    "path": w.get("path") or "",
                    "branch": branch,
                    "term": handle or pane,
                    "issue": (_issues(w, a) or [None])[0],
                    "dispatch": a.get("dispatchId") or "",
                    "title": title.strip().splitlines()[0] if title.strip() else "",
                    "pr": _pr_num(w),
                    "review": bool(re.match(r"review\b", disp, re.I)
                                   or branch.split("/")[-1].startswith("review")
                                   or REVIEW_RE.search(title)),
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
        who = "".join(f"{k} #{v} " for k, v in (("item", item), ("ticket", s["issue"])) if v)
        role = "reviewer " if s["review"] else ""
        lines.append(
            f"QUOTA_LIMIT {role}{who}branch {s['branch'] or '-'} path {s['path']} term {s['term'] or '-'}"
            + (f" title {s['title'][:70]!r}" if s["title"] else "")
        )
    return lines
