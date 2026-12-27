"""The adapter loader of `agy-harness-selftest.py`, and its checks that own their HOME.

Those checks run beside the main cases. `agy-harness-selftest.py` passes in its hook runner.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

from agy_plain_copy import ROOT
from host_pool_testkit import run_forked

# `subprocess` for the adapter: the first start of each Python guard is a real one, and the later ones are forks.
guard_run = types.SimpleNamespace(**dict(vars(subprocess), run=run_forked))


def load_adapter(path, name):
    """Import the `hook.py` at `path`. Each of its modules that starts a guard gets `guard_run`."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.subprocess = sys.modules["yw_shell"].subprocess = sys.modules["context_hook"].subprocess = guard_run
    return module


def hung_orca_check(tmp, hook_raw):
    """A hung orca CLI fails open. Own HOME and plugin copy: it runs beside cases that edit both."""
    home = tmp / "hang_home"
    bot = home / ".orca" / "bots" / "demo-bot"
    (bot / "memory").mkdir(parents=True)
    (bot / "bot.json").write_text(json.dumps({"name": "DemoBot"}), encoding="utf-8")
    (bot / "SOUL.md").write_text("# DemoBot\n", encoding="utf-8")
    (bot / "memory" / "HANDOFF.md").write_text("# Fresh\n", encoding="utf-8")
    stub = home / "stub-orca"
    stub.write_text("#!/bin/sh\nexec sleep 5\n", encoding="utf-8")
    stub.chmod(0o755)
    adapter = load_adapter(shutil.copytree(tmp / "plugin", home / "plugin") / "hook.py", "agy_hang_hook")
    out = hook_raw("session-start", {"conversationId": "ss7", "cwd": str(bot)}, adapter=adapter,
                   env_extra={"HOME": str(home), "USERPROFILE": str(home), "ORCA_CLI_COMMAND": str(stub)})[0]
    text = "\n".join(s["systemMessage"]["systemMessage"] for s in out["injectSteps"])
    assert "# Fresh" in text and "chat metadata unavailable" in text, text


# 6. End-to-end zero-Claude core-bot runtime enforcement (Blocking 1 & 2).
def core_bot_checks(cb_str, hook_raw):
    cb_home = Path(cb_str)
    cb_repo = cb_home / "workspace"
    subprocess.run(["git", "init", "-q", "-b", "main", str(cb_repo)], check=True)
    for idx in (1, 2):
        f = cb_repo / f"work_{idx}.py"
        f.write_text(f"x = {idx}\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(cb_repo), "add", f.name], check=True)
        subprocess.run(["git", "-C", str(cb_repo), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", f"work {idx}"], check=True)

    cb_settings = cb_home / ".gemini" / "antigravity-cli" / "settings.json"
    cb_settings.parent.mkdir(parents=True)
    cb_settings.write_text(json.dumps({"useG1Credits": True}), encoding="utf-8")

    cb_conf = json.loads((ROOT / "agy" / "harness.json").read_text(encoding="utf-8"))
    cb_conf["skills"]["plugin_skill_includes"] = {}
    cb_conf_path = cb_home / "harness.json"
    cb_conf_path.write_text(json.dumps(cb_conf), encoding="utf-8")

    cb_env = dict(os.environ, HOME=str(cb_home), USERPROFILE=str(cb_home))
    for k in ("ORCA_BOTS_JSON", "ORCA_REPOS_JSON", "ORCA_AUTOMATIONS_JSON"):
        cb_env.pop(k, None)
    subprocess.run([sys.executable, str(ROOT / "agy" / "sync.py"), "--apply", "--profile", "core-bot", "--scope", "global", "--config", str(cb_conf_path)], env=cb_env, check=True, capture_output=True, text=True)
    assert not (cb_home / ".claude").exists()

    cb_hook_py = cb_home / ".gemini" / "config" / "plugins" / "yw-harness" / "hook.py"

    cb_adapter = load_adapter(cb_hook_py, "agy_core_bot_hook")

    def cb_hook(mode, payload, e2e=False):
        return hook_raw(mode, payload, e2e=e2e, adapter=cb_adapter, base_env=cb_env)

    def cb_pre(name, _e2e=False, **args):
        return cb_hook("pre", {"conversationId": "cb", "cwd": str(cb_repo), "toolCall": {"name": name, "args": args}}, e2e=_e2e)[0]

    # Coding, PR-review, handoff, and prose guards are disabled under core-bot.
    assert cb_pre("run_command", CommandLine="gh pr merge 1") is None
    assert cb_pre("run_command", CommandLine="git commit -m 'note'") is None
    cb_footer = "Generated with " + "Claude Code"
    assert cb_pre("run_command", CommandLine=f"SKIP_LOOP1_GATE=1 gh pr create --body '{cb_footer}'") is None

    cb_tr = cb_home / "cb_stop.jsonl"
    cb_dash = chr(0x2014)
    cb_tr.write_text("".join(json.dumps(s) + "\n" for s in (
        {"type": "USER_INPUT", "content": "hi"},
        {"type": "PLANNER_RESPONSE", "content": f"Not a chatbot. A colleague that edits real files. {cb_dash}"},
    )), encoding="utf-8")
    stop_out, stop_err = cb_hook("stop", {"conversationId": "cb-stop", "cwd": str(cb_repo), "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(cb_tr)}, e2e=True)
    assert stop_out == {"decision": ""}, f"core-bot stop should allow prose: {stop_out!r}"
    assert "handoff-freshness" not in stop_err, f"unexpected handoff-freshness warning: {stop_err!r}"

    # Core safety guards remain active under zero-Claude core-bot install.
    assert cb_pre("mcp__gmail__send_email", _e2e=True, to="user@example.com")["decision"] == "deny"
    assert cb_pre("run_command", CommandLine="gws gmail +send --to user@example.com")["decision"] == "deny"
    sample_email = "alice" + "@" + "fakecorp.com"
    assert cb_pre("write_file", Path="/workspace/out.txt", Content=f"contact: {sample_email}")["decision"] == "deny"
    assert cb_pre("run_command", CommandLine=f"git commit -m 'contact: {sample_email}'")["decision"] == "deny"
    assert cb_pre("run_command", CommandLine="orca worktree create --name w1 --branch feat/test-core-bot-branch --agent claude --model sonnet --surface terminal")["decision"] == "deny"

    # Runtime ~/.handrail.toml override takes effect under both Python 3.9 and 3.11+.
    cb_hr = cb_home / ".handrail.toml"
    cb_hr_saved = cb_hr.read_text(encoding="utf-8")
    cb_hr.write_text(cb_hr_saved.replace("model_rule = true", "model_rule = false"), encoding="utf-8")
    try:
        assert cb_pre("run_command", CommandLine="orca worktree create --name w1 --branch feat/test-core-bot-branch --agent claude --model sonnet --surface terminal") is None
    finally:
        cb_hr.write_text(cb_hr_saved, encoding="utf-8")

    # When claude_hooks_dir is configured, handrail_config still gates issue-first, ste-guard, english-only.
    fake_cc_hooks = cb_home / "cc_hooks"
    fake_cc_hooks.mkdir()
    for fname in ("issue-first-guard.py", "ste-guard.py"):
        fp = fake_cc_hooks / fname
        fp.write_text("#!/usr/bin/env python3\nimport json\nprint(json.dumps({'decision': 'block', 'reason': 'blocked by fake'}))\n", encoding="utf-8")
        fp.chmod(0o755)
    fake_eng = cb_home / "english.py"
    fake_eng.write_text("#!/usr/bin/env python3\nimport json\nprint(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny', 'permissionDecisionReason': 'NOTENGLISH'}}))\n", encoding="utf-8")
    cb_paths_file = cb_home / ".gemini" / "config" / "plugins" / "yw-harness" / "paths.json"
    cb_paths_saved = cb_paths_file.read_text(encoding="utf-8")
    cb_paths_data = json.loads(cb_paths_saved)
    cb_paths_data["claude_hooks_dir"] = str(fake_cc_hooks)
    cb_paths_data["english_only"] = str(fake_eng)
    cb_paths_file.write_text(json.dumps(cb_paths_data), encoding="utf-8")
    try:
        assert cb_pre("write_file", Path="a.txt", Content="NOTENGLISH") is None
        cb_stop_gated, _ = cb_hook("stop", {"conversationId": "cb-stop-gated", "cwd": str(cb_repo), "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(cb_tr)})
        assert cb_stop_gated == {"decision": ""}, f"disabled issue_first_guard/ste_guard must stay skipped: {cb_stop_gated!r}"
    finally:
        cb_paths_file.write_text(cb_paths_saved, encoding="utf-8")


def isolated_checks(tmp, hook_raw):
    hung_orca_check(tmp, hook_raw)
    with tempfile.TemporaryDirectory() as cb_dir:
        core_bot_checks(cb_dir, hook_raw)
