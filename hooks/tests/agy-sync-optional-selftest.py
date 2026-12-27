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


SHIPPED_CONF = str(ROOT / "agy" / "harness.json")
SHIPPED_DROP = "- Memory: when I ask about my own notes"
NO_DROPS = {"rules": {"drop": []}}
STALE = "drop entries match no source line"


@contextlib.contextmanager
def local_host(content=None, rules="# Main\n- Only normal rule.\n"):
    """Yield (home, env, local file path); rules=None leaves ~/CLAUDE.md out."""
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        seed_fresh_home(home)
        if rules is not None:
            (home / "CLAUDE.md").write_text(rules, encoding="utf-8")
        local = home / ".config" / "yw-workflow" / "harness.local.json"
        local.parent.mkdir(parents=True)
        if content is not None:
            local.write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode())
        yield home, dict(os.environ, HOME=str(home), USERPROFILE=str(home), ORCA_REPOS_JSON="[]"), local


def run_global(mode, env, expected_code, *extra):
    return run_sync([mode, "--scope", "global", *extra], env, expected_code)


def snapshot(home):
    return {str(p): p.read_bytes() if p.is_file() else None for p in home.rglob("*")}


def assert_refused(home, env, needle):
    """Both modes exit 3, name the needle in the error, and write nothing."""
    before = snapshot(home)
    for mode in ("--check", "--apply"):
        _, err = run_global(mode, env, 3)
        assert needle in err, f"{mode}: {needle!r} not in {err!r}"
    assert snapshot(home) == before, "a refused run changed the home folder"


def test_no_local_file_keeps_strict_check():
    with local_host() as (home, env, _):
        assert_refused(home, env, STALE)
    with local_host(rules=f"# Main\n{SHIPPED_DROP}, query.\n- Keep small.\n") as (_, env, _):
        for mode in ("--apply", "--check"):
            out, _ = run_global(mode, env, 0)
            assert "local_config" not in out


def test_local_empty_drop_list():
    for extra in ((), ("--config", SHIPPED_CONF)):
        with local_host(NO_DROPS) as (_, env, local):
            line = f"global:local_config - rules.drop from {local}"
            for mode, code in (("--check", 1), ("--apply", 0), ("--check", 0)):
                out, _ = run_global(mode, env, code, *extra)
                assert f"IN_SYNC  {line}" in out, out
            out, _ = run_global("--check", env, 0, "--json", *extra)
            units = [u for u in json.loads(out)["units"] if u["unit"] == "local_config"]
            assert [(u["scope"], u["status"], u["detail"]) for u in units] == [
                ("global", "in_sync", f"rules.drop from {local}")]


def test_local_unit_only_in_global_scope():
    with local_host(NO_DROPS) as (_, env, _):
        out, _ = run_sync(["--check", "--scope", "repos"], env, 0)
        assert "local_config" not in out


def test_local_drop_entries_stay_strict():
    entry = {"rules": {"drop": ["- Host only"]}}
    with local_host(entry, rules="# Main\n- Host only: secret line.\n- Keep small.\n") as (home, env, _):
        run_global("--apply", env, 0)
        rule_files = (home / ".gemini" / "config" / "rules").glob("yw-owner-*.md")
        rendered = "\n".join(rf.read_text(encoding="utf-8") for rf in rule_files)
        assert "secret line" not in rendered and "Keep small." in rendered
    with local_host(entry) as (home, env, _):
        assert_refused(home, env, STALE)

    # A local entry with the shipped text has no owner, so an absent ~/CLAUDE.md does not excuse it.
    with local_host({"rules": {"drop": [SHIPPED_DROP]}}, rules=None) as (home, env, _):
        assert_refused(home, env, STALE)
        cc_sub = home / ".claude" / "CLAUDE.md"
        cc_sub.parent.mkdir()
        cc_sub.write_text("# Sub\n- Local rule.\n", encoding="utf-8")
        assert_refused(home, env, STALE)


def test_invalid_local_file_exits_3():
    bad_drops = (None, "x", {}, [""], ["  "], ["\t"], ["- a\n- b"], ["- a\n"], ["- a\r"], [1], [True], [None], ["- ok", 1])
    bad = [b"{", b"", b"[]", b"null", json.dumps(NO_DROPS).encode("utf-16"), {}, {"rules": {}}, {"rules": None},
           {"rules": []}, {"rules": "drop"}, {"rules": {"drop": []}, "plugin_dir": "~/x"}, {"rules": {"drop": [], "max_bytes": 1}}]
    for content in bad + [{"rules": {"drop": d}} for d in bad_drops]:
        with local_host(content) as (home, env, local):
            assert_refused(home, env, str(local))


def test_local_path_kinds():
    with local_host() as (home, env, local):
        local.mkdir()
        assert_refused(home, env, str(local))
    with local_host() as (home, env, local):
        dotfile = home / "dotfiles.json"
        local.symlink_to(dotfile)
        assert_refused(home, env, str(local))
        # A live link to a regular file is permitted, for hosts that keep dotfiles in a repo.
        dotfile.write_text(json.dumps(NO_DROPS), encoding="utf-8")
        run_global("--apply", env, 0)


def test_custom_config_ignores_local_file():
    with local_host(NO_DROPS) as (home, env, local):
        conf, conf_path = make_conf(home)
        custom = ("--config", str(conf_path))
        run_global("--check", env, 3, *custom)
        local.write_text("{", encoding="utf-8")
        _, err = run_global("--check", env, 3, *custom)
        assert STALE in err and str(local) not in err

        # A host that used --config moves to the bare command.
        local.write_text(json.dumps(NO_DROPS), encoding="utf-8")
        conf["rules"]["drop"] = []
        conf_path.write_text(json.dumps(conf), encoding="utf-8")
        out, _ = run_global("--apply", env, 0, *custom)
        assert "local_config" not in out
        for mode, code in (("--check", 1), ("--apply", 0), ("--check", 0)):
            run_global(mode, env, code)


def main():
    test_fresh_host_flow()
    test_installed_english_only_missing_exits_3()
    test_missing_required_repo_hook_exits_3()
    test_stale_drop_and_partial_sources()
    test_drop_matched_in_secondary_source_and_core_bot()
    test_absent_source_with_existing_marker_exits_3()
    test_no_local_file_keeps_strict_check()
    test_local_empty_drop_list()
    test_local_unit_only_in_global_scope()
    test_local_drop_entries_stay_strict()
    test_invalid_local_file_exits_3()
    test_local_path_kinds()
    test_custom_config_ignores_local_file()
    print("agy sync optional self-test passed")


if __name__ == "__main__":
    main()
