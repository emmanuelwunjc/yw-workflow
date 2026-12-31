"""Alert scenarios of the quota watchdog matrix: dedup, failed writes and the owed-alert queue.

quota_watchdog_cases.py imports this module to register them. Python 3.9 stdlib only.
"""
import json

import quota_watchdog_harness as h

ANTHROPIC_REVIEW = "Claude usage limit reached. Your limit will reset at 3am (America/New_York)."
BOTH_SENT = ["ALERT_SENT item #501 bots=Gemini Bot", "ALERT_SENT item #501 bots=Claude Bot"]
check, chat, hit_chat, only_agy, stop_w1 = h.check, h.chat, h.hit_chat, h.only_agy, h.stop_w1


def lock_w1():
    """A held lock makes failover.py refuse with BUSY."""
    (h.BOT_HOME / "locks" / "failover-w1").mkdir()


@h.case
def alert_dedup(w):
    stop_w1(w)
    reviewer = h.row(w, "review-10", ANTHROPIC_REVIEW, "claude", "term_r10", "d_r10", state="done",
                     label="Review pr 10", taskTitle="Review of PR 10.")
    w.worktrees.append(reviewer)
    w.terms["term_r10"] = ANTHROPIC_REVIEW
    hit_chat(w)
    w.helper()
    w.clear_log()
    rc, out, _ = w.helper()
    check("second run deduplicates Needs you alert",
          (rc, w.count("^ALERT_DEDUPED item #501", out), w.count("^bot item add "), w.count("^bot item set ")),
          (0, 1, 0, 0))
    w.item_status(501, "done")
    w.item_add = 502
    w.clear_log()
    rc, out, _ = w.helper()
    check("closed alert allows new Needs you alert on next hit",
          (rc, w.count("^ALERT_SENT item #502", out), w.count("^bot item add "),
           w.count("^bot item set 502 .*--status needs-you")), (0, 1, 1, 1))


@h.case
def no_claude_bots(w):
    only_agy(w)
    stop_w1(w)
    rc, out, _ = w.helper()
    check("no Claude bots emits ALERT_NONE without creating item",
          (rc, w.count("^ALERT_NONE", out), w.count("^bot item add ")), (0, 1, 0))


@h.case
def failed_alert_writes(w):
    hit_chat(w)
    rc, out, _ = w.helper(BOT_ITEM_ADD_FAIL="1")
    state = w.state()
    check("B2: failed item add exits 1, omits ALERT_SENT, and leaves chat unhandled",
          (rc, w.count("^ALERT_SENT", out), state.get("alert_item"), len(state.get("handled_chats") or {})),
          (1, 0, None, 0))
    rc, out, _ = w.precheck()
    check("B2: precheck still trips after failed item add",
          (rc, w.count("^QUOTA_BOT_CHAT .*chat=c_home", out)), (0, 1))
    rc, out, _ = w.helper()
    check("B2: retry without --force after failed item add emits ALERT_SENT and records handled_chats",
          (rc, w.count("^ALERT_SENT item #501", out), "c_home" in (w.state().get("handled_chats") or {})),
          (0, 1, True))

    w = h.world()
    hit_chat(w)
    rc, out, _ = w.helper(BOT_ITEM_SET_FAIL="1")
    check("B2: failed item set exits 1 and omits ALERT_SENT", (rc, w.count("^ALERT_SENT", out)), (1, 0))
    state = w.state()
    check("B2: state preserves alert_item 501, leaves alerted_bots empty, and leaves chat unhandled on failure",
          (state["alert_item"], len(state["alerted_bots"]), len(state.get("handled_chats") or {})), (501, 0, 0))
    rc, out, _ = w.precheck()
    check("B2: precheck still trips after failed item set",
          (rc, w.count("^QUOTA_BOT_CHAT .*chat=c_home", out)), (0, 1))
    w.clear_log()
    rc, out, _ = w.helper()
    state = w.state()
    check("B2: retry without --force reuses item 501 without adding a second item and marks "
          "alerted_bots + handled_chats",
          (rc, w.count("^ALERT_SENT item #501", out), w.count("^bot item add "), w.count("^bot item set 501 "),
           state["alerted_bots"], "c_home" in state.get("handled_chats", {})),
          (0, 1, 0, 1, ["Claude Bot"], True))


@h.case
def failed_failover_commands(w):
    hit_chat(w)
    rc, _, _ = w.helper(AUTOS_EDIT_FAIL="1")
    check("B5: failed yw-models failover all exits 1, records failure in alert, and leaves chat unhandled",
          (rc, w.count("failover all.*failed") > 0, len(w.state().get("handled_chats") or {})), (1, True, 0))

    w = h.world()
    lock_w1()
    stop_w1(w)
    rc, _, _ = w.helper()
    check("B5: failed terminal failover.py exits 1 and states failure in alert text",
          (rc, w.count("terminal failover failed") > 0), (1, True))


@h.case
def failed_terminal_without_bots(w):
    only_agy(w)
    lock_w1()
    stop_w1(w)
    rc, out, _ = w.helper()
    check("R2-B2: failed terminal failover with no pending bots exits 1 and emits failure alert",
          (rc, w.count("^ALERT_SENT item #501", out), w.count("^ALERT_NONE", out), w.count("^bot item add "),
           w.count("^bot item set 501 "), w.count("terminal failover failed") > 0), (1, 1, 0, 1, 1, True))
    check("R2-B2: alert uses failure title without empty bot switch heading",
          (w.count("Quota watchdog: automated failover failed") > 0, w.count("Switch these bots in Orca")),
          (True, 0))


def owed_terminal(w):
    only_agy(w)
    stop_w1(w)


def owed_text(w):
    return (w.state().get("owed_alerts") or [{}])[0].get("comment") or ""


@h.case
def owed_alert_after_failed_add(w):
    owed_terminal(w)
    rc, out, _ = w.helper(CLOSE_REMOVES_AGENT="1", START_FAIL="1", BOT_ITEM_ADD_FAIL="1")
    check("R3-B1a: failed item add exits 1 after terminal close removes old agent",
          (rc, w.agent_count(), w.count("^ALERT_SENT", out)), (1, 0, 0))
    check("R3-B1a: state saves owed_alerts with failure text", "terminal failover failed" in owed_text(w), True)
    rc, out, _ = w.precheck()
    check("R3-B1a: next precheck trips on owed_alerts even with old terminal gone",
          (rc, w.count("^QUOTA_OWED_ALERT ", out)), (0, 1))
    w.clear_log()
    rc, out, _ = w.helper()
    check("R3-B1a: next helper run without --force writes owed alert and clears owed_alerts",
          (rc, w.count("^ALERT_SENT item #501", out), w.count("^bot item add "), w.count("^bot item set 501 "),
           w.count("terminal failover failed") > 0, "owed_alerts" in w.state()), (0, 1, 1, 1, True, False))
    check("R3-B1a: precheck returns HEALTHY after owed_alerts is delivered", w.precheck()[:2], (1, "HEALTHY"))


@h.case
def owed_alert_after_failed_set(w):
    owed_terminal(w)
    rc, _, _ = w.helper(CLOSE_REMOVES_AGENT="1", START_FAIL="1", BOT_ITEM_SET_FAIL="1")
    check("R3-B1b: failed item set exits 1, keeps alert_item 501, and saves owed_alerts",
          (rc, w.agent_count(), w.state()["alert_item"], "terminal failover failed" in owed_text(w)),
          (1, 0, 501, True))
    rc, out, _ = w.precheck()
    check("R3-B1b: next precheck trips on owed_alerts even with old terminal gone",
          (rc, w.count("^QUOTA_OWED_ALERT ", out)), (0, 1))
    w.clear_log()
    rc, out, _ = w.helper()
    check("R3-B1b: next helper run without --force reuses item 501, writes owed alert, and clears owed_alerts",
          (rc, w.count("^ALERT_SENT item #501", out), w.count("^bot item add "), w.count("^bot item set 501 "),
           w.count("terminal failover failed") > 0, "owed_alerts" in w.state()), (0, 1, 0, 1, True, False))
    check("R3-B1b: precheck returns HEALTHY after owed_alerts is delivered", w.precheck()[:2], (1, "HEALTHY"))


def sent_lines(out):
    return [line for line in out.splitlines() if line.startswith("ALERT_SENT ")]


def queue_gemini_alert(w):
    """agy-claude preset, a third-party hit on Gemini Bot, and an alert write that fails."""
    w.yw_config({"preset": "agy-claude"})
    only_agy(w)
    hit_chat(w, "Gemini Bot", "g_home", h.THIRD_PARTY)
    return w.helper(BOT_ITEM_ADD_FAIL="1")[0]


def new_claude_hit(w):
    w.bots = [h.AGY_BOT, h.CLAUDE_BOT]
    hit_chat(w, ago_ms=10000)
    stop_w1(w)
    w.clear_log()


def owed_summary(w):
    return [(e.get("pending_bots"), f"- {(e.get('pending_bots') or [''])[0]}:" in (e.get("comment") or ""))
            for e in w.state().get("owed_alerts") or []]


def flushed_state(w):
    state = w.state()
    handled = state.get("handled_chats") or {}
    return ("owed_alerts" in state, state["alerted_bots"], "g_home" in handled, "c_home" in handled)


@h.case
def retry_with_new_hit(w):
    rc = queue_gemini_alert(w)
    check("R4-B1: initial failed item add exits 1 and saves owed_alerts for Gemini Bot",
          (rc, owed_summary(w)), (1, [(["Gemini Bot"], True)]))
    new_claude_hit(w)
    rc, out, _ = w.helper(CLOSE_REMOVES_AGENT="1")
    check("R4-B1: retry with new hit switches W1 first and writes owed Gemini Bot then Claude Bot",
          (rc, sent_lines(out), flushed_state(w), w.agent_count()),
          (0, BOTH_SENT, (False, ["Claude Bot", "Gemini Bot"], True, True), 0))
    check("R4-B1: precheck returns HEALTHY after queue is delivered", w.precheck()[:2], (1, "HEALTHY"))


@h.case
def owed_queue_keeps_failing(w):
    rc = queue_gemini_alert(w)
    check("16a: first failed alert write exits 1 and queues Gemini Bot",
          (rc, [bots for bots, _ in owed_summary(w)]), (1, [["Gemini Bot"]]))
    new_claude_hit(w)
    rc, _, _ = w.helper(CLOSE_REMOVES_AGENT="1", BOT_ITEM_ADD_FAIL="1")
    check("16a: second run with failing alert write still switches W1 and appends Claude Bot to queue",
          (rc, w.agent_count(), w.count(f"^agent launch --worktree path:{w.ws('w1')} "), owed_summary(w)),
          (1, 0, 1, [(["Gemini Bot"], True), (["Claude Bot"], True)]))
    w.clear_log()
    rc, out, _ = w.helper()
    # [1:] drops what precedes the first write, leaving one chunk per queued alert.
    writes = ("\n" + w.log()).split("\nbot item set 501 ")[1:]
    check("16b: when writing works again, both queued alerts write in order with their bot names",
          (rc, sent_lines(out),
           [(w.count("- Gemini Bot:", part), w.count("- Claude Bot:", part)) for part in writes], flushed_state(w)),
          (0, BOTH_SENT, [(1, 0), (0, 1)], (False, ["Claude Bot", "Gemini Bot"], True, True)))
    check("16b: precheck returns HEALTHY after queued alerts flush", w.precheck()[:2], (1, "HEALTHY"))


def seed_state(w, state):
    (h.BOT_HOME / "logs" / "quota-watchdog-state.json").write_text(json.dumps(state), encoding="utf-8")


def old_entry(n, chat_hit=False):
    entry = {"comment": f"old alert {n}\nsecond line", "pending_bots": ["Gemini Bot"]}
    if chat_hit:
        entry["chat_hits"] = [{"chat": f"old_{n}", "lastActivityAt": 1000 + n}]
    return entry


def queued_names(w):
    """First line of each queued alert."""
    return [e["comment"].splitlines()[0] for e in w.state().get("owed_alerts") or []]


@h.case
def legacy_owed_alert(w):
    seed_state(w, {"owed_alert": {"comment": "legacy alert text", "pending_bots": ["Gemini Bot"]}})
    hit_chat(w)
    rc, out, _ = w.helper()
    writes = ("\n" + w.log()).split("\nbot item set 501 ")[1:]
    check("legacy owed_alert is written before the new alert and its key leaves the state",
          (rc, sent_lines(out), [w.count("legacy alert text", part) > 0 for part in writes],
           "owed_alert" in w.state()), (0, BOTH_SENT, [True, False], False))


@h.case
def owed_queue_limit(w):
    seed_state(w, {"owed_alerts": [old_entry(n, chat_hit=n == 0) for n in range(53)]})
    hit_chat(w)
    rc, out, _ = w.helper(BOT_ITEM_ADD_FAIL="1")
    names = queued_names(w)
    check("a long queue keeps 50: the oldest chat entry, later entries, and the newest entry",
          (rc, len(names), names[:2], names[-2:]),
          (1, 50, ["old alert 0", "old alert 5"], ["old alert 52", "Quota watchdog triggered (0 terminal stop(s), 1 exhausted bot chat(s))."]))
    check("the newest entry is the alert of this run", w.count("- Claude Bot:", owed_comment(w, -1)), 1)
    check("one log line gives the number removed, and each removed text is logged",
          (w.count("^OWED_ALERTS_TRIMMED removed=4$", out),
           [w.count(f'^OWED_ALERT_REMOVED .*old alert {n}\\\\nsecond line', out) for n in range(1, 5)],
           w.count("^OWED_ALERT_REMOVED ", out), w.count("^OWED_ALERTS_OVER_LIMIT ", out)),
          (1, [1, 1, 1, 1], 4, 0))


@h.case
def owed_queue_all_chat_entries(w):
    seed_state(w, {"owed_alerts": [old_entry(n, chat_hit=True) for n in range(50)]})
    hit_chat(w)
    rc, out, _ = w.helper(BOT_ITEM_SET_FAIL="1")
    check("a queue of chat entries over the limit keeps them all and says so once",
          (rc, len(queued_names(w)), w.count("^OWED_ALERTS_OVER_LIMIT length=51 limit=50$", out),
           w.count("^OWED_ALERT_REMOVED ", out), w.count("^OWED_ALERTS_TRIMMED ", out)), (1, 51, 1, 0, 0))


def owed_comment(w, index):
    return (w.state().get("owed_alerts") or [{}])[index].get("comment") or ""


@h.case
def owed_entry_without_text(w):
    seed_state(w, {"owed_alert": {"comment": 5}, "owed_alerts": [{"comment": ["not text"]}]})
    hit_chat(w)
    rc, out, _ = w.helper()
    check("a queued entry whose comment is not text is left out, and the new alert is written",
          (rc, sent_lines(out), "owed_alerts" in w.state()), (0, BOTH_SENT[1:], False))


@h.case
def legacy_owed_alert_question_sanitized(w):
    seed_state(w, {"owed_alert": {
        "comment": "WARNING: failed (exit 2: Unknown flag? Keep `hint?`)",
        "pending_bots": ["Gemini Bot"],
    }})
    hit_chat(w)
    rc, out, _ = w.helper()
    writes = ("\n" + w.log()).split("\nbot item set 501 ")[1:]
    check("legacy owed_alert unquoted ? is sanitized while backticked ? stays intact",
          (rc, sent_lines(out),
           "Unknown flag. Keep `hint?`" in (writes[0] if writes else ""),
           "owed_alert" in w.state()),
          (0, BOTH_SENT, True, False))
