#!/usr/bin/env python3
"""PreToolUse hook: enforce one atomic decision per question on a `Needs you` card.

Intercepts `orca bot item set` (`--status needs-you`, `--status needs_you`,
or `--ask` when `--status` is omitted) and `skills/needs-you/ask.sh` in Bash,
PowerShell, and `run_command`. Allows multiple separate `--ask` flags on one
card (reading all repeated `--ask`, `--comment`, and `--comment-file` flags).
Refuses multiple questions (ASCII `?` or full-width U+FF1F), sequential list
items, or multi-decision bundler phrases packed inside a single `--ask`, any
unquoted question in `--comment` or `--comment-file` alongside `--ask`, or two
or more unquoted questions in `--comment` / `--comment-file` when `--ask` is
omitted. Comment lists, `--option` labels, and `--multi` are never restricted.

Command matching: matches `orca`, `orca.exe`, `orca.cmd`, full paths to `orca`,
the basename of `$ORCA_CLI_COMMAND`, `ORCA_CMD_RE` (`${ORCA_CLI_COMMAND:-orca}` /
`$ORCA_CLI_COMMAND`), `$env:ORCA_CLI_COMMAND`, and `skills/needs-you/ask.sh`,
including inside `bash`/`sh`/`zsh -c` (up to MAX_DEPTH), `$(...)` command
substitutions (quoted or unquoted), and PowerShell `$var = ...` assignments.
Wrappers handled: `env`, `command`, `exec`, `time`, `if`/`then`/`do`/`else`/
`while`/`until`/`!`. Out of scope: `timeout`, `nohup`, `xargs`, `eval`, external
script files, unexpanded variable values in command/flag values, `agy`
`_from_workflow` raw-text scripts, and bundles in `--ask` or `--comment`
written with at most one question mark and no recognized list marker or bundler.

Comment-file policy: `ask.sh` runs the full check on file content at runtime;
for a direct `orca` call, missing or unreadable `--comment-file` paths,
non-heredoc/non-redirect stdin (`--comment-file -`), `/dev/stdin <<EOF`, and
files written in the same command (same-command writes detected for `>`/`>>`
redirects, including unrelated prior `>>` redirects like `true >> c.txt`) are
never checked at PreToolUse time. `--comment-file -` reads heredoc bodies
(direct or piped upstream) and `< file` redirects; symlinked `--comment-file`
targets are followed. Callers should write `--comment-file` in a separate call.

Fail-open: unexpected errors and unreadable configs warn on stderr and allow
the call inside this hook and `ask.sh` (in `agy`, a worker crash or timeout
outside the hook still denies).

Switch (user config only): `[rules] needs_you_atomicity_guard = false`.
Tests: hooks/tests/needs-you-atomicity-guard-selftest.py
"""
import json
import os
import re
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import handrail_config  # noqa: E402
import hook_io  # noqa: E402
from bot_delegation_shell import ORCA_CMD_RE, SHELL_NAMES  # noqa: E402
from bot_relay_shell import shell_script_target, unwrap  # noqa: E402
from gh_shell_split import Redir, split_commands  # noqa: E402
from needs_you_atomicity_rules import check_atomicity  # noqa: E402

RULE = "needs_you_atomicity_guard"
MAX_DEPTH = 4
MAX_BODY_BYTES = 262144
SHELL_TOOLS = {"Bash": "command", "PowerShell": "command", "run_command": "CommandLine"}
BOOLEAN_FLAGS = frozenset((
    "--json", "--help", "-h", "--full", "--multi", "--force", "--allow-duplicate",
))
_SENTINEL_RE = re.compile(r"__HEREDOC_\d+__")
_PS_ORCA_CMD_RE = re.compile(r"^\$\{?env:ORCA_CLI_COMMAND\}?$", re.IGNORECASE)
_OUT_REDIRS = frozenset((">", ">>", ">|", "&>", "&>>"))
_IN_REDIRS = frozenset(("<<", "<<-", "<"))


def _is_regular(path):
    """True for a regular file on disk (follows symlinks); directories and FIFOs return False."""
    try:
        return stat.S_ISREG(os.stat(path).st_mode)
    except (OSError, ValueError):
        return False


def _is_ask_sh(word, folder):
    norm = word.replace("\\", "/")
    if norm.endswith("/needs-you/ask.sh") or norm == "needs-you/ask.sh":
        return True
    return os.path.basename(norm) == "ask.sh" and os.path.basename(os.path.normpath(folder)) == "needs-you"


def _skip_flags(words, at):
    while at < len(words) and words[at].startswith("-"):
        if words[at] == "--":
            return at + 1
        at += 1 if "=" in words[at] or words[at] in BOOLEAN_FLAGS else 2
    return at


def _is_orca_item_set(words):
    g1 = _skip_flags(words, 1)
    if words[g1:g1 + 1] != ["bot"]:
        return False
    g2 = _skip_flags(words, g1 + 1)
    if words[g2:g2 + 1] != ["item"]:
        return False
    g3 = _skip_flags(words, g2 + 1)
    return words[g3:g3 + 1] == ["set"]


def _parse_set_flags(words):
    """Parse all repeated --ask/--comment/--comment-file flags plus --status and --help/-h."""
    status, is_help = "", False
    asks, comments, comment_files = [], [], []
    rest = iter(words)
    for word in rest:
        if word == "--":
            break
        if word in ("--help", "-h"):
            is_help = True
            continue
        if not word.startswith("--"):
            continue
        name, equals, value = word.partition("=")
        if not equals and name not in BOOLEAN_FLAGS:
            value = next(rest, "")
        if name == "--status":
            status = value.replace("_", "-").lower()
        elif name == "--ask":
            asks.append(value)
        elif name == "--comment":
            comments.append(value)
        elif name == "--comment-file":
            comment_files.append(value)
    return status, is_help, asks, comments, comment_files


def _norm_path(raw, folder):
    native = hook_io.native_path(os.path.expanduser(raw))
    return os.path.normcase(os.path.realpath(os.path.join(folder, native)))


def _is_orca_binary(word):
    base = re.split(r"[\\/]", word)[-1].lower()
    program = os.path.splitext(base)[0]
    custom = (os.environ.get("ORCA_CLI_COMMAND") or "").strip()
    custom_base = re.split(r"[\\/]", custom)[-1].lower() if custom else ""
    custom_stem = os.path.splitext(custom_base)[0] if custom_base else ""
    return (
        program == "orca"
        or (bool(custom_base) and (base == custom_base or program == custom_stem))
        or bool(ORCA_CMD_RE.match(word))
        or bool(_PS_ORCA_CMD_RE.match(word))
    )


def _read_disk_file(raw, folder, written_paths):
    native = hook_io.native_path(os.path.expanduser(raw))
    resolved = os.path.join(folder, native)
    if os.path.normcase(os.path.realpath(resolved)) in written_paths or not _is_regular(resolved):
        return None
    try:
        with open(resolved, "rb") as handle:
            return handle.read(MAX_BODY_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return None


def _read_comment_files(paths, folder, heredoc_bodies, stdin_files, written_paths):
    texts = []
    for raw in paths:
        if raw == "-":
            texts.extend(heredoc_bodies)
            for src in stdin_files:
                body = _read_disk_file(src, folder, written_paths)
                if body is not None:
                    texts.append(body)
            continue
        body = _read_disk_file(raw, folder, written_paths)
        if body is not None:
            texts.append(body)
    return texts


def _extract_redirs(raw_tokens, heredocs, folder, written):
    """Strip Redir tokens, recording written outputs, heredoc bodies, and < files."""
    args, cmd_heredocs, stdin_files, i = [], [], [], 0
    while i < len(raw_tokens):
        tok = raw_tokens[i]
        if isinstance(tok, Redir):
            nxt = raw_tokens[i + 1] if i + 1 < len(raw_tokens) else ""
            if tok in ("<<", "<<-") and nxt in heredocs:
                cmd_heredocs.append(heredocs[nxt])
            elif tok == "<" and nxt:
                stdin_files.append(nxt)
            elif tok in _OUT_REDIRS and nxt and not nxt.startswith("&"):
                written.add(_norm_path(nxt, folder))
            i += 2
            continue
        args.append(_SENTINEL_RE.sub(lambda m: heredocs.get(m[0], m[0]), tok))
        i += 1
    return args, cmd_heredocs, stdin_files


def _step_folder(words, folder):
    for tok in words[1:]:
        if tok == "--" or tok.startswith("-"):
            continue
        return os.path.join(folder, hook_io.native_path(os.path.expanduser(tok)))
    return folder


def find_needs_you_calls(command, base, depth=0):
    """Return [(asks, comments)] for each `Needs you` set call or `--ask` update in `command`."""
    calls, seen = [], set()
    for items, heredocs in split_commands(command):
        folder, written, saved = str(base), set(), []
        pipe_heredocs, pipe_files = [], []
        for raw_tokens, prev_op, next_op in items:
            if raw_tokens in ("(", "$("):
                saved.append((folder, pipe_heredocs, pipe_files))
                pipe_heredocs, pipe_files = [], []
                continue
            if raw_tokens == ")":
                if saved:
                    folder, pipe_heredocs, pipe_files = saved.pop()
                continue
            args, cmd_hd, cmd_in = _extract_redirs(raw_tokens, heredocs, folder, written)
            bodies = (pipe_heredocs + cmd_hd) if prev_op in ("|", "|&") else cmd_hd
            in_files = (pipe_files + cmd_in) if prev_op in ("|", "|&") else cmd_in
            pipe_heredocs, pipe_files = (cmd_hd, cmd_in) if next_op in ("|", "|&") else ([], [])
            words, here = unwrap(args, folder)
            if not words:
                continue
            if words[0] in ("cd", "pushd") and prev_op not in ("|", "|&") and next_op not in ("|", "|&"):
                folder = _step_folder(words, folder)
                continue
            program = os.path.splitext(re.split(r"[\\/]", words[0])[-1].lower())[0]
            if program in SHELL_NAMES:
                inline, script_file, rest_args = shell_script_target(program, words[1:])
                if inline and depth < MAX_DEPTH:
                    for item in find_needs_you_calls(inline, here, depth + 1):
                        key = (tuple(item[0]), tuple(item[1]))
                        if key not in seen:
                            seen.add(key)
                            calls.append(item)
                    continue
                if script_file and _is_ask_sh(script_file, here):
                    words = [script_file, *rest_args]
                else:
                    continue
            elif not _is_ask_sh(words[0], here) and not (_is_orca_binary(words[0]) and _is_orca_item_set(words)):
                continue
            status, is_help, asks, comments, comment_files = _parse_set_flags(words[1:])
            if not is_help and (status == "needs-you" or (not status and bool(asks))):
                all_comments = comments + _read_comment_files(comment_files, here, bodies, in_files, written)
                key = (tuple(asks), tuple(all_comments))
                if key not in seen:
                    seen.add(key)
                    calls.append((asks, all_comments))
    return calls


def _command_of(payload):
    call = payload["toolCall"] if isinstance(payload.get("toolCall"), dict) else {}
    tool = payload.get("tool_name") or call.get("name")
    args = payload.get("tool_input") or call.get("args")
    if tool not in SHELL_TOOLS or not isinstance(args, dict):
        return ""
    command = args.get(SHELL_TOOLS[tool])
    if not isinstance(command, str):
        return ""
    if tool == "PowerShell" or payload.get("command_shell") == "powershell":
        command = hook_io.readable(hook_io._bash_text(command))
    return command


def rule_enabled(cwd):
    try:
        return handrail_config.load(cwd=cwd).enabled(RULE)
    except Exception as exc:
        sys.stderr.write(
            "handrail: config unreadable (%s), %s allows the call\n"
            % (handrail_config.safe_error(exc), RULE)
        )
        return False


def evaluate(payload, cwd=None):
    """Return a deny reason string for one PreToolUse payload, or None to allow."""
    command = _command_of(payload) if isinstance(payload, dict) else ""
    lowered = command.lower()
    if "needs" not in lowered and "--ask" not in lowered:
        return None
    base = cwd or payload.get("cwd") or os.getcwd()
    calls = find_needs_you_calls(command, base)
    if not calls or not rule_enabled(base):
        return None
    for asks, comments in calls:
        reason = check_atomicity(asks, comments)
        if reason:
            return reason
    return None


def main():
    payload = hook_io.event_or_exit(__file__)
    try:
        reason = evaluate(payload)
    except Exception as exc:
        sys.stderr.write(
            "%s: check failed (%s), allowing call\n"
            % (RULE, handrail_config.safe_error(exc))
        )
        return 0
    if reason:
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }))
    return 0


if __name__ == "__main__":
    sys.exit(hook_io.run(main))
