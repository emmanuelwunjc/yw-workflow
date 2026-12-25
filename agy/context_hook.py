"""The call of one context hook for the PreInvocation and PostInvocation modes of hook.py."""
import json
import os
import subprocess
import sys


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
