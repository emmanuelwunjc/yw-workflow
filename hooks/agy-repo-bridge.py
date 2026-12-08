#!/usr/bin/env python3
"""Claude Code SessionStart hook: bridge agy repo files and warn on cc/agy sync drift.

Injects repo AGENTS.md, GEMINI.md, .agents/rules/*.md, and unmirrored
.agents/skills/ when CLAUDE.md does not already mirror them, and runs a fast
stat/hash freshness check against ~/.gemini/yw-harness-state/sync-state.json so
agy-side global edits surface when opening Claude Code. It also says one line when
the installed agy hook.py or hooks.json is not this plugin's (warns only). Always
fails open.
"""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

MAX_RULE_BYTES = 24000
AGY_SOURCE = Path(__file__).resolve().parent.parent / "agy"


def _workspace_root(cwd):
    if not cwd or not os.path.isdir(cwd):
        return None
    home = Path.home().resolve()
    start = Path(cwd).resolve()
    if start == home:
        return None
    try:
        done = subprocess.run(
            ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=3,
        )
        if done.returncode == 0 and done.stdout.strip():
            root = Path(done.stdout.strip()).resolve()
            return None if root == home else root
    except (OSError, subprocess.SubprocessError):
        pass
    return start


def _cap_utf8(text, limit=MAX_RULE_BYTES):
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[:limit].decode("utf-8", errors="ignore") + "\n\n[truncated at 24 KB]\n"


def _repo_messages(cwd):
    root = _workspace_root(cwd)
    if root is None:
        return []
    messages = []
    claude_md = root / "CLAUDE.md"
    claude_txt = ""
    if claude_md.is_file():
        try:
            claude_txt = claude_md.read_text(encoding="utf-8").strip()
        except OSError:
            claude_txt = ""

    # Skip AGENTS.md when CLAUDE.md already imports @AGENTS.md or mirrors it identically.
    agents_md = root / "AGENTS.md"
    if agents_md.is_file():
        try:
            agents_txt = agents_md.read_text(encoding="utf-8")
            if claude_txt not in ("@AGENTS.md", "@./AGENTS.md") and agents_txt.strip() != claude_txt:
                messages.append(
                    f"[agy-repo-bridge] Repo instructions from {agents_md}:\n\n"
                    + _cap_utf8(agents_txt)
                )
        except OSError:
            pass

    gemini_md = root / "GEMINI.md"
    if gemini_md.is_file():
        try:
            g_txt = gemini_md.read_text(encoding="utf-8")
            if g_txt.strip() != claude_txt:
                messages.append(
                    f"[agy-repo-bridge] Repo instructions from {gemini_md}:\n\n"
                    + _cap_utf8(g_txt)
                )
        except OSError:
            pass

    agents_rules = root / ".agents" / "rules"
    if agents_rules.is_dir():
        for rf in sorted(agents_rules.glob("*.md")):
            if not rf.is_file() or (root / ".claude" / "rules" / rf.name).is_file():
                continue
            try:
                messages.append(
                    f"[agy-repo-bridge] Repo rule from {rf}:\n\n"
                    + _cap_utf8(rf.read_text(encoding="utf-8"))
                )
            except OSError:
                pass

    agents_skills = root / ".agents" / "skills"
    if agents_skills.is_dir():
        lines = []
        for entry in sorted(agents_skills.iterdir()):
            skill_md = entry / "SKILL.md"
            if not skill_md.is_file():
                continue
            if (root / ".claude" / "skills" / entry.name / "SKILL.md").is_file():
                continue
            lines.append(f"- {entry.name}: {skill_md}")
        if lines:
            messages.append(
                "[agy-repo-bridge] Unmirrored repo skills in .agents/skills/:\n"
                + "\n".join(lines)
            )
    return messages


def _installed():
    """agy/installed.py of the running plugin and the agy plugin folder it installs into.

    None when either cannot be read, so the other messages still print.
    """
    try:
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(AGY_SOURCE))
        import installed

        conf = json.loads((AGY_SOURCE / "harness.json").read_text(encoding="utf-8"))
        return installed, Path(conf["plugin_dir"]).expanduser()
    except (ImportError, SyntaxError, OSError, ValueError, KeyError, TypeError):
        return None


def _lag_message():
    """One line when the installed agy hook.py or hooks spec is not this plugin's. Warns only."""
    found = _installed()
    if not found or not found[1].is_dir():
        return None
    installed, plugin_dir = found
    differ = []
    try:
        if (plugin_dir / "hook.py").read_text(encoding="utf-8") != (AGY_SOURCE / "hook.py").read_text(encoding="utf-8"):
            differ.append("hook.py")
    except (OSError, ValueError):
        differ.append("hook.py")
    try:
        doc = json.loads((plugin_dir / "hooks.json").read_text(encoding="utf-8"))
        if not installed.spec_python(doc[installed.HOOK_KEY]):
            differ.append("hooks.json")
    except (OSError, ValueError, KeyError, TypeError):
        differ.append("hooks.json")
    if not differ:
        return None
    command = installed.clone_command(plugin_dir, "--apply --scope global")
    return (
        f"[agy-repo-bridge] WARNING: AGY HOOK MISMATCH. Installed agy files differ from this plugin "
        f"({', '.join(differ)}). Pull the clone, then run {command}. "
        "If that reports in sync, update the Claude plugin."
    )


def _freshness_message():
    state_dir = Path(os.environ.get("AGY_STATE", "~/.gemini/yw-harness-state")).expanduser()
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
    sample = ", ".join(drifted[:4]) + (f" (+{len(drifted) - 4} more)" if len(drifted) > 4 else "")
    args = "--check --scope global"
    found = _installed()
    command = (found[0].clone_command(found[1], args) if found
               else f"`python3 agy/sync.py {args}` from your primary yw-workflow clone")
    return (
        f"[agy-repo-bridge] Global cc/agy sync drift detected ({sample}). "
        f"Run {command}, then `--apply --scope global`."
    )


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        data = {}
    messages = _repo_messages(data.get("cwd") or os.getcwd())
    fresh = _freshness_message()
    if fresh:
        messages.append(fresh)
    lag = _lag_message()
    if lag:
        messages.append(lag)
    if messages:
        output = {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": "\n\n".join(messages),
            }
        }
        if lag:
            output["systemMessage"] = lag  # additionalContext reaches the model only
        json.dump(output, sys.stdout)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
