#!/usr/bin/env python3
"""Run Claude Code guard hooks and repo bridging on Antigravity CLI (agy) events.

Usage: hook.py {session-start|pre|post|pre-invocation|post-invocation|stop}, with the
agy hook JSON payload on stdin. Single-source guard scripts stay in their own
files; this adapter translates payloads and dynamically dispatches repo
.claude/settings.json hooks.
"""
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # no __pycache__ in the plugin folder
sys.path.insert(0, str(HERE))
try:
    from yw_shell import decided as _decided, git_shell  # noqa: E402
    MODULE_FAULT = None
except BaseException as why:  # an exit too: pre denies each call and names the file
    MODULE_FAULT = f"BLOCKED: the agy guard adapter cannot load {HERE / 'yw_shell.py'}: {why}"
# Keys of an edit call that hold the text being replaced.
OLD_KEYS = {"Target", "TargetContent"}
# Keys that hold no new text.
SKIP_KEYS = {"Path", "TargetFile", "AbsolutePath", "toolSummary", "toolAction"}
PURE_WRITE_TOOLS = {"write_file", "write_to_file"}
EDIT_TOOLS = {"edit_file", "replace_file_content", "multi_replace_file_content", "sed_file"}
NOTEBOOK_TOOLS = {"notebook_edit"}
SHELL_TOOLS = {"run_command": "CommandLine", "send_command_input": "Input"}
MAX_RULE_BYTES = 24000


def load_config():
    """Load paths.json beside this script; expand ~ and AGY_* env overrides."""
    raw = json.loads((HERE / "paths.json").read_text(encoding="utf-8"))
    out = {}
    for k, v in raw.items():
        env_val = os.environ.get("AGY_" + k.upper())
        if isinstance(v, bool):
            out[k] = v if env_val is None else env_val.lower() in ("1", "true", "yes")
        elif isinstance(v, int):
            if env_val is None:
                out[k] = v
            else:
                try:
                    out[k] = int(env_val)
                except ValueError:
                    out[k] = v
        elif v is None:
            out[k] = Path(env_val).expanduser() if env_val else None
        else:
            out[k] = Path(env_val if env_val is not None else str(v)).expanduser()
    return out


def strings(value, keys):
    """Yield every string under a dict key accepted by `keys`, at any depth."""
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, str):
                if keys(k):
                    yield v
            else:
                yield from strings(v, keys)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item, keys)


def workspace_root(cwd):
    """Resolve the git repo root or nearest workspace root, never returning HOME."""
    if not cwd or not os.path.isdir(cwd):
        return None
    home = Path.home().resolve()
    start = Path(cwd).resolve()
    if start == home:
        return None
    try:
        done = subprocess.run(
            ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=3,
        )
        if done.returncode == 0 and done.stdout.strip():
            root = Path(done.stdout.strip()).resolve()
            return None if root == home else root
    except (OSError, subprocess.SubprocessError):
        pass
    cur = start
    while cur != cur.parent and cur != home:
        if any((cur / name).is_file() for name in (".claude/settings.json", "CLAUDE.md", "bot.json")):
            return cur
        cur = cur.parent
    return None


def claude_calls(data):
    """Map one agy tool call to Claude-shaped PreToolUse/PostToolUse payloads."""
    call = data.get("toolCall") or {}
    name, args = call.get("name", ""), call.get("args") or {}
    cwd = args.get("Cwd") or data.get("cwd") or os.getcwd()
    base = {"session_id": data.get("conversationId", "nosession"), "cwd": cwd}
    if isinstance(data.get("transcriptPath"), str) and data["transcriptPath"]:
        base["transcript_path"] = data["transcriptPath"]
    agent_id = data.get("agent_id") or data.get("agentId")
    if agent_id:
        base["agent_id"] = agent_id
    if name in SHELL_TOOLS:
        command = str(args.get(SHELL_TOOLS[name]) or "")
        return [dict(base, tool_name="Bash", tool_input={"command": command})]
    if name == "manage_task" and args.get("Action") == "send_input":
        command = str(args.get("Input") or "")
        return [dict(base, tool_name="Bash", tool_input={"command": command})]
    if name == "run_workflow":
        script = str(args.get("Script") or "")
        if not script:
            return []
        wf_path = os.path.join(cwd, "workflow_script.py")
        return [
            dict(base, tool_name="Edit", tool_input={"file_path": wf_path, "old_string": "", "new_string": script}),
            dict(base, tool_name="Bash", tool_input={"command": script}, _from_workflow=True),
        ]
    if name in PURE_WRITE_TOOLS:
        path = args.get("Path") or args.get("TargetFile") or args.get("AbsolutePath") or name
        if "Content" in args:
            new = str(args.get("Content") or "")
        elif "CodeContent" in args:
            new = str(args.get("CodeContent") or "")
        else:
            new = "\n".join(strings(args, lambda k: k not in OLD_KEYS | SKIP_KEYS))
        return [dict(base, tool_name="Write", tool_input={
            "file_path": path, "content": new, "append": bool(args.get("Append")),
        })]
    if name in EDIT_TOOLS:
        path = args.get("Path") or args.get("TargetFile") or args.get("AbsolutePath") or name
        if name == "edit_file":
            raw_edits = args.get("Edits")
            if isinstance(raw_edits, list) and raw_edits:
                edits = [{"old_string": str(e.get("Target") or ""), "new_string": str(e.get("Replacement") or ""), "replace_all": True} for e in raw_edits if isinstance(e, dict)]
                return [dict(base, tool_name="Edit", tool_input={"file_path": path, "old_string": "\n".join(e["old_string"] for e in edits), "new_string": "\n".join(e["new_string"] for e in edits), "edits": edits})]
            return [dict(base, tool_name="Edit", tool_input={"file_path": path, "old_string": str(args.get("Target") or ""), "new_string": str(args.get("Replacement") or ""), "replace_all": True})]
        if name == "replace_file_content":
            return [dict(base, tool_name="Edit", tool_input={"file_path": path, "old_string": str(args.get("TargetContent") or ""), "new_string": str(args.get("ReplacementContent") or ""), "replace_all": bool(args.get("AllowMultiple"))})]
        if name == "multi_replace_file_content":
            chunks = args.get("ReplacementChunks")
            if isinstance(chunks, list) and chunks:
                edits = [{"old_string": str(c.get("TargetContent") or ""), "new_string": str(c.get("ReplacementContent") or ""), "replace_all": bool(c.get("AllowMultiple"))} for c in chunks if isinstance(c, dict)]
                return [dict(base, tool_name="Edit", tool_input={"file_path": path, "old_string": "\n".join(e["old_string"] for e in edits), "new_string": "\n".join(e["new_string"] for e in edits), "edits": edits})]
        new = "\n".join(strings(args, lambda k: k not in OLD_KEYS | SKIP_KEYS))
        old = "\n".join(strings(args, lambda k: k in OLD_KEYS))
        return [dict(base, tool_name="Edit", tool_input={"file_path": path, "old_string": old, "new_string": new})]
    if name in NOTEBOOK_TOOLS:
        path = args.get("Path") or args.get("TargetFile") or args.get("AbsolutePath") or name
        new = "\n".join(strings(args, lambda k: k not in OLD_KEYS | SKIP_KEYS))
        return [dict(base, tool_name="NotebookEdit", tool_input={
            "notebook_path": path, "file_path": path, "new_source": new,
        })]
    if name == "invoke_subagent":
        return [dict(base, tool_name="Agent", tool_input={
            "subagent_type": args.get("TypeName", ""),
            "model": args.get("Model", ""),
            "prompt": args.get("Prompt", ""),
        })]
    if name.startswith("mcp__"):
        return [dict(base, tool_name=name, tool_input=args)]
    return []


def _clean_payload(payload):
    return {k: v for k, v in payload.items() if not k.startswith("_")}


def _parse_pre_output(script_name, done):
    """Interpret a Claude PreToolUse hook's exit code and stdout."""
    if done.returncode == 2:
        return done.stderr.strip() or f"{script_name} blocked this call", None
    if done.returncode != 0:
        raise RuntimeError(f"{script_name} exited {done.returncode}: {done.stderr[-300:]}")
    if not done.stdout.strip():
        return None, None
    parsed = json.loads(done.stdout)
    out = parsed.get("hookSpecificOutput") or {}
    if str(out.get("permissionDecision")).lower() == "deny":
        return out.get("permissionDecisionReason") or f"{script_name} blocked this call", None
    msg = parsed.get("systemMessage")
    return None, (str(msg) if msg else None)


def run_guard(script, payload, env_extra=None):
    """Run one guard script; return (deny_reason, warning_message)."""
    cwd = payload["cwd"] if os.path.isdir(payload["cwd"]) else None
    interpreter = [sys.executable] if script.suffix == ".py" else [git_shell("bash")]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    if env_extra:
        env.update(env_extra)
    done = _decided(interpreter + [str(script)], _clean_payload(payload), cwd=cwd, timeout=20, env=env)
    return _parse_pre_output(script.name, done)


def _matcher_matches(matcher, tool_name):
    if not matcher or matcher == "*":
        return True
    try:
        return re.fullmatch(matcher, tool_name) is not None
    except re.error:
        return False


def _repo_settings_hooks(root, event_name):
    """Return hook groups from <root>/.claude/settings.json for event_name."""
    if root is None:
        return []
    settings_path = root / ".claude" / "settings.json"
    if not settings_path.is_file():
        return []
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        print(f"[yw-harness] malformed or unreadable {settings_path}: {err}", file=sys.stderr)
        return []
    if not isinstance(data, dict):
        print(f"[yw-harness] expected JSON object in {settings_path}", file=sys.stderr)
        return []
    return list((data.get("hooks") or {}).get(event_name) or [])


def _run_repo_command(cmd_template, root, payload, fail_closed=False):
    """Execute one command from a repo .claude/settings.json hook."""
    cmd = cmd_template.replace("${CLAUDE_PROJECT_DIR}", str(root))
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root), PYTHONDONTWRITEBYTECODE="1")
    done = _decided([git_shell("sh"), "-c", cmd], _clean_payload(payload), cwd=str(root), timeout=20, env=env)
    if fail_closed:
        return _parse_pre_output(cmd.split()[0], done)
    if done.returncode == 2:
        return done.stderr.strip() or f"{cmd.split()[0]} blocked this call", None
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


def _is_agy_model_rule_call(data):
    """True when an agy tool call is governed by hooks/model-rule.py."""
    call = data.get("toolCall")
    if not isinstance(call, dict):
        return False
    name = call.get("name", "")
    args = call.get("args") or {}
    if not isinstance(args, dict):
        return False
    if name in ("run_command", "send_command_input", "invoke_subagent"):
        return True
    if name == "manage_task" and args.get("Action") == "send_input":
        return True
    return False


def run_agy_model_rule(script, data):
    """Run hooks/model-rule.py --agy on a native agy payload; return deny reason or None."""
    call = data.get("toolCall") or {}
    args = call.get("args") or {}
    raw_cwd = args.get("Cwd") or data.get("cwd") or ""
    cwd = raw_cwd if isinstance(raw_cwd, str) and os.path.isdir(raw_cwd) else None
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    done = subprocess.run(
        [sys.executable, str(script), "--agy"],
        input=json.dumps(data),
        capture_output=True, encoding="utf-8", errors="replace", cwd=cwd, timeout=45, env=env,
    )
    if done.returncode != 0:
        raise RuntimeError(f"{script.name} exited {done.returncode}: {done.stderr[-300:]}")
    out = done.stdout.strip()
    if not out:
        return None
    parsed = json.loads(out)
    if not isinstance(parsed, dict):
        raise RuntimeError(f"{script.name} returned non-object JSON")
    if str(parsed.get("decision")).lower() == "deny":
        return parsed.get("reason") or f"{script.name} blocked this call"
    return None


def _load_handrail_config(p):
    """Import hooks/handrail_config.py from the configured hooks directory."""
    hooks_dir = p.get("hooks")
    if not hooks_dir:
        return None
    hc_path = hooks_dir / "handrail_config.py"
    if not hc_path.is_file():
        return None
    hooks_str = str(hooks_dir)
    if hooks_str not in sys.path:
        sys.path.insert(0, hooks_str)
    import handrail_config
    return handrail_config


def _load_policy(p, cwd=None):
    """Return (handrail_config_module, Config | None), failing safe to defaults."""
    hc = _load_handrail_config(p)
    if hc is None:
        return None, None
    try:
        return hc, hc.load(cwd=cwd)
    except Exception as exc:
        sys.stderr.write("handrail: config unreadable (%s), enforcing defaults\n" % hc.safe_error(exc))
        return hc, None


def _rule_enabled(hc, policy, rule, default=True, payload=None):
    """tools/local_review.py chooses. When it cannot load, require_review keeps its default."""
    try:
        sys.path.append(str(Path(hc.__file__).resolve().parent.parent / "tools")); from local_review import rule_enabled
        return rule_enabled(hc, policy, rule, default, payload)
    except Exception:
        return policy.enabled(rule) if policy is not None and rule != "require_review" else hc.DEFAULTS.get(rule, default) if hc else default


def _global_pre_guards(p, payload, hc=None, policy=None):
    """Return ordered guard scripts to run for one Claude-shaped payload."""
    tool = payload["tool_name"]
    hooks_dir = p.get("hooks")
    claude_dir = p.get("claude_hooks_dir")
    from_workflow = bool(payload.get("_from_workflow"))
    guards = []

    def add_optional(path):
        if path and path.is_file():
            guards.append(path)

    no_email_script = None
    if claude_dir and (claude_dir / "no-email-send.py").is_file():
        no_email_script = claude_dir / "no-email-send.py"
    elif hooks_dir and (hooks_dir / "no-email-send.py").is_file():
        no_email_script = hooks_dir / "no-email-send.py"

    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        if p.get("english_only") and _rule_enabled(hc, policy, "english_only", True):
            guards.append(p["english_only"])
        if hooks_dir:
            for opt, key in (("pii-env-guard.py", "pii_env_guard"), ("module-size.py", "module_size"), ("light-mode-only.py", "light_mode_only"), ("memory-write-guard.py", "memory_write_guard")):
                if _rule_enabled(hc, policy, key, True):
                    add_optional(hooks_dir / opt)
    elif tool == "Bash":
        if from_workflow:
            if hooks_dir:
                if _rule_enabled(hc, policy, "ai_attribution", True):
                    guards.append(hooks_dir / "no-ai-attribution.py")
                if _rule_enabled(hc, policy, "pii_env_guard", True):
                    add_optional(hooks_dir / "pii-env-guard.py")
            if _rule_enabled(hc, policy, "no_email_send", True):
                add_optional(no_email_script)
        else:
            if p.get("english_only") and _rule_enabled(hc, policy, "english_only", True):
                guards.append(p["english_only"])
            if hooks_dir:
                if _rule_enabled(hc, policy, "ai_attribution", True):
                    guards.append(hooks_dir / "no-ai-attribution.py")
                if _rule_enabled(hc, policy, "git_safety", True):
                    guards.append(hooks_dir / "git-safety-guard.sh")
                for opt, rule_key, default_on in (
                    ("branch-name-guard.py", "branch_name_guard", True),
                    ("require-code-review.py", "require_review", True),
                    ("slack-language.py", "slack_language", False),
                    ("zsh-trap-guard.py", "zsh_traps", True),
                    ("tmp-body-guard.py", "tmp_body_path", True),
                    ("issue-template-guard.py", "issue_template_guard", True),
                    ("pr-template-guard.py", "pr_template_guard", True),
                    ("pii-env-guard.py", "pii_env_guard", True), ("bot-handover.py", "bot_handover", True),
                    ("loop1-plan-guard.py", "loop1_plan_guard", True), ("bot-relay-sync-guard.py", "bot_relay_sync_guard", True),
                ):
                    if _rule_enabled(hc, policy, rule_key, default_on, payload):
                        add_optional(hooks_dir / opt)
            if _rule_enabled(hc, policy, "no_email_send", True):
                add_optional(no_email_script)
            if claude_dir:
                add_optional(claude_dir / "github-pause.py")
    elif tool.startswith("mcp__"):
        if _rule_enabled(hc, policy, "no_email_send", True):
            add_optional(no_email_script)
    return guards


def _bot_delegation_payload(data, call):
    """Build a normalized PreToolUse payload for hooks/bot-delegation-guard.py."""
    args = call.get("args") or {}
    session_cwd = data.get("cwd") or os.getcwd()
    payload = {
        "session_id": data.get("conversationId", "nosession"),
        "cwd": session_cwd,
        "hook_event_name": "PreToolUse",
        "tool_name": call.get("name", ""),
        "tool_input": args,
    }
    if args.get("Cwd"):
        payload["tool_cwd"] = args["Cwd"]
    if isinstance(data.get("transcriptPath"), str) and data["transcriptPath"]:
        payload["transcript_path"] = data["transcriptPath"]
    agent_id = data.get("agent_id") or data.get("agentId")
    if agent_id:
        payload["agent_id"] = agent_id
    for key in ("parentConversationId", "parent_conversation_id"):
        if data.get(key):
            payload[key] = data[key]
    return payload


def pre(data):
    """Deny, or say nothing. Never return 'allow' (that would skip agy prompts)."""
    if MODULE_FAULT:
        return {"decision": "deny", "reason": MODULE_FAULT}
    try:
        if not isinstance(data, dict):
            return {"decision": "deny", "reason": "BLOCKED: the agy hook payload must be a JSON object."}
        call = data.get("toolCall")
        if call is not None and not isinstance(call, dict):
            return {"decision": "deny", "reason": "BLOCKED: toolCall must be a JSON object."}
        if isinstance(call, dict) and call.get("args") is not None and not isinstance(call.get("args"), dict):
            return {"decision": "deny", "reason": "BLOCKED: toolCall.args must be a JSON object."}
        p = load_config()
        hooks_dir = p.get("hooks")
        if hooks_dir and not hooks_dir.is_dir():
            raise FileNotFoundError(f"hooks directory missing: {hooks_dir}")
        policy_cache = {}
        if isinstance(call, dict) and call.get("name") and hooks_dir:
            bdg = hooks_dir / "bot-delegation-guard.py"
            if bdg.is_file():
                bdg_payload = _bot_delegation_payload(data, call)
                cwd_key = bdg_payload["cwd"]
                policy_cache[cwd_key] = _load_policy(p, cwd=cwd_key)
                hc, policy = policy_cache[cwd_key]
                if _rule_enabled(hc, policy, "bot_delegation_guard", True):
                    reason, warning = run_guard(bdg, bdg_payload, env_extra=_context_env(p))
                    if warning:
                        print(f"[hook warning] {warning}", file=sys.stderr)
                    if reason:
                        return {"decision": "deny", "reason": reason}
        calls = claude_calls(data)
        if not calls:
            return None
        if _is_agy_model_rule_call(data):
            model_rule = (hooks_dir / "model-rule.py") if hooks_dir else None
            if model_rule and model_rule.is_file():
                reason = run_agy_model_rule(model_rule, data)
                if reason:
                    return {"decision": "deny", "reason": reason}
        for payload in calls:
            cwd_key = payload["cwd"]
            if cwd_key not in policy_cache:
                policy_cache[cwd_key] = _load_policy(p, cwd=cwd_key)
            hc, policy = policy_cache[cwd_key]
            for guard in _global_pre_guards(p, payload, hc=hc, policy=policy):
                guard_payload = dict(payload, hook_event_name="PreToolUse") if guard.name == "bot-handover.py" else payload
                guard_env = _context_env(p) if guard.name == "bot-handover.py" else None
                reason, warning = run_guard(guard, guard_payload, env_extra=guard_env)
                if warning:
                    print(f"[hook warning] {warning}", file=sys.stderr)
                if reason:
                    return {"decision": "deny", "reason": reason}
            root = workspace_root(payload["cwd"])
            for group in _repo_settings_hooks(root, "PreToolUse"):
                if not _matcher_matches(group.get("matcher", ""), payload["tool_name"]):
                    continue
                for handler in group.get("hooks") or []:
                    cmd = handler.get("command")
                    if not cmd:
                        continue
                    reason, warning = _run_repo_command(cmd, root, payload, fail_closed=True)
                    if warning:
                        print(f"[hook warning] {warning}", file=sys.stderr)
                    if reason:
                        return {"decision": "deny", "reason": reason}
    except BaseException as err:  # fail closed, on an exit too: an unchecked write must not pass
        return {"decision": "deny",
                "reason": f"BLOCKED: the agy guard adapter failed: {err}"}
    return None


def post(data):
    """Fail-open PostToolUse / PostToolUseFailure dispatcher for repo hooks."""
    try:
        calls = claude_calls(data)
        if not calls:
            return {}
        event_name = "PostToolUseFailure" if data.get("error") else "PostToolUse"
        for payload in calls:
            root = workspace_root(payload["cwd"])
            if not root:
                continue
            post_payload = dict(_clean_payload(payload), hook_event_name=event_name)
            if data.get("error"):
                post_payload["error"] = data["error"]
            for group in _repo_settings_hooks(root, event_name):
                if not _matcher_matches(group.get("matcher", ""), payload["tool_name"]):
                    continue
                for handler in group.get("hooks") or []:
                    cmd = handler.get("command")
                    if not cmd:
                        continue
                    try:
                        _, warning = _run_repo_command(cmd, root, post_payload, fail_closed=False)
                        if warning:
                            print(f"[post hook] {warning}", file=sys.stderr)
                    except Exception as err:
                        print(f"agy post hook failed ({cmd}): {err}", file=sys.stderr)
    except Exception as err:
        print(f"agy post hook adapter failed: {err}", file=sys.stderr)
    return {}


def _read_jsonl(path):
    steps = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                steps.append(obj)
    return steps


def _load_steps(transcript):
    """Load agy transcript steps, switching to transcript_full.jsonl when truncated."""
    tpath = Path(transcript)
    steps = _read_jsonl(tpath)
    if any(isinstance(tf, (list, tuple, set)) and ("content" in tf or "tool_calls" in tf)
           for tf in (s.get("truncated_fields") for s in steps)):
        full = tpath.with_name("transcript_full.jsonl")
        if full.is_file():
            return _read_jsonl(full)
    return steps


def _tool_use_blocks(calls):
    """Claude-shaped tool_use blocks. Malformed calls are skipped, bad input is {}."""
    blocks = []
    for call in calls if isinstance(calls, list) else []:
        if isinstance(call, dict) and isinstance(call.get("name"), str) and call["name"]:
            inp = call.get("args", call.get("arguments", call.get("input")))
            try:
                inp = json.loads(inp) if isinstance(inp, str) else inp
            except ValueError:
                inp = None
            inp = inp if isinstance(inp, dict) else {}
            blocks.append({"type": "tool_use", "name": call["name"], "input": inp})
    return blocks


def turn_entries(transcript, cwd=None):
    """Build Claude-shaped transcript entries for the current turn.

    Preserves the opening USER_INPUT (for worker/bot detection) and inserts a
    turn boundary on any SYSTEM_MESSAGE that follows a final PLANNER_RESPONSE
    (our own 'continue'), so a corrected reply is judged alone.
    """
    steps = _load_steps(transcript)
    start, final = 0, False
    first_user = None
    for i, s in enumerate(steps):
        if s.get("type") == "USER_INPUT":
            first_user = (s.get("content") or "") if first_user is None else first_user
            start, final = i, False
        elif final and s.get("type") == "SYSTEM_MESSAGE":
            start, final = i, False
        if s.get("type") == "PLANNER_RESPONSE":
            final = not s.get("tool_calls")

    entries = []
    if first_user is not None:
        entries.append({"type": "user", "message": {"role": "user", "content": first_user},
                        **({"cwd": cwd} if cwd else {})})
    if start > 0:
        kind, text = steps[start].get("type"), "Stop hook feedback: continue"
        if kind == "USER_INPUT":
            text = steps[start].get("content") or ""
        if kind in ("USER_INPUT", "SYSTEM_MESSAGE"):
            entries.append({"type": "user", "message": {"role": "user", "content": text}})
    for s in steps[start:]:
        content, calls = s.get("content"), s.get("tool_calls")
        if s.get("type") == "PLANNER_RESPONSE" and (content or calls):
            blocks = ([{"type": "text", "text": content}] if content else []) + _tool_use_blocks(calls)
            entries.append({"type": "assistant", "message": {"role": "assistant", "content": blocks}})
    return entries


def _user_explicitly_set_negation(p):
    """True when ~/.handrail.toml or ~/.handrail.json explicitly configures negation."""
    hc = _load_handrail_config(p)
    home = Path.home()
    for name in (".handrail.toml", ".handrail.json"):
        cfg = home / name
        if not cfg.is_file():
            continue
        try:
            text = cfg.read_text(encoding="utf-8")
            if name.endswith(".json"):
                parsed = json.loads(text)
            elif hc is not None:
                parsed = hc.parse_toml(text)
            else:
                import tomllib
                parsed = tomllib.loads(text)
            return "negation" in (parsed.get("rules") or {})
        except Exception:
            return False
    return False


def _run_claude_md_guard(p, transcript_file, session_id, stop_hook_active):
    spec = importlib.util.spec_from_file_location("guard", p["hooks"] / "claude-md-guard.py")
    guard = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    hooks_str = str(p["hooks"])
    if hooks_str not in sys.path:
        sys.path.insert(0, hooks_str)
    spec.loader.exec_module(guard)
    guard.STATE_DIR = p["state"]  # keep agy block counts out of ~/.claude
    hc = getattr(guard, "handrail_config", None)
    orig_neg = hc.DEFAULTS.get("negation") if hc else None
    changed_neg = False
    if hc and p.get("default_negation", True) and not _user_explicitly_set_negation(p):
        hc.DEFAULTS["negation"] = True
        changed_neg = True
    try:
        return guard.check({
            "transcript_path": transcript_file,
            "session_id": session_id,
            "stop_hook_active": stop_hook_active,
        })
    finally:
        if changed_neg and hc is not None:
            hc.DEFAULTS["negation"] = orig_neg


def _run_stop_script(script, args, payload, cwd, env_extra=None):
    """Run one Stop hook script; return (block_reason, advisory_context)."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    if env_extra:
        env.update(env_extra)
    done = _decided([sys.executable, str(script)] + list(args), payload, cwd=cwd if cwd and os.path.isdir(cwd) else None, timeout=15, env=env)
    if done.returncode == 2:
        return done.stderr.strip() or f"{script.name} blocked this turn", None
    if done.returncode == 0 and done.stdout.strip():
        try:
            parsed = json.loads(done.stdout)
        except ValueError:
            return None, None
        if parsed.get("decision") == "block":
            return parsed.get("reason") or f"{script.name} blocked this turn", None
        ctx = (parsed.get("hookSpecificOutput") or {}).get("additionalContext")
        if ctx:
            return None, str(ctx)
        msg = parsed.get("systemMessage")
        if msg:
            return None, str(msg)
    return None, None


def _context_env(p):
    """Build env overrides for context-handoff.py and bot-handover.py."""
    env = {}
    if p.get("state"):
        env["YW_HARNESS_STATE_DIR"] = str(p["state"])
    agy_win = p.get("antigravity_default_window")
    if isinstance(agy_win, int) and not isinstance(agy_win, bool) and agy_win > 0:
        env["YW_AGY_DEFAULT_WINDOW"] = str(agy_win)
    cfg_path = p.get("config_path")
    if cfg_path:
        env["YW_AGY_HARNESS_CONFIG"] = str(cfg_path)
    return env


def _run_context_hook(script, payload, cwd, env_extra=None):
    """Run context-handoff.py or bot-handover.py; return additionalContext or None."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    if env_extra:
        env.update(env_extra)
    done = subprocess.run(
        [sys.executable, str(script)], input=json.dumps(payload),
        capture_output=True, encoding="utf-8", errors="replace", cwd=cwd if cwd and os.path.isdir(cwd) else None, timeout=15, env=env,
    )
    out = done.stdout.strip()
    if not out:
        return None
    try:
        parsed = json.loads(out)
    except ValueError:
        return None
    ctx = (parsed.get("hookSpecificOutput") or {}).get("additionalContext")
    return str(ctx) if ctx else None


def _is_turn_start(data):
    """True when PreInvocation starts a user turn before any model step."""
    inv_num = data.get("invocationNum")
    transcript = data.get("transcriptPath")
    if isinstance(transcript, str) and transcript and os.path.isfile(transcript):
        try:
            steps = _read_jsonl(transcript)
        except (OSError, ValueError):
            steps = []
        last_user = -1
        last_planner = -1
        for i, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            stype = step.get("type")
            if stype == "USER_INPUT":
                last_user = i
            elif stype == "PLANNER_RESPONSE":
                last_planner = i
        if last_user > last_planner:
            return True
        if last_planner >= 0 and isinstance(inv_num, int) and not isinstance(inv_num, bool) and inv_num >= 1:
            return False
    return inv_num is None or inv_num == 0


def _run_invocation(data, claude_event):
    """Run context-handoff.py, bot-handover.py, and turn-reset hooks; return injectSteps."""
    if not isinstance(data, dict):
        return {}
    session_id = data.get("conversationId")
    if not session_id:
        return {}
    p = load_config()
    hooks_dir = p.get("hooks")
    if not hooks_dir or not hooks_dir.is_dir():
        return {}
    cwd = data.get("cwd") or ""
    transcript = data.get("transcriptPath")
    has_transcript = isinstance(transcript, str) and bool(transcript) and os.path.isfile(transcript)
    payload = {
        "session_id": session_id,
        "hook_event_name": claude_event,
        "cwd": cwd,
    }
    if has_transcript:
        payload["transcript_path"] = transcript
    if isinstance(data.get("modelName"), str) and data["modelName"] and data["modelName"] != "auto":
        payload["model_name"] = data["modelName"]
    agent_id = data.get("agent_id") or data.get("agentId")
    if agent_id:
        payload["agent_id"] = agent_id
    for key in ("parentConversationId", "parent_conversation_id"):
        if data.get(key):
            payload[key] = data[key]

    env_extra = _context_env(p)
    if claude_event == "UserPromptSubmit":
        hc, policy = _load_policy(p, cwd=cwd or None)
        if _rule_enabled(hc, policy, "bot_delegation_guard", True):
            bdg = hooks_dir / "bot-delegation-guard.py"
            if bdg.is_file():
                try:
                    _run_context_hook(bdg, payload, cwd, env_extra=env_extra)
                except Exception as err:
                    print(f"agy invocation bot-delegation-guard.py failed: {err}", file=sys.stderr)

    if not has_transcript:
        return {}

    messages = []
    for name in ("context-handoff.py", "bot-handover.py"):
        script = hooks_dir / name
        if not script.is_file():
            continue
        try:
            msg = _run_context_hook(script, payload, cwd, env_extra=env_extra)
            if msg:
                messages.append(msg)
        except Exception as err:
            print(f"agy invocation {name} failed: {err}", file=sys.stderr)
    if not messages:
        return {}
    return {
        "injectSteps": [{"systemMessage": {"systemMessage": m}} for m in messages],
        "terminationBehavior": "",
    }


def pre_invocation(data):
    """Fail-open PreInvocation check for 30% context wind-down and bot handover."""
    try:
        if not isinstance(data, dict):
            return {}
        claude_event = "UserPromptSubmit" if _is_turn_start(data) else "PostToolBatch"
        return _run_invocation(data, claude_event)
    except Exception as err:
        print(f"agy pre-invocation failed: {err}", file=sys.stderr)
        return {}


def post_invocation(data):
    """Fail-open PostInvocation check for 30% context wind-down and bot handover."""
    try:
        if not isinstance(data, dict):
            return {}
        return _run_invocation(data, "PostToolBatch")
    except Exception as err:
        print(f"agy post-invocation failed: {err}", file=sys.stderr)
        return {}


def stop(data):
    """Run writing, language, issue-first, STE, context, and repo Stop hooks on turn end."""
    if not isinstance(data, dict):
        return None
    reason_code = data.get("terminationReason") or ""
    if reason_code not in ("", "NO_TOOL_CALL"):
        return None
    stop_hook_active = bool(data.get("continuationActive", False))
    if stop_hook_active:
        return None
    p = load_config()
    cwd = data.get("cwd") or ""
    session_id = data.get("conversationId", "unknown")
    transcript_path = data.get("transcriptPath")
    entries = (
        turn_entries(transcript_path, cwd=cwd)
        if isinstance(transcript_path, str) and transcript_path and os.path.isfile(transcript_path)
        else []
    )
    last_message = "\n\n".join(
        b["text"] for e in entries if e.get("type") == "assistant"
        for b in e["message"]["content"] if b.get("type") == "text")
    old_cwd = os.getcwd()
    try:
        if cwd and os.path.isdir(cwd):
            os.chdir(cwd)
        hc, policy = _load_policy(p, cwd=cwd or old_cwd)
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", encoding="utf-8") as fh:
            fh.writelines(json.dumps(e) + "\n" for e in entries)
            fh.flush()
            result = _run_claude_md_guard(p, fh.name, session_id, stop_hook_active)
            if result.get("decision") == "block":
                return {"decision": "continue", "reason": result["reason"]}
            stop_payload = {
                "hook_event_name": "Stop",
                "transcript_path": fh.name,
                "session_id": session_id,
                "stop_hook_active": stop_hook_active,
                "cwd": cwd or old_cwd,
                "last_assistant_message": last_message,
            }
            claude_dir = p.get("claude_hooks_dir")
            if claude_dir:
                ofl = claude_dir / "orca-final-language.py"
                if ofl.is_file():
                    env_extra = {}
                    if any(os.environ.get(v) for v in ("ORCA_SESSION_ID", "ORCA_TERMINAL_ID", "ORCA_BOT_ID")):
                        env_extra["CLAUDE_CODE_ENTRYPOINT"] = "orca"
                    try:
                        blk, advisory = _run_stop_script(ofl, [], stop_payload, cwd, env_extra)
                        if advisory:
                            print(f"[orca-final-language] {advisory.strip()}", file=sys.stderr)
                        if blk:
                            return {"decision": "continue", "reason": blk}
                    except Exception as err:
                        print(f"agy stop orca-final-language failed: {err}", file=sys.stderr)
                ifg = claude_dir / "issue-first-guard.py"
                if ifg.is_file() and _rule_enabled(hc, policy, "issue_first_guard", True):
                    try:
                        blk, advisory = _run_stop_script(ifg, ["check"], stop_payload, cwd)
                        if advisory:
                            print(f"[issue-first-guard] {advisory.strip()}", file=sys.stderr)
                        if blk:
                            return {"decision": "continue", "reason": blk}
                    except Exception as err:
                        print(f"agy stop issue-first-guard failed: {err}", file=sys.stderr)
                ste = claude_dir / "ste-guard.py"
                ste_off = (Path.home() / ".claude" / ".ste-off").exists() or os.environ.get("STE_OFF") == "1"
                if ste.is_file() and p.get("enable_ste_guard", True) and _rule_enabled(hc, policy, "ste_guard", True) and not ste_off:
                    try:
                        blk, advisory = _run_stop_script(ste, ["check"], stop_payload, cwd)
                        if advisory:
                            print(f"[ste-guard] {advisory.strip()}", file=sys.stderr)
                        if blk:
                            return {"decision": "continue", "reason": blk}
                    except Exception as err:
                        print(f"agy stop ste-guard failed: {err}", file=sys.stderr)
            hooks_dir = p.get("hooks")
            if hooks_dir:
                has_transcript = isinstance(transcript_path, str) and bool(transcript_path) and os.path.isfile(transcript_path)
                hf = hooks_dir / "handoff-freshness.py"
                if hf.is_file() and (_rule_enabled(hc, policy, "handoff_freshness", True) or _rule_enabled(hc, policy, "handoff_shape", True)):
                    hf_payload = dict(stop_payload, transcript_path=transcript_path) if has_transcript else stop_payload
                    try:
                        blk, advisory = _run_stop_script(hf, [], hf_payload, cwd)
                        if advisory:
                            print(f"[handoff-freshness] {advisory.strip()}", file=sys.stderr)
                        if blk:
                            return {"decision": "continue", "reason": blk}
                    except Exception as err:
                        print(f"agy stop handoff-freshness failed: {err}", file=sys.stderr)
                ny = hooks_dir / "bot-needs-you-guard.py"
                if ny.is_file() and _rule_enabled(hc, policy, "bot_needs_you_guard", True):
                    ids = {k: data[k] for k in ("agent_id", "parentConversationId", "parent_conversation_id", "rootConversationId") if data.get(k)}
                    if data.get("agentId"):
                        ids.setdefault("agent_id", data["agentId"])
                    ny_payload = dict(stop_payload, **ids, **({"transcript_path": transcript_path} if has_transcript else {}))
                    try:
                        blk, _ = _run_stop_script(ny, [], ny_payload, cwd, env_extra=_context_env(p))
                        if blk:
                            return {"decision": "continue", "reason": blk}
                    except Exception as err:
                        print(f"agy stop bot-needs-you-guard failed: {err}", file=sys.stderr)
                ch = hooks_dir / "context-handoff.py"
                if ch.is_file() and _rule_enabled(hc, policy, "context_handoff", True) and has_transcript:
                    ch_payload = dict(stop_payload, transcript_path=transcript_path)
                    if isinstance(data.get("modelName"), str) and data["modelName"] and data["modelName"] != "auto":
                        ch_payload["model_name"] = data["modelName"]
                    agent_id = data.get("agent_id") or data.get("agentId")
                    if agent_id:
                        ch_payload["agent_id"] = agent_id
                    if "background_tasks" in data:
                        ch_payload["background_tasks"] = data["background_tasks"]
                    try:
                        blk, _ = _run_stop_script(ch, [], ch_payload, cwd, env_extra=_context_env(p))
                        if blk:
                            return {"decision": "continue", "reason": blk}
                    except Exception as err:
                        print(f"agy stop context-handoff failed: {err}", file=sys.stderr)
            root = workspace_root(cwd)
            for group in _repo_settings_hooks(root, "Stop"):
                for handler in group.get("hooks") or []:
                    cmd = handler.get("command")
                    if not cmd:
                        continue
                    try:
                        blk, _ = _run_repo_command(cmd, root, stop_payload, fail_closed=False)
                        if blk:
                            return {"decision": "continue", "reason": blk}
                    except Exception as err:
                        print(f"agy repo stop hook failed ({cmd}): {err}", file=sys.stderr)
    finally:
        try:
            os.chdir(old_cwd)
        except OSError:
            pass
    return None


def _cap_utf8(text, limit=MAX_RULE_BYTES):
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    clipped = raw[:limit].decode("utf-8", errors="ignore")
    return clipped + "\n\n[truncated at 24 KB by yw-harness]\n"


def _skill_one_liner(skill_md):
    try:
        text = skill_md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            for line in text[4:end].splitlines():
                if line.startswith("description:"):
                    return line.partition(":")[2].strip().strip("\"'")[:160]
    return ""


def _agents_md_warning(root):
    """Return a warning when AGENTS.md gives agy no repo rules, else None."""
    claude_md = root / "CLAUDE.md"
    if not ((root / ".git").exists() or claude_md.is_file()):
        return None
    agents_md = root / "AGENTS.md"
    command = "cp CLAUDE.md AGENTS.md"
    if agents_md.is_symlink():
        problem = f"{agents_md} is a symlink, not a copy of CLAUDE.md"
        # cp writes through a link, so remove the link first.
        command = f"rm AGENTS.md && {command}"
    elif not agents_md.is_file():
        problem = f"the repo at {root} has no AGENTS.md"
    else:
        try:
            text = agents_md.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return None
        # git with core.symlinks=false writes a symlink as a file holding its target.
        if not re.fullmatch(r"@?(\S+\.md|\S*/\S*)", text):
            return None
        problem = f"{agents_md} holds only a file path ({text})"
    fix = f"In {root}, run `{command}` and commit AGENTS.md."
    if claude_md.is_file():
        fix += f" Until then, read {claude_md} and follow it."
    else:
        fix = f"Write the repo rules in {claude_md} first. " + fix
    return f"[yw-harness] WARNING: {problem}, so agy may get no repo rules from it. {fix}"


def _repo_bridge_messages(cwd):
    """Build SessionStart chunks: AGENTS.md warning, .claude/rules, unbridged skills."""
    root = workspace_root(cwd)
    if root is None:
        return []
    warning = _agents_md_warning(root)
    messages = [warning] if warning else []

    claude_rules_dir = root / ".claude" / "rules"
    if claude_rules_dir.is_dir():
        for rule_file in sorted(claude_rules_dir.glob("*.md")):
            if not rule_file.is_file():
                continue
            if (root / ".agents" / "rules" / rule_file.name).is_file():
                continue
            try:
                content = rule_file.read_text(encoding="utf-8")
                messages.append(
                    f"[yw-harness] Repo rule from {rule_file}:\n\n"
                    + _cap_utf8(content)
                )
            except OSError:
                pass

    claude_skills_dir = root / ".claude" / "skills"
    if claude_skills_dir.is_dir() and not (root / ".agents" / "skills.json").is_file():
        lines = []
        for entry in sorted(claude_skills_dir.iterdir()):
            skill_md = entry / "SKILL.md"
            if not skill_md.is_file():
                continue
            if (root / ".agents" / "skills" / entry.name / "SKILL.md").is_file():
                continue
            desc = _skill_one_liner(skill_md)
            lines.append(f"- {entry.name}: {desc} ({skill_md})" if desc else f"- {entry.name}: {skill_md}")
        if lines:
            messages.append(
                "[yw-harness] Unbridged repo skills in .claude/skills/ "
                "(read SKILL.md on demand):\n" + "\n".join(lines)
            )
    return messages


def _fast_freshness_message(p):
    """Fast stat/hash check against sync-state.json; optional fast-forward apply."""
    state_dir = p.get("state")
    if not state_dir:
        return None
    state_path = state_dir / "sync-state.json"
    if not state_path.is_file():
        return None
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    watched = state.get("watched_files") or {}
    drifted = []
    for raw_path, meta in watched.items():
        path = Path(raw_path).expanduser()
        try:
            st = path.stat()
        except OSError:
            if meta.get("sha256"):
                drifted.append(raw_path)
            continue
        if st.st_mtime_ns == meta.get("mtime_ns") and st.st_size == meta.get("size"):
            continue
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            drifted.append(raw_path)
            continue
        if digest != meta.get("sha256"):
            drifted.append(raw_path)
    if not drifted:
        return None
    sync_script = p.get("sync_script")
    cmd_hint = f"python3 {sync_script}" if sync_script else "python3 agy/sync.py"
    if p.get("auto_sync_fast_forward", False) and sync_script and sync_script.is_file():
        cmd = [sys.executable, str(sync_script), "--apply", "--scope", "global",
               "--fast-forward-only", "--json"]
        if p.get("config_path") and p["config_path"].is_file():
            cmd += ["--config", str(p["config_path"])]
        try:
            done = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=10)
            if done.returncode == 0:
                return f"[yw-harness] Synced global cc/agy drift automatically ({len(drifted)} file(s))."
            if done.returncode == 2:
                return (f"[yw-harness] Sync conflict in global config ({', '.join(drifted[:3])}). "
                        f"Run `{cmd_hint} --check --scope global` to inspect and resolve.")
        except (OSError, subprocess.SubprocessError):
            pass
    sample = ", ".join(drifted[:4]) + (f" (+{len(drifted) - 4} more)" if len(drifted) > 4 else "")
    return (f"[yw-harness] Global cc/agy sync drift detected ({sample}). "
            f"Run `{cmd_hint} --check --scope global` or `--apply --scope global`.")


def _session_start_hook_output(script, cwd, session_id, env_extra=None,
                               agent_id=None, source="startup"):
    payload = {
        "hook_event_name": "SessionStart",
        "source": source,
        "cwd": cwd,
        "session_id": session_id,
    }
    if agent_id:
        payload["agent_id"] = agent_id
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    if env_extra:
        env.update(env_extra)
    done = subprocess.run(
        [sys.executable, str(script)], input=json.dumps(payload), capture_output=True, encoding="utf-8", errors="replace",
        cwd=cwd if cwd and os.path.isdir(cwd) else None, timeout=6, env=env,
    )
    out = done.stdout.strip()
    if not out:
        return None
    try:
        parsed = json.loads(out)
        ctx = (parsed.get("hookSpecificOutput") or {}).get("additionalContext")
        return str(ctx) if ctx else None
    except ValueError:
        return out


def session_start(data):
    """Inject repo rules/skills, run SessionStart hooks, check sync freshness."""
    messages = []
    try:
        p = load_config()
        cwd = data.get("cwd") or ""
        session_id = data.get("conversationId", "nosession")
        messages.extend(_repo_bridge_messages(cwd))
        hooks_dir = p.get("hooks")
        if hooks_dir and cwd and os.path.isdir(cwd):
            hc, policy = _load_policy(p, cwd=cwd)
            env_extra = _context_env(p)
            agent_id = data.get("agent_id") or data.get("agentId")
            source = data.get("source") or "startup"
            for name, rule_key in (
                ("handoff-freshness.py", "handoff_shape"),
                ("unpushed-branches.py", None), ("no-write-repos.py", None),
                ("bot-handover.py", "bot_handover"),
            ):
                if rule_key and not _rule_enabled(hc, policy, rule_key, True):
                    continue
                script = hooks_dir / name
                if script.is_file():
                    try:
                        msg = _session_start_hook_output(
                            script, cwd, session_id, env_extra=env_extra if name == "bot-handover.py" else None,
                            agent_id=agent_id, source=source,
                        )
                        if msg:
                            messages.append(msg)
                    except Exception as err:
                        print(f"agy session-start {name} failed: {err}", file=sys.stderr)
        fresh = _fast_freshness_message(p)
        if fresh:
            messages.append(fresh)
    except Exception as err:
        print(f"agy session-start failed: {err}", file=sys.stderr)
    if not messages:
        return {}
    return {"injectSteps": [{"systemMessage": {"systemMessage": m}} for m in messages]}


# Input that cannot be read blocks no turn and no stop: one line says so.
UNREADABLE = "[yw-harness] hook.py: the hook input is unreadable, so this check did not run."
UNREADABLE_STEPS = {"injectSteps": [{"systemMessage": {"systemMessage": UNREADABLE}}]}


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", errors="replace"))
    except Exception:  # the read failed, or the text is no JSON
        data = None
    unread = not isinstance(data, dict)
    if mode == "pre":
        result = pre(data) if data is not None else {
            "decision": "deny", "reason": "BLOCKED: the agy hook payload is not JSON."}
        if result and sys.stdout:
            sys.stdout.write(json.dumps(result) + "\n")  # the last thing written, in one write
            sys.stdout.flush()
        os._exit(0)  # nothing later may change the status, or the command adds its own answer
    elif mode == "post":
        print(json.dumps(post(data or {})))
    elif mode == "session-start":
        result = session_start({} if unread else data)
        print(json.dumps(result or (UNREADABLE_STEPS if unread else {})))
    elif mode in ("pre-invocation", "post-invocation"):
        check = pre_invocation if mode == "pre-invocation" else post_invocation  # both fail open
        print(json.dumps(UNREADABLE_STEPS if unread else check(data) or {}))
    elif mode == "stop":
        result = None
        if unread:
            print(UNREADABLE, file=sys.stderr)
        try:
            if not unread:
                result = stop(data)
        except Exception as err:  # fail open: a broken style check must not trap a session
            print(f"agy stop guard failed: {err}", file=sys.stderr)
        print(json.dumps(result or {"decision": ""}))
    else:
        print("usage: hook.py {session-start|pre|post|pre-invocation|post-invocation|stop}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    if sys.stderr is None:  # print(file=None) would write into the answer
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    main()
