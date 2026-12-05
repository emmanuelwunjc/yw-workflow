#!/usr/bin/env python3
"""Hermetic test fixture helpers for hooks/bot-delegation-guard-selftest.py."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "hooks" / "bot-delegation-guard.py"
AGY_HOOK = ROOT / "agy" / "hook.py"


class EnvFixture:
    """Isolated temp HOME, bot dir, ~/code dir, state dir, and agy plugin dir."""

    def __init__(self, tmp_dir):
        self.tmp = Path(tmp_dir)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.bots_dir = self.tmp / "bots_override"
        self.bot = self.bots_dir / "pm-bot"
        (self.bot / "memory").mkdir(parents=True)
        (self.bot / "bot.json").write_text('{"name": "pm-bot"}\n', encoding="utf-8")
        (self.bot / "MEMORY.md").write_text("# Memory\n", encoding="utf-8")
        self.default_bot = self.home / ".orca" / "bots" / "default-bot"
        self.default_bot.mkdir(parents=True)
        (self.default_bot / "bot.json").write_text('{"name": "default-bot"}\n', encoding="utf-8")
        self.code = self.home / "code" / "demo-repo"
        self.code.mkdir(parents=True)
        (self.code / "app.py").write_text("x = 1\n", encoding="utf-8")
        self.state = self.tmp / "state"
        self.state.mkdir()

    def base_env(self, use_bots_override=True, extra=None):
        env = {k: v for k, v in os.environ.items()
               if k not in ("ORCA_TERMINAL_ID", "ORCA_TASK_ID", "ORCA_BOTS_DIR",
                            "YW_ORCA_BOTS_DIR", "ANTIGRAVITY_APP_DATA_DIR")}
        env["HOME"] = str(self.home)
        env["YW_HARNESS_STATE_DIR"] = str(self.state)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if use_bots_override:
            env["YW_ORCA_BOTS_DIR"] = str(self.bots_dir)
        if extra:
            env.update(extra)
        return env

    def run_guard(self, payload, use_bots_override=True, extra_env=None):
        done = subprocess.run(
            [sys.executable, str(GUARD)],
            input=json.dumps(payload),
            capture_output=True, text=True,
            env=self.base_env(use_bots_override=use_bots_override, extra=extra_env),
        )
        assert done.returncode == 0, f"guard exited {done.returncode}: {done.stderr}"
        out = json.loads(done.stdout) if done.stdout.strip() else None
        if out is None:
            return False, ""
        ho = out["hookSpecificOutput"]
        assert ho["permissionDecision"] == "deny"
        return True, ho["permissionDecisionReason"]

    def setup_agy_plugin(self):
        pdir = self.tmp / "agy-plugin"
        pdir.mkdir()
        (pdir / "hook.py").write_text(AGY_HOOK.read_text(encoding="utf-8"), encoding="utf-8")
        (pdir / "paths.json").write_text(json.dumps({
            "hooks": str(ROOT / "hooks"),
            "claude_hooks_dir": str(self.tmp / "no-cc-hooks"),
            "english_only": None,
            "state": str(self.state),
            "sync_script": str(ROOT / "agy" / "sync.py"),
            "default_negation": False,
            "enable_ste_guard": False,
        }), encoding="utf-8")
        return pdir / "hook.py"

    def run_agy(self, agy_hook_copy, mode, payload, extra_env=None):
        done = subprocess.run(
            [sys.executable, str(agy_hook_copy), mode],
            input=json.dumps(payload),
            capture_output=True, text=True,
            env=self.base_env(use_bots_override=True, extra=extra_env),
        )
        assert done.returncode == 0, f"agy hook {mode} failed: {done.stderr}"
        return json.loads(done.stdout) if done.stdout.strip() else None
