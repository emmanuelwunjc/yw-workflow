#!/usr/bin/env python3
"""Owner and outside-message checks for memory-write-guard.py.

Reads the last 64 KB of a Claude Code or Antigravity (`agy`) transcript and tells
whether an outside message came after the last owner confirmation. Only a prompt
that the owner typed confirms. Orca mail, an Orca notice and a prompt that the
harness writes do not. Each entry is one unit: an entry that holds an outside
message never confirms, so the owner confirms in a separate message.
"""
import json
import os
import re

from bot_handover_turn import _HARNESS_PREFIXES, _MAIL_HEADER_RE, _ORCA_NOTICE_PREFIXES

TAIL_BYTES = 64 * 1024
# The owner types this in their own message to clear an outside-message taint.
OWNER_CONFIRM_MARKER = "[owner-confirmed]"
TAINT = r"from:\s*(?:slack|github|email)|<external-trigger|untrusted-source"
_TAINT_TRANSCRIPT = re.compile(TAINT, re.I)
_RELAY_MARKS = ("[Orca",) + _ORCA_NOTICE_PREFIXES + _HARNESS_PREFIXES


def _is_relayed(text):
    """True when `text` holds Orca mail or a notice the owner did not type."""
    text = text.replace("\r\n", "\n")
    return bool(_MAIL_HEADER_RE.search(text)) or any(m in text for m in _RELAY_MARKS)


def _transcript_entries(path):
    """Yield (owner_text, all_text) for each user and tool entry in the last 64 KB.

    `owner_text` is empty when the owner did not type the entry.
    """
    with open(path, "rb") as fh:
        fh.seek(0, 2)
        start = max(0, fh.tell() - TAIL_BYTES)
        fh.seek(start)
        lines = fh.read().split(b"\n")
    for index, raw in enumerate(lines):
        text = raw.decode("utf-8", errors="replace")
        try:
            entry = json.loads(text)
        except ValueError:
            if start and index == 0:
                yield "", text  # a cut-off entry may hold the outside message
            continue
        if not isinstance(entry, dict):
            continue
        kind = entry.get("type")
        if kind in ("GENERIC", "tool_result"):
            yield "", str(entry.get("content"))
            continue
        if kind == "USER_INPUT":
            blocks = [str(entry.get("content") or "")]
        elif kind == "user":
            message = entry.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            blocks = content if isinstance(content, list) else [content]
        else:
            continue
        typed, tools = [], []
        for block in blocks:
            if isinstance(block, str):
                typed.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                typed.append(str(block.get("text")))
            elif isinstance(block, dict) and block.get("type") == "tool_result":
                tools.append(str(block.get("content")))
        prompt = "\n".join(typed)
        # One relayed block makes the whole entry relayed.
        owner = not (entry.get("isSidechain") or entry.get("isMeta")
                     or entry.get("isCompactSummary") or _is_relayed(prompt))
        yield prompt if owner else "", "\n".join(typed + tools)


def transcript_tainted(path):
    """True when an outside message has no later owner confirmation."""
    if not isinstance(path, str) or not path or not os.path.isfile(path):
        return False
    tainted = False
    try:
        for owner_text, all_text in _transcript_entries(path):
            if _TAINT_TRANSCRIPT.search(all_text):
                tainted = True
            elif OWNER_CONFIRM_MARKER in owner_text:
                tainted = False
    except OSError:
        return False
    return tainted
