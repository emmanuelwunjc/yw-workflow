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
with grep, rg, ls, git (except git send-email) or orca (except ORCA_MAIL_SEND)
only read or record text, so the word rule skips them. The SMTP host rule still
applies to them.

A Bash call gets two checks. blocked_segment splits the raw text. blocked_nested
reads the text as a shell does, and also checks the commands in $(...), <(...)
and backticks. Text that it cannot read gets no exemption. The body of a message
heredoc, e.g. git commit -F - <<'EOF', is taken out first.

Self-test: ./hooks/tests/no-email-send-selftest.py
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
MAX_NESTING = 5

# The subcommand paths of the orca CLI that send mail, and the flags it takes before them.
ORCA_MAIL_SEND = (("gmail", "send"), ("google", "gmail", "send"))
ORCA_FLAGS = {"--json", "--help"}
ORCA_VALUE_FLAGS = {"--environment", "--pairing-code", "--account"}
PLAIN_WORD = re.compile(r"\w[\w-]*")

# The subcommands that take a message, by program. Only these can read a message heredoc.
MESSAGE_COMMANDS = {
    "git": {"commit", "tag", "merge", "notes"},
    "orca": {"orchestration", "bot", "slack", "gmail"},
}
# A quoted end word with nothing after it, then the body, then the end word alone on its line.
# An earlier line that starts with the end word stops the match, because some shells end there.
MESSAGE_HEREDOC = re.compile(
    r"<<(?P<dash>-)?[ \t]*(?P<quote>['\"])(?P<tag>\w+)(?P=quote)[ \t]*\n"
    r"(?:(?![ \t]*(?P=tag))[^\n]*\n)*"
    r"(?(dash)\t*)(?P=tag)(?=\n|\Z)"
)
CAT_OPEN = re.compile(r'"\$\(\s*cat\s*\Z')
SHELL_TEXT = re.compile(
    r"(?P<comment>(?<![^\s;&|()])#[^\n]*)"
    r"|(?P<join>\\\n)|\\."
    r"|\$'(?P<ansi>(?:\\.|[^'\\])*)'"
    r"|'[^']*'"
    r'|"(?:\\.|[^"\\])*"',
    re.DOTALL,
)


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


def _sends_mail(segment, exempt):
    """True when the text names a Gmail SMTP host, or Gmail and a send action."""
    return bool(
        SMTP.search(segment)
        or (not exempt and GMAIL.search(segment) and BASH_SEND.search(segment))
    )


def blocked_segment(command):
    """Return the first Bash segment that sends Gmail, else None."""
    for segment in SEGMENT_SPLIT.split(command):
        words = segment.split()
        read_only = words and words[0] in READ_ONLY and "send-email" not in segment
        message_text = words and words[0].strip('"').endswith(("orca", "ORCA_CLI_COMMAND:-orca"))
        read_only = read_only or message_text
        if _sends_mail(segment, read_only):
            return segment.strip()
    return None


def _plain(text):
    """Rewrite the shell text that shlex reads in another way than a shell does.

    Quotes leave comments, line joins close up, and $'...' becomes '...'.
    """
    def fix(match):
        if match["comment"] is not None:
            return re.sub(r"['\"`\\]", "", match["comment"])
        if match["join"]:
            return ""
        if match["ansi"] is not None:
            return "'" + match["ansi"].replace("\\'", "") + "'"
        return match[0]
    return SHELL_TEXT.sub(fix, text)


def _segments(text):
    """Return [(words, words and redirect targets as text)]. Raise ValueError on an unclosed quote."""
    # Import here, so that a missing module denies a Bash call and no other tool.
    from bot_delegation_rules import split_segments, tokenize_shell
    return [
        (words, " ".join(words + outs + ins))
        for words, outs, ins, _ in split_segments(tokenize_shell(text, strict=True))
    ]


def _orca_exempt(args):
    """True when the subcommand is known and is not a mail send."""
    path, args = (), iter(args)
    for word in args:
        if word in ORCA_FLAGS:
            continue
        if word in ORCA_VALUE_FLAGS:
            if next(args, None) is None:
                return False
            continue
        if not PLAIN_WORD.fullmatch(word):
            return False
        path += (word,)
        if path in ORCA_MAIL_SEND:
            return False
        if not any(send[:len(path)] == path for send in ORCA_MAIL_SEND):
            return True
    return True


def _exempt(words):
    """True when the command only reads or records text."""
    if not words:
        return False
    if words[0] in READ_ONLY:
        return "send-email" not in " ".join(words)
    return Path(words[0]).name == "orca" and _orca_exempt(words[1:])


def _takes_message(before):
    """True when the text before a heredoc proves that an exempt command records its body."""
    last = None
    for last in SHELL_TEXT.finditer(before):
        pass
    in_comment = last and last["comment"] is not None and last.end() == len(before)
    if in_comment:
        return False
    # Close the open "$(cat, or add a word so that a closed group is not the reader.
    before += ')"' if CAT_OPEN.search(before) else " _"
    try:
        words = _segments(_plain(before))[-1][0]
    except ValueError:
        return False
    return _exempt(words) and bool(MESSAGE_COMMANDS.get(Path(words[0]).name, set()) & set(words))


def drop_message_heredocs(text):
    """Take out each message heredoc. Stop at the first heredoc that is not provably one."""
    while True:
        match = MESSAGE_HEREDOC.match(text, max(text.find("<<"), 0))
        if not match or not _takes_message(text[:match.start()]):
            return text
        text = text[:match.start()] + text[match.end():]


def blocked_nested(text, depth=0):
    """Return the first command that sends Gmail, read as a shell reads it, else None."""
    from bot_delegation_rules import extract_subshells
    text = _plain(text)
    try:
        segments = _segments(text)
    except ValueError:  # an unclosed quote: no part is exempt
        segments = [((), part) for part in SEGMENT_SPLIT.split(text)]
    for words, segment in segments:
        if _sends_mail(segment, depth < MAX_NESTING and _exempt(words)):
            return segment.strip()
    if depth < MAX_NESTING:
        for body in extract_subshells(text):
            found = blocked_nested(body, depth + 1)
            if found:
                return found
    return None


def blocked_command(command):
    """Return the part of a Bash command that sends Gmail, else None."""
    for segment in SEGMENT_SPLIT.split(command):  # the SMTP rule reads heredoc bodies too
        if SMTP.search(segment):
            return segment.strip()
    text = drop_message_heredocs(command)
    return blocked_segment(text) or blocked_nested(text)


def main():
    cwd = None
    try:
        data = hook_io.read_event()
        if data is None:
            raise ValueError("payload must be a JSON object")
        cwd = data.get("cwd") or None
        tool = data.get("tool_name", "")
        if tool == "Bash":
            what = blocked_command(str((data.get("tool_input") or {}).get("command") or ""))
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
