#!/usr/bin/env python3
"""PreToolUse hook: enforce one atomic decision per question on a `Needs you` card.

Intercepts `orca bot item set` (with `--status needs-you`, `--status needs_you`,
or `--ask` when `--status` is omitted) and `skills/needs-you/ask.sh` in Bash,
PowerShell, and `run_command`. Allows multiple separate `--ask` flags on one
card (reading all repeated `--ask`, `--comment`, and `--comment-file` flags).
Refuses multiple questions (ASCII `?` or full-width U+FF1F), numbered or tagged
sub-items (including full-width digits), or multi-decision bundler phrases
packed inside a single `--ask`, any unquoted question in `--comment` or
`--comment-file` alongside `--ask`, or two or more unquoted questions in
`--comment` / `--comment-file` when `--ask` is omitted. Comment lists,
`--option` labels, and `--multi` are never restricted.

Command matching: matches `orca`, `orca.exe`, `orca.cmd`, full paths to `orca`,
the basename of `$ORCA_CLI_COMMAND`, `ORCA_CMD_RE` (`${ORCA_CLI_COMMAND:-orca}` /
`$ORCA_CLI_COMMAND`), and `skills/needs-you/ask.sh`, including inside
`bash`/`sh`/`zsh -c` (up to MAX_DEPTH). Wrappers handled: `env`, `command`,
`exec`, `time`, `if`/`then`/`do`/`else`/`!`. Out of scope: `timeout`, `nohup`,
`xargs`, `eval`, external script files, unexpanded variable values in
command/flag values, `agy` `_from_workflow` raw-text scripts, and a second
decision in `--comment` written without a question mark.

Comment-file policy: `ask.sh` runs the full check on file content at runtime;
for a direct `orca` call, missing or unreadable `--comment-file` paths,
non-heredoc stdin (`--comment-file -`), and files written in the same command
(same-command writes detected for `>` and `>>` redirects only) cannot be read
at PreToolUse time. Callers should write `--comment-file` in its own separate
tool call. `--comment-file -` reads heredoc bodies (direct or piped upstream).

Fail-open: unexpected errors and unreadable configs warn on stderr and allow
the call inside this hook and `ask.sh` (in `agy`, a worker crash or timeout
outside the hook still denies).

Switch (user config only): `[rules] needs_you_atomicity_guard = false`.
Tests: hooks/tests/needs-you-atomicity-guard-selftest.py
"""
import json
import os
import re
import shlex
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import handrail_config  # noqa: E402
import hook_io  # noqa: E402
from bot_delegation_shell import ORCA_CMD_RE, SHELL_NAMES  # noqa: E402
from bot_relay_shell import shell_script_target, split_segments_heredocs, unwrap  # noqa: E402
from needs_you_atomicity_rules import check_atomicity  # noqa: E402

RULE = "needs_you_atomicity_guard"
MAX_DEPTH = 4
MAX_BODY_BYTES = 262144
SHELL_TOOLS = {"Bash": "command", "PowerShell": "command", "run_command": "CommandLine"}
BOOLEAN_FLAGS = frozenset((
    "--json", "--help", "-h", "--full", "--multi", "--force", "--allow-duplicate",
))


def _is_regular(path):
    """True for a regular file on disk; symlinks, directories, and FIFOs return False."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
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
            status = value.rstrip(")").replace("_", "-").lower()
        elif name == "--ask":
            asks.append(value)
        elif name == "--comment":
            comments.append(value)
        elif name == "--comment-file":
            comment_files.append(value)
    return status, is_help, asks, comments, comment_files


_REDIRECT_TOKEN_RE = re.compile(r"^(?:\d+)?>>?(.*)$")


def _norm_path(raw, folder):
    native = hook_io.native_path(os.path.expanduser(raw))
    return os.path.normcase(os.path.realpath(os.path.join(folder, native)))


def _redirect_targets(words, folder):
    """Return normalized paths written by > or >> redirects in a command segment."""
    targets, i = set(), 0
    while i < len(words):
        match = _REDIRECT_TOKEN_RE.match(words[i])
        if match:
            target = match.group(1) or (words[i + 1] if i + 1 < len(words) else "")
            if target and not target.startswith("&"):
                targets.add(_norm_path(target, folder))
            if not match.group(1):
                i += 1
        i += 1
    return targets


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
    )


def _read_comment_files(paths, folder, heredoc_bodies, written_paths):
    texts = []
    for raw in paths:
        if raw == "-":
            texts.extend(heredoc_bodies)
            continue
        native = hook_io.native_path(os.path.expanduser(raw))
        resolved = os.path.join(folder, native)
        if os.path.normcase(os.path.realpath(resolved)) in written_paths:
            continue
        if _is_regular(resolved):
            try:
                with open(resolved, "rb") as handle:
                    texts.append(handle.read(MAX_BODY_BYTES).decode("utf-8", errors="replace"))
            except OSError:
                pass
    return texts


def find_needs_you_calls(command, base, depth=0):
    """Return [(asks, comments)] for each `Needs you` set call or `--ask` update in `command`."""
    calls, folder, written = [], str(base), set()
    for segment, bodies in split_segments_heredocs(command):
        try:
            words = shlex.split(segment)
        except ValueError:
            continue
        written.update(_redirect_targets(words, folder))
        words, here = unwrap(words, folder)
        if not words:
            continue
        if len(words) == 2 and words[0] in ("cd", "pushd"):
            target = hook_io.native_path(os.path.expanduser(words[1].rstrip(")")))
            folder = os.path.join(folder, target)
            continue
        program = os.path.splitext(re.split(r"[\\/]", words[0])[-1].lower())[0]
        if program in SHELL_NAMES:
            inline, script_file, rest_args = shell_script_target(program, words[1:])
            if inline and depth < MAX_DEPTH:
                calls.extend(find_needs_you_calls(inline, here, depth + 1))
                continue
            if script_file and _is_ask_sh(script_file, here):
                words = [script_file, *rest_args]
            else:
                continue
        elif _is_ask_sh(words[0], here):
            pass
        elif _is_orca_binary(words[0]):
            if not _is_orca_item_set(words):
                continue
        else:
            continue
        status, is_help, asks, comments, comment_files = _parse_set_flags(words[1:])
        if not is_help and (status == "needs-you" or (not status and bool(asks))):
            all_comments = comments + _read_comment_files(comment_files, here, bodies, written)
            calls.append((asks, all_comments))
    return calls


def _command_of(payload):
    call = payload["toolCall"] if isinstance(payload.get("toolCall"), dict) else {}
    tool = payload.get("tool_name") or call.get("name")
    args = payload.get("tool_input") or call.get("args")
    if tool not in SHELL_TOOLS or not isinstance(args, dict):
        return ""
    command = args.get(SHELL_TOOLS[tool])
    return command if isinstance(command, str) else ""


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
