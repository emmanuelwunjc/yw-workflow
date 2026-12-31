#!/usr/bin/env python3
"""Quota watchdog failover action helper.

On a quota hit:
  1. Runs `yw-models failover all` to flip all roles and `runsIn=new` automations
     (skipping pinned "Quota watchdog") to the failover preset.
  2. Runs `orca/loop/failover.py --worktree <path> --role <worker|reviewer>` for every
     stopped worker and reviewer terminal.
  3. Emits ONE deduped `Needs you` alert (state in `$BOT_HOME/logs/quota-watchdog-state.json`)
     listing any Claude bot Home Chats (`runsIn=chat` / bot defaults) needing manual UI switch.

Python 3.9 stdlib only.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
TOOLS = os.environ.get("FAILOVER_TOOLS") or os.path.join(REPO_ROOT, "tools")
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import patrol_quota  # noqa: E402
import quota_watchdog  # noqa: E402
import yw_models  # noqa: E402

ASK_SH = os.path.join(REPO_ROOT, "skills", "needs-you", "ask.sh")
AGENT_CANNOT = "orca bot has no edit CLI; Home Chat settings require the Orca UI"
MAX_OWED_ALERTS = 50  # queued alerts kept while item writes fail


def _utc_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run_cmd(cmd, timeout_secs, env=None):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_secs, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(cmd, 1, "", str(exc))


def _pending_manual_bots(bots, automations, chat_hits, effective, quota_scope=None):
    """Map bot_name -> list of reasons/chats needing manual Orca UI switch."""
    pending = {}
    bots_by_id = {b.get("id"): b for b in bots if b.get("id")}
    bots_by_name = {b.get("name"): b for b in bots if b.get("name")}
    include_anthropic = quota_scope != "third-party"

    for bot in bots:
        if bot.get("server"):
            continue
        name = bot.get("name") or bot.get("id") or ""
        if not name:
            continue
        agent = (bot.get("agent") or bot.get("agentId") or "").lower()
        model = bot.get("model") or ""
        if (include_anthropic and agent == "claude") or (model and yw_models.is_third_party({"agent": agent, "model": model}, effective)):
            pending.setdefault(name, []).append(f"Home Chat default ({agent})")

    for item in automations:
        bot_cfg = item.get("bot")
        if not item.get("enabled", True) or not isinstance(bot_cfg, dict) or (bot_cfg.get("runsIn") or "chat") == "new":
            continue
        bot_obj = bots_by_id.get(bot_cfg.get("botId") or "") or {}
        if bot_obj.get("server"):
            continue
        bot_name = bot_obj.get("name") or bot_cfg.get("botId") or ""
        if not bot_name or yw_models.pinned_automation_spec(effective, item.get("name") or "") is not None:
            continue
        aid = (item.get("agentId") or item.get("agent") or "").lower()
        setup = bot_cfg.get("agentSetup") if isinstance(bot_cfg.get("agentSetup"), dict) else {}
        launch = setup.get("launch") if isinstance(setup.get("launch"), dict) else {}
        setup_spec = {"agent": setup.get("agent") or aid, "model": launch.get("model") or ""}
        if bot_name in pending or (include_anthropic and aid == "claude") or yw_models.is_third_party(setup_spec, effective):
            pending.setdefault(bot_name, []).append(f"runsIn=chat automation {(item.get('name') or item.get('id') or 'automation')!r}")

    for hit in chat_hits:
        bname = hit.get("bot") or ""
        if bname and bname not in pending:
            bot_obj = bots_by_name.get(bname) or {}
            if bot_obj.get("server"):
                continue
            b_agent = (bot_obj.get("agent") or hit.get("agent") or "").lower()
            if hit.get("quota") == "third-party" and b_agent == "claude":
                continue
            pending.setdefault(bname, []).append(f"exhausted chat ({b_agent})")
    return pending


def _item_is_closed(number, timeout_secs):
    if not number:
        return True
    proc = _run_cmd(["orca", "bot", "item", "show", str(number), "--json"], timeout_secs)
    if proc.returncode != 0:
        return False
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        return False
    item = ((data.get("result") or {}).get("item") if isinstance(data.get("result"), dict) else None) or {}
    return (item.get("status") or "").lower() in ("done", "canceled")


def _extract_item_number(stdout):
    data = json.loads(stdout)
    if data.get("ok") is False:
        raise RuntimeError(str(data.get("error") or "ok=false"))
    res = data.get("result") or {}
    if isinstance(res.get("item"), dict) and res["item"].get("number") is not None:
        return int(res["item"]["number"])
    if res.get("number") is not None:
        return int(res["number"])
    raise RuntimeError("orca bot item add response missing item number")


def _alert_copy(pending, has_failures, quota_scope=None):
    if pending and has_failures:
        return (
            "Quota watchdog: failover failed and Claude bot Home Chats need switch",
            "Resolve the failed failover and switch listed Claude bot Home Chats in Orca?",
            ("Resolved and switched", "Retry failover"),
        )
    if pending:
        return (
            "Quota watchdog: switch Claude bot Home Chats to Antigravity Gemini",
            "Switch listed Claude bot Home Chats to Antigravity Gemini in Orca bot settings?",
            ("Switched in Orca UI", "Keep on Claude"),
        )
    if quota_scope == "agy" and not has_failures:
        return (
            "Quota watchdog: agy quota exhausted, workers failed over to Claude",
            "Acknowledge agy quota failover to Claude?",
            ("Acknowledged", "Reset to Antigravity"),
        )
    return (
        "Quota watchdog: automated failover failed",
        "Check the failed quota failover above and recover the listed target?",
        ("Recovered", "Retry failover"),
    )


def _set_needs_you(item_num, comment, ask, options, timeout_secs):
    args = [
        str(item_num), "--status", "needs-you", "--comment", comment, "--ask", ask,
        "--option", options[0], "--option", options[1], "--recommended", "1",
    ]
    cmd = ["bash", ASK_SH] + args + ["--agent-cannot", AGENT_CANNOT] if os.path.isfile(ASK_SH) else ["orca", "bot", "item", "set"] + args + ["--json"]
    proc = _run_cmd(cmd, timeout_secs)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"failed to set Needs you on item #{item_num}: {detail[-200:]}")


def _code_span(text):
    clean = str(text).replace("\r", " ").replace("\n", " ").replace("`", "'").strip()
    return f"`{clean}`" if clean else "``"


def _sanitize_queued_comment(comment):
    """Replace unquoted question marks in legacy queued comments so atomicity checks pass on flush."""
    if "?" not in comment and "\uff1f" not in comment:
        return comment
    parts = re.split(r"(`[^`]*`|https?://\S+)", comment)
    for idx in range(0, len(parts), 2):
        parts[idx] = parts[idx].replace("?", ".").replace("\uff1f", "\u3002")
    return "".join(parts)


def _format_alert_comment(pending, effective, stops, chat_hits, fo_ok, fo_rc, fo_err, failed_terminals, quota_scope=None):
    lines = [f"Quota watchdog triggered ({len(stops)} terminal stop(s), {len(chat_hits)} exhausted bot chat(s))."]
    if fo_ok and not failed_terminals:
        if quota_scope == "third-party":
            lines.append("Automated failover flipped agy-Claude `yw-models` roles and `runsIn=new` automations.")
        elif quota_scope == "agy":
            lines.append("Automated failover flipped Antigravity (`agy` quota) `yw-models` roles and `runsIn=new` automations to Claude.")
        else:
            lines.append("Automated failover flipped `yw-models` roles and `runsIn=new` automations.")
    if not fo_ok:
        cmd_label = f"yw-models failover all --quota {quota_scope}" if quota_scope in ("third-party", "agy", "anthropic") else "yw-models failover all"
        lines.append(f"WARNING: {cmd_label} failed (exit {fo_rc}: {_code_span(fo_err)}); roles and `runsIn=new` automations may remain on Claude.")
    for path, role, trc, detail in failed_terminals:
        lines.append(f"WARNING: terminal failover failed for {path} ({role}, exit {trc}: {_code_span(detail)}).")
    if pending:
        lines.append("Switch these bots in Orca -> Bots -> <bot> -> Settings:")
        for bot_name in sorted(pending):
            target = yw_models.format_short(yw_models.bot_spec(effective, bot_name))
            lines.append(f"- {bot_name}: {target} ({', '.join(dict.fromkeys(pending[bot_name]))})")
    return "\n".join(lines)


def parse_args(argv):
    p = argparse.ArgumentParser(description="Run Quota watchdog failover and emit deduped Needs you alert.")
    for opt in ("--bot-home", "--for-bot"):
        p.add_argument(opt, default="")
    for opt in ("--timeout", "--chat-limit", "--recency-mins"):
        p.add_argument(opt, type=int, default=0)
    p.add_argument("--force", action="store_true")
    return p.parse_args(argv)


def _handled_and_queued_chats(state, queue):
    """Merge handled_chats with chat_hits already queued from a succeeded failover."""
    tmp = {"handled_chats": dict(state.get("handled_chats") or {})}
    for entry in queue:
        if entry.get("failover_ok", True) and entry.get("chat_hits"):
            quota_watchdog.record_handled_chats(tmp, entry["chat_hits"])
    return tmp["handled_chats"]


def _limit_owed_alerts(queue):
    """Remove the oldest entries over the limit. Keep each chat alert and the newest entry."""
    excess = max(0, len(queue) - MAX_OWED_ALERTS)
    drop = [i for i, entry in enumerate(queue[:-1]) if not entry.get("chat_hits")][:excess]
    for i in drop:
        print(f"OWED_ALERT_REMOVED text={json.dumps(queue[i]['comment'], ensure_ascii=False)}")
    if drop:
        print(f"OWED_ALERTS_TRIMMED removed={len(drop)}")
    kept = [entry for i, entry in enumerate(queue) if i not in drop]
    if len(kept) > MAX_OWED_ALERTS:
        print(f"OWED_ALERTS_OVER_LIMIT length={len(kept)} limit={MAX_OWED_ALERTS}")
    return kept


def _flush_owed_alerts(state, queue, state_path, for_bot, timeout_secs, now):
    """Write queued alerts oldest-first, removing only entries written. Return True on full flush."""
    alert_item, alerted_bots = state.get("alert_item"), list(state.get("alerted_bots") or [])
    if alert_item and _item_is_closed(alert_item, timeout_secs):
        alert_item, alerted_bots = None, []
    state["alert_item"], state["alerted_bots"] = alert_item, alerted_bots

    for idx, entry in enumerate(queue):
        pending_bots = sorted(entry.get("pending_bots") or [])
        has_failures = bool(entry.get("has_failures"))
        chat_hits = list(entry.get("chat_hits") or [])
        fo_ok = bool(entry.get("failover_ok", True))

        if alert_item and set(pending_bots) <= set(alerted_bots) and not has_failures:
            if fo_ok and chat_hits:
                quota_watchdog.record_handled_chats(state, chat_hits)
            print(f"ALERT_DEDUPED item #{alert_item} bots={','.join(pending_bots)}")
            continue

        default_copy = _alert_copy(pending_bots, has_failures, quota_scope=entry.get("quota_scope"))
        title = entry.get("title") or default_copy[0]
        comment = _sanitize_queued_comment(entry["comment"])
        ask = entry.get("ask") or default_copy[1]
        options = tuple(entry.get("options") or default_copy[2])

        if not alert_item:
            add_cmd = ["orca", "bot", "item", "add", "--title", title, "--description", comment, "--status", "in-progress", "--json"]
            if for_bot:
                add_cmd += ["--for", f"bot:{for_bot}"]
            add_proc = _run_cmd(add_cmd, timeout_secs)
            if add_proc.returncode != 0:
                print(f"Warning: orca bot item add failed: {(add_proc.stderr or add_proc.stdout).strip()}", file=sys.stderr)
                state["owed_alerts"] = _limit_owed_alerts(queue[idx:])
                quota_watchdog.save_state(state_path, state)
                return False
            alert_item = _extract_item_number(add_proc.stdout)
            state["alert_item"] = alert_item

        try:
            _set_needs_you(alert_item, comment, ask, options, timeout_secs)
        except RuntimeError as exc:
            print(f"Warning: {exc}", file=sys.stderr)
            state["owed_alerts"] = _limit_owed_alerts(queue[idx:])
            print(f"ALERT_FAILED item #{alert_item}")
            quota_watchdog.save_state(state_path, state)
            return False

        alerted_bots = sorted(set(alerted_bots) | set(pending_bots))
        state["alert_item"] = alert_item
        state["alerted_bots"] = alerted_bots
        state["last_alert_at"] = now
        if fo_ok and chat_hits:
            quota_watchdog.record_handled_chats(state, chat_hits)
        print(f"ALERT_SENT item #{alert_item} bots={','.join(pending_bots) or 'none'}")

    state.pop("owed_alerts", None)
    return True


def main(argv):
    args = parse_args(argv)
    bot_home = args.bot_home or os.environ.get("BOT_HOME") or ""
    if not bot_home:
        print("quota_watchdog_failover: BOT_HOME is not set", file=sys.stderr)
        return 1
    timeout_secs = args.timeout or int(os.environ.get("WATCHDOG_CALL_SECS") or os.environ.get("LOOP_CALL_SECS") or "30")
    chat_limit = args.chat_limit or int(os.environ.get("WATCHDOG_CHAT_LIMIT") or "20")
    recency_mins = args.recency_mins or int(os.environ.get("WATCHDOG_RECENCY_MINS") or str(quota_watchdog.CHAT_RECENCY_MINS))
    if recency_mins <= 0:
        print(f"quota_watchdog_failover: recency window must be positive, got {recency_mins}", file=sys.stderr)
        return 1
    state_path = quota_watchdog.resolve_state_path(bot_home=bot_home)
    state = quota_watchdog.load_state(state_path, strict=False)
    queue = quota_watchdog.owed_alerts_of(state)
    state.pop("owed_alert", None)

    effective = yw_models.load_effective()
    stops = patrol_quota.scan(quota_watchdog.read_worktrees(timeout_secs), timeout_secs)
    bots = quota_watchdog.read_bots(timeout_secs)
    chat_hits = quota_watchdog.scan_bot_chats(
        bots, effective, timeout_secs, chat_limit=chat_limit,
        handled_chats=_handled_and_queued_chats(state, queue),
        recency_mins=recency_mins,
    )
    if not stops and not chat_hits and not queue and not args.force:
        print("HEALTHY: nothing to fail over")
        return 0

    rc, fo_ok, now = 0, True, _utc_iso()
    if stops or chat_hits or args.force:
        quotas = {s.get("quota") for s in stops if s.get("quota")} | {c.get("quota") for c in chat_hits if c.get("quota")}
        quota_scope = next(iter(quotas)) if len(quotas) == 1 and quotas <= {"third-party", "anthropic", "agy"} else None
        fo_cmd = [sys.executable, "-I", os.path.join(TOOLS, "yw_models.py"), "failover", "all"]
        if quota_scope:
            fo_cmd += ["--quota", quota_scope]
        fo_proc = _run_cmd(fo_cmd, max(timeout_secs, 60))
        if fo_proc.stdout.strip():
            print(fo_proc.stdout.strip())
        fo_ok, fo_err = fo_proc.returncode == 0, ""
        if not fo_ok:
            rc = 1
            err_lines = (fo_proc.stderr or fo_proc.stdout).strip().splitlines()
            fo_err = (err_lines[-1] if err_lines else f"exit {fo_proc.returncode}")[:160]
            print(f"Warning: yw-models failover all exited {fo_proc.returncode}: {fo_err}", file=sys.stderr)
        effective = yw_models.load_effective()

        child_env = dict(os.environ, BOT_HOME=bot_home)
        term_results, failed_terminals = [], []
        for stop in stops:
            role, path = ("reviewer" if stop.get("review") else "worker"), stop.get("path") or ""
            term_cmd = [sys.executable, "-I", os.path.join(HERE, "failover.py"), "--worktree", path, "--role", role]
            if quota_scope:
                term_cmd += ["--quota", quota_scope]
            proc = _run_cmd(term_cmd, max(timeout_secs, 120), env=child_env)
            detail = ((proc.stdout or proc.stderr).strip().splitlines() or [""])[-1][:160]
            term_results.append({"path": path, "role": role, "rc": proc.returncode, "detail": detail})
            print(f"TERMINAL_FAILOVER path={path} role={role} rc={proc.returncode} {detail[:120]}")
            if proc.returncode != 0:
                rc = 1
                failed_terminals.append((path, role, proc.returncode, detail or f"exit {proc.returncode}"))

        try:
            automations = quota_watchdog.read_automations(timeout_secs)
        except quota_watchdog.PrecheckError as exc:
            print(f"Warning: {exc}", file=sys.stderr)
            automations = []

        pending = _pending_manual_bots(bots, automations, chat_hits, effective, quota_scope=quota_scope)
        pending_bots = sorted(pending)
        state["last_hit_at"] = now
        state["last_failover"] = {"terminals": term_results, "bot_chats": len(chat_hits), "failover_all_ok": fo_ok}
        has_failures = (not fo_ok) or bool(failed_terminals)
        if pending_bots or has_failures or quota_scope == "agy":
            comment = _format_alert_comment(pending, effective, stops, chat_hits, fo_ok, fo_proc.returncode, fo_err, failed_terminals, quota_scope=quota_scope)
            title, ask, options = _alert_copy(pending_bots, has_failures, quota_scope=quota_scope)
            queue.append({
                "title": title, "comment": comment, "ask": ask,
                "options": list(options), "pending_bots": pending_bots, "has_failures": has_failures,
                "quota_scope": quota_scope, "chat_hits": chat_hits, "failover_ok": fo_ok,
            })
        elif fo_ok and chat_hits:
            quota_watchdog.record_handled_chats(state, chat_hits)

    if queue:
        if not _flush_owed_alerts(state, queue, state_path, args.for_bot, timeout_secs, now):
            return 1
    else:
        state.pop("owed_alerts", None)
        state["alert_item"] = None
        state["alerted_bots"] = []
        print("ALERT_NONE")

    quota_watchdog.save_state(state_path, state)
    return rc


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    sys.exit(main(sys.argv[1:]))
