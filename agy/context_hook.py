"""Calls of hooks whose text goes to the model: context hooks, and the file size notice of `post`."""
import hashlib
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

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


def _custom_config(p):
    """Return (config_path, exists) when p names a non-default config_path, else (None, True)."""
    raw_cfg = p.get("config_path")
    if not raw_cfg:
        return None, True
    try:
        cfg = Path(raw_cfg).expanduser()
        cfg_resolved = cfg.resolve()
        raw_sync = p.get("sync_script")
        default_resolved = (
            Path(raw_sync).expanduser().resolve().parent / "harness.json"
            if raw_sync
            else None
        )
        if cfg_resolved == default_resolved:
            return None, True
        return cfg, cfg.is_file()
    except (OSError, ValueError, TypeError, RuntimeError):
        return None, True


def _fast_freshness_message(p):
    """Fast stat/hash check against sync-state.json; optional fast-forward apply."""
    raw_state = p.get("state")
    if not raw_state:
        return None
    state_path = Path(raw_state).expanduser() / "sync-state.json"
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
    raw_sync = p.get("sync_script")
    sync_script = Path(raw_sync).expanduser() if raw_sync else None
    cmd_hint = f"python3 {sync_script}" if sync_script else "python3 agy/sync.py"
    custom_cfg, cfg_ok = _custom_config(p)
    cfg_suffix = f" --config {shlex.quote(str(custom_cfg))}" if custom_cfg else ""
    if p.get("auto_sync_fast_forward", False) and cfg_ok and sync_script and sync_script.is_file():
        cmd = [sys.executable, str(sync_script), "--apply", "--scope", "global",
               "--fast-forward-only", "--json"]
        raw_cfg = p.get("config_path")
        cfg_path = Path(raw_cfg).expanduser() if raw_cfg else None
        if cfg_path and cfg_path.is_file():
            cmd += ["--config", str(cfg_path)]
        try:
            done = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=10)
            if done.returncode == 0:
                return f"[yw-harness] Synced global cc/agy drift automatically ({len(drifted)} file(s))."
            if done.returncode == 2:
                return (f"[yw-harness] Sync conflict in global config ({', '.join(drifted[:3])}). "
                        f"Run `{cmd_hint} --check --scope global{cfg_suffix}` to inspect and resolve.")
        except (OSError, subprocess.SubprocessError):
            pass
    sample = ", ".join(drifted[:4]) + (f" (+{len(drifted) - 4} more)" if len(drifted) > 4 else "")
    missing = " (config file missing)" if custom_cfg and not cfg_ok else ""
    return (f"[yw-harness] Global cc/agy sync drift detected ({sample}). "
            f"Run `{cmd_hint} --check --scope global{cfg_suffix}` or `--apply --scope global{cfg_suffix}`.{missing}")
