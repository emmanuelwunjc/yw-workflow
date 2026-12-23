#!/usr/bin/env python3
"""Turn-state and reply-obligation helpers for bot_handover_session.py.

Reads the active turn from a Claude Code or Antigravity (`agy`) transcript tail
using a stable turn key (`uuid` / `step_index` / prompt hash, never a tail line
index that shifts once the file exceeds TAIL_BYTES), checks whether an earlier
tool call succeeded on `orca bot reply`, `orca orchestration reply`, or `orca
orchestration send`, and finds the newest prompt that asks for an answer. Orca
nudges, harness notes and no-reply mail add no reply duty and remove none.
"""
import hashlib
import json
import re

TAIL_BYTES = 2 * 1024 * 1024
_NEW_CHAT_REQ = re.compile(r"\b(new-chat|handover|hand over)\b", re.IGNORECASE)
_MAIL_HEADER_RE = re.compile(r"^──── From: .+ \(([^()\n]+)\) ────$", re.MULTILINE)
_ORCA_NOTICE_PREFIXES = (
    "[Orca:",
    "[Orca event:",
    "[Orca rules update:",
    "[Your MEMORY.md",
    "[Your SOUL.md",
    "[Your memory/",
)
_NO_REPLY_MAIL_TYPES = {"status", "worker_done", "merge_ready"}
# Prompts the harness writes itself.
_HARNESS_PREFIXES = ("Stop hook feedback:", "<task-notification>")
# The lines the Orca CLI prints when a reply or send went out.
_SENT_PROOF = re.compile(
    r"^(?:messageId=msg_|Sent msg_|Replied msg_|Posted to |Queued for |"
    r"Sent; Orca Cloud will post|Sent the card;|Posted the card )", re.MULTILINE)
# Its failure lines. One outweighs a success line in the same output, because
# `reply | tail -1; cat log` can print an error and then an old success line.
_FAILED_SEND = re.compile(
    r'^\s*(?:error:|Nothing was posted|(?:\{.*)?"ok":\s*false)',
    re.IGNORECASE | re.MULTILINE)


def _tool_result_text(block):
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            b.get("text", "") for b in content
            if isinstance(b, dict) and b.get("type") == "text" and b.get("text")
        )
    return ""


def _sent(text, exit_shown, exit_ok):
    """True when `text`, the output of a reply or send, shows it went out."""
    if _FAILED_SEND.search(text):
        return False
    return bool(_SENT_PROOF.search(text)) or (exit_shown and exit_ok)


def _reply_delivered(entries, reply_kind_fn):
    """True when a tool call in `entries` succeeded on Orca reply/send.

    `reply_kind_fn(command)` is True when the command's exit code is the
    reply's, False when a pipe or `;` hides it (then only Orca's own success
    line counts), and None when the command sends nothing.
    """
    pending_cc = {}
    pending_agy = []
    for entry in entries:
        etype = entry.get("type")
        if etype == "assistant":
            for block in (entry.get("message") or {}).get("content") or []:
                if (isinstance(block, dict) and block.get("type") == "tool_use"
                        and block.get("name") == "Bash"):
                    cmd = (block.get("input") or {}).get("command") or ""
                    kind = reply_kind_fn(cmd)
                    if kind is not None and block.get("id"):
                        pending_cc[block["id"]] = kind
        elif etype == "user":
            content = (entry.get("message") or {}).get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_result":
                    continue
                tid = block.get("tool_use_id")
                if tid not in pending_cc:
                    continue
                exit_shown = pending_cc.pop(tid)
                txt = _tool_result_text(block).lstrip()
                if not txt.startswith("PreToolUse:") and _sent(
                        txt, exit_shown, block.get("is_error") is not True):
                    return True
        elif etype == "PLANNER_RESPONSE":
            for tc in entry.get("tool_calls") or []:
                if isinstance(tc, dict):
                    cmd = (tc.get("args") or {}).get("CommandLine") or ""
                    pending_agy.append(
                        reply_kind_fn(cmd) if tc.get("name") == "run_command" else None
                    )
        elif etype == "GENERIC" and pending_agy:
            exit_shown = pending_agy.pop(0)
            txt = str(entry.get("content") or "")
            if exit_shown is not None and _sent(
                    txt, exit_shown, "Command exited with code 0." in txt):
                return True
    return False


def current_turn_info(transcript_path, reply_kind_fn):
    """Return `(turn_key, blocks, settled)`.

    `turn_key` names the last prompt. `blocks` is the newest prompt that asks
    for an answer, or [] when there is none. `settled` is True when nothing is
    owed: a reply went out since that prompt, or no prompt asks for one.
    """
    if not isinstance(transcript_path, str) or not transcript_path:
        return "session", [], False
    try:
        with open(transcript_path, "rb") as fh:
            fh.seek(0, 2)
            cut = fh.tell() > TAIL_BYTES
            fh.seek(max(0, fh.tell() - TAIL_BYTES))
            lines = fh.read().splitlines()
    except OSError:
        return "session", [], False
    entries = []
    for raw in lines:
        try:
            entry = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if isinstance(entry, dict) and not entry.get("isSidechain"):
            entries.append(entry)
    prompts = []
    for pos, entry in enumerate(entries):
        etype = entry.get("type")
        if etype == "USER_INPUT":
            text = str(entry.get("content") or "")
            digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]
            step, stamp = entry.get("step_index"), entry.get("created_at")
            key = (("agy:%s:%s" % (step, digest)) if step is not None
                   else (("agy:%s:%s" % (stamp, digest)) if stamp
                         else ("agy:%s" % digest)))
            prompts.append((pos, key, [text]))
        elif etype == "user":
            msg = entry.get("message")
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            if isinstance(content, str):
                blocks = [content] if content.strip() else []
            elif isinstance(content, list):
                blocks = [
                    b.get("text", "") for b in content
                    if isinstance(b, dict) and b.get("type") == "text"
                    and (b.get("text") or "").strip()
                ]
            else:
                blocks = []
            # A skill body or a compaction summary: the harness wrote it, so
            # it is a note even when its text says new-chat or handover.
            if blocks and (entry.get("isMeta") or entry.get("isCompactSummary")):
                blocks = [_HARNESS_PREFIXES[0]]
            if blocks:
                joined = "\n".join(blocks)
                digest = hashlib.sha256(joined.encode("utf-8", "replace")).hexdigest()[:12]
                uid, ts = entry.get("uuid"), entry.get("timestamp")
                key = (("cc:%s" % uid) if isinstance(uid, str) and uid
                       else (("cc:%s:%s" % (ts, digest)) if isinstance(ts, str) and ts
                             else ("cc:%s" % digest)))
                prompts.append((pos, key, blocks))
    if not prompts:
        return "session", [], False
    key = prompts[-1][1]
    for pos, _, blocks in reversed(prompts):
        if not turn_owes_no_reply(blocks):
            return key, blocks, _reply_delivered(entries[pos + 1:], reply_kind_fn)
    # Only notes. In a cut read, the prompt that asks may be before the cut.
    return key, [], not cut or _reply_delivered(entries, reply_kind_fn)


def _consume_orca_notices(text):
    """Return `(saw_notice, remainder)` after stripping leading Orca notices."""
    i, n, saw = 0, len(text), False
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if not text[i:].startswith(_ORCA_NOTICE_PREFIXES):
            break
        depth, j, in_quote = 0, i, False
        while j < n:
            if text[j:j + 3] == "<<<":
                in_quote = True
                j += 3
                continue
            if in_quote and text[j:j + 3] == ">>>":
                in_quote = False
                j += 3
                continue
            if not in_quote:
                if text[j] == "[":
                    depth += 1
                elif text[j] == "]":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
            j += 1
        if depth != 0:
            break
        saw, i = True, j
    return saw, text[i:].strip()


def _block_owes_no_reply(text):
    if text.lstrip().startswith(_HARNESS_PREFIXES):
        return True
    m = _MAIL_HEADER_RE.search(text)
    if m:
        _, rest = _consume_orca_notices(text[:m.start()])
        if rest:
            return False
        types = _MAIL_HEADER_RE.findall(text[m.start():])
        return bool(types) and all(t.strip().lower() in _NO_REPLY_MAIL_TYPES for t in types)
    saw, rest = _consume_orca_notices(text)
    return saw and not rest


def turn_owes_no_reply(blocks):
    """True when every prompt block is a harness note, an Orca nudge, or mail
    that asks for no answer."""
    non_empty = [b for b in blocks if b and b.strip()]
    return bool(non_empty) and all(_block_owes_no_reply(b) for b in non_empty)


def turn_requests_new_chat(prompt_text):
    """True when the turn prompt explicitly asks for new-chat or handover."""
    return bool(_NEW_CHAT_REQ.search(prompt_text or ""))
