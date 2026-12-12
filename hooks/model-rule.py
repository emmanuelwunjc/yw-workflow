#!/usr/bin/env python3
"""PreToolUse hook (Claude Code and agy): hold the agent, model, effort and surface of each role.

The presets live in tools/models.json and the active user choice lives in
~/.yw-models.json (managed by `yw-models`). A repo config cannot change them.
Accepts both Claude Code payloads (`Bash`, `Monitor`, `Agent`) and agy payloads
(`run_command`, `manage_task(send_input)`, `send_command_input`, `invoke_subagent`),
and exports `evaluate()` / `check_agy()` for agy/hook.py to call directly.
Roles:

- cli: a workspace named `cli-...` (interactive CLI defaults are synced by `yw-models`).
- orchestrator: a workspace named `orchestrator-...`, `orch-...`, `coordinator-...`, or `coord-...`.
- bot / automation: bot automations (`orca automations create|edit` of a bot).
- plan: a workspace named `plan-...`, and the Plan subagent type.
- grill: a workspace named `grill-...`.
- reviewer: a workspace named `review-...`.
- worker: every other workspace. A `loop-...` workspace accepts worker or reviewer.
- subagent: every other Agent or invoke_subagent call.

Blocks (exit 2, one line that names the fix):
- `orca orchestration worker-start` without `--terminal`, unless the role's
  surface is chat or `--on`/`--environment` targets a remote server and the
  flags match the role.
- `orca worktree create --agent ...` or `orca agent launch` unless its
  `--agent`, `--model`, `--effort` (when required) and `--surface` match the
  active role.
- `orca automations create|edit` of a bot automation with agent/model/effort
  flags that disagree with the active preset. `--agent bot` and edits with no
  agent/model/effort flags pass.
- `orca orchestration send --chat new` (spawning execution chats).
- An Agent call of type `fork`, which always takes the parent's model.

Rewrites (updatedInput, no permissionDecision, so permissions still apply):
- Every other Agent call gets `model` from the active preset's subagent rule
  (or its Plan subagent override).

Reads `orca`, a path to it, and `$ORCA_CLI_COMMAND` in any spelling, where the
shell runs it: first in a command, after a wrapper such as `timeout`, inside
`$(...)` or backticks, and in the text of `bash -c`, `eval` or a shell heredoc.
Comments, quoted text and other heredocs are data.

Misses: a command inside a script file, a start that another program runs (e.g.
`python3 -c`, `ssh`, `find -exec`), a shell alias or another variable that
holds `orca`, `orca terminal create --command ...`, a project automation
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

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "hooks"))
sys.path.insert(0, str(ROOT / "tools"))
import handrail_config
import yw_models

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
SUBCOMMAND = re.compile(r"worker-start|orchestration\s+send|worktree\s+create|agent\s+launch|automations\s+(create|edit)")
PREFIX_ROLES = (
    ("orchestrator-", ("orchestrator",)),
    ("orch-", ("orchestrator",)),
    ("coordinator-", ("orchestrator",)),
    ("coord-", ("orchestrator",)),
    ("cli-", ("cli",)),
    ("plan-", ("plan",)),
    ("grill-", ("grill",)),
    ("review-", ("reviewer",)),
    ("loop-", ("worker", "reviewer")),
)
STARTS = (("orchestration", "worker-start"), ("orchestration", "send"),
          ("worktree", "create"), ("agent", "launch"), ("automations", "create"), ("automations", "edit"))
ESCALATE_ENV_RE = re.compile(r"^([^/\s]+/[^/\s]+)#([1-9]\d*)$")
AUTO_EDIT_BOOL_FLAGS = frozenset({"--json", "--once", "--enabled", "--disabled", "--reuse-session", "--fresh-session"})
SEND_BOOL_FLAGS = frozenset({"--help", "-h", "--json", "--interrupt", "--full"})


def settings(home=None):
    """(on, effective) from the user config. Loaded from home, so no repo config applies."""
    base = Path(home) if home is not None else Path.home()
    try:
        on = handrail_config.load(base).enabled("model_rule")
    except Exception as exc:  # a broken config must not disarm the guard
        sys.stderr.write("handrail: model_rule config unreadable (%s), enforcing "
                         "defaults\n" % handrail_config.safe_error(exc))
        on = True
    effective = yw_models.load_effective(base)
    return on, effective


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


def _segment_ops(words):
    """Yield (segment, trailing_operator_word) pairs for simple commands."""
    current = []
    for word in words:
        if word and set(word) <= OPERATORS:
            yield current, word
            current = []
        else:
            current.append(word)
    yield current, ""


def segments(words):
    """The simple commands: the words between two operators."""
    for seg, _ in _segment_ops(words):
        yield seg


def _leading_escalate(segment, orca_idx, exported_esc=None):
    """Extract YW_ESCALATE from leading env assignments (or after `env` / `export`), else exported_esc."""
    j = 0
    found_esc = None
    while j < orca_idx and (segment[j] in KEYWORDS or ASSIGNMENT.match(segment[j])):
        if segment[j].startswith("YW_ESCALATE="):
            found_esc = segment[j].split("=", 1)[1]
        j += 1
    if j < orca_idx and os.path.basename(segment[j]) == "env":
        j += 1
        while j < orca_idx:
            word = segment[j]
            if word == "--":
                j += 1
                break
            if word in ("-u", "-C", "-S", "--unset", "--chdir", "--split-string"):
                if word in ("-u", "--unset") and j + 1 < orca_idx and segment[j + 1] == "YW_ESCALATE":
                    found_esc = None
                j += 2
                continue
            if word.startswith("--unset="):
                if word.split("=", 1)[1] == "YW_ESCALATE":
                    found_esc = None
                j += 1
                continue
            if word.startswith("-"):
                j += 1
                continue
            break
        while j < orca_idx and ASSIGNMENT.match(segment[j]):
            if segment[j].startswith("YW_ESCALATE="):
                found_esc = segment[j].split("=", 1)[1]
            j += 1
    return found_esc if found_esc is not None else exported_esc


def _update_exported_escalate(segment, current):
    """Track `export YW_ESCALATE=...` and `unset YW_ESCALATE` within one shell block."""
    j = 0
    while j < len(segment) and (segment[j] in KEYWORDS or ASSIGNMENT.match(segment[j])):
        j += 1
    if j >= len(segment):
        return current
    cmd = os.path.basename(segment[j])
    args = segment[j + 1:]
    if cmd == "export":
        unexport = any(a == "-n" or (a.startswith("-") and not a.startswith("--") and "n" in a[1:]) for a in args)
        for arg in args:
            if unexport and arg.split("=", 1)[0] == "YW_ESCALATE":
                current = None
            elif not unexport and arg.startswith("YW_ESCALATE="):
                current = arg.split("=", 1)[1]
    elif cmd == "unset" and "YW_ESCALATE" in args:
        current = None
    return current


def _orca_calls_ctx(command, depth=0, exported_esc=None):
    """(subcommand pair, argument list, YW_ESCALATE value or None) for each orca start."""
    text = command.replace("\\\n", " ")
    # A heredoc body is data, unless a shell reads it.
    text = HEREDOC.sub(lambda m: m.group(0) if reads_shell(m["head"])
                       else m["head"] + m["tail"], text)
    text, scan_bodies = scan(text)
    inner = [(body, exported_esc) for body in scan_bodies]
    env_stack = []
    for segment, op in _segment_ops(tokens(text)):
        exported_esc = _update_exported_escalate(segment, exported_esc)
        positions = command_positions(segment)
        for i in positions:
            word = segment[i]
            if os.path.basename(word) == "orca" or ORCA_VAR.match(word):
                j = i + 1
                while j < len(segment):
                    g = segment[j]
                    if g in ("--json", "--full") or g.startswith(("--environment=", "--pairing-code=")):
                        j += 1
                    elif g in ("--environment", "--pairing-code") and j + 1 < len(segment):
                        j += 2
                    else:
                        break
                pair = tuple(segment[j:j + 2])
                if len(pair) == 2 and pair in STARTS:
                    yield pair, segment[j + 2:], _leading_escalate(segment, i, exported_esc)
        if any(os.path.basename(segment[i]) in SHELLS for i in positions):
            inner += [(segment[j + 1], exported_esc)
                      for j in range(len(segment) - 1) if SHELL_C.match(segment[j])]
        if positions and segment[positions[0]] == "eval":
            inner.append((" ".join(segment[positions[0] + 1:]), exported_esc))
        for ch in op:
            if ch == "(":
                env_stack.append(exported_esc)
            elif ch == ")" and env_stack:
                exported_esc = env_stack.pop()
    for body, sub_esc in inner:
        if depth < 3 and SUBCOMMAND.search(body):
            yield from _orca_calls_ctx(body, depth + 1, exported_esc=sub_esc)


def orca_calls(command, depth=0):
    """(subcommand pair, argument list) for each orca start the command runs.

    Raises ValueError when the quoting cannot be read.
    """
    for pair, call_args, _ in _orca_calls_ctx(command, depth=depth):
        yield pair, call_args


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


def positional_arg(args, bool_flags=()):
    """First positional argument, skipping option flags and their values."""
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            return args[i + 1] if i + 1 < len(args) else ""
        if arg.startswith("--"):
            name, eq, _ = arg.partition("=")
            i += 1 if (eq or name in bool_flags) else 2
        elif arg.startswith("-") and len(arg) > 1:
            i += 1
        else:
            return arg
    return ""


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


def workspace_roles(name):
    for prefix, keys in PREFIX_ROLES:
        if name.startswith(prefix):
            return keys
    return ("worker",)


def lookup_bot_name(bot_id):
    if not bot_id:
        return ""
    try:
        out = subprocess.run(["orca", "bot", "list", "--json"], capture_output=True,
                             text=True, timeout=15, check=True).stdout
        for bot in json.loads(out)["result"]["bots"]:
            if bot.get("id") == bot_id or bot.get("name") == bot_id:
                return bot.get("name") or ""
    except Exception:
        pass
    return ""


def lookup_bot_automation(ident, need_name=False):
    """(is_bot, bot_name, auto_name, lookup_ok). Fails closed when lookup fails."""
    if not ident:
        return True, "", "", False
    try:
        out = subprocess.run(["orca", "automations", "list", "--json"], capture_output=True,
                             text=True, timeout=15, check=True).stdout
        for item in json.loads(out)["result"]["automations"]:
            if item["id"] == ident:
                auto_name = item.get("name") or ""
                bot = item.get("bot")
                if not bot:
                    return False, "", auto_name, True
                name = lookup_bot_name(bot.get("botId", "")) if need_name else ""
                return True, name, auto_name, True
    except Exception:
        pass
    return True, "", "", False


def matches_role(found, role, require_surface=True):
    if found.get("--agent", "") != role["agent"]:
        return False
    if not yw_models.is_model(found.get("--model", ""), role["model"], role["agent"]):
        return False
    if role["effort"] and found.get("--effort", "") != role["effort"]:
        return False
    if require_surface and found.get("--surface", "") != role["surface"]:
        return False
    return True


def format_auto_flags(want):
    parts = ["--agent", want["agent"], "--model", want["model"]]
    if want["effort"]:
        parts += ["--effort", want["effort"]]
    return " ".join(parts)


def _unique_rendered(specs, formatter):
    out = []
    for spec in specs:
        rendered = "`%s`" % formatter(spec)
        if rendered not in out:
            out.append(rendered)
    return out


def _github_repo_from_url(url):
    m = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?/?$", (url or "").strip())
    return m.group(1) if m else None


def _git_origin_repo(path):
    if not path or not os.path.isdir(path):
        return None
    try:
        out = subprocess.run(["git", "-C", path, "remote", "get-url", "origin"], capture_output=True, text=True, timeout=5)
    except Exception:
        return None
    return _github_repo_from_url(out.stdout) if out.returncode == 0 else None


def _load_projects_entries():
    candidates = []
    if os.environ.get("PROJECTS_JSON"):
        candidates.append(Path(os.environ["PROJECTS_JSON"]))
    if os.environ.get("BOT_HOME"):
        candidates.append(Path(os.environ["BOT_HOME"]) / "projects.json")
    candidates.append(ROOT / "orca" / "loop" / "projects.json")
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict) and isinstance(data.get("projects"), dict):
            yield from data["projects"].items()


def _project_repo_for_id(repo_id):
    for _, proj in _load_projects_entries():
        if isinstance(proj, dict) and proj.get("orca_repo_id") == repo_id and proj.get("repo"):
            return proj["repo"]
    return None


def _project_repo_for_name(name):
    for key, proj in _load_projects_entries():
        if not isinstance(proj, dict) or not proj.get("repo"):
            continue
        if key == name or proj["repo"].split("/")[-1] == name:
            return proj["repo"]
    return None


def _orca_repos():
    orca_bin = os.environ.get("ORCA_CLI_COMMAND", "orca")
    try:
        out = subprocess.run([orca_bin, "repo", "list", "--json"], capture_output=True, text=True, timeout=10)
    except Exception:
        return []
    if out.returncode != 0 or not out.stdout.strip():
        return []
    try:
        data = json.loads(out.stdout)
    except Exception:
        return []
    repos = (data.get("result") or {}).get("repos") if isinstance(data, dict) else None
    return repos if isinstance(repos, list) else []


def _orca_repo_slug(item):
    gri = item.get("gitRemoteIdentity") or {}
    for cand in (gri.get("remoteUrl"), gri.get("canonicalKey")):
        if isinstance(cand, str):
            repo = _github_repo_from_url(cand)
            if repo:
                return repo
    return _git_origin_repo(item.get("path")) if item.get("path") else None


def _resolve_repo_id(repo_id):
    if not repo_id:
        return None
    repo = _project_repo_for_id(repo_id)
    if repo:
        return repo
    for item in _orca_repos():
        if isinstance(item, dict) and item.get("id") == repo_id:
            return _orca_repo_slug(item)
    return None


def _resolve_repo_name(name, remote):
    if not name:
        return None
    repo = _project_repo_for_name(name)
    if repo or remote:
        return repo
    for item in _orca_repos():
        if isinstance(item, dict) and item.get("displayName") == name:
            return _orca_repo_slug(item)
    return None


def _target_workspace_repo(found, cwd):
    remote = ("--on" in found) or ("--environment" in found) or ("--pairing-code" in found)
    wt = found.get("--worktree", "")
    raw_repo = found.get("--repo", "")
    if raw_repo and wt in ("", "new-child", "new-top-level"):
        if raw_repo.startswith("id:"):
            return _resolve_repo_id(raw_repo[3:])
        if raw_repo.startswith("path:"):
            return None if remote else _git_origin_repo(raw_repo[5:])
        if raw_repo.startswith("name:"):
            return _resolve_repo_name(raw_repo[5:], remote)
        if "/" in raw_repo and ":" not in raw_repo:
            repo = re.sub(r"\.git$", "", raw_repo.strip(), flags=re.I)
            return repo if re.match(r"^[^/\s]+/[^/\s]+$", repo) else None
        return None
    if wt in ("", "active", "current"):
        if found.get("--project") or found.get("--project-host-setup"):
            return None
        return None if remote else _git_origin_repo(cwd)
    if wt.startswith("path:"):
        return None if remote else _git_origin_repo(wt[5:])
    if wt.startswith("id:"):
        repo_id, _, _ = wt[3:].partition("::")
        return _resolve_repo_id(repo_id)
    return None


def _escalation_decision(called, found, keys, esc_ref, cwd, effective, require_surface=True):
    """Return (handled, reason_or_None) when YW_ESCALATE is present on a non-default start."""
    if esc_ref is None:
        return False, None
    if "worker" not in keys:
        return True, "%s: YW_ESCALATE only applies to worker starts, not %s." % (called, " or ".join(keys))
    if yw_models.is_failover_active(effective, "worker"):
        return True, "%s: failover is active on worker, so YW_ESCALATE cannot escalate." % called
    m = ESCALATE_ENV_RE.match(esc_ref)
    if not m:
        return True, "%s: YW_ESCALATE must be <owner/repo>#<pr-number>, got %r." % (called, esc_ref)
    repo, pr_num = m.group(1), int(m.group(2))
    target_repo = _target_workspace_repo(found, cwd)
    if not target_repo:
        return True, "%s: YW_ESCALATE cannot determine the target workspace repo for %s." % (called, repo)
    if target_repo.lower() != repo.lower():
        return True, "%s: YW_ESCALATE PR repo %s does not match target workspace repo %s." % (called, repo, target_repo)
    esc_specs = []
    for spec in yw_models.allowed_role_specs(effective, "worker"):
        esc, changed = yw_models.escalate_spec(effective, spec)
        if changed and esc not in esc_specs:
            esc_specs.append(esc)
    if not esc_specs:
        return True, "%s: active worker spec has no escalation target in tools/models.json." % called
    if not any(matches_role(found, s, require_surface=require_surface) and found.get("--effort", "") == s["effort"]
               for s in esc_specs):
        fmt = yw_models.format_flags if require_surface else format_auto_flags
        return True, "%s: YW_ESCALATE needs %s." % (called, " or ".join(_unique_rendered(esc_specs, fmt)))
    try:
        import review_rounds
        info = review_rounds.resolve_round_count(repo, pr=pr_num)
    except Exception as exc:
        detail = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        return True, "%s: YW_ESCALATE could not verify PR #%d rounds in %s (%s)." % (called, pr_num, repo, detail)
    if info["rounds"] < yw_models.ESCALATE_THRESHOLD:
        return True, "%s: PR #%d in %s has %d non-PASS review rounds (needs %d) for YW_ESCALATE." % (
            called, pr_num, repo, info["rounds"], yw_models.ESCALATE_THRESHOLD,
        )
    return True, None


def _send_problem(args):
    """Deny `orca orchestration send --chat new` unless real `--help`/`-h` is passed."""
    k, has_chat_new = 0, False
    while k < len(args) and args[k] != "--":
        tok = args[k]
        if tok in ("--help", "-h"):
            return None
        if tok in SEND_BOOL_FLAGS:
            k += 1
        elif tok == "--chat":
            has_chat_new = has_chat_new or (k + 1 < len(args) and args[k + 1].strip().lower() == "new")
            k += 2
        elif tok.startswith("--chat="):
            has_chat_new = has_chat_new or tok.split("=", 1)[1].strip().lower() == "new"
            k += 1
        elif tok.startswith("--"):
            k += 1 if "=" in tok else 2
        else:
            k += 1
    if has_chat_new:
        return ("`orca orchestration send --chat new` is blocked: dispatch a CLI terminal worker "
                "(`orca/loop/start.sh` or `orca worktree create --surface terminal` + "
                "`orca orchestration worker-start --terminal`), or omit `--chat new` to message the bot's Home Chat.")
    return None


def problem(pair, args, cwd, effective, escalate_ref=None):
    """The reason to block one orca call, or None."""
    if pair == ("orchestration", "send"):
        return _send_problem(args)
    if "--help" in args or "-h" in args:
        return None
    found = flags(args)
    called = "`orca %s %s`" % pair

    if pair == ("orchestration", "worker-start"):
        if found.get("--terminal"):
            return None
        target = found.get("--name") or re.split(r"[/:]", found.get("--worktree", "").rstrip("/"))[-1]
        keys = workspace_roles(target)
        allowed = [spec for k in keys for spec in yw_models.allowed_role_specs(effective, k)]
        remote = bool(found.get("--on") or found.get("--environment", "") not in ("", "local"))
        for spec in allowed:
            if (remote or spec["surface"] == "chat") and matches_role(found, spec, require_surface=False):
                return None
        if remote:
            handled, esc_reason = _escalation_decision(called, found, keys, escalate_ref, cwd, effective, False)
            if handled:
                return esc_reason
            return "%s on a remote server needs %s." % (called, " or ".join(_unique_rendered(allowed, format_auto_flags)))
        chat_specs = [s for s in allowed if s["surface"] == "chat"]
        term_specs = [s for s in allowed if s["surface"] != "chat"]
        if chat_specs and not term_specs:
            return "%s without --terminal needs %s." % (called, " or ".join(_unique_rendered(chat_specs, format_auto_flags)))
        if chat_specs:
            return ("%s without --terminal needs %s, or run `orca worktree create` with %s "
                    "(or `orca agent launch` with the same flags), then `worker-start --terminal "
                    "<term_ handle>`." % (
                        called,
                        " or ".join(_unique_rendered(chat_specs, format_auto_flags)),
                        " or ".join(_unique_rendered(term_specs, yw_models.format_flags)),
                    ))
        term_opts = _unique_rendered(term_specs, yw_models.format_flags)
        if len(term_opts) == 1:
            return ("%s without --terminal follows your Chat or CLI setting: run `orca worktree create %s` "
                    "(or `orca agent launch` with the same flags), then `worker-start --terminal "
                    "<term_ handle>`." % (called, yw_models.format_flags(term_specs[0])))
        return ("%s without --terminal follows your Chat or CLI setting: run `orca worktree create` with %s "
                "(or `orca agent launch` with the same flags), then `worker-start --terminal "
                "<term_ handle>`." % (called, " or ".join(term_opts)))

    if pair[0] == "automations":
        has_model_flags = any(k in found for k in ("--agent", "--model", "--effort"))
        create_pinned = (pair[1] == "create" and "--bot" in found
                         and yw_models.pinned_automation_spec(effective, found.get("--name", "")) is not None)
        if not has_model_flags and not create_pinned:
            return None
        bot_agent_only = found.get("--agent") == "bot" and "--model" not in found and "--effort" not in found
        need_name = bool(effective["bots"])
        if pair[1] == "create":
            if "--bot" not in found:
                return None
            auto_name = found.get("--name", "")
            pinned = yw_models.pinned_automation_spec(effective, auto_name)
            if pinned is None and bot_agent_only:
                return None
            bot_ref = found["--bot"]
            bot_name = bot_ref if bot_ref in effective["bots"] else (lookup_bot_name(bot_ref) if need_name else bot_ref)
        else:
            ident = found.get("--id") or positional_arg(args, AUTO_EDIT_BOOL_FLAGS)
            is_bot, bot_name, auto_name, lookup_ok = lookup_bot_automation(ident, need_name=need_name)
            if not is_bot:
                return None
            if not lookup_ok and effective.get("pinned_automations"):
                return "%s: cannot verify whether this automation is pinned: pass `--id <id>` or retry when `orca automations list` succeeds." % called
            pinned = yw_models.pinned_automation_spec(effective, auto_name)
            if pinned is None and bot_agent_only:
                return None
            if pinned is None and need_name and not bot_name:
                return "%s: cannot verify which bot owns this automation: pass `--id <id>` or use `--agent bot`." % called
        want = pinned if pinned is not None else yw_models.automation_spec(effective, bot_name)
        need_agent = True if pinned is not None else (not yw_models.automation_uses_bot_default(effective, bot_name))
        agent = found.get("--agent", "")
        model = found.get("--model", "")
        effort = found.get("--effort", "")
        agent_ok = (agent == want["agent"]) if (agent or need_agent) else True
        model_ok = (yw_models.is_model(model, want["model"], want["agent"])
                    if (agent or need_agent or "--model" in found or bool(want["effort"])) else True)
        effort_ok = (not want["effort"]) or effort == want["effort"]
        if agent_ok and model_ok and effort_ok:
            return None
        if pinned is not None:
            return "%s: pinned automation %r needs `%s`." % (called, auto_name, format_auto_flags(want))
        return "%s: a bot automation needs `--agent bot` or `%s`." % (called, format_auto_flags(want))

    if pair == ("worktree", "create") and "--agent" not in found:
        return None
    name = workspace_name(pair, found, cwd)
    keys = workspace_roles(name)
    allowed = [spec for k in keys for spec in yw_models.allowed_role_specs(effective, k)]
    if any(matches_role(found, spec, require_surface=True) for spec in allowed):
        return None
    handled, esc_reason = _escalation_decision(called, found, keys, escalate_ref, cwd, effective, True)
    if handled:
        return esc_reason
    opts = _unique_rendered(allowed, yw_models.format_flags)
    label = " or ".join(keys)
    return "%s: the %s role needs %s." % (called, label, " or ".join(opts))


def check_bash(command, cwd, effective):
    try:
        calls = list(_orca_calls_ctx(command))
    except ValueError:
        if SUBCOMMAND.search(command):
            return ["the model rule hook cannot read the quoting of this orca command: "
                    "simplify it, e.g. put long text in a file."]
        return []
    return [p for p in (problem(pair, args, cwd, effective, escalate_ref=esc) for pair, args, esc in calls) if p]


def extract_call(payload, agy_mode=False):
    """Normalize a Claude Code or agy hook payload into (kind, data, cwd)."""
    if not isinstance(payload, dict):
        if agy_mode:
            raise ValueError("hook payload must be a JSON object.")
        return None, None, None
    if "toolCall" in payload:
        tc = payload["toolCall"]
        if not isinstance(tc, dict):
            if agy_mode:
                raise ValueError("toolCall must be a JSON object.")
            return None, None, None
        tool = tc.get("name")
        if agy_mode and (not isinstance(tool, str) or not tool):
            raise ValueError("toolCall.name must be a non-empty string.")
        raw_args = tc.get("args")
        if raw_args is None:
            args = {}
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            if agy_mode:
                raise ValueError("toolCall.args must be a JSON object.")
            return None, None, None
    elif agy_mode:
        raise ValueError("hook payload is missing toolCall.")
    elif "tool_name" in payload:
        tool = payload.get("tool_name")
        raw_args = payload.get("tool_input")
        args = {} if raw_args is None else raw_args
        if not isinstance(args, dict):
            return None, None, None
    else:
        return None, None, None
    raw_cwd = args.get("Cwd") or payload.get("cwd")
    cwd = raw_cwd if isinstance(raw_cwd, str) and raw_cwd else os.getcwd()
    if tool in ("Bash", "Monitor"):
        return "shell", str(args.get("command") or ""), cwd
    if tool == "run_command":
        return "shell", str(args.get("CommandLine") or ""), cwd
    if tool == "send_command_input":
        return "shell", str(args.get("Input") or ""), cwd
    if tool == "manage_task":
        if args.get("Action") == "send_input":
            return "shell", str(args.get("Input") or ""), cwd
        return None, None, None
    if tool == "Agent":
        return "claude_agent", args, cwd
    if tool == "invoke_subagent":
        return "agy_subagent", args, cwd
    return None, None, None


def evaluate(payload, home=None, effective=None, on=None, agy_mode=False):
    """Evaluate one Claude Code or agy PreToolUse payload without printing or exiting."""
    try:
        kind, data, cwd = extract_call(payload, agy_mode=agy_mode)
    except ValueError as exc:
        return {"decision": "deny", "reason": "Blocked by the model rule: %s" % exc}
    if kind is None:
        return {"decision": "allow"}
    if kind == "shell" and "orca" not in data and "ORCA_CLI_COMMAND" not in data:
        return {"decision": "allow"}  # the config costs a git call, so skip it when it cannot matter
    if on is None or effective is None:
        loaded_on, loaded_eff = settings(home=home)
        on = loaded_on if on is None else on
        effective = loaded_eff if effective is None else effective
    if not on:
        return {"decision": "allow"}
    if kind == "shell":
        found = check_bash(data, cwd, effective)
        if found:
            return {"decision": "deny", "reason": "Blocked by the model rule: " + " ".join(found)}
        return {"decision": "allow"}
    if kind == "claude_agent":
        spec = yw_models.subagent_spec(effective, data.get("subagent_type") or "")
        is_claude = yw_models.is_claude_family(spec, effective)
        want = yw_models.model_family(spec["model"], spec["agent"], effective) if is_claude else None
        if data.get("subagent_type") == "fork":
            hint = ' with model "%s"' % want if want else ""
            return {"decision": "deny", "reason": ('Blocked by the model rule: a fork takes the parent\'s model, '
                                                   'so use subagent_type "general-purpose"%s.' % hint)}
        if want and data.get("model") != want:
            return {"decision": "rewrite", "updatedInput": dict(data, model=want),
                    "additionalContext": "The model rule set this subagent's model to %s." % want}
        return {"decision": "allow"}
    if kind == "agy_subagent":
        sub_type = str(data.get("TypeName") or "")
        if sub_type.lower() == "fork":
            return {"decision": "deny",
                    "reason": "Blocked by the model rule: fork subagents are blocked; use an allowed subagent type."}
        spec = yw_models.subagent_spec(effective, sub_type)
        if spec["agent"] == "antigravity":
            agy_map = effective.get("agy_subagent_models") or {}
            allowed = agy_map.get(spec["model"]) or [spec["model"]]
            got = str(data.get("Model") or "inherit")
            if got not in allowed:
                return {"decision": "deny",
                        "reason": "Blocked by the model rule: `invoke_subagent` needs Model %s." % " or ".join(allowed)}
        return {"decision": "allow"}
    return {"decision": "allow"}


def check_agy(payload, home=None, effective=None, on=None):
    """Callable entry point for agy/hook.py: returns {'decision': 'deny', 'reason': ...} or None."""
    try:
        result = evaluate(payload, home=home, effective=effective, on=on, agy_mode=True)
    except Exception as exc:
        return {"decision": "deny",
                "reason": "Blocked by the model rule: hook failed (%s)." % handrail_config.safe_error(exc)}
    if result["decision"] == "deny":
        return {"decision": "deny", "reason": result["reason"]}
    return None


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    agy_mode = "--agy" in args
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        if agy_mode:
            print(json.dumps({"decision": "deny", "reason": "Blocked by the model rule: hook payload is not JSON."}))
        sys.exit(0)
    if agy_mode:
        deny = check_agy(payload)
        if deny:
            print(json.dumps(deny))
        sys.exit(0)
    result = evaluate(payload)
    if result["decision"] == "deny":
        print(result["reason"], file=sys.stderr)
        sys.exit(2)
    if result["decision"] == "rewrite":
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "updatedInput": result["updatedInput"],
            "additionalContext": result["additionalContext"],
        }}))
    sys.exit(0)


if __name__ == "__main__":
    main()
