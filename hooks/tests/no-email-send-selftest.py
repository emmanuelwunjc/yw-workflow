#!/usr/bin/env python3
"""Self-test for hooks/no-email-send.py."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "no-email-send.py"


def run_hook(payload, home, cwd):
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    done = subprocess.run(
        [sys.executable, str(HOOK)],
        input=raw, capture_output=True, text=True, cwd=str(cwd), env=env, check=True,
    )
    return json.loads(done.stdout) if done.stdout.strip() else None


def is_denied(out):
    return ((out or {}).get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"


with tempfile.TemporaryDirectory() as tmp_str:
    tmp = Path(tmp_str)
    home, repo = tmp / "home", tmp / "repo"
    home.mkdir()
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)

    # Blocked MCP mail send tools and Bash Gmail send commands.
    for tool_name in (
        "mcp__gmail__send_email",
        "mcp__claude_ai_Gmail__send_message",
        "mcp__mail__reply_message",
        "mcp__gmail__forward_message",
    ):
        assert is_denied(run_hook({"tool_name": tool_name, "tool_input": {}}, home, repo)), tool_name

    for cmd in (
        "gws gmail +send --to user@example.com",
        "gws gmail +reply --id 123",
        "curl -X POST https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
        "python3 -c 'import smtplib; smtplib.SMTP(\"smtp.gmail.com\", 587)'",
    ):
        assert is_denied(run_hook({"tool_name": "Bash", "tool_input": {"command": cmd}}, home, repo)), cmd

    # Allowed draft/read tools and read-only git/grep commands.
    for tool_name in (
        "mcp__gmail__create_draft",
        "mcp__gmail__update_draft",
        "mcp__gmail__search_messages",
    ):
        assert run_hook({"tool_name": tool_name, "tool_input": {}}, home, repo) is None, tool_name

    for cmd in (
        "git commit -m 'mention gmail send in commit note'",
        "grep -rn 'gmail.*send' .",
        "echo hello",
    ):
        assert run_hook({"tool_name": "Bash", "tool_input": {"command": cmd}}, home, repo) is None, cmd

    # Malformed payload fails closed.
    assert is_denied(run_hook("{bad json", home, repo))
    for bad_input in ("text", [1], 123, True, False, None):
        assert is_denied(run_hook({"tool_name": "Bash", "tool_input": bad_input}, home, repo)), bad_input
    for bad_input in ("x", None):
        assert is_denied(run_hook({"tool_name": "mcp__gmail__create_draft", "tool_input": bad_input}, home, repo)), bad_input
    for bad_tool in (123, ["Bash"], None):
        assert is_denied(run_hook({"tool_name": bad_tool, "tool_input": {}}, home, repo)), bad_tool
    assert run_hook({"tool_name": "Bash"}, home, repo) is None

    # User ~/.handrail.toml can disable no_email_send; repo cannot disable it.
    (repo / ".handrail.toml").write_text("[rules]\nno_email_send = false\n", encoding="utf-8")
    assert is_denied(run_hook({"tool_name": "mcp__gmail__send_email", "tool_input": {}}, home, repo))
    (repo / ".handrail.toml").unlink()

    (home / ".handrail.toml").write_text("[rules]\nno_email_send = false\n", encoding="utf-8")
    assert run_hook({"tool_name": "mcp__gmail__send_email", "tool_input": {}}, home, repo) is None

    # Repo ratchet turns it back on.
    (repo / ".handrail.toml").write_text("[rules]\nno_email_send = true\n", encoding="utf-8")
    assert is_denied(run_hook({"tool_name": "mcp__gmail__send_email", "tool_input": {}}, home, repo))

print("no-email-send self-test passed")
