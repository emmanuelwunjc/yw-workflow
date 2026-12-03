#!/usr/bin/env python3
"""PreToolUse hook (Bash and Agent): hold the model and surface of each agent role.

The roles, their models and surfaces come from `[model_rule]` in
~/.handrail.toml, and the defaults are in handrail_config.py (the owner's rule
of 2026-12-03). A repo config cannot change them. Roles:

- bot: a bot automation (`orca automations create|edit` of a bot).
- plan: a workspace named `plan-...`, and the Plan subagent type.
- grill: a workspace named `grill-...`.
- worker: every other workspace.
- subagent: every other Agent call.

Blocks (exit 2, one line that names the fix):
- `orca orchestration worker-start` without `--terminal`, unless the worker
  surface is chat and `--model` is the worker model.
- `orca worktree create` or `orca agent launch` of a claude agent unless it
  names the `--model` and `--surface` of its role. A missing `--surface` is
  blocked too, because it follows a user setting that can differ.
- `orca automations create|edit` of a bot automation with a `--model` other
  than the bot model. `edit` asks `orca automations list` whether the id is a
  bot's. No `--model` passes: the run follows the bot.
- An Agent call of type `fork`, which always takes the parent's model.

Rewrites (updatedInput, no permissionDecision, so permissions still apply):
- Every other Agent call gets `model` of role plan (type Plan) or subagent.
  In auto mode Claude Code can deny a changed call once. The model then sends
  the changed call again, which passes.

Reads `orca`, a path to it, and `$ORCA_CLI_COMMAND` in any spelling, where the
shell runs it: first in a command, after a wrapper such as `timeout`, inside
`$(...)` or backticks, and in the text of `bash -c`, `eval` or a shell heredoc.
Comments, quoted text and other heredocs are data.

Misses: a command inside a script file, a start that another program runs (e.g.
`python3 -c`, `ssh`, `find -exec`), a shell alias or another variable that
holds `orca`, `orca terminal create --command claude`, a project automation
(no `--bot`), and agents the Workflow tool starts.

A config that cannot load leaves the defaults in force.
Switch: `[rules] model_rule = false` in ~/.handrail.toml.
Self-test: model-rule-selftest.py.
"""
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import handrail_config

OPERATORS = set(";&|()<>\n")
ORCA_VAR = re.compile(r"^\$\{?ORCA_CLI_COMMAND\b")
HEREDOC = re.compile(
    r"^(?P<head>[^\n]*?)<<-?\s*[\\'\"]?(?P<tag>\w+)['\"]?(?P<tail>[^\n]*)\n"
    r"(?P<body>.*?)^\s*(?P=tag)\s*$", re.M | re.S)
SHELLS = ("bash", "sh", "zsh")
SHELL_C = re.compile(r"^-[a-z]*c$")
KEYWORDS = ("!", "{", "if", "then", "elif", "else", "while", "until", "do")
WRAPPERS = ("env", "timeout", "time", "nohup", "command", "exec", "xargs", "sudo", "nice", "caffeinate")
ASSIGNMENT = re.compile(r"^\w+\+?=")
SUBCOMMAND = re.compile(r"worker-start|worktree\s+create|agent\s+launch|automations\s+(create|edit)")
NAMED_ROLES = ("plan", "grill")  # a workspace named <role>-... has that role
STARTS = (("orchestration", "worker-start"), ("worktree", "create"), ("agent", "launch"),
          ("automations", "create"), ("automations", "edit"))


def family(model):
    """`claude-opus-5-5` and `opus` are both `opus`."""
    match = re.match(r"claude-([a-z]+)-", model)
    return match.group(1) if match else model


def is_model(value, want):
    """A full id satisfies an alias. A full id in the config wants itself."""
    return value == want or value.startswith("claude-%s-" % want)


def settings():
    """(on, roles) from the user config. Loaded from home, so no repo config applies."""
    defaults = handrail_config.VALUE_DEFAULTS["model_rule"]
    try:
        config = handrail_config.load(Path.home())
        roles = {}
        for name, default in defaults.items():
            role = dict(default, **config.value("model_rule", name))
            if not all(isinstance(role[k], str) and role[k] for k in default):
                raise ValueError(name)
            roles[name] = role
        return config.enabled("model_rule"), roles
    except Exception as exc:  # a broken config must not disarm the guard
        sys.stderr.write("handrail: model_rule config unreadable (%s), enforcing "
                         "defaults\n" % handrail_config.safe_error(exc))
        return True, defaults


def tokens(text):
    lexer = shlex.shlex(text, posix=True, punctuation_chars="".join(OPERATORS))
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def command_positions(segment):
    """The indexes of a simple command that can name its program.

    One index, after assignments and shell keywords. After a wrapper such as
    `timeout 60`, every later word, because the wrapper's own arguments vary.
    """
    for i, word in enumerate(segment):
        if word in KEYWORDS or ASSIGNMENT.match(word):
            continue
        return range(i, len(segment)) if os.path.basename(word) in WRAPPERS else range(i, i + 1)
    return range(0)


def reads_shell(head):
    """True when the command that takes a heredoc is a shell. `> x.sh` is a file."""
    words = re.sub(r"\d*>>?\s*\S+", " ", re.split(r"[;|&(]", head)[-1]).split()
    return any(os.path.basename(words[i]) in SHELLS for i in command_positions(words))


def closing(text, i):
    """The index of the `)` that closes a `$(` whose body starts at i."""
    depth, quote = 1, None
    while i < len(text):
        ch = text[i]
        if ch == "\\" and quote != "'":
            i += 1
        elif quote == '"' and text.startswith("$(", i):
            i = closing(text, i + 2)
        elif quote:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in "()":
            depth += 1 if ch == "(" else -1
            if not depth:
                return i
        i += 1
    return len(text)


def backtick(text, i):
    """The index of the backtick that closes the one before index i."""
    while i < len(text) and text[i] != "`":
        i += 2 if text[i] == "\\" else 1
    return min(i, len(text))


def scan(text):
    """(the text without comments and substitution bodies, the bodies that run).

    A substitution is `$(...)` or a backtick pair. `$_` stands in its place, so
    the argument that holds it stays one word. Single-quoted text stays as it is.
    """
    out, bodies, quote, i = [], [], None, 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and quote != "'":
            out.append(text[i:i + 2])
            i += 2
            continue
        opener = "$(" if text.startswith("$(", i) else "`" if ch == "`" else None
        if quote != "'" and opener:
            start = i + len(opener)
            end = closing(text, start) if opener == "$(" else backtick(text, start)
            bodies.append(text[start:end])
            out.append("$_")
            i = end + 1
            continue
        if quote:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (not i or text[i - 1] in " \t\n;&|()"):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
            continue
        out.append(ch)
        i += 1
    return "".join(out), bodies


def segments(words):
    """The simple commands: the words between two operators."""
    current = []
    for word in words:
        if set(word) <= OPERATORS:
            yield current
            current = []
        else:
            current.append(word)
    yield current


def orca_calls(command, depth=0):
    """(subcommand pair, argument list) for each orca start the command runs.

    Raises ValueError when the quoting cannot be read.
    """
    text = command.replace("\\\n", " ")
    # A heredoc body is data, unless a shell reads it.
    text = HEREDOC.sub(lambda m: m.group(0) if reads_shell(m["head"])
                       else m["head"] + m["tail"], text)
    text, inner = scan(text)
    for segment in segments(tokens(text)):
        positions = command_positions(segment)
        for i in positions:
            word = segment[i]
            if os.path.basename(word) == "orca" or ORCA_VAR.match(word):
                pair = tuple(segment[i + 1:i + 3])
                if pair in STARTS:
                    yield pair, segment[i + 3:]
        if any(os.path.basename(segment[i]) in SHELLS for i in positions):
            inner += [segment[j + 1] for j in range(len(segment) - 1) if SHELL_C.match(segment[j])]
        if positions and segment[positions[0]] == "eval":
            inner.append(" ".join(segment[positions[0] + 1:]))
    for body in inner:
        if depth < 3 and SUBCOMMAND.search(body):
            yield from orca_calls(body, depth + 1)


def flags(args):
    found = {}
    for i, arg in enumerate(args):
        if not arg.startswith("--"):
            continue
        name, eq, value = arg.partition("=")
        if not eq:
            value = args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("--") else ""
        found[name] = value
    return found


def workspace_name(pair, found, cwd):
    if pair == ("worktree", "create"):
        return found.get("--name", "")
    selector = found.get("--worktree", "")
    if selector in ("", "active", "current"):
        path = os.path.abspath(cwd)
        while path != os.path.dirname(path) and not os.path.exists(os.path.join(path, ".git")):
            path = os.path.dirname(path)
        selector = path if os.path.dirname(path) != path else cwd
    return re.split(r"[/:]", selector.rstrip("/"))[-1]


def is_bot_automation(ident):
    """False only when Orca lists the automation and it has no bot."""
    try:
        out = subprocess.run(["orca", "automations", "list", "--json"], capture_output=True,
                             text=True, timeout=15, check=True).stdout
        for item in json.loads(out)["result"]["automations"]:
            if item["id"] == ident:
                return bool(item.get("bot"))
    except Exception:
        pass
    return True


def problem(pair, args, cwd, roles):
    """The reason to block one orca call, or None."""
    if "--help" in args or "-h" in args:
        return None
    found = flags(args)
    called = "`orca %s %s`" % pair
    model = found.get("--model", "")
    if pair == ("orchestration", "worker-start"):
        role = roles["worker"]
        if found.get("--terminal") or (role["surface"] == "chat" and is_model(model, role["model"])):
            return None
        if role["surface"] == "chat":
            return "%s without --terminal needs `--model %s`." % (called, role["model"])
        flag = "--agent claude --model %s --surface %s" % (role["model"], role["surface"])
        return ("%s without --terminal follows your Chat or CLI setting: run `orca worktree create %s` "
                "(or `orca agent launch` with the same flags), then `worker-start --terminal "
                "<term_ handle>`." % (called, flag))
    if pair[0] == "automations":
        want = roles["bot"]["model"]
        if "--model" not in found or is_model(model, want):
            return None
        if pair[1] == "create":
            bot = "--bot" in found
        else:
            ident = found.get("--id") or next((a for a in args[:1] if not a.startswith("--")), "")
            bot = is_bot_automation(ident)
        return ("%s: a bot automation runs on %s, so drop --model or use --model %s."
                % (called, want, want) if bot else None)
    agent = found.get("--agent", "")
    if not agent.startswith(("claude", "$")):  # a variable can hold claude
        return None
    name = workspace_name(pair, found, cwd)
    key = next((r for r in NAMED_ROLES if name.startswith(r + "-")), "worker")
    role = roles[key]
    if found.get("--surface") == role["surface"] and is_model(model, role["model"]):
        return None
    return "%s: the %s role needs `--model %s --surface %s`." % (called, key, role["model"], role["surface"])


def check_bash(command, cwd, roles):
    try:
        calls = list(orca_calls(command))
    except ValueError:
        if SUBCOMMAND.search(command):
            return ["the model rule hook cannot read the quoting of this orca command: "
                    "simplify it, e.g. put long text in a file."]
        return []
    return [p for p in (problem(pair, args, cwd, roles) for pair, args in calls) if p]


def main():
    try:
        payload = json.load(sys.stdin)
        tool, data = payload["tool_name"], payload["tool_input"]
    except (ValueError, KeyError, TypeError):
        sys.exit(0)
    if tool not in ("Bash", "Monitor", "Agent"):
        sys.exit(0)
    command = str(data.get("command") or "")
    if tool != "Agent" and "orca" not in command and "ORCA_CLI_COMMAND" not in command:
        sys.exit(0)  # the config costs a git call, so skip it when it cannot matter
    on, roles = settings()
    if not on:
        sys.exit(0)
    if tool != "Agent":
        found = check_bash(command, payload.get("cwd") or os.getcwd(), roles)
        if found:
            print("Blocked by the model rule: " + " ".join(found), file=sys.stderr)
            sys.exit(2)
        sys.exit(0)
    plan = data.get("subagent_type") == "Plan"
    want = family(roles["plan" if plan else "subagent"]["model"])
    if data.get("subagent_type") == "fork":
        print("Blocked by the model rule: a fork takes the parent's model, so use "
              'subagent_type "general-purpose" with model "%s".' % want, file=sys.stderr)
        sys.exit(2)
    if data.get("model") != want:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "updatedInput": dict(data, model=want),
            "additionalContext": "The model rule set this subagent's model to %s." % want,
        }}))
    sys.exit(0)


if __name__ == "__main__":
    main()
