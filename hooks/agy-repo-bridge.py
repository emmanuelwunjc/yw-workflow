#!/usr/bin/env python3
"""Claude Code SessionStart hook: bridge agy repo files and warn on cc/agy sync drift.

Injects repo AGENTS.md, GEMINI.md, .agents/rules/*.md, and unmirrored
.agents/skills/ when CLAUDE.md does not already mirror them, and runs a fast
stat/hash freshness check against ~/.gemini/yw-harness-state/sync-state.json so
agy-side global edits surface when opening Claude Code. It also warns when the
installed agy hook.py or hooks.json differs from this plugin. Always fails open.
"""
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hook_io  # noqa: E402

MAX_RULE_BYTES = 24000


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
            capture_output=True, encoding="utf-8", errors="replace", timeout=3,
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


AGY = Path(__file__).resolve().parent.parent / "agy"


def _installed():
    """`(agy/installed.py, the agy plugin folder)`, or None. Fails open like the rest of this hook."""
    try:
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(AGY))
        import installed

        conf = json.loads((AGY / "harness.json").read_text(encoding="utf-8"))
        return installed, Path(conf["plugin_dir"]).expanduser()
    except (ImportError, SyntaxError, OSError, ValueError, KeyError, TypeError):
        return None


def _matches_clone(installed, plugin_dir, clone):
    """True when the installed files are what `clone` installs, by its own hook spec."""
    try:
        spec = importlib.util.spec_from_file_location("agy_clone_installed", clone / "agy" / "installed.py")
        theirs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(theirs)
        return not installed.differing_files(plugin_dir, clone, theirs.hook_spec)
    except Exception:  # an old or broken clone
        return False


def _lag_message():
    """One warning when the installed agy hook.py or hooks.json is not this plugin's. Writes nothing."""
    found = _installed()
    if not found or not found[1].is_dir():  # no agy install, nothing to say
        return None
    installed, plugin_dir = found
    differ = installed.differing_files(plugin_dir, AGY.parent)
    if not differ:
        return None
    head = f"[agy-repo-bridge] WARNING: the installed agy files differ from this plugin ({', '.join(differ)})."
    cfg_flag, cfg_ok = installed.config_args(plugin_dir)
    cfg_suffix = f" {cfg_flag}" if cfg_flag else ""
    missing = " (config file missing)" if cfg_flag and not cfg_ok else ""
    script = installed.clone_script(plugin_dir)
    if script and _matches_clone(installed, plugin_dir, script.parent.parent):
        if installed.version_of(script.parent.parent) < installed.version_of(AGY.parent):
            command = installed.clone_command(plugin_dir, "--apply --scope global" + cfg_suffix)
            return f"{head} They match your clone, which is behind. Pull the clone, then run {command}.{missing}"
        return f"{head} They match your clone. Update the Claude plugin, then restart the session."
    args = "--apply --scope global --resolve prefer-cc" + cfg_suffix
    command = installed.clone_command(plugin_dir, args)
    advice = f"run {command}" if command else f"run it from your primary clone, with `{args}`"
    return f"{head} Pull the clone, then {advice}. It also overwrites other conflicts, such as rules or MCP servers.{missing}"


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
    found = _installed()
    cfg_flag, cfg_ok = found[0].config_args(found[1]) if found else ("", True)
    cfg_suffix = f" {cfg_flag}" if cfg_flag else ""
    command = found[0].clone_command(found[1], f"--check --scope global{cfg_suffix}") if found else None
    advice = (
        f"Run {command} or `--apply --scope global{cfg_suffix}`." if command
        else f"For `--check` or `--apply` with `--scope global{cfg_suffix}`, run it from your primary clone."
    )
    missing = " (config file missing)" if cfg_flag and not cfg_ok else ""
    return f"[agy-repo-bridge] Global cc/agy sync drift detected ({sample}). {advice}{missing}"


def main():
    event = hook_io.read_event()  # None: it cannot be read
    data = event or {}
    messages = _repo_messages(data.get("cwd") or os.getcwd())
    fresh = _freshness_message()
    if fresh:
        messages.append(fresh)
    lag = _lag_message()
    if lag:
        messages.append(lag)
    if messages:
        output = {"hookSpecificOutput": {"hookEventName": "SessionStart",
                                         "additionalContext": "\n\n".join(messages)}}
        if lag:
            output["systemMessage"] = lag  # additionalContext reaches the model only
        json.dump(output, sys.stdout)
    elif event is None:
        print(hook_io.unreadable(__file__, "SessionStart"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
