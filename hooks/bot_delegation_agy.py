#!/usr/bin/env python3
"""Antigravity (agy) subagent detection for hooks/bot-delegation-guard.py."""
import json
import os
import re
import sqlite3
from pathlib import Path

SUBAGENT_SENDER_RE = re.compile(
    r"<SYSTEM_MESSAGE>\s*\[Message\]\s+[^\n]*\bsender=([A-Za-z0-9-]+)"
)


def _agy_app_data_dir(data):
    """Resolve agy app_data_dir from transcript_path, env, or default ~/.gemini/antigravity-cli."""
    tpath = data.get("transcript_path") or data.get("transcriptPath")
    if isinstance(tpath, str) and tpath:
        parts = Path(tpath).parts
        if "brain" in parts:
            b_idx = len(parts) - 1 - parts[::-1].index("brain")
            if b_idx > 0 and b_idx + 1 < len(parts):
                return Path(*parts[:b_idx])
    env_dir = os.environ.get("ANTIGRAVITY_APP_DATA_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / ".gemini" / "antigravity-cli"


def _query_agy_db_subagent(db_path, session_id):
    """Query agy conversation_summaries.db for parent/nesting metadata; None if absent."""
    if not db_path.is_file():
        return None
    for uri in (f"file:{db_path}?mode=ro", f"file:{db_path}?mode=ro&immutable=1"):
        try:
            con = sqlite3.connect(uri, uri=True, timeout=0.5)
            try:
                row = con.execute(
                    "SELECT parent_conversation_id, nesting_depth FROM conversation_summaries "
                    "WHERE conversation_id = ?",
                    (session_id,),
                ).fetchone()
            finally:
                con.close()
            if row is None:
                return None
            parent_id, depth = row
            if (isinstance(depth, int) and depth > 0) or (
                isinstance(parent_id, str) and parent_id and parent_id != session_id
            ):
                return True
            return False
        except sqlite3.Error:
            continue
    return None


def _verify_agy_transcript_subagent(data, app_data_dir, session_id):
    """Fallback when DB lacks row: verify SYSTEM_MESSAGE sender against parent transcript."""
    tpath = data.get("transcript_path") or data.get("transcriptPath")
    if not isinstance(tpath, str) or not tpath:
        return False
    tp = Path(tpath)
    if not tp.is_file():
        return False
    brain_root = (app_data_dir / "brain").resolve()
    try:
        rel = tp.resolve().relative_to(brain_root)
    except (OSError, ValueError):
        return False
    if not rel.parts or rel.parts[0] != session_id:
        return False
    try:
        with open(tp, encoding="utf-8", errors="replace") as fh:
            for idx, raw in enumerate(fh):
                if idx >= 12:
                    break
                try:
                    entry = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                if entry.get("type") == "USER_INPUT":
                    return False
                if entry.get("type") == "SYSTEM_MESSAGE" and entry.get("source") == "SYSTEM":
                    m = SUBAGENT_SENDER_RE.search(str(entry.get("content") or ""))
                    if m and m.group(1) != session_id:
                        parent_logs = brain_root / m.group(1) / ".system_generated" / "logs"
                        for name in ("transcript.jsonl", "transcript_full.jsonl"):
                            pt = parent_logs / name
                            if pt.is_file():
                                with open(pt, encoding="utf-8", errors="replace") as pfh:
                                    if any(session_id in line for line in pfh):
                                        return True
    except OSError:
        return False
    return False


def is_agy_subagent(data, session_id):
    """True when agy runtime metadata identifies session_id as a nested subagent.

    agy's hook runner omits agent_id and parentConversationId from stdin JSON,
    so check agy's conversation_summaries.db (nesting_depth > 0 or
    parent_conversation_id) and fall back to parent-verified SYSTEM_MESSAGE
    headers when the DB row is not yet flushed.
    """
    if not session_id or session_id in ("default", "nosession"):
        return False
    app_data_dir = _agy_app_data_dir(data)
    db_verdict = _query_agy_db_subagent(app_data_dir / "conversation_summaries.db", session_id)
    if db_verdict is not None:
        return db_verdict
    return _verify_agy_transcript_subagent(data, app_data_dir, session_id)
