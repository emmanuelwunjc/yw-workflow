#!/usr/bin/env python3
"""Fixture helpers for hooks/tests/agy-repo-hook-trust-selftest.py."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "agy"))
import installed  # noqa: E402


def clean_git_env(base=None):
    src = os.environ if base is None else base
    return {k: v for k, v in src.items() if not k.startswith("GIT_")}


def git(repo, *args):
    env = clean_git_env()
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
        check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )


def init_commit(repo, bare=False):
    repo.mkdir(parents=True, exist_ok=True)
    if bare:
        git(repo, "init", "-q", "--bare", "-b", "main")
        return repo
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("seed\n", encoding="utf-8")
    git(repo, "add", "README.md")
    git(repo, "commit", "-qm", "init")
    return repo


def make_hooks_dir(hooks_dir):
    """Minimal real hooks dir (keeps tests fast while exercising real guards)."""
    hooks_dir.mkdir(parents=True, exist_ok=True)
    direct = {"git-safety-guard.sh", "module-size.py", "claude-md-guard.py", "no-ai-attribution.py"}
    for src in (ROOT / "hooks").iterdir():
        if not src.is_file():
            continue
        if src.name in direct or (src.suffix == ".py" and "_" in src.stem):
            dst = hooks_dir / src.name
            if not dst.exists():
                dst.write_bytes(src.read_bytes())
                if src.suffix == ".sh":
                    dst.chmod(0o755)
    return hooks_dir


def make_plugin(plugin_dir, hooks_dir=None):
    plugin_dir.mkdir(parents=True, exist_ok=True)
    spec = installed.hook_spec(sys.executable)
    for name, data in installed.plugin_files(ROOT / "agy", sys.executable, spec).items():
        (plugin_dir / name).write_bytes(data.encode("utf-8"))
    (plugin_dir / "hooks.json").write_text(json.dumps({installed.HOOK_KEY: spec}), encoding="utf-8")
    hdir = hooks_dir or make_hooks_dir(plugin_dir.parent / "hooks")
    state_dir = plugin_dir.parent / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "paths.json").write_text(
        json.dumps({"hooks": str(hdir), "state": str(state_dir)}), encoding="utf-8",
    )
    return plugin_dir / "hook.py"


def make_env(home, extra=None):
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home), "USERPROFILE": str(home),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if extra:
        env.update(extra)
    return env


def write_trust(home, workspaces):
    sfile = home / ".gemini" / "antigravity-cli" / "settings.json"
    sfile.parent.mkdir(parents=True, exist_ok=True)
    sfile.write_text(json.dumps({"trustedWorkspaces": list(workspaces)}), encoding="utf-8")
    return sfile


def write_repo_hooks(repo, pre_cmd=None, post_cmd=None, stop_cmd=None, matcher="Bash"):
    hooks = {}
    if pre_cmd is not None:
        hooks["PreToolUse"] = [{"matcher": matcher, "hooks": [{"type": "command", "command": pre_cmd}]}]
    if post_cmd is not None:
        hooks["PostToolUse"] = [{"matcher": matcher, "hooks": [{"type": "command", "command": post_cmd}]}]
    if stop_cmd is not None:
        hooks["Stop"] = [{"hooks": [{"type": "command", "command": stop_cmd}]}]
    (repo / ".claude").mkdir(parents=True, exist_ok=True)
    (repo / ".claude" / "settings.json").write_text(json.dumps({"hooks": hooks}), encoding="utf-8")


def deny_cmd(marker, tag="REPO_DENY"):
    return f"touch '{marker}' && echo {tag} >&2; exit 2"


def run_hook(hook_py, mode, payload, env):
    done = subprocess.run(
        [sys.executable, str(hook_py), mode],
        input=json.dumps(payload), capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=env, timeout=30,
    )
    out = json.loads(done.stdout) if done.stdout.strip() else None
    return done.returncode, out, done.stderr


def bash_payload(cwd, cmd="echo hi", tool_cwd=None, result=None, cid="t1"):
    args = {"CommandLine": cmd}
    if tool_cwd is not None:
        args["Cwd"] = str(tool_cwd)
    payload = {"conversationId": cid, "cwd": str(cwd), "toolCall": {"name": "run_command", "args": args}}
    if result is not None:
        payload["result"] = result
    return payload
