#!/usr/bin/env python3
"""Self-test for what `orca bot new-chat` still owes the owner (issue #837).

The reply-first guard of bot-handover.py. Its older cases are in
bot-handover-selftest.py, the fixtures in bot_handover_testkit.py.

Run: ./hooks/tests/bot-reply-owed-selftest.py
"""
import os

from bot_handover_testkit import NEW_CHAT, Env, check, finish

QUESTION = "send the numbers?"
RULE = "\u2500" * 4
NOTICE = "<task-notification>done</task-notification>"
FEEDBACK = "Stop hook feedback:\nfix the wording"
NUDGE = "[Orca: Item 1 is In progress but nothing is running for it.]"
ALIAS = 'O="${ORCA_CLI_COMMAND:-orca}"; $O orchestration reply --id m --body hi'


def mail(kind):
    return "%s From: w (%s) %s\nSubject: s" % (RULE, kind, RULE)


def turn(env, text):
    env.append_entries({"type": "user", "message": {"role": "user", "content": text}})


def blocked(env, command=NEW_CHAT):
    return env.run_pre(command)[0] == "deny"


def case(label, want_blocked, prompt=QUESTION, reply=None, result="messageId=msg_1",
         later=()):
    env = Env(1000, 0, prompt=prompt)
    if reply:
        env.add_reply_tool(reply, result=result)
    for text in later:
        turn(env, text)
    check(label, blocked(env) is want_blocked)


case("a question with no reply is blocked", True)

# A reply that a pipe, `;` or an alias hides counts with Orca's success line.
for line in ("messageId=msg_1", "Sent msg_1", "Replied msg_1", "Posted to #team.",
             "Queued for #team.", "Sent; Orca Cloud will post it to #team.",
             "Sent the card; Orca Cloud will post it to #team."):
    case("piped reply, success line %r" % line, False,
         reply="orca bot reply hi | tail -1", result=line)
case("reply through a shell alias", False, reply=ALIAS)
case("piped reply with no success line stays blocked", True,
     reply="orca bot reply hi | tail -1", result="ok")
for failure in ("error: runtime_error: x", "Nothing was posted: the reply could not be saved.",
                '{"ok": false, "error": {}}'):
    case("failure %r outweighs an old success line" % failure[:20], True,
         reply="orca bot reply hi | tail -1; cat log", result=failure + "\nmessageId=msg_old")

# Notes and no-reply mail add no reply duty and remove none.
for label, note in (("task notification", NOTICE), ("Stop-hook feedback", FEEDBACK),
                    ("Orca note", NUDGE), ("worker_done mail", mail("worker_done")),
                    ("note with the word handover", "<task-notification>handover</task-notification>")):
    if "handover" not in label:
        case("%s alone owes nothing" % label, False, prompt=note)
    case("question, no reply, then %s is blocked" % label, True, later=(note,))
    case("question, reply sent, then %s is allowed" % label, False,
         reply="orca bot reply hi", later=(note,))
case("an escalation turn with no reply is blocked", True, prompt=mail("escalation"))

# A skill body (isMeta) and a compaction summary are written by the harness.
for flag in ("isMeta", "isCompactSummary"):
    env = Env(1000, 0, prompt=QUESTION)
    env.append_entries({"type": "user", flag: True, "message": {
        "role": "user", "content": "Run orca bot new-chat at the handover."}})
    turn(env, NOTICE)
    check("question, no reply, then an %s entry is blocked" % flag, blocked(env))

# The hook reads the last 2 MB only. A cut read with no real prompt blocks once.
env = Env(1000, 0, prompt=QUESTION)
env.append_entries(*({"type": "progress", "pad": "x" * 2048} for _ in range(1100)))
turn(env, NOTICE)
check("a cut transcript with only a note blocks", blocked(env))
check("and blocks once", not blocked(env))

# A block that cannot be remembered would repeat on every retry.
env = Env(1000, 0, prompt=QUESTION)
os.environ["YW_HARNESS_STATE_DIR"] = os.devnull
check("state file cannot be written: new-chat passes", not blocked(env))
del os.environ["YW_HARNESS_STATE_DIR"]

finish()
