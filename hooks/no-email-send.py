#!/usr/bin/env python3
"""PreToolUse hook on every tool: block any email send through Gmail.

Drafts are fine. The owner presses send. Honor `[rules] no_email_send` from
`.handrail.toml` (default on; only `~/.handrail.toml` can switch it off).

Blocked:
- An MCP tool whose name names mail (gmail, mail, messages_send, drafts_send)
  and a send action (send, reply, forward), e.g. mcp__gmail__send_email.
- A Bash segment that talks to a Gmail SMTP host, or names Gmail and a send
  action, e.g. a curl to gmail.googleapis.com/.../messages/send or `gws gmail +reply`.

Allowed: create_draft, update_draft, search, read, labels. Segments that start
with grep, rg, ls or git (except git send-email) only read or record text, so
the word rule skips them. The SMTP host rule still applies to them.

Self-test: ./hooks/no-email-send-selftest.py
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

MAIL_TOOL = re.compile(r"mail|messages_send|drafts_send", re.IGNORECASE)
SEND_ACTION = re.compile(r"send|reply|forward", re.IGNORECASE)
SMTP = re.compile(r"smtp(-relay)?\.(gmail|googlemail)\.com", re.IGNORECASE)
GMAIL = re.compile(r"g(oogle)?mail", re.IGNORECASE)
BASH_SEND = re.compile(r"\b(send(_message|mail)?|reply|forward)\b", re.IGNORECASE)
READ_ONLY = {"grep", "rg", "ls", "git"}
SEGMENT_SPLIT = re.compile(r"&&|\|\||[;|\n]")


def _enabled(cwd=None):
    """True when no_email_send is active under handrail_config (default True)."""
    if handrail_config is None:
        return True
    try:
        return handrail_config.load(cwd).enabled("no_email_send")
    except Exception as exc:
        sys.stderr.write(
            "handrail: config unreadable (%s), enforcing no_email_send defaults\n"
            % handrail_config.safe_error(exc)
        )
        return True


def _citation(cwd=None):
    if handrail_config is None:
        return ""
    try:
        cite = handrail_config.load(cwd).citation()
        return (" " + cite) if cite else ""
    except Exception:
        return ""


def blocked_tool(tool_name):
    """True when an MCP tool name is a mail send."""
    return (
        tool_name.startswith("mcp__")
        and bool(MAIL_TOOL.search(tool_name))
        and bool(SEND_ACTION.search(tool_name))
    )


def blocked_segment(command):
    """Return the first Bash segment that sends Gmail, else None."""
    for segment in SEGMENT_SPLIT.split(command):
        words = segment.split()
        read_only = words and words[0] in READ_ONLY and "send-email" not in segment
        message_text = words and words[0].strip('"').endswith(("orca", "ORCA_CLI_COMMAND:-orca"))
        read_only = read_only or message_text
        if SMTP.search(segment) or (not read_only and GMAIL.search(segment) and BASH_SEND.search(segment)):
            return segment.strip()
    return None


def main():
    cwd = None
    try:
        data = json.loads(hook_io.read_input())
        if not isinstance(data, dict):
            raise ValueError("payload must be a JSON object")
        cwd = data.get("cwd") or None
        tool = data.get("tool_name", "")
        if tool == "Bash":
            what = blocked_segment(str((data.get("tool_input") or {}).get("command") or ""))
        else:
            what = tool if blocked_tool(tool) else None
    except Exception as err:  # fail closed: unreadable payload must not pass
        what = f"(the hook could not read this call: {err.__class__.__name__})"
    if not what:
        return
    if not _enabled(cwd):
        return
    message = (
        f"BLOCKED: `{what}` would send email from Gmail. No agent sends mail. "
        "Write a Gmail draft with create_draft and tell the owner where it is. The owner presses send."
        + _citation(cwd)
    )
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": message,
        }
    }))


if __name__ == "__main__":
    main()
