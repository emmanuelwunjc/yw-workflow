#!/usr/bin/env python3
"""Hermetic test fixture helpers for the bot-delegation-guard self-tests.

run_guard() and pre_agy() call the hook code inside this process, so a large
table of cases pays no Python start-up cost. run_guard(real=True) and run_agy()
start the real scripts. Each self-test keeps a few of those to cover the real
stdin, stdout and exit code contract.
"""
import contextlib
import functools
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "hooks" / "bot-delegation-guard.py"
AGY_HOOK = ROOT / "agy" / "hook.py"


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@functools.lru_cache(maxsize=None)
def _guard_module():
    return _load_module("bot_delegation_guard_inproc", GUARD)


@contextlib.contextmanager
def _swapped_environ(env):
    """Replace all of os.environ with env, and put the old one back after."""
    saved = dict(os.environ)
    try:
        os.environ.clear()
        os.environ.update(env)
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved)


def _guard_stdout(payload):
    """What the guard CLI would print for payload, computed in this process."""
    out = _guard_module().evaluate(json.loads(json.dumps(payload)))
    return json.dumps(out) if out else ""


def _load_agy_hook(agy_hook_copy):
    """Import an agy hook copy that answers its delegation guard in-process.

    Every other guard the adapter starts still runs as a real subprocess.
    """
    mod = _load_module("agy_hook_inproc", agy_hook_copy)
    spawn_guard = mod.run_guard

    def run_guard(script, payload, env_extra=None):
        if script.name != GUARD.name:
            return spawn_guard(script, payload, env_extra=env_extra)
        with _swapped_environ({**os.environ, **(env_extra or {})}):
            stdout = _guard_stdout(mod._clean_payload(payload))
        done = subprocess.CompletedProcess([], 0, stdout, "")
        return mod._parse_pre_output(script.name, done)

    mod.run_guard = run_guard
    return mod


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
        self._agy_modules = {}

    def base_env(self, use_bots_override=True, extra=None):
        env = {k: v for k, v in os.environ.items()
               if k not in ("ORCA_TERMINAL_ID", "ORCA_TASK_ID", "ORCA_BOTS_DIR",
                            "YW_ORCA_BOTS_DIR", "ANTIGRAVITY_APP_DATA_DIR")}
        env["HOME"] = env["USERPROFILE"] = str(self.home)
        env["YW_HARNESS_STATE_DIR"] = str(self.state)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if use_bots_override:
            env["YW_ORCA_BOTS_DIR"] = str(self.bots_dir)
        if extra:
            env.update(extra)
        return env

    def environ(self, use_bots_override=True, extra=None):
        """Context manager: os.environ is base_env() inside, restored after."""
        return _swapped_environ(self.base_env(use_bots_override, extra))

    def run_guard(self, payload, use_bots_override=True, extra_env=None, real=False):
        """Return (denied, reason). real=True starts the guard CLI."""
        if real:
            done = subprocess.run(
                [sys.executable, str(GUARD)],
                input=json.dumps(payload),
                capture_output=True, text=True,
                env=self.base_env(use_bots_override=use_bots_override, extra=extra_env),
            )
            assert done.returncode == 0, f"guard exited {done.returncode}: {done.stderr}"
            stdout = done.stdout
        else:
            with self.environ(use_bots_override, extra_env):
                stdout = _guard_stdout(payload)
        out = json.loads(stdout) if stdout.strip() else None
        if out is None:
            return False, ""
        ho = out["hookSpecificOutput"]
        assert ho["permissionDecision"] == "deny"
        return True, ho["permissionDecisionReason"]

    def setup_agy_plugin(self):
        pdir = self.tmp / "agy-plugin"
        pdir.mkdir()
        for name in ("yw_shell.py", "tool_calls.py", "repo_root.py", "repo_hooks.py"):
            (pdir / name).write_bytes(AGY_HOOK.with_name(name).read_bytes())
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

    def pre_agy(self, agy_hook_copy, payload, extra_env=None):
        """In-process form of run_agy(agy_hook_copy, "pre", payload)."""
        if agy_hook_copy not in self._agy_modules:
            self._agy_modules[agy_hook_copy] = _load_agy_hook(agy_hook_copy)
        with self.environ(extra=extra_env):
            out = self._agy_modules[agy_hook_copy].pre(json.loads(json.dumps(payload)))
        return json.loads(json.dumps(out)) if out else None

    def run_agy(self, agy_hook_copy, mode, payload, extra_env=None):
        done = subprocess.run(
            [sys.executable, str(agy_hook_copy), mode],
            input=json.dumps(payload),
            capture_output=True, text=True,
            env=self.base_env(use_bots_override=True, extra=extra_env),
        )
        assert done.returncode == 0, f"agy hook {mode} failed: {done.stderr}"
        return json.loads(done.stdout) if done.stdout.strip() else None
