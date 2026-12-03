#!/usr/bin/env python3
"""Run the Claude Code guard hooks on Antigravity CLI (agy) hook events.

Usage: hook.py {pre|stop}, with the agy hook payload on stdin. See README.md.
The guards stay the single source of the rules. This file only translates.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Keys of an edit call that hold the text being replaced.
OLD_KEYS = {"Target", "TargetContent"}
# Keys that hold no new text.
SKIP_KEYS = {"Path", "TargetFile", "AbsolutePath", "toolSummary", "toolAction"}
WRITE_TOOLS = {"write_file", "write_to_file", "edit_file", "replace_file_content",
               "multi_replace_file_content", "sed_file", "notebook_edit"}
SHELL_TOOLS = {"run_command": "CommandLine", "send_command_input": "Input"}


def paths():
    """Where the guards live. paths.json beside this file; ~ is expanded."""
    conf = json.loads((HERE / "paths.json").read_text(encoding="utf-8"))
    return {k: Path(os.environ.get("AGY_" + k.upper(), v)).expanduser()
            for k, v in conf.items()}


def strings(value, keys):
    """Every string under a key that `keys` accepts, at any depth."""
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
    """The Claude-shaped PreToolUse payloads for one agy tool call."""
    call = data.get("toolCall") or {}
    name, args = call.get("name", ""), call.get("args") or {}
    base = {"session_id": data.get("conversationId", "nosession"),
            "cwd": args.get("Cwd") or data.get("cwd") or os.getcwd()}
    if name in SHELL_TOOLS:
        command = args.get(SHELL_TOOLS[name]) or ""
        return [dict(base, tool_name="Bash", tool_input={"command": command})]
    if name not in WRITE_TOOLS:
        return []
    path = args.get("Path") or args.get("TargetFile") or args.get("AbsolutePath") or name
    new = "\n".join(strings(args, lambda k: k not in OLD_KEYS | SKIP_KEYS))
    old = "\n".join(strings(args, lambda k: k in OLD_KEYS))
    return [dict(base, tool_name="Edit", tool_input={
        "file_path": path, "old_string": old, "new_string": new})]


def run_guard(script, payload):
    """The deny reason from one guard, or None when it lets the call through."""
    cwd = payload["cwd"] if os.path.isdir(payload["cwd"]) else None
    # ~/.claude/hooks/english-only.py has no execute bit, so name the interpreter.
    interpreter = [sys.executable] if script.suffix == ".py" else ["bash"]
    done = subprocess.run(
        interpreter + [str(script)], input=json.dumps(payload), capture_output=True, text=True,
        cwd=cwd, timeout=20, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    if done.returncode == 2:
        return done.stderr.strip() or f"{script.name} blocked this call"
    if done.returncode != 0:
        raise RuntimeError(f"{script.name} exited {done.returncode}: {done.stderr[-300:]}")
    if not done.stdout.strip():
        return None
    out = json.loads(done.stdout).get("hookSpecificOutput") or {}
    if out.get("permissionDecision") == "deny":
        return out.get("permissionDecisionReason") or f"{script.name} blocked this call"
    return None


def pre(data):
    """Deny, or say nothing. Never "allow": that would skip agy's own prompts."""
    try:
        calls = claude_calls(data)
        if not calls:
            return None
        p = paths()
        for payload in calls:
            guards = [p["english_only"]]
            if payload["tool_name"] == "Bash":
                guards += [p["hooks"] / "no-ai-attribution.py",
                           p["hooks"] / "git-safety-guard.sh"]
            for guard in guards:
                reason = run_guard(guard, payload)
                if reason:
                    return {"decision": "deny", "reason": reason}
    except Exception as err:  # fail closed: an unchecked write must not pass
        return {"decision": "deny",
                "reason": f"BLOCKED: the agy guard adapter failed: {err}"}
    return None


def turn_entries(transcript):
    """Claude-shaped entries for the model messages of the turn that is ending.

    A turn starts at a user input, or at a system message that answers a final
    reply (our own "continue"), so a corrected reply is judged alone.
    """
    steps = []
    for line in Path(transcript).read_text(encoding="utf-8").splitlines():
        try:
            steps.append(json.loads(line))
        except ValueError:
            continue
    start, final = 0, False
    for i, s in enumerate(steps):
        if s.get("type") == "USER_INPUT" or (final and s.get("type") == "SYSTEM_MESSAGE"):
            start = i
        if s.get("type") == "PLANNER_RESPONSE":
            final = not s.get("tool_calls")
    texts = [s["content"] for s in steps[start:]
             if s.get("type") == "PLANNER_RESPONSE" and s.get("content")]
    return [{"message": {"role": "assistant", "content": [{"type": "text", "text": t}]}}
            for t in texts]


def stop(data):
    """Run claude-md-guard's writing rules on the turn that is about to end."""
    p = paths()
    spec = importlib.util.spec_from_file_location("guard", p["hooks"] / "claude-md-guard.py")
    guard = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(p["hooks"]))
    spec.loader.exec_module(guard)
    guard.STATE_DIR = p["state"]  # keep agy's block counts out of ~/.claude
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", encoding="utf-8") as f:
        f.writelines(json.dumps(e) + "\n" for e in turn_entries(data["transcriptPath"]))
        f.flush()
        result = guard.check({"transcript_path": f.name,
                              "session_id": data.get("conversationId", "unknown"),
                              "stop_hook_active": False})
    if result.get("decision") == "block":
        # agy has no "block" for Stop: "continue" sends the reason back to the model.
        # The guard's own per-session budget ends a repeat loop.
        return {"decision": "continue", "reason": result["reason"]}
    return None


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        data = json.load(sys.stdin)
    except ValueError:
        data = None
    if mode == "pre":
        result = pre(data) if data is not None else {
            "decision": "deny", "reason": "BLOCKED: the agy hook payload is not JSON."}
        if result:
            print(json.dumps(result))
    elif mode == "stop":
        result = None
        try:
            result = stop(data)
        except Exception as err:  # fail open: a broken style check must not trap a session
            print(f"agy stop guard failed: {err}", file=sys.stderr)
        print(json.dumps(result or {"decision": ""}))
    else:
        sys.exit("usage: hook.py {pre|stop}")


if __name__ == "__main__":
    main()
