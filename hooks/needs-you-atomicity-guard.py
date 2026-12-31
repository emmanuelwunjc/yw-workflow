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
`ORCA_CMD_RE` (`${ORCA_CLI_COMMAND:-orca}` / `$ORCA_CLI_COMMAND`), and
`skills/needs-you/ask.sh`, including inside `bash`/`sh`/`zsh -c` (up to
MAX_DEPTH). Wrappers handled: `env`, `command`, `exec`, `time`,
`if`/`then`/`do`/`else`/`!`. Out of scope: `timeout`, `nohup`, `xargs`, `eval`,
external script files, unexpanded variable values in command/flag values,
`agy` `_from_workflow` raw-text scripts, and a second decision in `--comment`
written without a question mark.

Comment-file policy: missing or unreadable `--comment-file` paths (including a
file written or overwritten earlier in the same command) are skipped at
PreToolUse time; callers should write `--comment-file` in its own separate tool
call (`ask.sh` checks readability at runtime). `--comment-file -` reads heredoc
bodies (direct or piped upstream).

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
from claude_md_prose import prose_only, strip_url_query_marks  # noqa: E402

RULE = "needs_you_atomicity_guard"
MAX_DEPTH = 4
MAX_BODY_BYTES = 262144
SHELL_TOOLS = {"Bash": "command", "PowerShell": "command", "run_command": "CommandLine"}
BOOLEAN_FLAGS = frozenset((
    "--json", "--help", "-h", "--full", "--multi", "--force", "--allow-duplicate",
))

_QMARK_RE = re.compile(r"[?\uff1f]")
_URL_RE = re.compile(r"https?://[^\s<>()\[\]{}\"']+", re.IGNORECASE)
_LEAD_BADGE_RE = re.compile(r"^\s*\u3010[^\u3011\n]*\d+/\d+[^\u3011\n]*\u3011")
_PAREN_EXAMPLE_RE = re.compile(
    r"[\uff08(]\s*(?:e\.g\.|for\s+example|such\s+as|\u4f8b\u5982|\u6bd4\u5982|\u793a\u4f8b|\u4e3e\u4f8b|\u5982[\uff1a:])"
    r"[^()\uff08\uff09\n]{0,200}[)\uff09]",
    re.IGNORECASE,
)
_BLOCKQUOTE_LINE_RE = re.compile(r"(?m)^\s*>.*$")
_QUOTED_SPAN_RE = re.compile(
    r'"[^"\n]*"'
    r"|(?<![A-Za-z0-9_])'(?:(?<=[A-Za-z0-9_])'(?=[A-Za-z0-9_])|[^'\n])*'(?![A-Za-z0-9_])"
    r'|\u201c[^\u201d\n]*\u201d|\u2018[^\u2019\n]*\u2019'
    r'|\u300c[^\u300d\n]*\u300d|\u300e[^\u300f\n]*\u300f'
)

_PAREN_NUM_RE = re.compile(r"[\uff08(]\s*\d{1,2}\s*[)\uff09]")
_RIGHT_PAREN_NUM_RE = re.compile(r"(?<![0-9\uff10-\uff19A-Za-z.(\uff08])\d{1,2}\s*[)\uff09]")
_CN_ENUM_NUM_RE = re.compile(r"(?<![0-9\uff10-\uff19.\u7b2c])\d{1,2}\s*\u3001(?!\s*\d)")
_DOT_NUM_RE = re.compile(r"(?:^|[\s;\uff1b\n])\d{1,2}[.\uff0e](?=\s+\S)")
_CIRCLED_RE = re.compile(r"[\u2460-\u2473]")
_ORDINAL_ITEM_RE = re.compile(
    r"\u7b2c[\u4e00\u4e8c\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u5341\d]+"
    r"[\u9879\u6761\u70b9\u95ee\u6b65\u4ef6\u4e8b]"
)
_Q_LABEL_RE = re.compile(r"(?:\u95ee\u9898|\bQ)\s*\d{1,2}(?:[\uff1a:\s.\uff0e]|$)", re.IGNORECASE)
_TAG_RE = re.compile(r"\u3010[^\]\u3011\n]+\u3011")
_BULLET_LINE_RE = re.compile(r"(?m)^\s*[-*\u2022]\s+\S")

_BUNDLER_RES = (
    re.compile(
        r"(?:\u4e00\u5e76|\u4e00\u8d77|\u987a\u4fbf|\u540c\u65f6|\u4e00\u5757\u513f?)"
        r"\s*(?:\u628a.{0,12})?"
        r"(?:\u5b9a|\u9009|\u786e\u8ba4|\u62cd\u677f|\u51b3\u5b9a|\u56de\u590d|\u5b9a\u4e0b|\u9009\u597d|\u6572\u5b9a)"
    ),
    re.compile(
        r"\u8fd9\s*(?:[\u4e24\u4e8c\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u51e0\u591a]|[2-9]|\d{2,})"
        r"\s*[\u4e2a\u9879\u6761\u70b9\u7ec4]\s*"
        r"(?:\u95ee\u9898|\u51b3\u5b9a|\u51b3\u7b56|\u4e8b\u9879|\u4e8b\u60c5|\u90fd|\u4e00\u8d77|\u5206\u522b)"
    ),
    re.compile(
        r"\u5206\u522b\s*(?:\u9009|\u5b9a|\u786e\u8ba4|\u51b3\u5b9a|\u62cd\u677f|\u56de\u590d|\u8bf4\u4e00\u4e0b)"
    ),
    re.compile(
        r"\b(?:both|all\s+\d+|two|three|multiple|several)\s+(?:questions|decisions)\b",
        re.IGNORECASE,
    ),
)


def _is_regular(path):
    """True for a regular file on disk; symlinks, directories, and FIFOs return False."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except (OSError, ValueError):
        return False


def _clean_for_scan(text, strip_badge=False):
    """Remove code blocks, inline code, URLs, optional leading badge, and parenthetical examples."""
    cleaned = strip_url_query_marks(prose_only(text))
    cleaned = _URL_RE.sub(" ", cleaned)
    if strip_badge:
        cleaned = _LEAD_BADGE_RE.sub("", cleaned, count=1)
    return _PAREN_EXAMPLE_RE.sub(" ", cleaned)


def _clean_comment_for_questions(text):
    """Strip code, URLs, examples, blockquotes, and quoted spans before counting comment questions."""
    cleaned = _clean_for_scan(text, strip_badge=False)
    cleaned = _BLOCKQUOTE_LINE_RE.sub(" ", cleaned)
    return _QUOTED_SPAN_RE.sub(" ", cleaned)


def _check_single_ask(ask):
    """Return a block reason when one `--ask` text packs multiple decisions, else None."""
    cleaned = _clean_for_scan(ask, strip_badge=True)
    q_count = len(_QMARK_RE.findall(cleaned))
    if q_count >= 2:
        return (
            "needs-you-atomicity-guard: an --ask question contains multiple questions (%d question marks). "
            "Put each decision in its own --ask flag, or ask one decision at a time and wait for the answer."
            % q_count
        )
    numbered_hits = sum(
        len(rx.findall(cleaned))
        for rx in (
            _PAREN_NUM_RE, _RIGHT_PAREN_NUM_RE, _CN_ENUM_NUM_RE,
            _DOT_NUM_RE, _CIRCLED_RE, _ORDINAL_ITEM_RE, _Q_LABEL_RE,
        )
    )
    if numbered_hits >= 2 or len(_TAG_RE.findall(cleaned)) >= 2 or len(_BULLET_LINE_RE.findall(cleaned)) >= 2:
        return (
            "needs-you-atomicity-guard: an --ask question bundles multiple numbered or tagged items. "
            "Put each decision in its own --ask flag, or ask one decision at a time."
        )
    if any(rx.search(cleaned) for rx in _BUNDLER_RES):
        return (
            "needs-you-atomicity-guard: an --ask question uses a multi-decision bundler phrase. "
            "Put each decision in its own --ask flag, or ask one decision at a time."
        )
    return None


def check_atomicity(asks, comments=()):
    """Return a block reason when a card packs multiple decisions into one question, else None."""
    non_empty_asks = [a for a in asks if isinstance(a, str) and a.strip()]
    for ask in non_empty_asks:
        reason = _check_single_ask(ask)
        if reason:
            return reason

    combined = "\n".join(c for c in comments if isinstance(c, str) and c.strip())
    if not combined:
        return None
    comment_q = len(_QMARK_RE.findall(_clean_comment_for_questions(combined)))
    if non_empty_asks:
        if comment_q >= 1:
            return (
                "needs-you-atomicity-guard: --comment/--comment-file contains an unquoted question mark "
                "alongside --ask. Move any question into its own --ask flag, or wrap non-question text "
                "(such as error or log output) in code spans or quotes so --comment holds context only."
            )
        return None
    if comment_q >= 2:
        return (
            "needs-you-atomicity-guard: --ask was omitted and --comment/--comment-file contains "
            "%d unquoted questions. Put each decision in its own --ask flag and keep only context in --comment."
            % comment_q
        )
    return None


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


def _read_comment_files(paths, folder, heredoc_bodies):
    texts = []
    for raw in paths:
        if raw == "-":
            texts.extend(heredoc_bodies)
            continue
        native = hook_io.native_path(os.path.expanduser(raw))
        resolved = os.path.join(folder, native)
        if _is_regular(resolved):
            try:
                with open(resolved, "rb") as handle:
                    texts.append(handle.read(MAX_BODY_BYTES).decode("utf-8", errors="replace"))
            except OSError:
                pass
    return texts


def find_needs_you_calls(command, base, depth=0):
    """Return [(asks, comments)] for each `Needs you` set call or `--ask` update in `command`."""
    calls, folder = [], str(base)
    for segment, bodies in split_segments_heredocs(command):
        try:
            words = shlex.split(segment)
        except ValueError:
            continue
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
        elif program == "orca" or ORCA_CMD_RE.match(words[0]):
            if not _is_orca_item_set(words):
                continue
        else:
            continue
        status, is_help, asks, comments, comment_files = _parse_set_flags(words[1:])
        if not is_help and (status == "needs-you" or (not status and bool(asks))):
            all_comments = comments + _read_comment_files(comment_files, here, bodies)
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
