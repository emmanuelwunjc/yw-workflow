#!/usr/bin/env python3
"""In-process self-test for optional user-local files in agy global sync."""
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

from agy_plain_copy import ROOT
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "agy"))
import sync  # noqa: E402

WARN_LINE = "WARNING: optional english_only guard absent, skipped"


@contextlib.contextmanager
def in_process(env):
    """Run agy sync in-process under an isolated environment."""
    environ, cwd, path, modules = dict(os.environ), os.getcwd(), list(sys.path), set(sys.modules)
    out, err = io.StringIO(), io.StringIO()
    try:
        os.environ.clear()
        os.environ.update(env)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            yield out, err
    finally:
        os.environ.clear()
        os.environ.update(environ)
        os.chdir(cwd)
        sys.path[:] = path
        for name in set(sys.modules) - modules:
            if str(getattr(sys.modules[name], "__file__", None)).startswith(str(ROOT)):
                del sys.modules[name]


def run_sync(args, env, expected_code):
    with in_process(env) as (out, err):
        code = sync.run(list(args))
    stdout, stderr = out.getvalue(), err.getvalue()
    assert code == expected_code, (
        f"sync {args} exited {code}, expected {expected_code}\n"
        f"STDOUT:\n{stdout}\nSTDERR:\n{stderr}"
    )
    return stdout, stderr


def make_conf(home, overrides=None):
    conf = json.loads((ROOT / "agy" / "harness.json").read_text(encoding="utf-8"))
    conf["skills"]["plugin_skill_includes"] = {}
    if overrides:
        for k, v in overrides.items():
            conf[k] = v
    conf_path = home / "harness.json"
    conf_path.write_text(json.dumps(conf), encoding="utf-8")
    return conf, conf_path


def seed_fresh_home(home):
    settings_json = home / ".gemini" / "antigravity-cli" / "settings.json"
    settings_json.parent.mkdir(parents=True, exist_ok=True)
    settings_json.write_text(json.dumps({"useG1Credits": True}), encoding="utf-8")
    (home / ".gemini" / "config").mkdir(parents=True, exist_ok=True)


def test_fresh_host_flow():
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        seed_fresh_home(home)
        _, conf_path = make_conf(home)
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))

        out1, err1 = run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, 1)
        assert WARN_LINE in out1 and WARN_LINE in err1
        assert not (home / ".yw-models.json").exists()

        out2, err2 = run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, 0)
        assert WARN_LINE in out2 and WARN_LINE in err2
        assert not (home / ".yw-models.json").exists()

        out3, err3 = run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, 0)
        assert WARN_LINE in out3 and WARN_LINE in err3

        paths_doc = json.loads(
            (home / ".gemini" / "config" / "plugins" / "yw-harness" / "paths.json").read_text(encoding="utf-8")
        )
        assert paths_doc["english_only"] is None


def test_installed_english_only_missing_exits_3():
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        seed_fresh_home(home)
        eng = home / ".claude" / "hooks" / "english-only.py"
        eng.parent.mkdir(parents=True, exist_ok=True)
        eng.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
        _, conf_path = make_conf(home)
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))

        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, 0)
        eng.unlink()
        _, err = run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, 3)
        assert "english_only" in err


def test_missing_required_repo_hook_exits_3():
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        seed_fresh_home(home)
        fake_hooks = home / "repo-hooks"
        fake_hooks.mkdir()
        for req in ("git-safety-guard.sh", "claude-md-guard.py"):
            (fake_hooks / req).write_text("#!/bin/sh\n", encoding="utf-8")
        conf, conf_path = make_conf(home)
        conf["paths"]["hooks"] = str(fake_hooks)
        conf_path.write_text(json.dumps(conf), encoding="utf-8")
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))

        _, err = run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, 3)
        assert "no-ai-attribution.py" in err


def test_stale_drop_and_partial_sources():
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        seed_fresh_home(home)
        cc_main = home / "CLAUDE.md"
        cc_sub = home / ".claude" / "CLAUDE.md"
        cc_sub.parent.mkdir(parents=True, exist_ok=True)
        cc_main.write_text("# Main\n- Memory: when I ask about my own notes, query.\n- Keep small.\n", encoding="utf-8")
        cc_sub.write_text("# Sub\n- Local rule.\n", encoding="utf-8")
        conf, conf_path = make_conf(home)
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))

        # All sources present + stale drop -> exits 3.
        bad_conf = json.loads(json.dumps(conf))
        bad_conf["rules"]["drop"].append("- Stale drop line")
        bad_conf_path = home / "bad-drop.json"
        bad_conf_path.write_text(json.dumps(bad_conf), encoding="utf-8")
        _, err = run_sync(["--check", "--scope", "global", "--config", str(bad_conf_path)], env, 3)
        assert "drop entries match no source line" in err

        # Partial sources: ~/CLAUDE.md absent, ~/.claude/CLAUDE.md present.
        cc_main.unlink()
        # Unowned stale drop still fails with exit 3 even when ~/CLAUDE.md is absent.
        run_sync(["--check", "--scope", "global", "--config", str(bad_conf_path)], env, 3)
        # Drop owned by absent ~/CLAUDE.md is skipped cleanly.
        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, 0)
        run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, 0)


def test_drop_matched_in_secondary_source_and_core_bot():
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        seed_fresh_home(home)
        cc_sub = home / ".claude" / "CLAUDE.md"
        cc_sub.parent.mkdir(parents=True, exist_ok=True)
        cc_sub.write_text(
            "# Sub\n- Memory: when I ask about my own notes, query claude-mem.\n- Keep small.\n",
            encoding="utf-8",
        )
        _, conf_path = make_conf(home)
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))

        # B1: no ~/CLAUDE.md, ~/.claude/CLAUDE.md has dropped line -> dropped, not copied.
        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, 0)
        rule_files = sorted((home / ".gemini" / "config" / "rules").glob("yw-owner-*.md"))
        rendered = "\n".join(rf.read_text(encoding="utf-8") for rf in rule_files)
        assert "query claude-mem" not in rendered
        assert "Keep small." in rendered

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        seed_fresh_home(home)
        (home / "CLAUDE.md").write_text("# Main\n- Only normal rule.\n", encoding="utf-8")
        _, conf_path = make_conf(home)
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))

        # B2: core-bot with ~/CLAUDE.md lacking drop line exits 1 (not 3).
        run_sync(["--check", "--profile", "core-bot", "--scope", "global", "--config", str(conf_path)], env, 1)


def test_absent_source_with_existing_marker_exits_3():
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        seed_fresh_home(home)
        cc_main = home / "CLAUDE.md"
        cc_sub = home / ".claude" / "CLAUDE.md"
        cc_sub.parent.mkdir(parents=True, exist_ok=True)
        cc_main.write_text("# Main\n- Memory: when I ask about my own notes, query.\n- Keep small.\n", encoding="utf-8")
        cc_sub.write_text("# Sub\n- Local rule.\n", encoding="utf-8")
        _, conf_path = make_conf(home)
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))

        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, 0)
        cc_main.unlink()
        _, err = run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, 3)
        assert "yw-sync:source" in err
        assert "restore" in err


def main():
    test_fresh_host_flow()
    test_installed_english_only_missing_exits_3()
    test_missing_required_repo_hook_exits_3()
    test_stale_drop_and_partial_sources()
    test_drop_matched_in_secondary_source_and_core_bot()
    test_absent_source_with_existing_marker_exits_3()
    print("agy sync optional self-test passed")


if __name__ == "__main__":
    main()
