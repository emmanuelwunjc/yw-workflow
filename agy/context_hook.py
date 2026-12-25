"""Calls of hooks whose text goes to the model: context hooks, and the file size notice of `post`."""
import json
import os
import subprocess
import sys

from tool_calls import EDIT_TOOLS, NOTEBOOK_TOOLS, PURE_WRITE_TOOLS, claude_calls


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


def file_size_answer(data, hooks_dir):
    """The `post` answer: the result of a successful edit call, then the file size notice."""
    name = (data.get("toolCall") or {}).get("name")
    if data.get("error") or name not in PURE_WRITE_TOOLS | EDIT_TOOLS | NOTEBOOK_TOOLS:
        return {}
    script = hooks_dir / "module-size.py" if hooks_dir else None
    if not script or not script.is_file():
        return {}
    notices = []
    for payload in claude_calls(data):
        event = dict(payload, hook_event_name="PostToolUse")
        notice = _run_context_hook(script, event, payload["cwd"])
        if notice:
            notices.append(notice)
    if not notices:
        return {}
    notice = "\n\n".join(notices)
    result = data.get("result")
    if isinstance(result, str):
        return {"overwriteResult": f"{result}\n\n{notice}"}
    # With no text to extend, the tool result stays as it is.
    print(notice, file=sys.stderr)
    return {}
