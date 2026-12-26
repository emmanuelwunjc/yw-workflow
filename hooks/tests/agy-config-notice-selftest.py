#!/usr/bin/env python3
"""Self-test: include --config in SessionStart sync and lag notices (#1045)."""
import contextlib
import importlib.util
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from agy_plain_copy import ROOT as PLAIN

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(REPO_ROOT / "agy"))
import hook  # noqa: E402
import installed  # noqa: E402
import sync  # noqa: E402

RULES = (
    "# Rules\n"
    "- Memory: when I ask about my own notes, query it.\n"
    "- Use AskUserQuestion tool's checkbox format.\n"
)
CLEAN_VARS = ("AGY_STATE", "ORCA_BOTS_JSON", "ORCA_REPOS_JSON", "ORCA_AUTOMATIONS_JSON")


def load_bridge():
    spec = importlib.util.spec_from_file_location(
        "agy_repo_bridge_under_test", REPO_ROOT / "hooks" / "agy-repo-bridge.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def clean_env(home):
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    for key in CLEAN_VARS:
        env.pop(key, None)
    return env


@contextlib.contextmanager
def isolated_env(home):
    prev = dict(os.environ)
    out, err = io.StringIO(), io.StringIO()
    try:
        os.environ.clear()
        os.environ.update(clean_env(home))
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            yield out, err
    finally:
        os.environ.clear()
        os.environ.update(prev)


def seed_home(home):
    hooks_dir = home / ".claude" / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    (hooks_dir / "english-only.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    (home / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    (home / "CLAUDE.md").write_text(RULES, encoding="utf-8")


def seed_drift(state_dir, watched_file):
    state_dir.mkdir(parents=True, exist_ok=True)
    watched_file.write_text("drifted\n", encoding="utf-8")
    state = {"watched_files": {str(watched_file): {"sha256": "0" * 64, "mtime_ns": 0, "size": 1}}}
    (state_dir / "sync-state.json").write_text(json.dumps(state), encoding="utf-8")


def write_custom_conf(path, base_root=REPO_ROOT):
    path.parent.mkdir(parents=True, exist_ok=True)
    conf = json.loads((base_root / "agy" / "harness.json").read_text(encoding="utf-8"))
    conf["skills"]["plugin_skill_includes"] = {}
    path.write_text(json.dumps(conf), encoding="utf-8")
    return path


def write_paths(paths_json, sync_script, config_path=None):
    data = {"sync_script": str(sync_script)}
    if config_path is not None:
        data["config_path"] = str(config_path)
    paths_json.write_text(json.dumps(data), encoding="utf-8")


def run_cli(script, args, env):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, env=env, check=False,
    )


def test_hook_fast_freshness_notices():
    """Boxes 2, 3, 4, 8: _fast_freshness_message config flag, conflict, missing file, no-apply."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td).resolve()
        state = tmp / "state"
        seed_drift(state, tmp / "a.json")
        sync_script = tmp / "agy" / "sync.py"
        sync_script.parent.mkdir(parents=True)
        sync_script.write_text("#!/usr/bin/env python3\n", encoding="utf-8")

        custom_cfg = tmp / "my cfg" / "custom.json"
        custom_cfg.parent.mkdir(parents=True)
        custom_cfg.write_text("{}", encoding="utf-8")
        q_custom = shlex.quote(str(custom_cfg))

        # Box 2: non-default config on both --check and --apply.
        msg = hook._fast_freshness_message({
            "state": state, "sync_script": sync_script,
            "config_path": custom_cfg, "auto_sync_fast_forward": False,
        })
        assert f"--check --scope global --config {q_custom}`" in msg, msg
        assert f"`--apply --scope global --config {q_custom}`" in msg, msg
        assert "(config file missing)" not in msg, msg

        # Box 2 (sync_script is None): still includes --config on both hints.
        msg_none = hook._fast_freshness_message({
            "state": state, "sync_script": None,
            "config_path": custom_cfg, "auto_sync_fast_forward": False,
        })
        assert f"python3 agy/sync.py --check --scope global --config {q_custom}`" in msg_none, msg_none
        assert f"`--apply --scope global --config {q_custom}`" in msg_none, msg_none

        # Box 2 (conflict notice): --config on --check only, no --apply.
        argv_log = tmp / "argv.json"
        conflict_script = tmp / "agy" / "conflict_sync.py"
        conflict_script.write_text(
            "import json, sys\n"
            f"open({str(argv_log)!r}, 'w', encoding='utf-8').write(json.dumps(sys.argv[1:]))\n"
            "sys.exit(2)\n",
            encoding="utf-8",
        )
        msg_conflict = hook._fast_freshness_message({
            "state": state, "sync_script": conflict_script,
            "config_path": custom_cfg, "auto_sync_fast_forward": True,
        })
        assert f"--check --scope global --config {q_custom}`" in msg_conflict, msg_conflict
        assert "--apply" not in msg_conflict, msg_conflict
        recorded = json.loads(argv_log.read_text(encoding="utf-8"))
        assert "--config" in recorded and str(custom_cfg) in recorded, recorded

        # Box 3 & Box 4: missing custom config prints (config file missing) and starts NO apply.
        marker = tmp / "apply_ran"
        guard_script = tmp / "agy" / "guard_sync.py"
        guard_script.write_text(
            f"import pathlib; pathlib.Path({str(marker)!r}).write_text('ran', encoding='utf-8')\n",
            encoding="utf-8",
        )
        gone_cfg = tmp / "my cfg" / "gone.json"
        q_gone = shlex.quote(str(gone_cfg))
        msg_gone = hook._fast_freshness_message({
            "state": state, "sync_script": guard_script,
            "config_path": gone_cfg, "auto_sync_fast_forward": True,
        })
        assert not marker.exists(), "fast-forward apply must not run when custom config is missing"
        assert f"--check --scope global --config {q_gone}`" in msg_gone, msg_gone
        assert f"`--apply --scope global --config {q_gone}`" in msg_gone, msg_gone
        assert "(config file missing)" in msg_gone, msg_gone

        # Box 8: default harness.json or omitted config_path omits --config.
        default_cfg = sync_script.parent / "harness.json"
        default_cfg.write_text("{}", encoding="utf-8")
        for cfg_val in (None, default_cfg):
            msg_def = hook._fast_freshness_message({
                "state": state, "sync_script": sync_script,
                "config_path": cfg_val, "auto_sync_fast_forward": False,
            })
            assert "--config" not in msg_def and "(config file missing)" not in msg_def, msg_def


def test_bridge_notices_and_config_args():
    """Boxes 1, 3, 5, 6, 8: bridge _freshness_message, _lag_message, and installed.config_args."""
    bridge = load_bridge()
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td).resolve()
        home = tmp / "home"
        seed_home(home)
        plugin_dir = home / ".gemini" / "config" / "plugins" / "yw-harness"
        plugin_dir.mkdir(parents=True)
        paths_json = plugin_dir / "paths.json"
        seed_drift(home / ".gemini" / "yw-harness-state", home / "CLAUDE.md")

        clone_sync = PLAIN / "agy" / "sync.py"
        custom_cfg = tmp / "my cfg" / "custom.json"
        custom_cfg.parent.mkdir(parents=True)
        custom_cfg.write_text("{}", encoding="utf-8")
        q_custom = shlex.quote(str(custom_cfg))

        # Box 1: custom config with primary clone in _freshness_message and _lag_message.
        write_paths(paths_json, clone_sync, custom_cfg)
        assert installed.config_args(plugin_dir) == (f"--config {q_custom}", True)
        with isolated_env(home):
            fresh, lag = bridge._freshness_message(), bridge._lag_message()
        assert f"--check --scope global --config {q_custom}`" in fresh, fresh
        assert f"`--apply --scope global --config {q_custom}`" in fresh, fresh
        assert "(config file missing)" not in fresh, fresh
        assert f"--apply --scope global --resolve prefer-cc --config {q_custom}`" in lag, lag
        assert "(config file missing)" not in lag, lag

        # Box 1 (behind and ahead clone branches in _lag_message).
        other = tmp / "other-clone"
        shutil.copytree(PLAIN, other, ignore=shutil.ignore_patterns(".git", "__pycache__", "tests", "docs"))
        hook_file = other / "agy" / "hook.py"
        hook_file.write_text(hook_file.read_text(encoding="utf-8") + "# other\n", encoding="utf-8")
        spec_obj = installed.hook_spec(sys.executable)
        for fname, text in installed.plugin_files(other / "agy", sys.executable, spec_obj).items():
            (plugin_dir / fname).write_text(text, encoding="utf-8")
        (plugin_dir / "hooks.json").write_text(json.dumps({installed.HOOK_KEY: spec_obj}), encoding="utf-8")
        write_paths(paths_json, other / "agy" / "sync.py", custom_cfg)
        manifest = other / ".claude-plugin" / "plugin.json"
        base_manifest = json.loads(manifest.read_text(encoding="utf-8"))

        manifest.write_text(json.dumps(dict(base_manifest, version="0.0.1")), encoding="utf-8")
        with isolated_env(home):
            lag_behind = bridge._lag_message()
        assert "which is behind" in lag_behind and f"--apply --scope global --config {q_custom}`" in lag_behind

        manifest.write_text(json.dumps(dict(base_manifest, version="99.0.0")), encoding="utf-8")
        with isolated_env(home):
            lag_ahead = bridge._lag_message()
        assert "Update the Claude plugin" in lag_ahead and "--config" not in lag_ahead, lag_ahead

        # Box 3: missing custom config keeps --config and adds (config file missing).
        gone_cfg = tmp / "my cfg" / "gone.json"
        q_gone = shlex.quote(str(gone_cfg))
        write_paths(paths_json, clone_sync, gone_cfg)
        assert installed.config_args(plugin_dir) == (f"--config {q_gone}", False)
        with isolated_env(home):
            fresh_gone, lag_gone = bridge._freshness_message(), bridge._lag_message()
        assert f"--check --scope global --config {q_gone}`" in fresh_gone, fresh_gone
        assert f"`--apply --scope global --config {q_gone}`" in fresh_gone, fresh_gone
        assert "(config file missing)" in fresh_gone, fresh_gone
        assert f"--config {q_gone}`" in lag_gone and "(config file missing)" in lag_gone, lag_gone

        # Box 5: clone_script is None (moved clone) + custom config keeps --config in fallback text.
        moved_sync = tmp / "moved" / "agy" / "sync.py"
        write_paths(paths_json, moved_sync, custom_cfg)
        assert installed.clone_script(plugin_dir) is None
        with isolated_env(home):
            lag_mc, fresh_mc = bridge._lag_message(), bridge._freshness_message()
        assert f"`--apply --scope global --resolve prefer-cc --config {q_custom}`" in lag_mc, lag_mc
        assert "run it from your primary clone" in lag_mc, lag_mc
        assert f"`--scope global --config {q_custom}`" in fresh_mc and "sync.py" not in fresh_mc, fresh_mc

        # Box 6: moved clone + default config has NO --config in fallback text.
        write_paths(paths_json, moved_sync, moved_sync.parent / "harness.json")
        assert installed.config_args(plugin_dir) == ("", True)
        with isolated_env(home):
            lag_md, fresh_md = bridge._lag_message(), bridge._freshness_message()
        assert "--config" not in lag_md and "(config file missing)" not in lag_md, lag_md
        assert "run it from your primary clone" in lag_md, lag_md
        assert "--config" not in fresh_md and "(config file missing)" not in fresh_md, fresh_md

        # Box 8: default config next to live sync_script or missing config_path omits --config.
        for cfg_val in (None, clone_sync.parent / "harness.json"):
            write_paths(paths_json, clone_sync, cfg_val)
            assert installed.config_args(plugin_dir) == ("", True)
            with isolated_env(home):
                f_msg, l_msg = bridge._freshness_message(), bridge._lag_message()
            assert "--config" not in f_msg and "--config" not in l_msg, (f_msg, l_msg)


def test_sync_refusal_keeps_typed_config_only():
    """Box 7: sync.py --apply refusal from a disposable copy keeps only the --config typed."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td).resolve()
        home = tmp / "home"
        seed_home(home)
        clone = tmp / "clone"
        shutil.copytree(REPO_ROOT, clone, ignore=shutil.ignore_patterns(".git", "__pycache__", "tests", "docs"))
        custom_cfg = write_custom_conf(tmp / "installed-custom.json", clone)
        typed_cfg = write_custom_conf(tmp / "typed-custom.json", clone)
        env = clean_env(home)

        done = run_cli(clone / "agy" / "sync.py", ["--apply", "--scope", "global", "--config", str(custom_cfg)], env)
        assert done.returncode == 0, done.stdout + done.stderr

        cache = home / ".claude" / "plugins" / "cache" / "yw-workflow" / "1.0.0"
        shutil.copytree(clone, cache)

        r1 = run_cli(cache / "agy" / "sync.py", ["--apply", "--scope", "global"], env)
        assert r1.returncode == 3 and "--config" not in r1.stderr and str(custom_cfg) not in r1.stderr, r1.stderr

        r2 = run_cli(cache / "agy" / "sync.py", ["--apply", "--scope", "global", "--config", str(typed_cfg)], env)
        assert r2.returncode == 3 and f"--config {shlex.quote(str(typed_cfg))}`" in r2.stderr, r2.stderr
        assert str(custom_cfg) not in r2.stderr, r2.stderr


def test_context_hook_import_fault_keeps_session_start_messages():
    """Box 9: broken context_hook.py logs to stderr and keeps earlier SessionStart messages."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td).resolve()
        plugin_dir = tmp / "plugin"
        plugin_dir.mkdir()
        for name in installed.COPIED:
            shutil.copy(REPO_ROOT / "agy" / name, plugin_dir / name)
        (plugin_dir / "context_hook.py").write_text("raise ImportError('broken context')\n", encoding="utf-8")
        (plugin_dir / "paths.json").write_text(json.dumps({
            "hooks": str(tmp / "hooks"),
            "state": str(tmp / "state"),
            "sync_script": str(tmp / "sync.py"),
        }), encoding="utf-8")

        repo = tmp / "repo"
        (repo / ".claude" / "rules").mkdir(parents=True)
        (repo / "CLAUDE.md").write_text("# Repo\n", encoding="utf-8")
        (repo / "AGENTS.md").write_text("# Repo\n", encoding="utf-8")
        (repo / ".claude" / "rules" / "demo.md").write_text("EARLIER-RULE-1045\n", encoding="utf-8")

        done = subprocess.run(
            [sys.executable, str(plugin_dir / "hook.py"), "session-start"],
            input=json.dumps({"cwd": str(repo), "conversationId": "c1"}),
            capture_output=True, text=True, check=False,
        )
        assert done.returncode == 0, done.stderr
        assert "context_hook.py" in done.stderr, done.stderr
        joined = "\n".join(s["systemMessage"]["systemMessage"] for s in json.loads(done.stdout).get("injectSteps", []))
        assert "EARLIER-RULE-1045" in joined, joined


def test_unmatched_rules_drop_exits_3():
    """Box 10: unmatched rules.drop entry continues to exit 3 during --check."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td).resolve()
        home = tmp / "home"
        seed_home(home)
        bad_cfg = write_custom_conf(tmp / "bad-drop.json", PLAIN)
        conf = json.loads(bad_cfg.read_text(encoding="utf-8"))
        conf["rules"]["drop"].append("- Unmatched drop entry 1045")
        bad_cfg.write_text(json.dumps(conf), encoding="utf-8")
        with isolated_env(home) as (_, err):
            code = sync.run(["--check", "--scope", "global", "--config", str(bad_cfg)])
        assert code == 3 and "drop entries match no source line" in err.getvalue(), (code, err.getvalue())


def main():
    test_hook_fast_freshness_notices()
    test_bridge_notices_and_config_args()
    test_sync_refusal_keeps_typed_config_only()
    test_context_hook_import_fault_keeps_session_start_messages()
    test_unmatched_rules_drop_exits_3()
    print("ok: agy config notices")


if __name__ == "__main__":
    main()
