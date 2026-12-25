#!/usr/bin/env python3
"""Tell an Orca bot Home Chat to hand over and run `orca bot new-chat` itself.

Issue #336 and #458. A bot Home Chat gets mail all day, so it never has the
one long turn that context-handoff.py's wind-down expects. Only the Home Chat
can run `orca bot new-chat`. Near `near_percent` (80%) of context-handoff.py's
wind-down line (`first_percent`, 30%) when at least `min_hours` (4) old, or
at the limit regardless of age, the hook prompts two stages:

1. No fresh non-symlink handoff newer than chat start named in MEMORY.md:
   archive any prior memory/HANDOFF.md to memory/archive/handoff-<ts>.md,
   rewrite memory/HANDOFF.md in place, and keep one undated MEMORY.md pointer.
2. Both exist: deliver any owed reply or plan to the owner first, then run
   `orca bot new-chat` when no owner reply is owed in the current turn.

UserPromptSubmit repeats the notice; PostToolBatch sends stage 2 once.
PreToolUse (`Bash`) guards `orca bot new-chat` once per turn against missing
handoffs or pending owner replies. SessionStart injects non-empty
memory/HANDOFF.md into fresh Home Chats (via bot_handover_session.py).

A bot Home Chat is a main-thread session whose cwd is ~/.orca/bots/<name>/
with bot.json and that `orca bot chats --all --json` marks `self` and `home`.
After `orca bot new-chat`, Orca marks the old chat closed and the hook stays
silent. When `orca bot chats` fails, the notice still comes with UNSURE.
Never fails the turn: any error prints nothing. Config in .handrail.toml:
[rules] bot_handover, and [bot_handover] near_percent, min_hours, and
handoff_glob.
"""
import datetime
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hook_io  # noqa: E402
import bot_handover_session  # noqa: E402
try:
    import handrail_config
except Exception:  # a broken config module still leaves the defaults below
    handrail_config = None

try:  # the context reading and the limit come from context-handoff.py
    _spec = importlib.util.spec_from_file_location(
        "context_handoff", HERE / "context-handoff.py")
    context_handoff = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(context_handoff)
except Exception:  # without it there is no size to read: see respond()
    context_handoff = None

RULE = "bot_handover"
# The same values as handrail_config.VALUE_DEFAULTS, for when it fails to load.
DEFAULTS = {"near_percent": 80, "min_hours": 4,
            "handoff_glob": "memory/HANDOFF.md"}
VALID = {"near_percent": lambda v: type(v) is int and 0 < v <= 100,
         "min_hours": lambda v: type(v) is int and v >= 0,
         "handoff_glob": lambda v: (isinstance(v, str) and v.strip() != ""
                                    and not v.startswith("/"))}
HEAD_LINES = 50  # the chat's start time is on one of its first lines
CHATS_TIMEOUT = 10  # seconds; `orca bot chats --json` takes about 0.3

WRITE = (
    "This bot Home Chat is at %(size)dk tokens of context%(why)s. Hand over "
    "now. Finish or park the step in hand, and put open work on items. "
    "Move any prior memory/HANDOFF.md snapshot into "
    "memory/archive/handoff-<YYYY-MM-DD-HHMMSS>.md, then rewrite %(glob)s "
    "in place in this bot home: what is done, what waits on the owner, "
    "what you wait on and the event that wakes it, and the first three "
    "steps for the next chat. Write the command that derives a number, "
    "never the number. Keep at most one undated pointer line in MEMORY.md "
    "(`- Current Home Chat handover: memory/HANDOFF.md`), and never append "
    "per-restart dated handover lines to MEMORY.md. If this turn still owes "
    "a reply or plan to the owner, deliver that reply first. The next notice "
    "gives the command that starts the new chat.")
CLEAR = (
    "This bot Home Chat is at %(size)dk tokens of context%(why)s, and "
    "%(file)s is written and named in MEMORY.md. Reply-first rule: if this "
    "turn still owes a reply or plan to the owner, deliver that reply first "
    "and end this turn without running `orca bot new-chat` (calling it "
    "mid-turn swallows the pending reply and marks unread agent requests as "
    "interrupted). Once any owed owner reply is delivered (or when this turn "
    "owes no owner reply), finish any tool calls and worker replies, then run "
    "`orca bot new-chat` as the last step. Only this chat can run it.")
# context-handoff.py gives its own wind-down notice at the same limit. Its
# text is for a work session, so a Home Chat is told which one to follow.
FOLLOW = (" In a bot Home Chat, this handover is how you follow the wind-down "
          "notice: the handoff goes in this bot home, and the new chat is the "
          "fresh session.")
UNSURE = (" This hook could not ask `orca bot chats --all --json` whether "
          "this chat is the Home Chat. Run `\"${ORCA_CLI_COMMAND:-orca}\" bot "
          "chats --json` and read the row marked self: act on this notice "
          "only when that row is home.")
AT_LIMIT = (", at or past the ~%(limit)dk limit. The limit wins over the "
            "once-every-%(hours)d-hours guard")
NEAR = ", near the ~%(limit)dk limit, and this chat is over %(hours)d hours old"


def settings():
    """(enabled, values). A config that cannot be read means defaults."""
    try:
        cfg = handrail_config.load()
        enabled = cfg.enabled(RULE)
        values = {key: cfg.value(RULE, key) for key in DEFAULTS}
    except Exception:
        return True, dict(DEFAULTS)
    return enabled, {key: val if VALID[key](val) else DEFAULTS[key]
                     for key, val in values.items()}


def bot_home(cwd):
    """The bot home this cwd is, or None."""
    if not cwd:
        return None
    # ponytail: the cwd must be the bot home itself. A Home Chat that has cd'd
    # into a subfolder gets no notice that turn. Read the transcript's project
    # folder instead if that ever happens.
    path = Path(cwd).resolve()
    bots = (Path.home() / ".orca" / "bots").resolve()
    if path.parent == bots and (path / "bot.json").is_file():
        return path
    return None


def is_home_chat(timeout=None):
    """True or False from `orca bot chats --all --json`, or None on error.
    Run from a bot's chat, it marks that chat `self`, and the Home Chat
    `home`."""
    command = os.environ.get("ORCA_CLI_COMMAND") or "orca"
    wait = CHATS_TIMEOUT if timeout is None else timeout
    try:
        out = subprocess.run([command, "bot", "chats", "--all", "--json"],
                             capture_output=True, encoding="utf-8", errors="replace",
                             timeout=wait).stdout
        chats = json.loads(out)["result"]["chats"]
        mine = [c for c in chats if c.get("self") is True]
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            subprocess.SubprocessError):
        return None
    if len(mine) != 1:
        return None
    return mine[0].get("home") is True and mine[0].get("closed") is not True


def chat_start(transcript):
    """Epoch seconds of the transcript's first timestamp, else its mtime."""
    with open(transcript, encoding="utf-8", errors="replace") as fh:
        for _, raw in zip(range(HEAD_LINES), fh):
            try:
                entry = json.loads(raw)
                stamp = entry.get("timestamp") or entry.get("created_at")
                # Python < 3.11 rejects Z; 3.9/3.10 accept <=6 fractional digits.
                stamp = re.sub(r"\.(\d{6})\d+", r".\1", stamp).replace("Z", "+00:00")
                return datetime.datetime.fromisoformat(stamp).timestamp()
            except (ValueError, TypeError, AttributeError):
                continue
    # ponytail: the mtime is about now, so below the limit the age guard holds
    # the notice back. At the limit it still comes.
    return Path(transcript).stat().st_mtime


def fresh_handoff(home, glob, since):
    """The newest non-symlink handoff newer than `since` named in MEMORY.md."""
    try:
        memory = (home / "MEMORY.md").read_text(encoding="utf-8")
    except OSError:
        return None
    home_resolved = home.resolve()
    candidates = []
    for p in home.glob(glob):
        if p.is_symlink() or p.parent.is_symlink():
            continue
        try:
            st = p.stat()
            if not p.is_file() or st.st_size == 0 or st.st_mtime <= since:
                continue
            p.resolve().relative_to(home_resolved)
        except (OSError, ValueError):
            continue
        candidates.append((st.st_mtime, p))
    for _, path in sorted(candidates, key=lambda item: item[0], reverse=True):
        rel = path.relative_to(home).as_posix()
        if rel in memory:
            return rel
    return None


def state_path(session):
    """Per-session state path under YW_HARNESS_STATE_DIR or ~/.claude/state."""
    name = "".join(c for c in str(session) if c.isalnum() or c in "-_")
    if not name:
        return ""
    override = os.environ.get("YW_HARNESS_STATE_DIR")
    base = Path(override) if override else (Path.home() / ".claude" / "state")
    return base / "bot-handover" / name


def _context_usage(data, transcript):
    if context_handoff is None or not isinstance(transcript, str) or not transcript:
        return None
    found = context_handoff.context_tokens(transcript)
    if found is None:
        return None
    tokens, model = found
    if not model and isinstance(data.get("model_name"), str) and data["model_name"] != "auto":
        model = data["model_name"]
    wind = context_handoff.settings()[1]
    limit = context_handoff.window(wind, model) * wind["first_percent"] // 100
    return tokens, limit


def respond(data, now):
    """The JSON object to print for this event, or None to stay silent."""
    event = data.get("hook_event_name", "UserPromptSubmit")
    if event == "SessionStart":
        return bot_handover_session.session_start_response(
            data, is_home_chat, bot_home, settings)
    if event == "PreToolUse":
        return bot_handover_session.pre_tool_use_response(data, now, {
            "bot_home": bot_home, "settings": settings,
            "is_home_chat": is_home_chat, "state_path": state_path,
            "context_usage": _context_usage, "chat_start": chat_start,
            "fresh_handoff": fresh_handoff, "context_handoff": context_handoff,
        })
    session = data.get("session_id")
    if not session or data.get("agent_id") or context_handoff is None:
        return None
    home = bot_home(data.get("cwd"))
    if home is None:
        return None
    enabled, cfg = settings()
    if not enabled:
        return None
    usage = _context_usage(data, data.get("transcript_path"))
    if usage is None:
        return None
    tokens, limit = usage
    if tokens * 100 < limit * cfg["near_percent"]:
        return None
    start = chat_start(data["transcript_path"])
    at_limit = tokens >= limit
    if not at_limit and now - start < cfg["min_hours"] * 3600:
        return None
    handoff = fresh_handoff(home, cfg["handoff_glob"], start)
    state = state_path(session)
    state_obj = bot_handover_session.read_bot_state(state)
    # PostToolBatch: once per chat, and only stage 2.
    if event == "PostToolBatch" and (not handoff or not state
                                     or state_obj.get("asked")):
        return None
    home_chat = is_home_chat()  # slow check: every return above it is cheap
    if home_chat is False:
        return None
    if event == "PostToolBatch":
        state_obj["asked"] = now
        context_handoff.write_state(state, state_obj, now)
    fill = {"size": tokens // 1000, "limit": limit // 1000, "file": handoff,
            "hours": cfg["min_hours"], "glob": cfg["handoff_glob"]}
    fill["why"] = (AT_LIMIT if at_limit else NEAR) % fill
    text = (CLEAR if fill["file"] else WRITE) % fill
    if at_limit:
        text += FOLLOW
    if home_chat is None:
        text += UNSURE
    return {"hookSpecificOutput": {"hookEventName": event,
                                   "additionalContext": text}}


def main(stdin_text, now):
    """What to print. Any failure prints nothing: it never fails the turn."""
    try:
        out = respond(json.loads(stdin_text), now)
        return json.dumps(out) if out else ""
    except Exception:
        return ""


if __name__ == "__main__":
    event = hook_io.event_or_exit(__file__, *sys.argv[1:2])
    sys.stdout.write(main(json.dumps(event), time.time()))
    sys.exit(0)
