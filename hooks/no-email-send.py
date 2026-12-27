#!/usr/bin/env python3
"""PreToolUse hook on every tool: block any email send through Gmail.

Drafts are fine. The owner presses send. Honor `[rules] no_email_send` from
`.handrail.toml` (default on; only `~/.handrail.toml` can switch it off).

Blocked:
- An MCP tool whose name names mail (gmail, mail, messages_send, drafts_send)
  and a send action (send, reply, forward), e.g. mcp__gmail__send_email.
- A Bash segment that talks to a Gmail SMTP host, or names Gmail and a send
  action, e.g. a curl to gmail.googleapis.com/.../messages/send or `gws gmail +reply`.

Allowed: create_draft, update_draft, search, read, labels.

A Bash call gets two checks. blocked_segment splits the raw text and is the older
one. blocked_call exempts a command from the word rule only when the full call is
simple text (shell_text.py) and each program in it is known: grep, rg, ls, the git
and orca commands below, and HARMLESS. If the call is not simple, it is one piece
with no exemption. A message heredoc is the one exception: see records_message.
The SMTP host rule applies to all text.

Self-test: ./hooks/tests/no-email-send-selftest.py
"""
import json
import re
import shlex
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
# The orca commands that record text or read. `terminal` is not one: it can run the text.
ORCA_PROSE = {"orchestration", "bot", "slack", "gmail", "agent", "worktree", "search", "linear", "jira"}
PLAIN_WORD = re.compile(r"\w[\w-]*")
GLOB = re.compile(r"[*?\[~]")

GIT_FLAGS = {"-P", "--no-pager"}
GIT_VALUE_FLAGS = {"-C", "--git-dir", "--work-tree"}
GIT_PROSE = {
    "add", "blame", "branch", "checkout", "commit", "diff", "fetch", "grep", "log", "merge",
    "pull", "push", "show", "status", "switch", "tag",
}
# The arguments that name a program to run. Git and sort take short forms of a long flag.
RUNS_PROGRAM = {
    "git": re.compile(r"-\w*O|--op|--ex?(=|$)|--exec?(=|$)|--rece|--upl|.*::", re.DOTALL),
    "rg": re.compile(r"--pre(=|$)|--hostname-bin"),
    "sort": re.compile(r"--co"),
}
# Programs that can stand beside an exempt command. The word rule still applies to them.
HARMLESS = {"cd", "head", "sort", "tail", "uniq", "wc"}

# The only flags of a git commit that takes a message heredoc. None of them opens an editor.
COMMIT_FLAGS = {
    "-a", "--all", "--allow-empty", "--amend", "-n", "--no-edit", "--no-verify", "-q", "--quiet",
    "-s", "--signoff",
}
COMMIT_VALUE_FLAGS = {"-m", "-am", "--message", "-F", "--file"}
# A quoted end word with nothing after it, then the body, then the end word alone on its line.
# An earlier line that starts with the end word stops the match, because some shells end there.
MESSAGE_HEREDOC = re.compile(
    r"<<(?P<dash>-)?[ \t]*(?P<quote>['\"])(?P<tag>\w+)(?P=quote)[ \t]*\n"
    r"(?:(?![ \t]*(?P=tag))[^\n]*\n)*"
    r"(?(dash)\t*)(?P=tag)(?=\n|\Z)"
)
CAT_OPEN = re.compile(r'"\$\([ \t]*cat[ \t]*\Z')
CAT_CLOSE = re.compile(r'[ \t\n]*\)"')
# Bash 3.2 reads the body as code, and a `)` ends the substitution there. A pair with no quote is safe.
PAREN_PAIR = re.compile(r"""(?<!\\)\([^()'"`\\\n]*\)""")
# Words and quotes with no expansion, separator or redirect.
MESSAGE_ARGS = re.compile(r"""(?:[\w@%+=:,./ \t-]|'[^']*'|"(?:[^"$`\\]|\\[^\n])*")*""")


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


def _literal(word):
    """True when the shell gives this word to the program as it is, and as one word."""
    from shell_text import EXPANDS
    return not (EXPANDS.search(word) or GLOB.search(word))


def _orca_path(args):
    """Return the subcommand words that settle a mail send or its absence, else None."""
    path, args = (), iter(args)
    for word in args:
        if word in ORCA_FLAGS:
            continue
        if word in ORCA_VALUE_FLAGS:
            value = next(args, None)
            if value is None or not _literal(value):
                return None
            continue
        if not PLAIN_WORD.fullmatch(word):
            return None
        path += (word,)
        if path in ORCA_MAIL_SEND or not any(send[:len(path)] == path for send in ORCA_MAIL_SEND):
            return path
    return None


def _git_command(args):
    """Return the git subcommand and its arguments. Return (None, args) after an unknown flag."""
    args = iter(args)
    for word in args:
        if word in GIT_VALUE_FLAGS:
            next(args, None)
        elif word not in GIT_FLAGS:
            return (None if word.startswith("-") else word), args
    return None, args


def _runs_program(words):
    """True when an argument names a program to run, or an expansion can give such an argument."""
    from shell_text import EXPANDS
    flags = RUNS_PROGRAM.get(words[0])
    return bool(flags) and any(flags.match(word) or EXPANDS.search(word) for word in words[1:])


def _exempt(words):
    """True when the command only reads or records text."""
    if Path(words[0]).name == "orca":
        if "=" in words[0] or not _literal(words[0]):  # `FOO=/orca` sets a variable
            return False
        path = _orca_path(words[1:])
        return bool(path) and path[0] in ORCA_PROSE and path not in ORCA_MAIL_SEND
    if words[0] == "git" and _git_command(words[1:])[0] not in GIT_PROSE:
        return False
    return words[0] in READ_ONLY and not _runs_program(words)


def _mentions_send(text):
    """True when a view of the text sends mail, or can hide a part of a send."""
    from shell_text import has_coded_ansi, views
    found = views(text)
    return any(_sends_mail(view, False) for view in found) or (
        has_coded_ansi(text) and any(GMAIL.search(view) or BASH_SEND.search(view) for view in found)
    )


def records_message(command):
    """True when the full call is one git commit or orca command that records a heredoc.

    The body can come from `-F - <<'EOF'` or from "$(cat <<'EOF' ... )". A mark stands in for
    the second form, so a word that contains the body is not a known word.
    """
    from shell_text import MARK
    match = MESSAGE_HEREDOC.match(command, max(command.find("<<"), 0))
    if not match:
        return False
    before, after = command[:match.start()], command[match.end():]
    opened = CAT_OPEN.search(before)
    if opened:
        closed = CAT_CLOSE.match(after)
        if not closed or ")" in PAREN_PAIR.sub("", match[0] + after[closed.end():]):
            return False
        before, after = before[:opened.start()], after[closed.end():]
    after = after.rstrip(" \t\n")  # any other new line starts a second command
    if (after and not opened) or not all(MESSAGE_ARGS.fullmatch(part) for part in (before, after)):
        return False
    words = shlex.split(before + (MARK if opened else "") + after)
    if not words:
        return False
    if words[0] != "git":
        return _exempt(words) and Path(words[0]).name == "orca"
    name, args = _git_command(words[1:])
    for word in args:
        if word in COMMIT_VALUE_FLAGS:
            next(args, None)
        elif word not in COMMIT_FLAGS:
            return False
    return name == "commit"


def blocked_call(command):
    """Return the command that sends Gmail in a Bash call, else None."""
    # Import here, so that a missing module denies a Bash call and no other tool.
    from bot_delegation_rules import split_segments, tokenize_shell
    from shell_text import expand, simple_commands
    try:
        commands = simple_commands(command)
        segments = [
            (words, depth) for flat, depth in commands
            for words, *_ in split_segments(tokenize_shell(flat, strict=True))
        ]
    except ValueError:  # not simple: one piece with no exemption
        return command.strip() if _mentions_send(command) else None
    # An unknown program can change what a name runs, e.g. alias.
    known = all(
        _exempt(words) or (words[0] in HARMLESS and not _runs_program(words)) for words, _ in segments
    )
    for words, depth in segments:
        text = expand(" ".join(words), commands)
        if _sends_mail(text, known and depth < MAX_NESTING and _exempt(words)):
            return text.strip()
    return None


def blocked_command(command):
    """Return the part of a Bash command that sends Gmail, else None."""
    for segment in SEGMENT_SPLIT.split(command):  # the SMTP rule reads heredoc bodies too
        if SMTP.search(segment):
            return segment.strip()
    if records_message(command):
        return None
    return blocked_segment(command) or blocked_call(command)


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
        what = f"(no-email-send could not read this call: {err.__class__.__name__})"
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
