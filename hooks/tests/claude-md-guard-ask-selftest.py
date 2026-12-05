#!/usr/bin/env python3
"""Self-test for claude-md-guard.py rule 1 (AskUserQuestion, URL queries, grill end).

Split from claude-md-guard-selftest.py so every test file stays <= 300 lines.
Covers #308 acceptance criteria, round-4 regressions, #308 nits 1-4 (nit 5,
in_orca_bot_home, was removed in #319 / PR #325), tail-window order, and
linear-time performance on 50,000 unbroken characters.

Run: ./hooks/tests/claude-md-guard-ask-selftest.py
"""
import importlib.util
import json
import sys
import tempfile
import time
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "guard", Path(__file__).resolve().parent.parent / "claude-md-guard.py"
)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

_tmpdir = tempfile.TemporaryDirectory()
_tmp = Path(_tmpdir.name)
guard.STATE_DIR = _tmp / "state"
guard._policy = lambda ci=False: None  # defaults: every rule on, no citation
_BOTS = Path.home() / ".orca" / "bots"
_BOT_HOME = str(_BOTS / "yw-workflow")
_ITEM = ("Yiming, **select a choice on item 129: which change to the mutation "
         "gate do you want?** I recommend option A.")

ASK_CASES = [
    # (name, reply, cwd, must block[, in grill mode, default True])
    ("bot Home Chat with no grill, pointing to an item card",
     _ITEM, _BOT_HOME, False, False),
    ("bot Home Chat with no grill, a subfolder of the bot home",
     "Which option do you want?", _BOT_HOME + "/memory", False, False),
    ("bot Home Chat in a grill, a prose question",
     "Yiming, which option do you want?", _BOT_HOME, True),
    ("bot Home Chat in a grill, a subfolder of the bot home",
     "Which option do you want?", _BOT_HOME + "/memory", True),
    ("a ? only inside inline code",
     "Yiming, the line `x = a ? b : c` stays and I took option A.", "/tmp", False),
    ("a ? only inside a fenced block",
     "Yiming, I took option A.\n```\nok = input('go?')\n```", "/tmp", False),
    ("a real prose question outside a bot home",
     "Yiming, which option do you want?", "/tmp", True),
    ("a bold prose question outside a bot home", _ITEM, "/tmp", True),
    ("a folder that only looks like a bot home",
     "Which option do you want?",
     str(Path.home() / ".orca" / "bots-old" / "x"), True),
    ("a bot home path under another root",
     "Which option do you want?", "/srv/.orca/bots/x", True),
    ("no cwd in the hook input", "Which option do you want?", None, True),
    ("the bots folder itself is no bot home",
     "Which option do you want?", str(_BOTS), True),
    ("a .. path that leaves the bot home",
     "Which option do you want?", str(_BOTS / "x" / ".." / ".." / "y"), True),
    ("a question right after a URL",
     "Yiming, is the list at https://x.org/issues?", "/tmp", True),
    ("a URL that ends in a ? asks it",
     "Yiming, do you mean https://x.org/search?", "/tmp", True),
    ("a cwd that cannot be read as a path",
     "Which option do you want?", str(_BOTS / "x") + "\x00y", True),
    # #308 URL-query skip cases (must NOT block)
    ("mid-sentence URL query in plain text",
     "Yiming, the list is at https://github.com/o/r/issues?q=is%3Aopen now.",
     "/tmp", False),
    ("URL queries starting with capital, digit, and %",
     "Yiming, see https://x.org/a?Q=1, https://x.org/b?9=1 and "
     "https://x.org/c?%41=1 for the list.", "/tmp", False),
    ("URL query with fragment and & parameters",
     "Yiming, see https://x.org/a?ref=main#c and http://x.org/b?a=1&b=%20-x.",
     "/tmp", False),
    ("URL query in Markdown link and odd RFC-3986 schemes",
     "Yiming, [the list](https://x.org/i?q=open) and s3://b/k?versionId=3 "
     "and git+ssh://h/r?x=1 hold it.", "/tmp", False),
    ("autolink, empty-path URL, and nested URL query",
     "Yiming, see <https://x.org/i?q=open>, https://x.org?q=1, and "
     "https://x.org/r?to=https://y.org/p?a=1 now.", "/tmp", False),
    # #308 round-4 failure cases and regressions (must block)
    ("glued ? right before a URL scheme",
     "Ready?https://x/p/5", "/tmp", True),
    ("glued Chinese prose before a link with colon",
     "\u5408\u5e76PR 5?PR\u94fe\u63a5:https://x/p/5", "/tmp", True),
    ("glued Chinese prose directly before a link",
     "\u5408\u5e76PR 5?\u94fe\u63a5https://x/p/5", "/tmp", True),
    ("glued ? at URL end followed by prose sentence",
     "merge https://x/p/5?Reply A or B.", "/tmp", True),
    ("bold question ending in a link and ?Reply",
     "**Yiming, should I merge https://x.org/pull/5?Reply A or B.", "/tmp", True),
    ("question ending in a URL that has a query",
     "Yiming, should I merge https://x.org/pull/5?q=1?", "/tmp", True),
    ("italicized question (_Which one?_)", "_Which one?_", "/tmp", True),
    ("a :// with no scheme before it is no URL",
     "Yiming, the text ://?q=1 is no link.", "/tmp", True),
    ("a scheme starting with a digit or + is no RFC-3986 scheme",
     "Yiming, 1http://x.org/a?q=1 and +http://x.org/a?q=1 fail.", "/tmp", True),
    ("an empty host before ? is no URL",
     "Yiming, http://?q=1 is no URL.", "/tmp", True),
    ("? inside Markdown link text still blocks",
     "Yiming, [is it open?](https://x.org/i?q=open)", "/tmp", True),
    ("? after closing paren of URL still blocks",
     "Yiming, (see https://x.org/i)?q=1.", "/tmp", True),
    ("? inside a URL fragment still blocks",
     "Yiming, see https://x.org/i#sec?q=1 now.", "/tmp", True),
    # #308 tail-window order (URL query handled BEFORE 400-char tail slice)
    ("long URL spanning 400-char boundary keeps scheme and does not block",
     "Yiming, see https://x.org/" + ("a/" * 20) + "issues?q=1 " + ("b" * 380) + ".",
     "/tmp", False),
    ("prose ? at -401 stays outside 400-char tail when URL query ? is blanked",
     "Yiming, which? " + ("b" * 373) + " https://x.org/issues?q=1.",
     "/tmp", False),
    ("prose ? at -400 is inside 400-char tail and blocks",
     "Yiming, which? " + ("b" * 372) + " https://x.org/issues?q=1.",
     "/tmp", True),
    # #308 nits 1-3 (nit 4 is MULTI_BLOCK_CASES; nit 5 removed in #319 / PR #325)
    ("nit 1: bare github.com path without scheme still blocks",
     "Yiming, see github.com/o/r/issues?q=1 now.", "/tmp", True),
    ("nit 2: full-width question mark U+FF1F is not counted",
     "Yiming, which option do you want\uff1f", "/tmp", False),
    ("nit 3: ? inside 4-space-indented code block still counts",
     "Yiming, example:\n\n    ok = input('go?')\n", "/tmp", True),
]
for tail in ("?!", "?:", "?.", "?,", "?\u201d", "?\U0001f642", "?|", "?~~",
             "?<br>", "?\u2013", "?_", "?__", "?Reply with A or B.", "?-",
             "?/", "?#", "?=", "?&", "?%"):
    ASK_CASES.append(("a question ending in " + repr(tail),
                      "Yiming, which option do you want" + tail, "/tmp", True))
for tail in ("?", "?**", "?*", "?_", "?\"", "?\u201d", "?)", "?.", "?,", "?!",
             "?:", "?;", "?]", "?<br>", "?|", "?\U0001f642", "?>"):
    ASK_CASES.append(("a question ending in a link and " + repr(tail),
                      "**Yiming, should I merge https://x.org/pull/5" + tail,
                      "/tmp", True))

failures = []


def _run_turn(sid, content, cwd="/tmp", grill=True):
    transcript = _tmp / (sid + ".jsonl")
    transcript.write_text(
        json.dumps({"type": "user", "message": {"role": "user", "content": "grill me"}}) + "\n"
        + json.dumps({"type": "assistant", "message": {
            "role": "assistant", "content": content}}) + "\n"
    )
    guard.STATE_DIR.mkdir(parents=True, exist_ok=True)
    if grill:
        guard.state_file(sid, "grill").write_text("1")
    data = {"session_id": sid, "transcript_path": str(transcript)}
    if cwd is not None:
        data["cwd"] = cwd
    return guard.check(data).get("decision") == "block"


for i, (name, reply, cwd, must_block, *grill) in enumerate(ASK_CASES):
    if _run_turn("ask%d" % i, [{"type": "text", "text": reply}], cwd, grill != [False]) != must_block:
        failures.append("ASK: %s (expected block=%s)" % (name, must_block))

# #308 nit 4: two text blocks in a turn (only the last text block is read)
MULTI_BLOCK_CASES = [
    ("nit 4: question in first block, answer in last block does not block",
     [{"type": "text", "text": "Which option?"},
      {"type": "text", "text": "I took option A."}], False),
    ("nit 4: answer in first block, question in last block blocks",
     [{"type": "text", "text": "I took option A."},
      {"type": "text", "text": "Which option?"}], True),
]
for i, (name, blocks, must_block) in enumerate(MULTI_BLOCK_CASES):
    if _run_turn("multi%d" % i, blocks) != must_block:
        failures.append("MULTI: %s (expected block=%s)" % (name, must_block))

# Ticket 319: grill mode ends at the first grill-mode turn that asks no
# question (no AskUserQuestion call and no "?" in prose).
_ASK = "ASK"
GRILL_END_CASES = [
    ("turn 2 of a grill: the tool asked, then a prose question",
     [_ASK, "Yiming, which option comes next?"], "/tmp", True),
    ("turn 2 of a grill: a blocked prose question, then another",
     ["Which option first?", "Which option next?"], "/tmp", True),
    ("turn 2 of a grill in a bot Home Chat",
     [_ASK, "Yiming, which option comes next?"], _BOT_HOME, True),
    ("a prose question after a grill turn that asked nothing",
     ["The plan is settled: option A.", "Which option do you want?"],
     "/tmp", False),
    ("an item card in a bot Home Chat after the grill ended",
     ["The plan is settled: option A.", _ITEM], _BOT_HOME, False),
    ("a ? only in code asks nothing, so the grill ends",
     ["I keep `x = a ? b : c`.", "Which option do you want?"], "/tmp", False),
    ("a ? only in a URL query asks nothing, so the grill ends",
     ["The list is at https://github.com/o/r/issues?q=is%3Aopen now.",
      "Which option do you want?"], "/tmp", False),
]
for i, (name, turns, cwd, must_block) in enumerate(GRILL_END_CASES):
    sid = "end%d" % i
    guard.state_file(sid, "grill").write_text("1")
    blocked = False
    for j, reply in enumerate(turns):
        content = ([{"type": "tool_use", "name": "AskUserQuestion", "input": {}},
                    {"type": "text", "text": "Yiming, I took option A."}]
                   if reply == _ASK else [{"type": "text", "text": reply}])
        transcript = _tmp / ("%s-%d.jsonl" % (sid, j))
        transcript.write_text(
            json.dumps({"type": "user", "message": {"role": "user", "content": "A"}}) + "\n"
            + json.dumps({"type": "assistant", "message": {
                "role": "assistant", "content": content}}) + "\n"
        )
        blocked = guard.check({"session_id": sid, "cwd": cwd,
                               "transcript_path": str(transcript)}).get("decision") == "block"
    if blocked != must_block:
        failures.append("GRILL END: %s (expected block=%s)" % (name, must_block))

# #308 linear-time performance: check() on 50,000 unbroken characters < 0.1 s
PERF_INPUTS = [
    ("50k unbroken letters", "a" * 50000, False),
    ("50k repeated scheme markers", "a://" * 12500, False),
    ("50k unbroken letters with trailing URL query",
     ("a" * 49975) + "https://x.org/a?q=1", False),
    ("50k unbroken letters with glued ? before URL",
     ("a" * 49975) + "?https://x.org/a?q=1", True),
]
for i, (name, text, must_block) in enumerate(PERF_INPUTS):
    sid = "perf%d" % i
    transcript = _tmp / (sid + ".jsonl")
    transcript.write_text(
        json.dumps({"type": "user", "message": {"role": "user", "content": "grill"}}) + "\n"
        + json.dumps({"type": "assistant", "message": {
            "role": "assistant", "content": [{"type": "text", "text": text}]}}) + "\n"
    )
    guard.STATE_DIR.mkdir(parents=True, exist_ok=True)
    guard.state_file(sid, "grill").write_text("1")
    t0 = time.monotonic()
    res = guard.check({"session_id": sid, "cwd": "/tmp", "transcript_path": str(transcript)})
    dt = time.monotonic() - t0
    if (res.get("decision") == "block") != must_block:
        failures.append("PERF: %s (expected block=%s)" % (name, must_block))
    if dt >= 0.1:
        failures.append("PERF: %s took %.4fs (>= 0.1s)" % (name, dt))

_tmpdir.cleanup()

total = len(ASK_CASES) + len(MULTI_BLOCK_CASES) + len(GRILL_END_CASES) + len(PERF_INPUTS)
if failures:
    print("\n".join(failures))
    print("\nRESULT: %d failed of %d cases" % (len(failures), total))
    sys.exit(1)
print("claude-md-guard-ask: %d cases pass (%d question, %d multi-block, %d grill end, %d perf)"
      % (total, len(ASK_CASES), len(MULTI_BLOCK_CASES), len(GRILL_END_CASES), len(PERF_INPUTS)))
