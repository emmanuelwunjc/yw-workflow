#!/usr/bin/env python3
"""PreToolUse and UserPromptSubmit hook: enforce 3-tier delegation in Orca bot main sessions.

Issue #499. Active only in a Bot main session (cwd under ~/.orca/bots/<bot>
containing bot.json). Subagents and CLI terminal workers run unrestricted.
  Rule 1: Block direct writes or git-writes targeting ~/code/*.
  Rule 2: Cap direct ~/code/* reads at 2 per turn (reset each user turn).
  Rule 3: Cap non-allowlisted tool calls at 4 per turn (reset each user turn).
Allow-list (excluded from caps): orca bot/orchestration/worktree(ps|create|set|rm),
skills/slack-post/post.sh, skills/needs-you/ask.sh, bot memory/* & MEMORY.md &
scratch dirs, and delegation/meta tools.
Off-switch: ~/.claude/.bot-delegation-guard-off or [rules] bot_delegation_guard = false.
"""
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hook_io  # noqa: E402

from bot_delegation_agy import is_agy_subagent  # noqa: E402
from bot_delegation_rules import bot_home, classify_tool_call  # noqa: E402

try:
    import handrail_config
except Exception:
    handrail_config = None

RULE = "bot_delegation_guard"
MAX_REPO_READS = 2
MAX_OTHER_CALLS = 4
STATE_TTL_SECONDS = 7 * 24 * 3600
TAIL_BYTES = 2 * 1024 * 1024


def _off_switch_active():
    return (Path.home() / ".claude" / ".bot-delegation-guard-off").exists()


def _is_excluded_session(data):
    for key in ("agent_id", "agentId", "parentConversationId", "parent_conversation_id"):
        if data.get(key):
            return True
    session_id = str(data.get("session_id") or data.get("conversationId") or "").strip()
    root_id = str(data.get("rootConversationId") or "").strip()
    if root_id and session_id and root_id != session_id:
        return True
    if os.environ.get("ORCA_TERMINAL_ID", "").startswith("term_"):
        return True
    if os.environ.get("ORCA_TASK_ID"):
        return True
    return is_agy_subagent(data, session_id)


def _load_policy(cwd):
    if handrail_config is None:
        return True, ""
    try:
        cfg = handrail_config.load(cwd=cwd)
        return cfg.enabled(RULE), cfg.citation()
    except Exception as exc:
        sys.stderr.write(
            "handrail: config unreadable (%s), enforcing bot_delegation_guard defaults\n"
            % handrail_config.safe_error(exc)
        )
        return True, ""


def _state_path(session_id):
    name = "".join(c for c in str(session_id or "") if c.isalnum() or c in "-_") or "default"
    override = os.environ.get("YW_HARNESS_STATE_DIR")
    base = Path(override) if override else (Path.home() / ".claude" / "state")
    return base / "bot-delegation-guard" / name


def _read_state(path):
    state = {"turn_index": None, "repo_reads": 0, "other_calls": 0}
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            if isinstance(saved.get("turn_index"), int):
                state["turn_index"] = saved["turn_index"]
            if isinstance(saved.get("repo_reads"), int) and saved["repo_reads"] >= 0:
                state["repo_reads"] = saved["repo_reads"]
            if isinstance(saved.get("other_calls"), int) and saved["other_calls"] >= 0:
                state["other_calls"] = saved["other_calls"]
    except (OSError, ValueError):
        pass
    return state


def _write_state(path, state, now):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state), encoding="utf-8")
        cutoff = now - STATE_TTL_SECONDS
        for old in path.parent.glob("*"):
            try:
                if old.is_file() and old.stat().st_mtime < cutoff:
                    old.unlink()
            except OSError:
                pass
    except OSError:
        pass


def _transcript_turn_index(transcript_path):
    """Count real user turns in a Claude Code or agy JSONL transcript."""
    if not isinstance(transcript_path, str) or not transcript_path:
        return None
    p = Path(transcript_path)
    if not p.is_file():
        return None
    turns = 0
    try:
        with open(p, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - TAIL_BYTES))
            lines = fh.read().splitlines()
        for raw in lines:
            try:
                entry = json.loads(raw.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("isSidechain"):
                continue
            etype = entry.get("type")
            if etype == "USER_INPUT":
                turns += 1
                continue
            msg = entry.get("message") or {}
            role = msg.get("role") or etype
            if role == "user":
                content = msg.get("content")
                is_tool_out = (
                    isinstance(content, list)
                    and bool(content)
                    and all(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
                )
                if not is_tool_out:
                    turns += 1
    except OSError:
        return None
    return turns


def _deny(reason, citation=""):
    if citation:
        reason = reason + " " + citation
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def evaluate(data, now=None):
    """Evaluate one hook event payload; return deny JSON dict or None."""
    if not isinstance(data, dict) or _off_switch_active() or _is_excluded_session(data):
        return None
    session_cwd = data.get("cwd") or os.getcwd()
    bot_dir = bot_home(session_cwd)
    if bot_dir is None:
        return None
    enabled, citation = _load_policy(str(bot_dir))
    if not enabled:
        return None

    now = time.time() if now is None else now
    session_id = data.get("session_id") or data.get("conversationId") or "default"
    spath = _state_path(session_id)
    state = _read_state(spath)
    turn_idx = _transcript_turn_index(data.get("transcript_path") or data.get("transcriptPath"))
    event = data.get("hook_event_name", "PreToolUse")

    if event == "UserPromptSubmit":
        state = {"turn_index": turn_idx, "repo_reads": 0, "other_calls": 0}
        _write_state(spath, state, now)
        return None

    if turn_idx is not None and turn_idx != state.get("turn_index"):
        state = {"turn_index": turn_idx, "repo_reads": 0, "other_calls": 0}

    tool_name = str(data.get("tool_name") or "")
    if not tool_name:
        return None
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    effective_cwd = data.get("tool_cwd") or tool_input.get("Cwd") or str(session_cwd)
    category, detail = classify_tool_call(tool_name, tool_input, bot_dir, effective_cwd)

    if category == "allowlist":
        return None
    if category == "deny_write":
        return _deny(
            f"Blocked by bot-delegation-guard (Rule 1): direct repo write ({detail}) "
            "is blocked in a bot main session. Delegate edits, commits, and "
            "tests to a CLI terminal worker or the owning PM bot.",
            citation,
        )
    if category == "repo_read":
        if state["repo_reads"] >= MAX_REPO_READS:
            return _deny(
                f"Blocked by bot-delegation-guard (Rule 2): direct ~/code/* reads "
                f"are capped at {MAX_REPO_READS} per turn. Call invoke_subagent with "
                'TypeName="research" (or Agent with subagent_type="research") to read '
                "the files and return a concise summary.",
                citation,
            )
        if state["other_calls"] >= MAX_OTHER_CALLS:
            return _deny(
                f"Blocked by bot-delegation-guard (Rule 3): non-allowlisted tool calls "
                f"are capped at {MAX_OTHER_CALLS} per turn. Delegate investigation to a "
                "research subagent or execution to a CLI terminal worker.",
                citation,
            )
        state["repo_reads"] += 1
        state["other_calls"] += 1
        _write_state(spath, state, now)
        return None

    if state["other_calls"] >= MAX_OTHER_CALLS:
        return _deny(
            f"Blocked by bot-delegation-guard (Rule 3): non-allowlisted tool calls "
            f"are capped at {MAX_OTHER_CALLS} per turn. Delegate investigation to a "
            "research subagent or execution to a CLI terminal worker.",
            citation,
        )
    state["other_calls"] += 1
    _write_state(spath, state, now)
    return None


def main():
    try:
        data = json.loads(hook_io.read_input())
    except (ValueError, json.JSONDecodeError):
        sys.exit(0)
    out = evaluate(data)
    if out:
        print(json.dumps(out))
    sys.exit(0)


if __name__ == "__main__":
    main()
