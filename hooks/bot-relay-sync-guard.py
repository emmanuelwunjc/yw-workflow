#!/usr/bin/env python3
"""PreToolUse hook: link a peer bot's waiting item when the boss bot relays to it.

When <peer> has open `Needs you` items, `orca orchestration send --to bot:<peer>`
is denied unless it names one: `--item <n>`, or `item:<n>` in the body. Only in
the boss bot's home, outside subagents and workers. `--type status`, `--on`,
`--on-client` and any failed check pass. `reply` names no target, so it is out.
Off: `[rules] bot_relay_sync_guard = false`. Boss bot: `[orca_bot] boss_bot` /
`boss_bot_names` in the user's own config, or env YW_BOSS_BOT. Mail to a bot on
`[orca_bot] independent_bots` passes.
"""
import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_io  # noqa: E402
import handrail_config  # noqa: E402
import bot_needs_you  # noqa: E402
from bot_delegation_agy import is_agy_subagent  # noqa: E402
from bot_delegation_shell import ORCA_CMD_RE, SHELL_NAMES  # noqa: E402
from bot_relay_shell import shell_script, unwrap  # noqa: E402
from gh_shell_split import Redir, split_commands  # noqa: E402

RULE = "bot_relay_sync_guard"
DEADLINE = 5.0
MAX_PAGES = 20
MAX_BODY_BYTES = 1024 * 1024
MAX_TITLE = 120
MAX_DEPTH = 4  # `-c` strings inside `-c` strings
SHELL_TOOLS = {"Bash": "command", "run_command": "CommandLine"}
SUBAGENT_KEYS = ("agent_id", "agentId", "parentConversationId", "parent_conversation_id")
BOOLEAN_FLAGS = ("--json", "--full", "--help", "--interrupt")
_SENTINEL_RE = re.compile(r"__HEREDOC_\d+__")


def _is_regular(path):
    """True for a real file. A symlink, FIFO or folder is refused."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except (OSError, ValueError):
        return False


def _warn(what, exc):
    sys.stderr.write("handrail: %s (%s), %s allows the call\n"
                     % (what, handrail_config.safe_error(exc), RULE))


def boss_names():
    """Boss bot names from env or the user's own config. Never a repo config."""
    override = os.environ.get("YW_BOSS_BOT", "").strip()
    if override:
        return {override.casefold()}
    paths = (Path.home() / name for name in handrail_config.BASENAMES)
    path = next((p for p in paths if os.path.lexists(p)), None)
    if path is None or not _is_regular(path):
        return set()
    try:
        parse = json.loads if path.suffix == ".json" else handrail_config.parse_toml
        bot = parse(path.read_text(encoding="utf-8")).get("orca_bot", {})
        extra = bot.get("boss_bot_names")
        names = [bot.get("boss_bot")] + (extra if isinstance(extra, list) else [])
    except Exception as exc:
        _warn("user config unreadable", exc)
        return set()
    return {n.strip().casefold() for n in names if isinstance(n, str) and n.strip()}


def bot_names(home):
    """The names this bot answers to, or an empty set outside a bot home."""
    if not any(_is_regular(home / marker) for marker in ("bot.json", "SOUL.md")):
        return set()
    names = [home.name]
    if _is_regular(home / "bot.json"):
        try:
            data = json.loads((home / "bot.json").read_text(encoding="utf-8"))
            names.append(str(data.get("name") or ""))
        except (OSError, ValueError, AttributeError):
            pass
    return {n.strip().casefold() for n in names if n.strip()}


def rule_enabled(cwd):
    try:
        return handrail_config.load(cwd=cwd).enabled(RULE)
    except Exception as exc:
        _warn("config unreadable", exc)
        return False


def _strip_redirs(raw_tokens, heredocs):
    args, i = [], 0
    while i < len(raw_tokens):
        tok = raw_tokens[i]
        if isinstance(tok, Redir):
            i += 2
            continue
        args.append(_SENTINEL_RE.sub(lambda m: heredocs.get(m[0], m[0]), tok))
        i += 1
    return args


def parse_flags(words):
    flags, rest = {}, iter(words)
    for word in rest:
        if not word.startswith("--"):
            continue
        name, equals, value = word.partition("=")
        if not equals and name not in BOOLEAN_FLAGS:
            value = next(rest, "")
        flags[name] = value
    return flags


def skip_flags(words, at):
    """The index of the first word from `at` on that is no global flag or flag value."""
    while at < len(words) and words[at].startswith("--"):
        at += 1 if "=" in words[at] or words[at] in BOOLEAN_FLAGS else 2
    return at


def find_relays(command, base, depth=0):
    """Return (flags, folder) for each send to a bot on this computer."""
    relays, seen = [], set()
    for items, heredocs in split_commands(command):
        folder, saved = str(base), []
        for raw_tokens, prev_op, next_op in items:
            if raw_tokens in ("(", "$("):
                saved.append(folder)
                continue
            if raw_tokens == ")":
                if saved:
                    folder = saved.pop()
                continue
            args = _strip_redirs(raw_tokens, heredocs)
            words, here = unwrap(args, folder)
            if not words:
                continue
            if len(words) == 2 and words[0] == "cd" and prev_op not in ("|", "|&") and next_op not in ("|", "|&"):
                folder = os.path.join(folder, os.path.expanduser(words[1]))
            program = os.path.splitext(re.split(r"[\\/]", words[0])[-1].lower())[0]
            if program in SHELL_NAMES and depth < MAX_DEPTH:
                for item in find_relays(shell_script(program, words[1:]), here, depth + 1):
                    key = (tuple(sorted(item[0].items())), item[1])
                    if key not in seen:
                        seen.add(key)
                        relays.append(item)
                continue
            if program != "orca" and not ORCA_CMD_RE.match(words[0]):
                continue
            group = skip_flags(words, 1)
            verb = skip_flags(words, group + 1)
            if words[group:group + 1] != ["orchestration"] or words[verb:verb + 1] != ["send"]:
                continue
            # In command order, so a later flag wins, as in `orca`.
            flags = parse_flags(words[1:group] + words[group + 1:verb] + words[verb + 1:])
            if (flags.get("--to", "").startswith("bot:") and flags.get("--type") != "status"
                    and flags.get("--help", "false") == "false"  # `orca` reads only this as off
                    and not any(f in flags for f in ("--on", "--on-client"))):
                key = (tuple(sorted(flags.items())), here)
                if key not in seen:
                    seen.add(key)
                    relays.append((flags, here))
    return relays


def open_items(target, flags, run, deadline):
    """Return [(number, title)] waiting on <target>, or None when it cannot tell."""
    base = [os.environ.get("ORCA_CLI_COMMAND") or "orca", "bot", "item", "list",
            "--bot", target, "--status", "needs_you", "--json", "--limit", "100"]
    for name in ("--environment", "--pairing-code"):
        if flags.get(name):
            base += [name, flags[name]]
    if base[0].lower().endswith((".cmd", ".bat")) and re.search('[&|<>^%!"\r\n]', "".join(base)):
        return None  # cmd.exe would run these characters before the call is approved
    items, cursor = [], None
    for _ in range(MAX_PAGES):
        left = deadline - time.monotonic()
        if left <= 0:
            return None
        try:
            done = run(base + (["--cursor", cursor] if cursor else []), capture_output=True,
                       encoding="utf-8", errors="replace", timeout=left,
                       stdin=subprocess.DEVNULL)
            if done.returncode != 0:
                return None
            result = json.loads(done.stdout)["result"]
            items += [(row["number"], str(row.get("title") or "")) for row in result["items"]
                      if row.get("status") == "needs_you" and type(row.get("number")) is int]
            cursor = result.get("nextCursor")
        except Exception:  # a timeout, a missing CLI or an odd reply all allow the call
            return None
        if not cursor:
            return items
        cursor = str(cursor)
    return None


def cites_open_item(flags, folder, numbers):
    """True when --item, --body or --body-file names an open item."""
    if flags.get("--item", "").strip().lstrip("#") in numbers:
        return True
    texts = [flags.get("--body", "")]
    name = flags.get("--body-file", "")
    if name and name != "-":
        path = os.path.join(folder, os.path.expanduser(name))
        if _is_regular(path):
            try:
                with open(path, "rb") as handle:
                    texts.append(handle.read(MAX_BODY_BYTES).decode("utf-8", errors="replace"))
            except OSError:
                pass
    pattern = re.compile(r"\bitem(?::|\s+#?)(%s)\b" % "|".join(numbers), re.I)
    return any(pattern.search(text) for text in texts)


def command_of(payload):
    """The shell command in a Claude Code or raw agy payload, or ""."""
    call = payload["toolCall"] if isinstance(payload.get("toolCall"), dict) else {}
    tool = payload.get("tool_name") or call.get("name")
    args = payload.get("tool_input") or call.get("args")
    if tool not in SHELL_TOOLS or not isinstance(args, dict):
        return ""
    command = args.get(SHELL_TOOLS[tool])
    return command if isinstance(command, str) else ""


def deny_reason(target, items):
    # A title is written by another bot, so keep it to one short line.
    listed = "\n".join("  item %d: %s" % (n, " ".join(t.split())[:MAX_TITLE]) for n, t in items)
    return ("bot-relay-sync-guard: %s has open Needs you items and this message names none "
            "of them:\n%s\nPass `--item <number>` or cite `item:<number>` in the body, so "
            "the waiting item is linked." % (" ".join(target.split())[:MAX_TITLE], listed))


def evaluate(payload, cwd=None, run=subprocess.run):
    """Return a deny reason for one PreToolUse payload, or None to allow."""
    command = command_of(payload) if isinstance(payload, dict) else ""
    if ("orchestration" not in command or any(payload.get(k) for k in SUBAGENT_KEYS)
            or os.environ.get("ORCA_TASK_ID")
            or os.environ.get("ORCA_TERMINAL_ID", "").startswith("term_")
            or is_agy_subagent(payload, str(payload.get("session_id")
                                            or payload.get("conversationId") or "").strip())):
        return None
    base = cwd or payload.get("cwd") or os.getcwd()
    relays = find_relays(command, base)
    if not relays:
        return None
    home = Path(os.path.realpath(base))  # a linked home still sees its sibling bots
    names = bot_names(home)
    if not names & boss_names() or not rule_enabled(base):
        return None
    skipped = names | bot_needs_you.independent_names(home.parent)
    deadline = time.monotonic() + DEADLINE
    for flags, folder in relays:
        target = flags["--to"][len("bot:"):].strip()
        if not target or target.casefold() in skipped:
            continue
        items = open_items(target, flags, run, deadline)
        if items and not cites_open_item(flags, folder, [str(n) for n, _ in items]):
            return deny_reason(target, items)
    return None


def main():
    payload = hook_io.event_or_exit(__file__)
    try:
        reason = evaluate(payload)
    except Exception as exc:
        _warn("could not check this call", exc)
        return 0
    if reason:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
              "permissionDecision": "deny", "permissionDecisionReason": reason}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
