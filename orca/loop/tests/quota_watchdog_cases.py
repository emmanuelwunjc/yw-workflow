#!/usr/bin/env python3
"""Quota watchdog state-machine matrix, run in one process. test-quota-watchdog.sh runs it.

Each @case gets a fresh quota_watchdog_harness.World, then calls the precheck (`w.precheck`)
or the failover helper (`w.helper`). This file holds detection and routing;
quota_watchdog_alert_cases.py holds the alert scenarios. Section numbers match the shell test,
which keeps the real subprocess runs of the same scripts. Offline. Python 3.9 stdlib only.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quota_watchdog_harness as h  # noqa: E402
import quota_watchdog_alert_cases  # noqa: E402,F401 - registers its cases

BROKEN_BOT = {"id": "b_broken", "name": "Broken Bot", "agent": "claude"}
PAIRED_BOT = {"id": "b_paired", "name": "Remote Host", "agent": "claude", "server": {"name": "Remote Host", "on": "Remote Host"}}
PAIRED_AUTOMATION = {"id": "a_paired", "name": "Paired Chat", "agentId": "claude", "enabled": True,
                     "bot": {"botId": "b_paired", "runsIn": "chat"}}
ANTHROPIC, THIRD_PARTY = h.ANTHROPIC, h.THIRD_PARTY
check, chat, hit_chat, stop_w1, stop_third_party = h.check, h.chat, h.hit_chat, h.stop_w1, h.stop_third_party


@h.case
def third_party_terminal(w):
    stop_third_party(w)
    rc, out, _ = w.precheck()
    check("antigravity third-party terminal banner exits 0",
          (rc, w.count("^QUOTA_TERMINAL .*agent=antigravity quota=third-party", out)), (0, 1))


@h.case
def exhausted_bot_chats(w):
    hit_chat(w)
    rc, out, _ = w.precheck()
    check("exhausted claude bot chat exits 0",
          (rc, w.count("^QUOTA_BOT_CHAT bot=Claude Bot chat=c_home .*quota=anthropic", out)), (0, 1))
    w.yw_config({"preset": "agy-claude"})
    w.chats["Claude Bot"] = [chat(w, "c_home", "All clear.")]
    w.chats["Gemini Bot"] = [chat(w, "g_run", "Third-party quota reached for claude-opus-5-5-high. Resets at 5pm.",
                                  home=False, title="Patrol")]
    rc, out, _ = w.precheck()
    check("agy-claude bot third-party chat banner exits 0",
          (rc, w.count("^QUOTA_BOT_CHAT bot=Gemini Bot chat=g_run .*quota=third-party", out)), (0, 1))


@h.case
def false_positives(w):
    limit = "You've hit your limit · resets 11pm"
    w.chats["Claude Bot"] = [
        chat(w, "c_closed", limit, ago_ms=7200000, home=False, title="Old Home", closed=True),
        chat(w, "c_asked", "Working on it.", home=False, title="Question", lastAsked=limit),
        chat(w, "c_quote", f"Checked log:\n> {limit}\nNothing broken.", title="Review"),
    ]
    check("closed/lastAsked/quoted bot chats stay HEALTHY", w.precheck()[:2], (1, "HEALTHY"))


@h.case
def fail_open(w):
    def error_lines(label, **env):
        rc, out, _ = w.precheck(**env)
        check(label, (rc, w.count("^PRECHECK ERROR:", out)), (0, 1))

    w.truncated, w.worktrees = 10, []
    error_lines("fail-open on truncated worktree ps")
    w.truncated = None
    error_lines("fail-open on bot list failure", BOT_LIST_FAIL="1")
    error_lines("fail-open on bot chats failure", BOT_CHATS_FAIL="1")


@h.case
def handled_idle_chat(w):
    hit_chat(w, cid="c_side", home=False, title="Side run")
    w.helper()
    w.yw_models("reset", "--no-automations")
    check("B3: precheck skips handled idle chat banner (HEALTHY exit 1)", w.precheck()[:2], (1, "HEALTHY"))
    rc, out, _ = w.helper()
    config = w.config()
    check("B3: helper skips handled idle chat banner and leaves claude preset untouched",
          (rc, w.count("^HEALTHY:", out), config["preset"], len(config.get("overrides") or {})),
          (0, 1, "claude", 0))
    hit_chat(w, cid="c_side", said="You've hit your limit · resets 1am (America/New_York)",
             ago_ms=10000, home=False, title="Side run")
    rc, out, _ = w.precheck()
    check("B3: newer activity on same chat re-trips precheck",
          (rc, w.count("^QUOTA_BOT_CHAT .*chat=c_side", out)), (0, 1))


@h.case
def recency_window(w):
    w.chats["Claude Bot"] = [
        chat(w, "c_old_tp", THIRD_PARTY, ago_ms=7200000, home=False, title="Old run 1"),
        chat(w, "c_old_anth", ANTHROPIC, ago_ms=7200000, title="Old home"),
        chat(w, "c_notime", THIRD_PARTY, ago_ms=None, home=False, title="No timestamp"),
    ]
    check("17a: old (>60m) and timestamp-less bot chats are ignored (HEALTHY exit 1)",
          w.precheck()[:2], (1, "HEALTHY"))
    rc, out, _ = w.helper()
    config = w.config()
    check("17a: failover helper ignores old chats and leaves claude preset untouched",
          (rc, w.count("^HEALTHY:", out), config["preset"], len(config.get("overrides") or {})),
          (0, 1, "claude", 0))
    hit_chat(w, cid="c_90m", said=THIRD_PARTY, ago_ms=5400000, home=False, title="Run 90m")
    check("17b: 90m-old chat is ignored under default 60m window", w.precheck()[:2], (1, "HEALTHY"))
    rc, out, _ = w.precheck(WATCHDOG_RECENCY_MINS="120")
    check("17b: 90m-old chat is detected when WATCHDOG_RECENCY_MINS=120",
          (rc, w.count("^QUOTA_BOT_CHAT .*chat=c_90m ", out)), (0, 1))


@h.case
def third_party_bot_hit(w):
    hit_chat(w, cid="c_tp", said=THIRD_PARTY, home=False, title="Automation run")
    rc, out, _ = w.precheck()
    check("18a: recent third-party bot chat is detected by precheck",
          (rc, w.count("^QUOTA_BOT_CHAT .*chat=c_tp .*quota=third-party", out)), (0, 1))
    w.clear_log()
    rc, out, _ = w.helper()
    config = w.config()
    check("18a: third-party-only hit leaves claude preset untouched and emits ALERT_NONE",
          (rc, w.count("^ALERT_NONE$", out), config["preset"], len(config.get("overrides") or {}),
           w.count("^automations edit "), w.count("^bot item add "), "c_tp" in w.state()["handled_chats"]),
          (0, 1, "claude", 0, 0, 0, True))
    check("18a: precheck returns HEALTHY after handled third-party chat", w.precheck()[:2], (1, "HEALTHY"))


@h.case
def third_party_moves_only_agy_claude_role(w):
    w.yw_config({"preset": "claude", "overrides": {"reviewer": {
        "agent": "antigravity", "model": "claude-sonnet-5-5-high", "effort": "", "surface": "terminal"}}})
    hit_chat(w, cid="c_tp2", said=THIRD_PARTY, home=False, title="Automation run")
    rc, _, _ = w.helper()
    config = w.config()
    overrides = config["overrides"]
    check("18b: third-party hit flips only agy-Claude reviewer override and leaves worker/bot/cli on claude",
          (rc, config["preset"], overrides["reviewer"]["agent"], overrides["reviewer"]["model"],
           [r for r in ("worker", "bot", "cli", "automation") if r in overrides], w.count("^bot item add ")),
          (0, "claude", "antigravity", "gemini-4-hydrogen", [], 0))


@h.case
def third_party_terminal_under_hybrid(w):
    w.yw_config({"preset": "hybrid"})
    stop_third_party(w)
    rc, _, _ = w.helper()
    config = w.config()
    check("18c: third-party terminal hit under hybrid leaves hybrid preset and real claude roles untouched",
          (rc, config["preset"], len(config.get("overrides") or {}),
           w.count(f"^agent launch --worktree path:{w.ws('w1')} "), w.count("^bot item add ")),
          (0, "hybrid", 0, 1, 0))


@h.case
def anthropic_hit_fails_over_all(w):
    hit_chat(w, cid="c_anth_recent")
    rc, out, _ = w.helper()
    overrides = w.config()["overrides"]
    check("19: recent Anthropic hit still flips claude roles to antigravity and alerts for Claude Bot",
          (rc, [overrides[r]["agent"] for r in ("cli", "subagent", "automation")],
           w.count("^ALERT_SENT item #501 bots=Claude Bot$", out)), (0, ["antigravity"] * 3, 1))


@h.case
def paired_server_bots(w):
    w.bots, w.automations = [PAIRED_BOT, h.AGY_BOT], [PAIRED_AUTOMATION]
    rc, out, _ = w.precheck()
    check("20a: precheck skips paired-server bot Remote Host and returns HEALTHY (exit 1)",
          (rc, out, w.count("Remote Host")), (1, "HEALTHY", 0))
    stop_w1(w)
    w.clear_log()
    rc, out, _ = w.helper()
    check("20b: failover skips paired bot Remote Host and emits ALERT_NONE when no local Claude bot exists",
          (rc, w.count("^ALERT_NONE$", out), w.count("Remote Host"), w.count("^bot item add ")), (0, 1, 0, 0))

    w = h.world()
    w.bots, w.automations = [PAIRED_BOT, h.CLAUDE_BOT], [PAIRED_AUTOMATION]
    hit_chat(w)
    rc, out, _ = w.helper()
    check("20c: failover alerts only local Claude Bot and excludes paired Remote Host",
          (rc, w.count("^ALERT_SENT item #501 bots=Claude Bot$", out), w.count("Remote Host"), w.state()["alerted_bots"]),
          (0, 1, 0, ["Claude Bot"]))


@h.case
def one_broken_bot(w):
    w.bots = [BROKEN_BOT, h.CLAUDE_BOT]
    hit_chat(w)
    rc, out, err = w.precheck()
    check("21a: failing Broken Bot does not hide Claude Bot quota hit in precheck",
          (rc, w.count("^QUOTA_BOT_CHAT bot=Claude Bot ", out), "Broken Bot" in err), (0, 1, True))
    rc, out, err = w.helper()
    check("21b: failing Broken Bot does not stop failover helper from detecting Claude Bot hit",
          (rc, w.count("^ALERT_SENT item #501 ", out), "Broken Bot" in err), (0, 1, True))

    w = h.world()
    w.bots = [BROKEN_BOT, h.CLAUDE_BOT]
    rc, out, err = w.precheck()
    check("21c: failing Broken Bot with healthy Claude Bot still returns HEALTHY (exit 1) and logs warning",
          (rc, out, "Broken Bot" in err), (1, "HEALTHY", True))


@h.case
def orca_error_messages(w):
    w.bots = [BROKEN_BOT]
    rc, out, _ = w.precheck()
    check("22a: all-bot failure surfaces multi-line JSON error.message instead of '}'",
          (rc, w.count("^PRECHECK ERROR: orca bot chats failed: No bot named Broken Bot$", out)), (0, 1))
    rc, out, _ = w.precheck(BOT_CHATS_FAIL="1")
    check("22b: non-JSON error falls back to raw stderr tail",
          (rc, w.count("^PRECHECK ERROR: orca bot chats failed: bot chats failed$", out)), (0, 1))


if __name__ == "__main__":
    sys.exit(h.run_cases())
