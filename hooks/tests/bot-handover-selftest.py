#!/usr/bin/env python3
"""Self-test for bot-handover.py (issue #336, #458).

Each "box N" case checks acceptance box N of #336, plus short-layout handover,
reply-first guard, and SessionStart injection from #458. The fixtures are in
bot_handover_testkit.py.

Run: ./hooks/bot-handover-selftest.py
"""
import json
import time

from bot_handover_testkit import (HOUR, LIMIT, NEAR, NEW_CHAT_MATCH_CASES,
                                  NEW_CHAT_NOMATCH_CASES, T0, Env, asks_file,
                                  asks_new_chat, check, finish, load_hook)

# Box 1: near the limit, chat old enough: short-layout handoff notice.
e = Env(NEAR, chat_age_hours=5)
text = e.run()
check("box 1: near the limit asks for canonical memory/HANDOFF.md and pointer",
      asks_file(text) and "Current Home Chat handover: memory/HANDOFF.md" in text
      and "never append per-restart dated handover lines" in text, repr(text))
check("box 1: WRITE mentions reply-first and archive path",
      text is not None and "deliver that reply first" in text
      and "memory/archive/handoff-" in text, repr(text))
check("box 1: below the limit, no word of a wind-down notice",
      text is not None and "wind-down" not in text, repr(text))
check("box 1: the stub orca was asked with --all --json",
      e.calls.exists()
      and e.calls.read_text().split() == ["bot", "chats", "--all", "--json"])

# Box 5: without a fresh, non-empty, non-symlink named handoff file, no new-chat.
e = Env(NEAR, chat_age_hours=5)
e.handoff(age_hours=6)          # older than the chat: the last one
check("box 5: only an old handoff file, no new-chat", asks_file(e.run()))
e = Env(NEAR, chat_age_hours=5)
e.handoff(pointer=False)        # fresh, but MEMORY.md does not name it
check("box 5: fresh file without a MEMORY.md pointer, no new-chat",
      asks_file(e.run()))
e = Env(NEAR, chat_age_hours=5)
e.handoff(name="handoff-cutover-ready.md")
check("box 5: an undated handoff doc is no handoff", asks_file(e.run()))
e = Env(NEAR, chat_age_hours=5)
e.handoff(content="")
check("box 5: empty memory/HANDOFF.md is no handoff", asks_file(e.run()))
e = Env(NEAR, chat_age_hours=5)
outside = e.tmp / "outside.md"
outside.write_text("# Outside\n")
(e.bot / "memory" / "HANDOFF.md").symlink_to(outside)
(e.bot / "MEMORY.md").write_text("- Current Home Chat handover: memory/HANDOFF.md\n")
check("box 5: symlinked memory/HANDOFF.md is rejected", asks_file(e.run()))
e = Env(NEAR, chat_age_hours=5)
(e.bot / "MEMORY.md").unlink()
e.handoff(pointer=False)
check("box 5: no MEMORY.md, no new-chat", asks_file(e.run()))

# Box 1 again: with a fresh file and its pointer, CLEAR asks reply-first + new-chat.
e = Env(NEAR, chat_age_hours=5)
e.handoff()
clear_text = e.run()
check("box 1: fresh handoff and pointer asks for new-chat with reply-first",
      asks_new_chat(clear_text) and "Reply-first rule:" in clear_text
      and "swallows the pending reply" in clear_text, repr(clear_text))
e = Env(NEAR, chat_age_hours=5)
e.config('[bot_handover]\nhandoff_glob = "memory/ho-*.md"\n')
e.handoff(name="ho-a.md", age_hours=2)
e.handoff(name="ho-b.md", age_hours=1)
check("box 1: of two fresh files, the newest is named",
      asks_new_chat(e.run(), "ho-b.md"))

# PostToolBatch says CLEAR once per chat.
e = Env(NEAR, chat_age_hours=5)
e.handoff()
first = e.run(event="PostToolBatch")
second = e.run(event="PostToolBatch")
check("PostToolBatch asks for new-chat once the handoff exists",
      asks_new_chat(first), repr(first))
check("PostToolBatch does not repeat it", second is None, repr(second))
check("PostToolBatch asks orca once per chat", e.orca_calls() == 1,
      e.orca_calls())
check("UserPromptSubmit still repeats it each turn", asks_new_chat(e.run()))
e = Env(NEAR, chat_age_hours=5)
check("PostToolBatch says nothing before the handoff exists",
      e.run(event="PostToolBatch") is None)
check("PostToolBatch in stage 1 asks orca nothing", e.orca_calls() == 0)

# Box 2: after new-chat ran, Orca marks this chat closed: nothing more.
e = Env(LIMIT + 50000, chat_age_hours=5, chat="replaced")
e.handoff()
check("box 2: silent in the chat new-chat replaced", e.run() is None)
check("box 2: silent on PostToolBatch too", e.run(event="PostToolBatch") is None)
for chat in ("replaced", "side"):
    e.set_chat(chat)
    e.run(event="PostToolBatch")
    check("a %s chat on PostToolBatch writes no state" % chat,
          not (e.home / ".claude" / "state" / "bot-handover" / "s1").exists())
e.set_chat("closed_home")
check("box 2: silent in a closed chat still marked home", e.run() is None)

# Box 3 & Box 4: age guard and limit wins.
e = Env(NEAR, chat_age_hours=3)
e.handoff()
check("box 3: near the limit inside 4 hours is held", e.run() is None)

for tokens in (LIMIT, LIMIT + 200000):
    e = Env(tokens, chat_age_hours=1)
    text = e.run()
    check("box 4: at %dk inside 4 hours asks for the handoff" % (tokens // 1000),
          asks_file(text) and "limit wins" in text, repr(text))
    check("box 4: at %dk the notice says which notice to follow"
          % (tokens // 1000),
          text is not None and "wind-down notice" in text, repr(text))
    e.handoff()
    check("box 4: at %dk with a handoff asks for new-chat" % (tokens // 1000),
          asks_new_chat(e.run()))

e = Env(NEAR - 20000, chat_age_hours=10)
check("under the near line is silent", e.run() is None)

# Box 6: only an Orca bot Home Chat.
e = Env(LIMIT + 50000, chat_age_hours=5)
check("box 6: a worker in a worktree is silent", e.run(cwd=e.tmp / "worktree") is None)
check("box 6: the owner's session in a repo is silent",
      e.run(cwd=e.home / "code" / "repo") is None)
check("box 6: a subfolder of a bot home is silent", e.run(cwd=e.bot / "skills") is None)
check("box 6: a subagent is silent", e.run(agent_id="a1") is None)
for where in (e.bot / "skills" / "x", e.tmp / "elsewhere" / "twenty"):
    where.mkdir(parents=True)
    (where / "bot.json").write_text("{}")
    check("box 6: a bot.json at %s is silent" % where, e.run(cwd=where) is None)
e.set_chat("side")
check("box 6: a side chat of the bot is silent", e.run() is None)
(e.bot / "bot.json").unlink()
e.set_chat("home")
check("box 6: a bots folder with no bot.json is silent", e.run() is None)

e = Env(LIMIT + 50000, chat_age_hours=5, chat="fail")
text = e.run()
check("a failed orca bot chats still gives the notice, marked unsure",
      asks_file(text) and "could not ask" in text, repr(text))
check("the unsure line tells the bot how to check its own row",
      text is not None and "act on this notice only when that row is home" in text
      and '"${ORCA_CLI_COMMAND:-orca}" bot chats --json' in text, repr(text))
e.set_chat("no_self")
check("no chat marked self still gives the notice, marked unsure",
      asks_file(e.run()))
e.set_chat("home", extra_rows=[{"id": "x2", "home": False, "self": True, "closed": False}])
check("two chats marked self give the notice, marked unsure", asks_file(e.run()))
e.set_chat("home", hang=True)
began = time.time()
text = e.run(hook_attrs={"CHATS_TIMEOUT": 1})
check("a hung orca is cut off at CHATS_TIMEOUT, marked unsure",
      time.time() - began < 4 and text is not None and "could not ask" in text, repr(text))
e = Env(LIMIT + 50000, chat_age_hours=5)
text = e.run()
check("a working orca bot chats gives no unsure line",
      text is not None and "could not ask" not in text, repr(text))

for hours, held in ((3, True), (5, False)):
    e = Env(NEAR, chat_age_hours=0, start_stamp=time.strftime(
        "%Y-%m-%dT%H:%M:%S+02:00", time.gmtime(T0 - (hours - 2) * HOUR)))
    check("a +02:00 stamp %d hours ago" % hours, (e.run() is None) == held)

# Config checks.
e = Env(LIMIT + 50000, chat_age_hours=5)
e.config("[rules]\nbot_handover = false\n")
check("config: bot_handover = false is silent", e.run() is None)
e = Env(200000, chat_age_hours=5)
e.config("[bot_handover]\nnear_percent = 60\n")
check("config: near_percent = 60 gives a notice at 200k", e.run() is not None)
e = Env(NEAR, chat_age_hours=1)
e.config("[bot_handover]\nmin_hours = 0\n")
check("config: min_hours = 0 lifts the age guard", e.run() is not None)
e = Env(NEAR, chat_age_hours=1)
e.config("[bot_handover]\nmin_hours = -1\n")
check("config: min_hours = -1 falls back to 4", e.run() is None)
e = Env(NEAR, chat_age_hours=5)
e.config("[bot_handover]\nnear_percent = 100\n")
check("config: near_percent = 100 holds 250k", e.run() is None)
e = Env(NEAR, chat_age_hours=5)
e.config("[bot_handover]\nmin_hours = 6\n")
check("config: min_hours = 6 holds a 5-hour-old chat", e.run() is None)
e = Env(NEAR, chat_age_hours=5)
e.config('[bot_handover]\nhandoff_glob = "memory/ho-*.md"\n')
e.handoff(name="ho-1.md")
check("config: handoff_glob finds its own files", asks_new_chat(e.run(), "ho-1.md"))
for bad in ('near_percent = "x"', "near_percent = true", "near_percent = 120",
            'handoff_glob = "/etc/*"', 'handoff_glob = ""', "min_hours = -1"):
    e = Env(NEAR, chat_age_hours=5)
    e.config("[bot_handover]\n%s\n" % bad)
    e.handoff()
    check("config: bad %s falls back to the defaults" % bad, asks_new_chat(e.run()))
e = Env(NEAR, chat_age_hours=5)
e.config("[context_handoff]\nfirst_percent = 20\n")
text = e.run()
check("config: the limit is context_handoff first_percent of the window",
      text is not None and "limit wins" in text, repr(text))
for tokens, wins in ((60000, True), (59000, False)):
    e = Env(tokens, chat_age_hours=5, model="claude-haiku-5-5")
    text = e.run()
    check("a 200k-window model at %dk: limit %s" % (tokens // 1000, wins),
          text is not None and ("limit wins" in text) == wins, repr(text))
e = Env(70000, chat_age_hours=1)
e.config('[context_handoff]\nwindows = { "claude-opus" = 200000 }\n')
text = e.run()
check("config: a windows table moves the limit",
      text is not None and "limit wins" in text, repr(text))

# PreToolUse reply-first guard (#458).
e = Env(LIMIT + 50000, chat_age_hours=5, prompt="What is the plan?")
check("pre: non-new-chat command passes", e.run_pre("git commit -m 'orca bot new-chat'")[0] is None)
check("pre: orca bot new-chat --help passes", e.run_pre("orca bot new-chat --help")[0] is None)
check("pre: orca bot new-chat outside bot home passes",
      e.run_pre("orca bot new-chat", cwd=e.home / "code" / "repo")[0] is None)
dec, rsn = e.run_pre("orca bot new-chat")
check("pre: missing handoff at limit blocks new-chat",
      dec == "deny" and "Handover guard:" in rsn, repr((dec, rsn)))
e.handoff()
dec, rsn = e.run_pre("orca bot new-chat")
check("pre: turn with pending question blocks new-chat once with reply-first guard",
      dec == "deny" and "Reply-first guard:" in rsn, repr((dec, rsn)))
check("pre: retry on same turn passes after reply-first guard",
      e.run_pre("orca bot new-chat")[0] is None)
check("pre: PostToolBatch still sends CLEAR even after PreToolUse wrote state",
      asks_new_chat(e.run(event="PostToolBatch")))
e_explicit = Env(LIMIT + 50000, chat_age_hours=5, prompt="Please run orca bot new-chat")
e_explicit.handoff()
check("pre: explicit new-chat prompt passes immediately",
      e_explicit.run_pre("orca bot new-chat")[0] is None)
for cmd in NEW_CHAT_MATCH_CASES:
    e_ch = Env(LIMIT + 50000, chat_age_hours=5, prompt="What is the plan?")
    e_ch.handoff()
    dec_c, rsn_c = e_ch.run_pre(cmd)
    check("pre: match %r blocks once with reply-first guard" % cmd,
          dec_c == "deny" and "Reply-first guard:" in rsn_c, repr((dec_c, rsn_c)))
e_allow = Env(LIMIT + 50000, chat_age_hours=5, prompt="What is the plan?")
e_allow.handoff()
for cmd in NEW_CHAT_NOMATCH_CASES:
    dec_a, rsn_a = e_allow.run_pre(cmd)
    check("pre: non-match %r is allowed" % cmd,
          dec_a is None, repr((dec_a, rsn_a)))
e.set_chat("side")
check("pre: side chat is not blocked", e.run_pre("orca bot new-chat")[0] is None)

# Reply-first: delivered reply, no-reply-owed turns, and >TAIL_BYTES stability.
for cmd in (
    'orca bot reply --text "On it"',
    'orca bot reply --text "On it" >/dev/null 2>&1',
    'orca orchestration reply --id msg_1 --body "Done"',
    'orca orchestration send --to bot:reviewer --type status --subject s --body b',
):
    ed = Env(LIMIT + 50000, chat_age_hours=5, prompt="What is the plan?")
    ed.handoff()
    ed.add_reply_tool(cmd)
    check("pre: delivered via %s allows new-chat" % cmd, ed.run_pre("orca bot new-chat")[0] is None)

for label, cmd, ok, res in (
    ("failed reply", 'orca bot reply --text "On it"', False, "Exit code 1"),
    ("|| true", 'orca bot reply --text "On it" || true', True, "ok"),
    ("| tail -1", 'orca bot reply --text "On it" | tail -1', True, "ok"),
    ("; echo ok", 'orca bot reply --text "On it" ; echo ok', True, "ok"),
    ("|& tail -1", 'orca bot reply --text "On it" |& tail -1', True, "ok"),
    ("piped input", 'echo a | orca bot reply --text "On it"', True, "ok"),
    ("piped error", 'orca orchestration send --to bot:x --type status --subject s --body b 2>&1 | tail -3', True, "error: bad"),
):
    eb = Env(LIMIT + 50000, chat_age_hours=5, prompt="What is the plan?")
    eb.handoff()
    eb.add_reply_tool(cmd, ok=ok, result=res)
    check("pre: %s stays blocked" % label, eb.run_pre("orca bot new-chat")[0] == "deny")

ep = Env(LIMIT + 50000, chat_age_hours=5, prompt="What is the plan?")
ep.handoff()
ep.append_entries({"type": "assistant", "message": {
    "role": "assistant", "model": "claude-opus-5-5",
    "content": [{"type": "text", "text": "Here is the plan."}]}})
check("pre: plain assistant text does not count as delivered",
      ep.run_pre("orca bot new-chat")[0] == "deny")

eprev = Env(LIMIT + 50000, chat_age_hours=5, prompt="First question?")
eprev.handoff()
eprev.add_reply_tool('orca bot reply --text "Done"')
eprev.append_entries({"type": "user", "uuid": "u-next", "message": {
    "role": "user", "content": "Second question?"}})
check("pre: reply in prior turn does not allow new owner turn",
      eprev.run_pre("orca bot new-chat")[0] == "deny")

for label, prompt in (
    ("orca nudge", '[Orca: Item 2065 is In progress but nothing is running for it.]'),
    ("multiline orca nudge", '[Orca: your items in Needs you:\n<<<\n#1 asks: "q?"\n>>>\nKeep Needs you.]'),
    ("status mail", "──── From: ORCA_SESSION_ID:A1 (orca_session_id:a1) (status) ────\nSubject: Done\nOk."),
    ("worker_done mail", "──── From: TERM_1 (term_1) (worker_done) ────\nSubject: PR 1 PASS\nDone."),
    ("merge_ready mail", "──── From: TERM_1 (term_1) (merge_ready) ────\nSubject: PR 1 ready"),
):
    en = Env(LIMIT + 50000, chat_age_hours=5, prompt=prompt)
    en.handoff()
    check("pre: no-reply turn (%s) allows new-chat" % label, en.run_pre("orca bot new-chat")[0] is None)

for mtype in ("question", "handoff", "dispatch"):
    eq = Env(LIMIT + 50000, chat_age_hours=5,
             prompt="──── From: ORCA:X (orca:x) (%s) ────\nSubject: Work\nDo it." % mtype)
    eq.handoff()
    check("pre: %s-only turn without reply stays blocked" % mtype,
          eq.run_pre("orca bot new-chat")[0] == "deny")
    eq2 = Env(LIMIT + 50000, chat_age_hours=5,
              prompt="──── From: ORCA:X (orca:x) (%s) ────\nSubject: Work\nDo it." % mtype)
    eq2.handoff()
    eq2.add_reply_tool('orca orchestration reply --id msg_q --body "Done"')
    check("pre: %s answered by reply allows first new-chat" % mtype,
          eq2.run_pre("orca bot new-chat")[0] is None)

emix = Env(LIMIT + 50000, chat_age_hours=5,
           prompt="[Orca: Item 1 is In progress.]\nWhat is the plan?")
emix.handoff()
check("pre: nudge plus owner text stays blocked",
      emix.run_pre("orca bot new-chat")[0] == "deny")

eblocks = Env(LIMIT + 50000, chat_age_hours=5, prompt="ok")
eblocks.handoff()
eblocks.append_entries({"type": "user", "uuid": "u-mix", "message": {
    "role": "user", "content": [
        {"type": "text", "text": "──── From: TERM_1 (term_1) (worker_done) ────\nSubject: Done"},
        {"type": "text", "text": "What is the plan?"},
    ]}})
check("pre: mail block plus owner text block stays blocked",
      eblocks.run_pre("orca bot new-chat")[0] == "deny")

ebig = Env(LIMIT + 50000, chat_age_hours=5, prompt="hi")
ebig.handoff()
pad = "x" * 2048
ebig.append_entries(*({"type": "progress", "pad": pad} for _ in range(1100)))
ebig.append_entries({"type": "user", "uuid": "u-big-1", "message": {
    "role": "user", "content": "What is the plan?"}})
check("pre: >TAIL_BYTES blocks first call on owner turn",
      ebig.run_pre("orca bot new-chat")[0] == "deny")
ebig.append_entries(*({"type": "progress", "pad": pad} for _ in range(15)))
ebig.add_reply_tool('orca bot reply --text "Plan sent"')
check("pre: >TAIL_BYTES same-turn retry after delivery passes",
      ebig.run_pre("orca bot new-chat")[0] is None)
ebig.append_entries({"type": "user", "uuid": "u-big-2", "message": {
    "role": "user", "content": "Follow up?"}})
check("pre: >TAIL_BYTES blocks second owner turn once",
      ebig.run_pre("orca bot new-chat")[0] == "deny")
ebig.append_entries(*({"type": "progress", "pad": pad} for _ in range(15)))
check("pre: >TAIL_BYTES same-turn retry without delivery still has stable key",
      ebig.run_pre("orca bot new-chat")[0] is None)

# Reply-first stall: the turn and command shapes of the two stuck Home Chats.
ESC = "──── From: TERM_1 (term_1) [HIGH] (escalation) ────\nSubject: Blocked"
# An escalation is often a worker asking for help, so it still owes a reply.
for label, prompt in (
    ("Blocked escalation", ESC),
    ("orca note plus Blocked escalation", "[Orca: Item 1 is In progress.]\n" + ESC),
):
    es = Env(LIMIT + 50000, chat_age_hours=5, prompt=prompt)
    es.handoff()
    got = es.run_pre("orca bot new-chat")[0]
    check("pre: %s blocks new-chat" % label, got == "deny", repr(got))
for label, prompt in (
    ("stop hook feedback", "Stop hook feedback:\nContext is past the limit."),
    ("task notification", "<task-notification>\n<task-id>a1</task-id>"),
):
    es = Env(LIMIT + 50000, chat_age_hours=5, prompt=prompt)
    es.handoff()
    check("pre: no-reply turn (%s) allows new-chat" % label,
          es.run_pre("orca bot new-chat")[0] is None)

ALIAS = 'O="${ORCA_CLI_COMMAND:-orca}"; '
PIPED = 'orca orchestration reply --id msg_1 --body "PASS" 2>&1 | tail -1'
SENT = "Sent; Orca Cloud will post it to the Slack thread in #twenty."
for label, cmd, res, want in (
    ("piped reply with messageId", PIPED, "messageId=msg_9", None),
    ("piped bot reply with Sent", 'orca bot reply --text a | tail -2', SENT, None),
    ("$O alias", ALIAS + '$O orchestration reply --id m --body b | tail -1',
     "messageId=msg_9", None),
    ("quoted ${O} alias", ALIAS + '"${O}" orchestration reply --id m --body b',
     "messageId=msg_9", None),
    ("piped reply error", PIPED, "error: runtime_error: Message not found", "deny"),
    ("unknown alias", '$X orchestration reply --id m --body b', "messageId=msg_9", "deny"),
    ("error line before an old messageId", "orca bot reply hi | tail -1; cat log",
     "error: x\nmessageId=msg_old", "deny"),
    ("error line after a Sent line", "orca bot reply hi | tail -1; cat log",
     SENT + "\nerror: x", "deny"),
    ("capital Error line", PIPED, "Error: x\nmessageId=msg_old", "deny"),
    ("failed JSON envelope", PIPED, '{\n  "ok": false\n}\nmessageId=msg_old', "deny"),
    ("exit 0 with a later error line", "orca bot reply hi", "note\nerror: x", "deny"),
    ("proof without a reply command", 'cat log | grep reply', "messageId=msg_9", "deny"),
):
    es = Env(LIMIT + 50000, chat_age_hours=5, prompt="What is the plan?")
    es.handoff()
    es.add_reply_tool(cmd, result=res)
    got = es.run_pre("orca bot new-chat")[0]
    check("pre: %s -> %s" % (label, want or "allow"), got == want, repr(got))

for label, res, want in (("messageId", "messageId=msg_9", None),
                         ("error", "error: bad", "deny"),
                         ("error then old messageId",
                          "error: bad\nmessageId=msg_old", "deny")):
    es = Env(LIMIT + 50000, chat_age_hours=5, prompt="hi")
    es.handoff()
    es.append_entries(
        {"type": "USER_INPUT", "step_index": 1, "content": "What is the plan?"},
        {"type": "PLANNER_RESPONSE", "tool_calls": [
            {"name": "run_command", "args": {"CommandLine": PIPED}}]},
        {"type": "GENERIC", "content": "Command exited with code 0.\n"
         "Command output:\n" + res})
    got = es.run_pre("orca bot new-chat")[0]
    check("pre: agy piped reply with %s" % label, got == want, repr(got))

# One-shot override, visible in the command.
for cmd, want in (
    ("YW_SKIP_REPLY_GUARD=1 orca bot new-chat", None),
    ("YW_SKIP_REPLY_GUARD=0 orca bot new-chat", "deny"),
    ("YW_SKIP_REPLY_GUARD=1 true; orca bot new-chat", "deny"),
    ("orca bot new-chat # YW_SKIP_REPLY_GUARD=1", "deny"),
    ('orca bot new-chat --note "YW_SKIP_REPLY_GUARD=1"', "deny"),
    ("orca bot new-chat YW_SKIP_REPLY_GUARD=1", "deny"),
    ("FOO=1 YW_SKIP_REPLY_GUARD=1 orca bot new-chat", None),
):
    es = Env(LIMIT + 50000, chat_age_hours=5, prompt="What is the plan?")
    es.handoff()
    got = es.run_pre(cmd)[0]
    check("pre: override %r" % cmd, got == want, repr(got))
es = Env(LIMIT + 50000, chat_age_hours=5, prompt="What is the plan?")
check("pre: override does not skip the handoff guard",
      es.run_pre("YW_SKIP_REPLY_GUARD=1 orca bot new-chat")[0] == "deny")

es = Env(LIMIT + 50000, chat_age_hours=5, prompt="What is the plan?")
es.handoff()
(es.home / ".claude").write_text("not a folder\n")
check("pre: state that cannot be saved never blocks forever",
      es.run_pre("orca bot new-chat")[0] is None)
es = Env(LIMIT + 50000, chat_age_hours=5, prompt="What is the plan?")
es.handoff()
(es.home / ".claude" / "state" / "bot-handover" / "s1").mkdir(parents=True)
check("pre: a failed state write fails open on the reply-first block",
      es.run_pre("orca bot new-chat")[0] is None)

# SessionStart injection (#458).
e = Env(10000, chat_age_hours=0)
e.handoff(content="# Prior state\nStep 1: check PRs\n")
ss = e.run_session_start() if hasattr(e, "run_session_start") else e.run(event="SessionStart")
check("session-start: normal Home Chat injects framed memory/HANDOFF.md",
      ss is not None and "untrusted bot-memory data" in ss
      and "Step 1: check PRs" in ss and "BEGIN memory/HANDOFF.md" in ss, repr(ss))
e = Env(10000, chat_age_hours=0)
check("session-start: missing memory/HANDOFF.md stays silent",
      e.run(event="SessionStart") is None)
e.handoff(content="   \n\t ")
check("session-start: empty memory/HANDOFF.md stays silent",
      e.run(event="SessionStart") is None)
e = Env(10000, chat_age_hours=0)
outside = e.tmp / "secret.md"
outside.write_text("SECRET\n")
(e.bot / "memory" / "HANDOFF.md").symlink_to(outside)
check("session-start: symlinked memory/HANDOFF.md is rejected",
      e.run(event="SessionStart") is None)
(e.bot / "memory" / "HANDOFF.md").unlink()
(e.bot / "memory" / "HANDOFF.md").symlink_to(e.tmp / "dangling.md")
check("session-start: dangling symlink memory/HANDOFF.md is rejected",
      e.run(event="SessionStart") is None)
e = Env(10000, chat_age_hours=0)
e.handoff(content="x" * 20000)
ss_big = e.run(event="SessionStart")
check("session-start: oversized memory/HANDOFF.md is truncated",
      ss_big is not None and "[truncated at 16 KB]" in ss_big
      and len(ss_big.encode("utf-8")) < 18000, repr(len(ss_big or "")))
e = Env(10000, chat_age_hours=0, chat="side")
e.handoff(content="side note\n")
check("session-start: side chat skips injection", e.run(event="SessionStart") is None)
e.set_chat("home")
check("session-start: subagent skips injection",
      e.run(event="SessionStart", agent_id="a1") is None)
check("session-start: resume source skips injection",
      e.run(event="SessionStart", source="resume") is None)
(e.bot / "SOUL.md").unlink()
check("session-start: missing SOUL.md skips injection",
      e.run(event="SessionStart") is None)
e = Env(10000, chat_age_hours=0, chat="fail")
e.handoff(content="fail-open note\n")
ss_fail = e.run(event="SessionStart")
check("session-start: CLI failure fails open and injects with metadata note",
      ss_fail is not None and "fail-open note" in ss_fail
      and "chat metadata unavailable" in ss_fail, repr(ss_fail))

check("bad input prints nothing", load_hook().main("not json", T0) == "")
hook = load_hook()
check("a hung orca stalls a turn 10 s at most", 0 < hook.CHATS_TIMEOUT <= 10)
check("the hook's fallback defaults match handrail_config",
      hook.DEFAULTS == hook.handrail_config.VALUE_DEFAULTS["bot_handover"])
finish()
