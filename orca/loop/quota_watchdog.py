#!/usr/bin/env python3
"""Read-only Quota watchdog precheck for terminal worktrees and Claude-backed bot chats.

Exits 1 with HEALTHY when no quota exhaustion is detected (zero LLM tokens).
Exits 0 with hit lines on terminal or bot-chat quota banners, or PRECHECK ERROR on
subprocess, timeout, truncation, or JSON parse failures. Python 3.9 stdlib only.
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.environ.get("FAILOVER_TOOLS") or os.path.join(HERE, "..", "..", "tools")
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import patrol_quota  # noqa: E402
import yw_models  # noqa: E402


class PrecheckError(Exception):
    """Raised when an Orca inspection command fails or returns invalid data."""


def run_json(cmd, timeout_secs, check_orca=True):
    """Run cmd with timeout and return parsed JSON, raising PrecheckError on error."""
    label = " ".join(cmd[:3])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_secs)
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
    """Return non-archived worktrees from `orca worktree ps --agent-wait`."""
    ps = run_json(
        ["orca", "worktree", "ps", "--agent-wait", "--json", "--limit", "100000"],
        timeout_secs,
    ).get("result")
    if not isinstance(ps, dict) or not isinstance(ps.get("worktrees"), list):
        raise PrecheckError("orca worktree ps missing result.worktrees")
    raw = ps["worktrees"]
    if ps.get("truncated") and len(raw) < ps.get("totalCount", float("inf")):
        raise PrecheckError("orca worktree ps output is truncated")
    return [w for w in raw if isinstance(w, dict) and not w.get("isArchived")]


def read_bots(timeout_secs):
    """Return reachable bot dicts from `orca bot list --json`."""
    res = run_json(["orca", "bot", "list", "--json"], timeout_secs).get("result")
    if not isinstance(res, dict) or not isinstance(res.get("bots"), list):
        raise PrecheckError("orca bot list missing result.bots")
    return [b for b in res["bots"] if isinstance(b, dict)]


def read_automations(timeout_secs):
    """Return automation dicts from `orca automations list --json`."""
    res = run_json(["orca", "automations", "list", "--json"], timeout_secs).get("result")
    if not isinstance(res, dict) or not isinstance(res.get("automations"), list):
        raise PrecheckError("orca automations list missing result.automations")
    return [a for a in res["automations"] if isinstance(a, dict)]


def is_claude_backed_bot(bot, effective):
    """True when bot runs native Claude or Antigravity third-party Claude."""
    agent = (bot.get("agent") or bot.get("agentId") or "").lower()
    if agent == "claude":
        return True
    model = bot.get("model") or ""
    if model and yw_models.is_third_party({"agent": agent, "model": model}, effective):
        return True
    if agent == "antigravity":
        spec = yw_models.bot_spec(effective, bot.get("name") or "")
        if spec.get("agent") == "antigravity" and yw_models.is_third_party(spec, effective):
            return True
    return False


def select_recent_chats(chats, chat_limit):
    """Return newest non-closed chats up to chat_limit, always keeping active Home Chat."""
    open_chats = [c for c in chats if isinstance(c, dict) and not c.get("closed")]
    has_ts = any(isinstance(c.get("lastActivityAt"), (int, float)) for c in open_chats)
    if has_ts:
        indexed = sorted(
            enumerate(open_chats),
            key=lambda pair: (float(pair[1].get("lastActivityAt") or 0), -pair[0]),
            reverse=True,
        )
        ordered = [c for _, c in indexed]
    else:
        ordered = open_chats
    picked = ordered[:chat_limit]
    seen_ids = {c.get("id") for c in picked if c.get("id")}
    for c in ordered[chat_limit:]:
        if c.get("home") and c.get("id") not in seen_ids:
            picked.append(c)
            seen_ids.add(c.get("id"))
    return picked


def _bot_chat_quota(chat, bot_agent):
    """Detect Anthropic or Antigravity third-party quota banner in bot chat output."""
    parts = [chat.get(k) for k in ("lastSaid", "lastError", "error") if chat.get(k)]
    if not parts:
        return None
    lines = patrol_quota.tail_lines(parts)
    if not lines:
        return None
    if bot_agent == "claude" and patrol_quota.is_banner(lines, patrol_quota.BANNER_RE):
        return "anthropic"
    if patrol_quota.is_banner(lines, patrol_quota.AGY_THIRD_PARTY_BANNER_RE):
        return "third-party"
    return None


def scan_bot_chats(bots, effective, timeout_secs, chat_limit=20):
    """Inspect recent chats of Claude-backed bots for quota banners."""
    hits = []
    for bot in bots:
        if not is_claude_backed_bot(bot, effective):
            continue
        bot_name = bot.get("name") or bot.get("id") or ""
        if not bot_name:
            continue
        bot_agent = (bot.get("agent") or bot.get("agentId") or "").lower() or "claude"
        res = run_json(["orca", "bot", "chats", "--bot", bot_name, "--json"], timeout_secs).get("result")
        if not isinstance(res, dict) or not isinstance(res.get("chats"), list):
            raise PrecheckError(f"orca bot chats for {bot_name} missing result.chats")
        for chat in select_recent_chats(res["chats"], chat_limit):
            quota = _bot_chat_quota(chat, bot_agent)
            if quota:
                hits.append({
                    "bot": bot_name,
                    "agent": bot_agent,
                    "chat": chat.get("id") or "",
                    "home": bool(chat.get("home")),
                    "title": (chat.get("title") or "").strip(),
                    "quota": quota,
                })
    return hits


def format_hits(stops, chat_hits):
    """Format terminal and bot-chat quota hits as plain single-line records."""
    lines = []
    for s in stops:
        role = "reviewer" if s.get("review") else "worker"
        lines.append(
            f"QUOTA_TERMINAL role={role} branch={s.get('branch') or '-'} "
            f"path={s.get('path') or '-'} term={s.get('term') or '-'} "
            f"agent={s.get('agent') or '-'} quota={s.get('quota') or '-'}"
        )
    for c in chat_hits:
        title = f" title={c['title']!r}" if c.get("title") else ""
        home = "true" if c.get("home") else "false"
        lines.append(
            f"QUOTA_BOT_CHAT bot={c['bot']} chat={c['chat'] or '-'} home={home} "
            f"agent={c['agent']} quota={c['quota']}{title}"
        )
    return lines


def parse_args(argv):
    p = argparse.ArgumentParser(description="Read-only Quota watchdog precheck.")
    p.add_argument("--timeout", type=int, default=0)
    p.add_argument("--chat-limit", type=int, default=0)
    p.add_argument("--json", action="store_true")
    return p.parse_args(argv)


def main(argv):
    try:
        args = parse_args(argv)
    except SystemExit as exc:
        if exc.code != 0:
            print(f"PRECHECK ERROR: invalid arguments (exit {exc.code})")
        return 0
    try:
        timeout_secs = args.timeout or int(os.environ.get("WATCHDOG_CALL_SECS") or os.environ.get("LOOP_CALL_SECS") or "20")
        chat_limit = args.chat_limit or int(os.environ.get("WATCHDOG_CHAT_LIMIT") or "20")
        effective = yw_models.load_effective()
        worktrees = read_worktrees(timeout_secs)
        stops = patrol_quota.scan(worktrees, timeout_secs)
        bots = read_bots(timeout_secs)
        chat_hits = scan_bot_chats(bots, effective, timeout_secs, chat_limit=chat_limit)
    except PrecheckError as exc:
        print(f"PRECHECK ERROR: {exc}")
        return 0
    except Exception as exc:  # noqa: BLE001 - fail open on unexpected precheck error
        print(f"PRECHECK ERROR: {type(exc).__name__}: {exc}")
        return 0

    lines = format_hits(stops, chat_hits)
    if args.json:
        print(json.dumps({"healthy": not lines, "terminals": stops, "bot_chats": chat_hits}))
        return 1 if not lines else 0
    print("HEALTHY" if not lines else "\n".join(lines))
    return 1 if not lines else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
