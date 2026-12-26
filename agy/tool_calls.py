"""Turn one agy tool call into the Claude-shaped payloads that hook.py gives to the guards."""
import os

# Keys of an edit call that hold the text being replaced.
OLD_KEYS = {"Target", "TargetContent"}
# Keys that hold no new text.
SKIP_KEYS = {"Path", "TargetFile", "AbsolutePath", "toolSummary", "toolAction"}
PURE_WRITE_TOOLS = {"write_file", "write_to_file"}
EDIT_TOOLS = {"edit_file", "replace_file_content", "multi_replace_file_content", "sed_file"}
NOTEBOOK_TOOLS = {"notebook_edit"}
SHELL_TOOLS = {"run_command": "CommandLine", "send_command_input": "Input"}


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
            dict(base, tool_name="Edit", tool_input={
                "file_path": wf_path, "old_string": "", "new_string": script,
            }),
            dict(base, tool_name="Bash", tool_input={"command": script}, _from_workflow=True, command_shell="python"),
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
