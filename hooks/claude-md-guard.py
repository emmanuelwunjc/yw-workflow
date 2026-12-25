#!/usr/bin/env python3
"""
CLAUDE.md guard. Mechanically enforces three standing rules from a user CLAUDE.md
that prose alone kept failing to hold.

WHY THIS EXISTS
    All three rules below were stated in that CLAUDE.md for months and violated anyway,
    most recently on 2026-08-03. Per CLAUDE.md section 3 ("the fix is a
    mechanism, not a stronger sentence"), restating them harder is not a fix.
    This hook is the mechanism.

RULE 1 - AskUserQuestion for interview-style questions (CLAUDE.md section 6)
    Root cause of the repeat failures: a skill body (e.g. the mattpocock
    `grilling` skill) is injected into the turn mid-conversation, at far higher
    recency than CLAUDE.md. Its wording ("ask the questions one at a time")
    specifies no format, so prose wins over the older CLAUDE.md instruction.
    Two layers counter that:
      remind -> re-inject the rule at the SAME recency as the skill text.
      check  -> refuse to end the turn if a grill-mode turn still asked in prose.
    The check skips a "?" in code (ticket 303) and a "?" starting a URL query
    (ticket 308). Grill mode ends at the first grill-mode turn that asks no
    question (ticket 319, see check).
    A prior attempt to fix this with a memory file failed twice over: memory is
    advisory, and that one was scoped to a single project so it never loaded
    elsewhere. Hence a global hook.

RULE 2 - No em-dashes (CLAUDE.md section 1)
    Near-zero false positive: a literal character match. Code fences and inline
    code are stripped first, so quoting a file that contains an em-dash (several
    repo READMEs do) does not trip it.

RULE 3 - No negation-then-correction (CLAUDE.md section 1)
    Tuned for precision over recall, because a false positive BLOCKS a turn and
    burns one of two block slots, which then stops RULE 2 from being enforced
    for the rest of the session. Every pattern requires the substituted claim to
    be present, so a plain negative ("Not yet.", "the build is not green") never
    trips. It therefore misses forms it could catch. That trade is deliberate:
    two earlier versions matched on the negative alone and tripped on roughly
    half of ordinary engineering prose, measured twice.

WIRING (all three rules)
    hooks/hooks.json in this plugin, under ${CLAUDE_PLUGIN_ROOT}.
    UserPromptSubmit -> claude-md-guard.py remind
    Stop             -> claude-md-guard.py check

SAFETY
    Each rule carries its own MAX_BLOCKS_PER_SESSION budget, so the negation
    heuristic can never spend the em-dash rule's slots and switch off a
    near-zero-false-positive literal match. Honors
    stop_hook_active, so it cannot trap a session in a loop. Any parse failure
    returns "no opinion" (empty output) rather than blocking.
"""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_io  # noqa: E402
try:
    import handrail_config
except Exception:  # a missing or broken config must not disarm the guard
    handrail_config = None

import claude_md_negation as _negation_mod  # noqa: E402
from claude_md_negation import NEGATION_PATTERNS  # noqa: E402
from claude_md_prose import (  # noqa: E402
    ASKUSER_PROBLEM,
    EM_DASH,
    EMDASH_PROBLEM,
    GRILL_TRIGGER,
    INLINE_CODE,
    NEGATION_PROBLEM,
    REMINDER,
    last_assistant_turn,
    prose_only,
    prune_state_dir,
    scan_files,
    strip_fences,
    strip_url_query_marks,
    texts_and_tools,
)


def find_negation(text):
    """Delegate with module NEGATION_PATTERNS so selftests can mutate it."""
    return _negation_mod.find_negation(text, NEGATION_PATTERNS)


def _policy(ci=False):
    """Effective policy, or None when it cannot be read.

    None means "enforce everything on by default, cite nothing": a config that
    fails to load is a reason to keep guarding, never a reason to stop.
    """
    if handrail_config is None:
        return None
    try:
        return handrail_config.load(ci=ci)
    except Exception as exc:
        # The kind of failure, never the parser's message: that message quotes
        # the config back, and a TOML key is arbitrary text of unbounded length
        # reaching a block reason the model reads as an instruction.
        sys.stderr.write("handrail: config unreadable (%s), enforcing "
                         "defaults\n" % handrail_config.safe_error(exc))
        return None


def _on(policy, rule):
    return True if policy is None else policy.enabled(rule)


def _safe_path(value):
    if handrail_config:
        return handrail_config.safe_path(value)
    return re.sub(r"[^A-Za-z0-9._/-]", "?", str(value))


def _safe_error(exc):
    return (handrail_config.safe_error(exc) if handrail_config
            else type(exc).__name__)


def _cite(policy):
    citation = policy.citation() if policy else ""
    return (" " + citation) if citation else ""


STATE_DIR = Path.home() / ".claude" / "state" / "claude-md-guard"
MAX_BLOCKS_PER_SESSION = 2
STATE_TTL_SECONDS = 7 * 24 * 3600


def read_input():
    try:
        return json.loads(hook_io.read_input())
    except Exception:
        return {}


def state_file(session_id, name):
    return STATE_DIR / f"{session_id}.{name}"


def remind(data):
    prompt = data.get("prompt") or ""
    if not GRILL_TRIGGER.search(prompt):
        return {}
    # Same switch as the Stop-hook half. Injecting the format reminder while the
    # check that enforces it is off would be an instruction with no gate behind
    # it, which is what this package exists to stop shipping.
    if not _on(_policy(), "ask_user_question"):
        return {}

    session_id = data.get("session_id") or "unknown"
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        state_file(session_id, "grill").write_text("1")
        prune_state_dir(STATE_DIR, STATE_TTL_SECONDS)
    except OSError:
        pass  # reminder still worth injecting even if the flag write fails

    return {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": REMINDER,
        }
    }


def check(data):
    # The harness sets this when it is re-running us after a block. Bail out so
    # a block can never chain into a loop.
    if data.get("stop_hook_active"):
        return {}

    # The transcript is written late, so it can lack the final reply (#156). The
    # event carries that reply. The transcript still gives the rest of the turn.
    final = data.get("last_assistant_message")
    final = final if isinstance(final, str) else ""

    policy = _policy()
    session_id = data.get("session_id") or "unknown"
    turn = last_assistant_turn(data.get("transcript_path") or "")
    texts, tools = texts_and_tools(turn)
    # A reply can be many text blocks. White space is ignored, so the way they are joined does not matter.
    # A blank block is left out: it must not become the last text of the turn.
    texts = [t for t in texts if t.strip()]
    said = "".join(final.split())
    tail, size = [], 0  # the last blocks, up to the length of the reply
    for text in reversed(texts):
        if size >= len(said):
            break
        tail.append("".join(text.split()))
        size += len(tail[-1])
    if said and "".join(reversed(tail)) != said:
        texts.append(final)
    if not texts:
        return {}

    def budget(rule):
        f = state_file(session_id, "blocks" if rule == "emdash" else rule)
        try:
            return f, int(f.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return f, 0

    # Separate budgets per rule. A shared counter let the negation heuristic
    # spend the em-dash rule's slots, so one wrong negation block could switch
    # off a near-zero-false-positive literal match for the rest of the session.
    spent = {rule: budget(rule) for rule in ("emdash", "negation", "askuser")}
    problems, charged = [], []
    prose = prose_only("\n".join(texts))

    if (_on(policy, "em_dash") and EM_DASH in prose
            and spent["emdash"][1] < MAX_BLOCKS_PER_SESSION):
        charged.append("emdash")
        problems.append(EMDASH_PROBLEM % _cite(policy))

    negation = (find_negation(prose)
                if _on(policy, "negation")
                and spent["negation"][1] < MAX_BLOCKS_PER_SESSION else None)
    if negation:
        charged.append("negation")
        label, quote = negation
        problems.append(NEGATION_PROBLEM % (label, quote, _cite(policy)))

    # Ticket 319: grill mode ends at the first grill-mode turn that asks no
    # question, through the tool or in prose. A grill asks every turn, so its
    # turn 2 (the owner answers "A", the next question follows) stays checked.
    # URL-query "?" replacement runs before the 400-char tail slice so a long
    # URL spanning the boundary keeps its scheme and does not false-block.
    grill_flag = state_file(session_id, "grill")
    if (_on(policy, "ask_user_question") and grill_flag.exists()
            and tools.isdisjoint(("AskUserQuestion", "ask_question"))):
        tail = strip_url_query_marks(prose_only(texts[-1])).strip()[-400:]
        if "?" not in tail:
            try:
                grill_flag.unlink()
            except OSError:
                pass
        elif spent["askuser"][1] < MAX_BLOCKS_PER_SESSION:
            charged.append("askuser")
            problems.append(ASKUSER_PROBLEM % _cite(policy))

    if not problems:
        return {}

    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        for rule in charged:
            f, n = spent[rule]
            f.write_text(str(n + 1))
    except OSError:
        pass

    return {"decision": "block", "reason": "\n\n".join(problems)}


def scan(paths):
    return scan_files(paths, _safe_path, _safe_error, find_negation)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    # scan takes paths on argv and never reads stdin: CI has no hook payload,
    # and blocking on a stdin read would hang the job.
    if mode == "scan":
        return 1 if scan(sys.argv[2:]) else 0
    data = read_input()
    if mode == "remind":
        result = remind(data)
    elif mode == "check":
        result = check(data)
    else:
        sys.stderr.write("usage: claude-md-guard.py {remind|check|scan FILE...}\n")
        return 0
    if result:
        json.dump(result, sys.stdout)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        # A guard that crashes must never break the session. Fail open.
        #
        # CI is the opposite: a scan that crashed proved nothing, and exiting 0
        # would turn a required check into a rubber stamp. Fail closed there.
        if len(sys.argv) > 1 and sys.argv[1] == "scan":
            raise
        sys.exit(0)
