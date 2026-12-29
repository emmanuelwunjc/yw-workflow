#!/usr/bin/env python3
"""Stop hook: an Orca bot updates its `Needs you` items before the turn ends.

Bot home main sessions only. Mode 1 blocks a decision question left in chat alone.
Mode 2 blocks a boss bot that mailed a peer while its own matching item is open.
At most MAX_BLOCKS_PER_SESSION blocks per turn. Unreadable input, state, config
or CLI answers allow the turn. Off switch: `[rules] bot_needs_you_guard = false`.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_io  # noqa: E402

import bot_needs_you  # noqa: E402
import handrail_config  # noqa: E402
from bot_delegation_agy import is_agy_subagent  # noqa: E402
from bot_delegation_shell import HEREDOC_RE, ORCA_CMD_RE  # noqa: E402
from bot_handover_session import _exit_code_preserved, _split_shell_items  # noqa: E402
from bot_handover_turn import TAIL_BYTES, current_turn_info, turn_owes_no_reply  # noqa: E402
from claude_md_prose import prose_only, prune_state_dir, strip_url_query_marks  # noqa: E402

RULE = "bot_needs_you_guard"
MAX_BLOCKS_PER_SESSION = 2
STATE_TTL_SECONDS = 7 * 24 * 3600
CLI_DEADLINE_SECONDS, MAX_PAGES = 5.0, 10
ASK_TOOLS = ("ask_question", "AskUserQuestion")
CLEAR_STATUSES = ("in-progress", "waiting", "done", "canceled")
BOOL_FLAGS = ("--json", "--help", "--interrupt", "--full", "--all")
CHAT_ONLY = ("You ask the owner to decide something in chat only. Ask it with "
             "ask_question (AskUserQuestion), or put it on your item: `orca bot item set "
             "<number> --status needs-you --ask <question> --option <choice>`.")
STILL_OPEN = "You passed work to a peer bot and these `Needs you` items of yours are still open:"
STALE = ('\n  item {0} "{1}": `orca bot item set {0} --status in-progress` '
         'or `orca bot item done {0}`')

_CUES = re.compile(
    r"\bwhich (?:option|one|approach|path|design|should|would|do you)\b"
    r"|\b(?:should|shall) (?:i|we)\b|\bdo you (?:want|prefer)\b|\bcan you confirm\b"
    r"|\bwould you (?:like|prefer|rather)\b|\bplease (?:confirm|choose|pick|decide)\b"
    r"|\breply with\b|\byour (?:call|choice|decision)\b|\boption [a-d1-4] or\b"
    "|\u8bf7\u786e\u8ba4|\u8acb\u78ba\u8a8d|\u8bf7\u9009|\u8acb\u9078|\u8981\u4e0d\u8981"
    "|\u662f\u5426|\u54ea\u4e2a|\u54ea\u500b|\u54ea\u79cd|\u54ea\u4e00|\u8fd8\u662f|\u9084\u662f"
    "|\u53ef\u4ee5\u5417|\u53ef\u4ee5\u55ce|\u9700\u8981\u6211|\u4f60\u51b3\u5b9a|\u56de\u590d",
    re.IGNORECASE)
_OPTION_LINE = re.compile(r"^\s*(?:[-*]\s*)?(?:\d+[.)]|[A-Da-d][.)]|option [A-Da-d1-4]\b)\s*\S",
                          re.IGNORECASE | re.MULTILINE)


def _excluded(data, session_id):  # subagents and CLI terminal workers
    root = str(data.get("rootConversationId") or "").strip()
    return bool(any(data.get(k) for k in ("agent_id", "agentId", "parentConversationId",
                                          "parent_conversation_id"))
                or (root and session_id and root != session_id)
                or os.environ.get("ORCA_TERMINAL_ID", "").startswith("term_")
                or os.environ.get("ORCA_TASK_ID") or is_agy_subagent(data, session_id))


def _bot_home(cwd):
    home = Path(os.path.realpath(str(cwd)))
    roots = (os.environ.get("YW_ORCA_BOTS_DIR"), os.environ.get("ORCA_BOTS_DIR"), "~/.orca/bots")
    under = any(r and os.path.normcase(os.path.realpath(os.path.expanduser(r)))
                == os.path.normcase(str(home.parent)) for r in roots)
    markers = (home / "bot.json", home / "SOUL.md")
    return home if under and all(m.is_file() and not m.is_symlink() for m in markers) else None


def _own_names(home):
    """This bot's names: the `bot.json` name first, then the folder name."""
    try:
        name = str(json.loads((home / "bot.json").read_text(encoding="utf-8")).get("name") or "")
    except (OSError, ValueError, AttributeError):
        name = ""
    return [n for n in (name.strip(), home.name) if n]


def _boss_names():
    """Lower-cased boss names from YW_BOSS_BOT or a non-symlink user config file."""
    linked = any((Path.home() / n).is_symlink() for n in handrail_config.BASENAMES)
    if linked and not os.environ.get("YW_BOSS_BOT", "").strip():
        return set()
    return {n.casefold() for n in bot_needs_you.boss_names()}


def _read_entries(path):
    with open(path, "rb") as fh:
        fh.seek(max(0, fh.seek(0, 2) - TAIL_BYTES))
        lines = fh.read().splitlines()
    entries = []
    for raw in lines:
        try:
            entry = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if isinstance(entry, dict) and not (entry.get("isSidechain") or entry.get("isMeta")):
            entries.append(entry)
    return entries


def _load_turn(payload):
    """Return (path read, prompt blocks, entries after the prompt)."""
    transcript = payload.get("transcript_path") or payload.get("transcriptPath")
    if not isinstance(transcript, str) or not os.path.isfile(transcript):
        return "", [], []
    path, entries = Path(transcript), _read_entries(transcript)
    full = path.with_name("transcript_full.jsonl")
    if full.is_file() and any({"content", "tool_calls"} & set(e.get("truncated_fields") or [])
                              for e in entries):
        path, entries = full, _read_entries(full)
    start, blocks = -1, []
    for pos, entry in enumerate(entries):
        if entry.get("type") == "USER_INPUT":
            start, blocks = pos, [str(entry.get("content") or "")]
        elif entry.get("type") == "user":
            found = [str(b.get("text") or "") for b in _blocks(entry) if b.get("type") == "text"]
            if any(t.strip() for t in found):
                start, blocks = pos, found
    return str(path), blocks, entries[start + 1:]


def _blocks(entry):
    content = (entry.get("message") or {}).get("content")
    content = [{"type": "text", "text": content}] if isinstance(content, str) else content
    return [b for b in content or [] if isinstance(b, dict)]


def _turn_activity(entries):
    """Return (asked, successful shell commands, assistant texts) of a turn."""
    asked, commands, texts, pending, queue = False, [], [], {}, []
    for entry in entries:
        kind = entry.get("type")
        if kind in ("assistant", "user"):
            for b in _blocks(entry):
                if b.get("type") == "text" and kind == "assistant":
                    texts.append(str(b.get("text") or ""))
                elif b.get("type") == "tool_use":
                    asked = asked or b.get("name") in ASK_TOOLS
                    if b.get("name") in ("Bash", "PowerShell"):
                        pending[b.get("id")] = (b.get("input") or {}).get("command")
                elif b.get("type") == "tool_result" and b.get("tool_use_id") in pending:
                    command, out = pending.pop(b["tool_use_id"]), b.get("content")
                    if isinstance(out, list):
                        out = "".join(str(x.get("text") or "") for x in out if isinstance(x, dict))
                    failed = str(out or "").lstrip().startswith(("error:", "PreToolUse:"))
                    commands += [] if failed or b.get("is_error") is True else [command]
        elif kind == "PLANNER_RESPONSE":
            texts += [str(entry["content"])] if entry.get("content") else []
            for call in (c for c in entry.get("tool_calls") or [] if isinstance(c, dict)):
                asked = asked or call.get("name") in ASK_TOOLS
                args = call.get("args") if call.get("name") == "run_command" else None
                queue.append(args.get("CommandLine") if isinstance(args, dict) else None)
        elif kind == "GENERIC" and queue:
            command, out = queue.pop(0), str(entry.get("content") or "")
            if ("Command exited with code 0." in out
                    and not re.search(r"\nCommand output:\s*\nerror:", out)):
                commands.append(command)
    return asked, [c for c in commands if isinstance(c, str)], texts


def _parse_args(words):
    """Split CLI words into (positionals, {flag: value})."""
    pos, flags, i = [], {}, 0
    while i < len(words):
        word, i = words[i], i + 1
        if not word.startswith("--"):
            pos.append(word)
            continue
        name, eq, value = word.partition("=")
        if not eq and name not in BOOL_FLAGS and i < len(words) and not words[i].startswith("--"):
            value, i = words[i], i + 1
        flags[name] = value
    return pos, flags


def _invocations(commands):
    """Yield (is ask.sh, positionals, flags) for each `orca` or `ask.sh` call."""
    orca = {"orca", "orca.exe", Path(os.environ.get("ORCA_CLI_COMMAND") or "orca").name}
    for command in commands:
        items = _split_shell_items(HEREDOC_RE.sub(lambda m: m["head"] + m["tail"], command))
        for index, (kind, words) in enumerate(items or []):
            if kind != "seg" or not _exit_code_preserved(items, index):
                continue
            while words and (re.match(r"[A-Za-z_]\w*=", words[0]) or words[0] in ("bash", "sh")):
                words.pop(0)
            exe = words[0].replace("\\", "/") if words and "--help" not in words else ""
            ask = exe.endswith("needs-you/ask.sh")
            if exe and (ask or exe.rsplit("/", 1)[-1] in orca or ORCA_CMD_RE.match(words[0])):
                yield (ask,) + _parse_args(words[1:])


def _summarize(commands, own):
    """Return (set needs-you, {(peer, item id)} mailed, {cleared item numbers})."""
    needs, sends, cleared = False, set(), set()
    for ask, pos, flags in _invocations(commands):
        status = flags.get("--status", "").replace("_", "-")
        numbers = [p.lstrip("#") for p in pos[3:4]]
        if ask or pos[:3] == ["bot", "item", "set"]:
            needs = needs or status == "needs-you"
            cleared.update(numbers if not ask and status in CLEAR_STATUSES else [])
        elif pos[:3] in (["bot", "item", "done"], ["bot", "item", "cancel"]):
            cleared.update(numbers)
        elif pos[:2] == ["orchestration", "send"]:
            to = flags.get("--to", "")
            peer = to[4:].strip() if to.startswith("bot:") else ""
            if (peer and peer.casefold() not in own and flags.get("--type") != "status"
                    and not {"--on", "--on-client"} & set(flags)):
                sends.add((peer, flags.get("--item", "").lstrip("#")))
    return needs, sends, cleared


def _asks_decision(message):
    """True when the prose asks the owner to decide something."""
    prose = strip_url_query_marks(prose_only(message))
    prose = "\n".join(x for x in prose.splitlines() if not x.lstrip().startswith(">"))
    paragraphs = re.split(r"\n\s*\n", prose)
    for index, paragraph in enumerate(paragraphs):
        near = "\n".join(paragraphs[max(0, index - 1):index + 2])
        if re.search("[?\uff1f]", paragraph) and (
                _CUES.search(near) or len(_OPTION_LINE.findall(near)) >= 2):
            return True
    return False


def _open_items(bot, run):
    """This bot's open `Needs you` items, or None when Orca cannot say."""
    name = os.environ.get("ORCA_CLI_COMMAND") or "orca"
    argv = [shutil.which(name) or name, "bot", "item", "list", "--bot", bot,
            "--status", "needs_you", "--json", "--limit", "100"]
    deadline, items, cursor = time.monotonic() + CLI_DEADLINE_SECONDS, [], None
    try:
        for _ in range(MAX_PAGES):
            done = run(argv + (["--cursor", cursor] if cursor else []), capture_output=True,
                       encoding="utf-8", errors="replace",
                       timeout=max(0.01, deadline - time.monotonic()))
            if done.returncode != 0:
                return None
            result = json.loads(done.stdout)["result"]
            items += [i for i in result["items"] if isinstance(i, dict)]
            if not (cursor := result.get("nextCursor")):
                break
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return None
    return items


def _mentions(item, peer, item_id):
    """True when title, description or links name the peer (CJK may touch it) or the item."""
    links = [v for link in item.get("links") or [] if isinstance(link, dict)
             for v in link.values() if isinstance(v, str)]
    text = "\n".join([str(item.get("title") or ""), str(item.get("description") or "")] + links)
    wanted = [r"(?<![A-Za-z0-9_-])%s(?![A-Za-z0-9_-])" % re.escape(peer)]
    if item_id:
        ref = r"(?<![A-Za-z0-9_])(?:item\s*#?\s*|(?<![A-Za-z0-9_/])(?<!PR )#)%s(?![A-Za-z0-9_])"
        wanted.append(ref % re.escape(item_id))
    return item_id in links or any(re.search(w, text, re.IGNORECASE) for w in wanted)


def _take_block(session_id, turn_key):
    """Count one block for this turn. False when the cap is spent or unreliable."""
    base = os.environ.get("YW_HARNESS_STATE_DIR") or Path.home() / ".claude" / "state"
    folder = Path(base) / "bot-needs-you-guard"
    path = folder / (re.sub(r"[^A-Za-z0-9_-]", "", session_id)[:128] or "default")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if folder.is_symlink() or path.is_symlink():
            return False
        try:
            counts = dict(json.loads(path.read_text(encoding="utf-8")))
        except (FileNotFoundError, ValueError, TypeError):
            counts = {}
        count = counts.get(turn_key, 0)
        if not isinstance(count, int) or count >= MAX_BLOCKS_PER_SESSION:
            return False
        counts[turn_key] = count + 1
        path.write_text(json.dumps(counts), encoding="utf-8")
    except OSError:
        return False
    prune_state_dir(folder, STATE_TTL_SECONDS)
    return True


def evaluate(payload, run=subprocess.run):
    """Return the Stop block for one hook payload, or None to allow."""
    if not isinstance(payload, dict) or payload.get("stop_hook_active"):
        return None
    session_id = str(payload.get("session_id") or payload.get("conversationId") or "").strip()
    home = _bot_home(payload.get("cwd") or os.getcwd())
    if home is None or _excluded(payload, session_id):
        return None
    citation = ""
    try:
        config = handrail_config.load(str(home))
        if not config.enabled(RULE):
            return None
        citation = config.citation()
    except Exception as exc:
        sys.stderr.write("handrail: config unreadable (%s), enforcing %s defaults\n"
                         % (handrail_config.safe_error(exc), RULE))

    path, blocks, entries = _load_turn(payload)
    asked, commands, texts = _turn_activity(entries)
    message = str(payload.get("last_assistant_message") or "").strip() or "\n\n".join(texts).strip()
    if message == "NO_REPLY" or turn_owes_no_reply(blocks):
        return None
    names = _own_names(home)
    own = {n.casefold() for n in names}
    needs, sends, cleared = _summarize(commands, own)

    problems = [CHAT_ONLY] if not (asked or needs) and _asks_decision(message) else []
    if sends and own & _boss_names():
        free = bot_needs_you.independent_names(home.parent)  # plain mail
        sends = {s for s in sends if s[0].casefold() not in free}
        stale = [i for i in _open_items(names[0], run) or []
                 if str(i.get("number")) not in cleared
                 and any(_mentions(i, peer, item_id) for peer, item_id in sends)]
        if stale:
            problems.append(STILL_OPEN + "".join(
                STALE.format(i.get("number"), str(i.get("title") or "")[:120]) for i in stale))
    if not problems or not _take_block(session_id,
                                       current_turn_info(path, lambda _command: False)[0]):
        return None
    reason = "bot-needs-you-guard: " + "\n".join(problems) + " " + citation
    return {"decision": "block", "reason": reason.strip()}


def main():
    payload = hook_io.event_or_exit(__file__, "Stop")
    try:
        out = evaluate(payload)
        if out:
            print(json.dumps(out))
    except Exception as exc:  # a broken guard must never hold a turn open
        sys.stderr.write("bot-needs-you-guard: skipped (%s)\n" % type(exc).__name__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
