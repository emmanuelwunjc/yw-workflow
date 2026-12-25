#!/usr/bin/env python3
"""Read-only Quota watchdog precheck for terminal worktrees and Claude-backed bot chats.

Exits 1 with HEALTHY when no unhandled quota exhaustion is detected (zero LLM tokens).
Exits 0 with hit lines on terminal or bot-chat quota banners, or PRECHECK ERROR on
subprocess, timeout, truncation, or JSON parse failures. Python 3.9 stdlib only.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time

CHAT_RECENCY_MINS = 60

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.environ.get("FAILOVER_TOOLS") or os.path.join(HERE, "..", "..", "tools")
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import patrol_quota  # noqa: E402
import yw_models  # noqa: E402


class PrecheckError(Exception):
    """Raised when an Orca inspection command fails or returns invalid data."""


def resolve_state_path(state_file="", bot_home=""):
    """Resolve quota-watchdog-state.json path from explicit args, BOT_HOME, or cwd."""
    if state_file:
        return state_file
    base = bot_home or os.environ.get("BOT_HOME") or ""
    if not base and os.path.isfile(os.path.join(os.getcwd(), "bot.json")):
        base = os.getcwd()
    return os.path.join(base, "logs", "quota-watchdog-state.json") if base else ""


def load_state(path, strict=False):
    """Load quota-watchdog-state.json; raise PrecheckError if strict and corrupt."""
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
        if strict:
            raise PrecheckError(f"invalid state JSON in {path}: expected object")
    except (OSError, ValueError) as exc:
        if strict:
            raise PrecheckError(f"cannot read state {path}: {exc}")
    return {}


def save_state(path, state):
    """Atomically write quota-watchdog-state.json."""
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".quota-watchdog.", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def chat_sig(chat):
    """Short fingerprint of chat error/output fields for activity-less fixtures."""
    raw = "\n".join(str(chat.get(k) or "") for k in ("lastSaid", "lastError", "error"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def is_handled_chat(hit, handled_chats):
    """True when chat hit matches an already-handled chat id + lastActivityAt."""
    cid = hit.get("chat") or ""
    entry = handled_chats.get(cid) if (isinstance(handled_chats, dict) and cid) else None
    if entry is None:
        return False
    ts = hit.get("lastActivityAt")
    old_ts = entry.get("lastActivityAt") if isinstance(entry, dict) else entry
    if isinstance(ts, (int, float)) and isinstance(old_ts, (int, float)):
        return float(ts) <= float(old_ts)
    if isinstance(entry, dict) and ts is None and old_ts is None:
        return bool(entry.get("sig")) and entry.get("sig") == hit.get("sig")
    return False


def record_handled_chats(state, chat_hits):
    """Record handled bot chat hits (id + lastActivityAt) in state."""
    handled = dict(state.get("handled_chats") or {})
    for hit in chat_hits:
        cid = hit.get("chat") or ""
        if cid:
            handled[cid] = {
                "bot": hit.get("bot") or "",
                "lastActivityAt": hit.get("lastActivityAt"),
                "sig": hit.get("sig") or "",
            }
    if len(handled) > 200:
        handled = {k: handled[k] for k in list(handled.keys())[-200:]}
    state["handled_chats"] = handled


def _extract_orca_error(data):
    """Return error.message (or string error) from a parsed JSON dict, or None."""
    if not isinstance(data, dict):
        return None
    err = data.get("error")
    if isinstance(err, dict):
        msg = err.get("message")
        return str(msg).strip() if msg and str(msg).strip() else None
    return str(err).strip() if err and str(err).strip() else None


def _json_error_message(text):
    """Parse JSON text and return error.message (or string error), or None."""
    raw = (text or "").strip()
    if not raw:
        return None
    try:
        return _extract_orca_error(json.loads(raw))
    except ValueError:
        return None


def run_json(cmd, timeout_secs, check_orca=True):
    """Run cmd with timeout and return parsed JSON, raising PrecheckError on error."""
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
        msg = _json_error_message(proc.stdout) or _json_error_message(proc.stderr)
        if not msg:
            detail = (proc.stderr or proc.stdout).strip().splitlines()
            msg = detail[-1] if detail else f"exit {proc.returncode}"
        raise PrecheckError(f"{label} failed: {msg[:200]}")
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        raise PrecheckError(f"{label} returned invalid JSON: {exc}")
    if check_orca and isinstance(data, dict) and data.get("ok") is False:
        msg = _extract_orca_error(data) or "ok=false"
        raise PrecheckError(f"{label} error: {msg[:200]}")
    return data


def read_worktrees(timeout_secs):
    """Return non-archived worktrees from `orca worktree ps --agent-wait`."""
    ps = run_json(["orca", "worktree", "ps", "--agent-wait", "--json", "--limit", "100000"], timeout_secs).get("result")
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
        return spec.get("agent") == "antigravity" and yw_models.is_third_party(spec, effective)
    return False


def select_recent_chats(chats, chat_limit):
    """Return newest non-closed chats up to chat_limit, always keeping active Home Chat."""
    open_chats = [c for c in chats if isinstance(c, dict) and not c.get("closed")]
    if any(isinstance(c.get("lastActivityAt"), (int, float)) for c in open_chats):
        ordered = [c for _, c in sorted(
            enumerate(open_chats),
            key=lambda p: (float(p[1].get("lastActivityAt") or 0), -p[0]),
            reverse=True,
        )]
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
    lines = patrol_quota.tail_lines(parts) if parts else []
    if not lines:
        return None
    if bot_agent == "claude" and patrol_quota.is_banner(lines, patrol_quota.BANNER_RE):
        return "anthropic"
    if patrol_quota.is_banner(lines, patrol_quota.AGY_THIRD_PARTY_BANNER_RE):
        return "third-party"
    return None


def parse_ts(val):
    """Parse epoch seconds/ms or ISO-8601 string into UTC epoch seconds, or None."""
    if val is None or val == "" or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val) / 1000.0 if val > 1e11 else float(val)
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not s:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        num = float(s)
        return num / 1000.0 if num > 1e11 else num
    try:
        s = re.sub(
            r"\.(\d+)",
            lambda m: "." + (m.group(1) + "000000")[:6],
            s.replace("Z", "+00:00").replace(" ", "T"),
            count=1,
        )
        dt = datetime.datetime.fromisoformat(s)
        return (dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)).timestamp()
    except ValueError:
        return None


def is_recent_chat(chat, now_ts, recency_mins=CHAT_RECENCY_MINS):
    """True when chat has a valid lastActivityAt within recency_mins of now_ts."""
    if recency_mins <= 0:
        return False
    ts = parse_ts(chat.get("lastActivityAt"))
    if ts is None:
        return False
    return (now_ts - ts) <= recency_mins * 60


def scan_bot_chats(bots, effective, timeout_secs, chat_limit=20, handled_chats=None, recency_mins=CHAT_RECENCY_MINS, now_ts=None):
    """Inspect recent chats of local Claude-backed bots for unhandled quota banners."""
    now = time.time() if now_ts is None else now_ts
    hits = []
    attempted = 0
    succeeded = 0
    last_err = None
    for bot in bots:
        if bot.get("server"):
            continue
        if not is_claude_backed_bot(bot, effective):
            continue
        bot_name = bot.get("name") or bot.get("id") or ""
        if not bot_name:
            continue
        attempted += 1
        bot_agent = (bot.get("agent") or bot.get("agentId") or "").lower() or "claude"
        try:
            res = run_json(["orca", "bot", "chats", "--bot", bot_name, "--json"], timeout_secs).get("result")
            if not isinstance(res, dict) or not isinstance(res.get("chats"), list):
                raise PrecheckError(f"orca bot chats for {bot_name} missing result.chats")
        except PrecheckError as exc:
            last_err = exc
            print(f"Warning: skipping bot {bot_name}: {exc}", file=sys.stderr)
            continue
        succeeded += 1
        for chat in select_recent_chats(res["chats"], chat_limit):
            if not is_recent_chat(chat, now, recency_mins):
                continue
            quota = _bot_chat_quota(chat, bot_agent)
            if quota:
                hit = {
                    "bot": bot_name, "agent": bot_agent, "chat": chat.get("id") or "",
                    "home": bool(chat.get("home")), "title": (chat.get("title") or "").strip(),
                    "quota": quota, "lastActivityAt": chat.get("lastActivityAt"), "sig": chat_sig(chat),
                }
                if not is_handled_chat(hit, handled_chats):
                    hits.append(hit)
    if attempted > 0 and succeeded == 0 and last_err is not None:
        raise last_err
    return hits


def owed_alerts_of(state):
    """Return persisted owed alert queue (oldest first) when valid and non-empty."""
    if not isinstance(state, dict):
        return []
    raw = state.get("owed_alerts")
    queue = [item for item in raw if isinstance(item, dict) and item.get("comment")] if isinstance(raw, list) else []
    legacy = state.get("owed_alert")
    if isinstance(legacy, dict) and legacy.get("comment"):
        queue = [legacy] + queue
    return queue


def format_hits(stops, chat_hits, owed_alerts=None):
    """Format terminal, bot-chat, and owed-alert hits as plain single-line records."""
    lines = [
        f"QUOTA_TERMINAL role={'reviewer' if s.get('review') else 'worker'} "
        f"branch={s.get('branch') or '-'} path={s.get('path') or '-'} "
        f"term={s.get('term') or '-'} agent={s.get('agent') or '-'} quota={s.get('quota') or '-'}"
        for s in stops
    ]
    for c in chat_hits:
        title = f" title={c['title']!r}" if c.get("title") else ""
        home = "true" if c.get("home") else "false"
        lines.append(f"QUOTA_BOT_CHAT bot={c['bot']} chat={c['chat'] or '-'} home={home} agent={c['agent']} quota={c['quota']}{title}")
    for owed in owed_alerts or []:
        lines.append(f"QUOTA_OWED_ALERT title={(owed.get('title') or 'Quota watchdog alert')!r}")
    return lines


def parse_args(argv):
    p = argparse.ArgumentParser(description="Read-only Quota watchdog precheck.")
    for opt in ("--bot-home", "--state-file"):
        p.add_argument(opt, default="")
    for opt in ("--timeout", "--chat-limit", "--recency-mins"):
        p.add_argument(opt, type=int, default=0)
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
        recency_mins = args.recency_mins or int(os.environ.get("WATCHDOG_RECENCY_MINS") or str(CHAT_RECENCY_MINS))
        if recency_mins <= 0:
            raise PrecheckError(f"recency window must be positive, got {recency_mins}")
        state = load_state(resolve_state_path(args.state_file, args.bot_home), strict=True)
        owed = owed_alerts_of(state)
        effective = yw_models.load_effective()
        stops = patrol_quota.scan(read_worktrees(timeout_secs), timeout_secs)
        chat_hits = scan_bot_chats(
            read_bots(timeout_secs), effective, timeout_secs,
            chat_limit=chat_limit, handled_chats=state.get("handled_chats"),
            recency_mins=recency_mins,
        )
    except PrecheckError as exc:
        print(f"PRECHECK ERROR: {exc}")
        return 0
    except Exception as exc:  # noqa: BLE001 - fail open on unexpected precheck error
        print(f"PRECHECK ERROR: {type(exc).__name__}: {exc}")
        return 0
    lines = format_hits(stops, chat_hits, owed_alerts=owed)
    if args.json:
        print(json.dumps({"healthy": not lines, "terminals": stops, "bot_chats": chat_hits, "owed_alerts": owed}))
        return 1 if not lines else 0
    print("HEALTHY" if not lines else "\n".join(lines))
    return 1 if not lines else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    sys.exit(main(sys.argv[1:]))
