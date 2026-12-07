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


def _utc_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run_cmd(cmd, timeout_secs, env=None):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_secs, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(cmd, 1, "", str(exc))


def _pending_manual_bots(bots, automations, chat_hits, effective):
    """Map bot_name -> list of reasons/chats needing manual Orca UI switch."""
    pending = {}
    bots_by_id = {b.get("id"): b for b in bots if b.get("id")}
    bots_by_name = {b.get("name"): b for b in bots if b.get("name")}

    for bot in bots:
        name = bot.get("name") or bot.get("id") or ""
        if not name:
            continue
        agent = (bot.get("agent") or bot.get("agentId") or "").lower()
        model = bot.get("model") or ""
        if agent == "claude" or (model and yw_models.is_third_party({"agent": agent, "model": model}, effective)):
            pending.setdefault(name, []).append(f"Home Chat default ({agent})")

    for item in automations:
        bot_cfg = item.get("bot")
        if not item.get("enabled", True) or not isinstance(bot_cfg, dict) or (bot_cfg.get("runsIn") or "chat") == "new":
            continue
        bot_obj = bots_by_id.get(bot_cfg.get("botId") or "") or {}
        bot_name = bot_obj.get("name") or bot_cfg.get("botId") or ""
        if not bot_name or yw_models.pinned_automation_spec(effective, item.get("name") or "") is not None:
            continue
        aid = (item.get("agentId") or item.get("agent") or "").lower()
        setup = bot_cfg.get("agentSetup") if isinstance(bot_cfg.get("agentSetup"), dict) else {}
        launch = setup.get("launch") if isinstance(setup.get("launch"), dict) else {}
        setup_spec = {"agent": setup.get("agent") or aid, "model": launch.get("model") or ""}
        if bot_name in pending or aid == "claude" or yw_models.is_third_party(setup_spec, effective):
            pending.setdefault(bot_name, []).append(f"runsIn=chat automation {(item.get('name') or item.get('id') or 'automation')!r}")

    for hit in chat_hits:
        bname = hit.get("bot") or ""
        if bname and bname not in pending:
            b_agent = ((bots_by_name.get(bname) or {}).get("agent") or hit.get("agent") or "").lower()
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


def _alert_copy(pending, has_failures):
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


def _format_alert_comment(pending, effective, stops, chat_hits, fo_ok, fo_rc, fo_err, failed_terminals):
    lines = [f"Quota watchdog triggered ({len(stops)} terminal stop(s), {len(chat_hits)} exhausted bot chat(s))."]
    if fo_ok and not failed_terminals:
        lines.append("Automated failover flipped `yw-models` roles and `runsIn=new` automations.")
    if not fo_ok:
        lines.append(f"WARNING: yw-models failover all failed (exit {fo_rc}: {fo_err}); roles and `runsIn=new` automations may remain on Claude.")
    for path, role, trc, detail in failed_terminals:
        lines.append(f"WARNING: terminal failover failed for {path} ({role}, exit {trc}: {detail}).")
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
    for opt in ("--timeout", "--chat-limit"):
        p.add_argument(opt, type=int, default=0)
    p.add_argument("--force", action="store_true")
    return p.parse_args(argv)


def main(argv):
    args = parse_args(argv)
    bot_home = args.bot_home or os.environ.get("BOT_HOME") or ""
    if not bot_home:
        print("quota_watchdog_failover: BOT_HOME is not set", file=sys.stderr)
        return 1
    timeout_secs = args.timeout or int(os.environ.get("WATCHDOG_CALL_SECS") or os.environ.get("LOOP_CALL_SECS") or "30")
    chat_limit = args.chat_limit or int(os.environ.get("WATCHDOG_CHAT_LIMIT") or "20")
    state_path = quota_watchdog.resolve_state_path(bot_home=bot_home)
    state = quota_watchdog.load_state(state_path, strict=False)
    owed = quota_watchdog.owed_alert_of(state)

    effective = yw_models.load_effective()
    stops = patrol_quota.scan(quota_watchdog.read_worktrees(timeout_secs), timeout_secs)
    bots = quota_watchdog.read_bots(timeout_secs)
    chat_hits = quota_watchdog.scan_bot_chats(
        bots, effective, timeout_secs, chat_limit=chat_limit, handled_chats=state.get("handled_chats"),
    )
    if not stops and not chat_hits and not owed and not args.force:
        print("HEALTHY: nothing to fail over")
        return 0

    rc, fo_ok, now = 0, True, _utc_iso()
    if stops or chat_hits or args.force:
        fo_proc = _run_cmd([sys.executable, "-I", os.path.join(TOOLS, "yw_models.py"), "failover", "all"], max(timeout_secs, 60))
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
            proc = _run_cmd([sys.executable, "-I", os.path.join(HERE, "failover.py"), "--worktree", path, "--role", role], max(timeout_secs, 120), env=child_env)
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

        pending = _pending_manual_bots(bots, automations, chat_hits, effective)
        pending_bots = sorted(pending)
        state["last_hit_at"] = now
        state["last_failover"] = {"terminals": term_results, "bot_chats": len(chat_hits), "failover_all_ok": fo_ok}
        has_failures = (not fo_ok) or bool(failed_terminals)
        comment = _format_alert_comment(pending, effective, stops, chat_hits, fo_ok, fo_proc.returncode, fo_err, failed_terminals)
        if owed:
            extra_warns = [ln for ln in owed["comment"].splitlines() if ln.startswith("WARNING:") and ln not in comment]
            if extra_warns:
                comment = "\n".join(extra_warns) + "\n" + comment
            has_failures = has_failures or bool(owed.get("has_failures"))
            pending_bots = sorted(set(pending_bots) | set(owed.get("pending_bots") or []))
        title, ask, options = _alert_copy(pending_bots, has_failures)
    else:
        pending_bots = sorted(owed.get("pending_bots") or [])
        has_failures = bool(owed.get("has_failures"))
        default_copy = _alert_copy(pending_bots, has_failures)
        title = owed.get("title") or default_copy[0]
        comment = owed["comment"]
        ask = owed.get("ask") or default_copy[1]
        options = tuple(owed.get("options") or default_copy[2])

    alert_item, alerted_bots = state.get("alert_item"), list(state.get("alerted_bots") or [])
    if alert_item and _item_is_closed(alert_item, timeout_secs):
        alert_item, alerted_bots = None, []

    if pending_bots or has_failures:
        if alert_item and set(pending_bots) <= set(alerted_bots) and not has_failures:
            state.pop("owed_alert", None)
            if fo_ok and chat_hits:
                quota_watchdog.record_handled_chats(state, chat_hits)
            print(f"ALERT_DEDUPED item #{alert_item} bots={','.join(pending_bots)}")
        else:
            owed_payload = {
                "title": title, "comment": comment, "ask": ask,
                "options": list(options), "pending_bots": pending_bots, "has_failures": has_failures,
            }
            if not alert_item:
                add_cmd = ["orca", "bot", "item", "add", "--title", title, "--description", comment, "--status", "in-progress", "--json"]
                if args.for_bot:
                    add_cmd += ["--for", f"bot:{args.for_bot}"]
                add_proc = _run_cmd(add_cmd, timeout_secs)
                if add_proc.returncode != 0:
                    print(f"Warning: orca bot item add failed: {(add_proc.stderr or add_proc.stdout).strip()}", file=sys.stderr)
                    state["owed_alert"] = owed_payload
                    quota_watchdog.save_state(state_path, state)
                    return 1
                alert_item = _extract_item_number(add_proc.stdout)
                state["alert_item"] = alert_item
            try:
                _set_needs_you(alert_item, comment, ask, options, timeout_secs)
            except RuntimeError as exc:
                print(f"Warning: {exc}", file=sys.stderr)
                state["alert_item"] = alert_item
                state["owed_alert"] = owed_payload
                print(f"ALERT_FAILED item #{alert_item}")
                quota_watchdog.save_state(state_path, state)
                return 1
            state.pop("owed_alert", None)
            state["alert_item"] = alert_item
            state["alerted_bots"] = sorted(set(alerted_bots) | set(pending_bots))
            state["last_alert_at"] = now
            if fo_ok and chat_hits:
                quota_watchdog.record_handled_chats(state, chat_hits)
            print(f"ALERT_SENT item #{alert_item} bots={','.join(pending_bots) or 'none'}")
    else:
        state.pop("owed_alert", None)
        state["alert_item"] = None
        state["alerted_bots"] = []
        if fo_ok and chat_hits:
            quota_watchdog.record_handled_chats(state, chat_hits)
        print("ALERT_NONE")

    quota_watchdog.save_state(state_path, state)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
