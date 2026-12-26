"""Select, validate, and execute trusted repository .claude/settings.json hooks.

--apply copies this file beside hook.py. Stdlib only and no side effects on import.
On Windows, explicit .bat/.cmd targets are rejected in args-form hooks; bare command
names that resolve through PATH/PATHEXT to .bat/.cmd shims still run via cmd.exe by
OS behavior, so prefer direct executables (e.g. python.exe) when paths hold metacharacters.
"""
import json
import os
import re
import sys
from pathlib import Path

from repo_root import is_trusted_workspace
from yw_shell import clean_payload, decided, git_shell, parse_pre_output

REPO_HOOK_EVENTS = ("PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop")
UNTRUSTED_SKIP_NOTICE = (
    "[yw-harness] Skipped repo .claude/settings.json hooks because this workspace "
    "is not in ~/.gemini/antigravity-cli/settings.json trustedWorkspaces."
)
UNTRUSTED_SESSION_NOTICE = (
    "[yw-harness] Repo .claude/settings.json defines hooks, but this workspace is "
    "not in ~/.gemini/antigravity-cli/settings.json trustedWorkspaces; repo hooks "
    "will be skipped until trusted."
)
_PROJECT_DIR_RE = re.compile(r"\$\{CLAUDE_PROJECT_DIR\}|\$CLAUDE_PROJECT_DIR(?![A-Za-z0-9_])")
_WIN_BATCH_EXTS = (".bat", ".cmd")


def matcher_matches(matcher, tool_name):
    if not matcher or matcher == "*":
        return True
    try:
        return re.fullmatch(matcher, tool_name) is not None
    except re.error:
        return False


def _has_command_handler(handler):
    return isinstance(handler, dict) and (
        bool(handler.get("command")) or handler.get("args") is not None
    )


def _matching_groups(groups, tool_name=None):
    if not isinstance(groups, list):
        return []
    matched = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        if tool_name is not None and not matcher_matches(group.get("matcher", ""), tool_name):
            continue
        handlers = group.get("hooks") or []
        if isinstance(handlers, list) and any(_has_command_handler(h) for h in handlers):
            matched.append(group)
    return matched


def _repo_hooks_map(root, warn=False):
    settings_path = root / ".claude" / "settings.json"
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        if warn:
            print(f"[yw-harness] malformed or unreadable {settings_path}: {err}", file=sys.stderr)
        return None
    if not isinstance(data, dict):
        if warn:
            print(f"[yw-harness] expected JSON object in {settings_path}", file=sys.stderr)
        return None
    hooks = data.get("hooks")
    return hooks if isinstance(hooks, dict) else None


def repo_settings_hooks(root, event_name, tool_name=None):
    """Return hook groups from <root>/.claude/settings.json only for trusted workspaces."""
    groups, _, _ = post_repo_hooks(root, event_name, tool_name, check_pre=False)
    return groups


def post_repo_hooks(root, event_name, tool_name=None, check_pre=True):
    """Return (groups, untrusted_notice, warned_stderr) for trusted/untrusted repo hooks."""
    if root is None or not (root / ".claude" / "settings.json").is_file():
        return [], None, False
    trusted = is_trusted_workspace(root)
    hooks = _repo_hooks_map(root, warn=trusted)
    matched = _matching_groups(hooks.get(event_name) if hooks else None, tool_name=tool_name)
    if trusted:
        return matched, None, False
    if matched:
        print(UNTRUSTED_SKIP_NOTICE, file=sys.stderr)
        return [], UNTRUSTED_SKIP_NOTICE, True
    if check_pre and hooks and _matching_groups(hooks.get("PreToolUse"), tool_name=tool_name):
        return [], UNTRUSTED_SKIP_NOTICE, False
    return [], None, False


def untrusted_hooks_notice(root):
    """Return fixed SessionStart warning if an untrusted workspace defines repo hooks."""
    if root is None or not (root / ".claude" / "settings.json").is_file():
        return None
    hooks = _repo_hooks_map(root, warn=False)
    if not hooks or not any(_matching_groups(hooks.get(ev)) for ev in REPO_HOOK_EVENTS):
        return None
    return None if is_trusted_workspace(root) else UNTRUSTED_SESSION_NOTICE


def combine_post_answer(data, answer, notice, warned_stderr=False):
    """Append an untrusted-hooks notice to PostToolUse overwriteResult or fall back to stderr."""
    if not notice:
        return answer
    if isinstance(answer.get("overwriteResult"), str):
        return {"overwriteResult": f"{answer['overwriteResult']}\n\n{notice}"}
    if isinstance(data.get("result"), str):
        return {"overwriteResult": f"{data['result']}\n\n{notice}"}
    if not warned_stderr:
        print(notice, file=sys.stderr)
    return answer


def expand_project_dir(text, root):
    """Expand ${CLAUDE_PROJECT_DIR} and $CLAUDE_PROJECT_DIR once without re-scanning."""
    root_str = str(root)
    return _PROJECT_DIR_RE.sub(lambda _match: root_str, text)


def repo_command_argv(cmd_template, args, root, windows=os.name == "nt"):
    """Validate and expand a command + args repo hook handler into a direct argv list."""
    if not isinstance(cmd_template, str) or not cmd_template.strip():
        raise ValueError("command must be a non-empty string when args is set")
    if not isinstance(args, list):
        raise ValueError("args must be a JSON list of strings")
    if not all(isinstance(item, str) for item in args):
        raise ValueError("each item in args must be a string")
    cmd = expand_project_dir(cmd_template, root)
    if not cmd.strip():
        raise ValueError("expanded command must be non-empty")
    if windows and cmd.rstrip(" .").lower().endswith(_WIN_BATCH_EXTS):
        raise ValueError("Windows .bat/.cmd targets are rejected in args-form repo hooks")
    return [cmd, *(expand_project_dir(item, root) for item in args)]


def run_repo_command(cmd_template, root, payload, fail_closed=False, args=None):
    """Execute one command (string form via sh -c, or args form directly) from a repo hook."""
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root), PYTHONDONTWRITEBYTECODE="1")
    if args is not None:
        try:
            argv = repo_command_argv(cmd_template, args, root)
        except ValueError as err:
            if fail_closed:
                return f"BLOCKED: invalid repo hook args: {err}", None
            print(f"[yw-harness] skipped invalid repo hook args: {err}", file=sys.stderr)
            return None, None
        label = Path(argv[0]).name or "repo-hook"
    else:
        if not isinstance(cmd_template, str) or not cmd_template:
            if fail_closed:
                return "BLOCKED: invalid repo hook command: command must be a non-empty string", None
            print("[yw-harness] skipped invalid repo hook command: command must be a non-empty string", file=sys.stderr)
            return None, None
        argv = [git_shell("sh"), "-c", cmd_template]
        label = (cmd_template.split() or ["repo-hook"])[0]
    done = decided(argv, clean_payload(payload), cwd=str(root), timeout=20, env=env)
    if fail_closed:
        return parse_pre_output(label, done)
    if done.returncode == 2:
        return done.stderr.strip() or f"{label} blocked this call", None
    if done.returncode == 0 and done.stdout.strip():
        try:
            parsed = json.loads(done.stdout)
        except ValueError:
            return None, None
        if parsed.get("decision") == "block":
            return parsed.get("reason") or "repo Stop hook blocked this turn", None
        out = parsed.get("hookSpecificOutput") or {}
        if out.get("permissionDecision") == "deny":
            return out.get("permissionDecisionReason") or "repo hook denied", None
        msg = parsed.get("systemMessage")
        return None, (str(msg) if msg else None)
    return None, None
