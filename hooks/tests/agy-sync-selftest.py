#!/usr/bin/env python3
"""Self-test for agy/sync.py, dynamic repo dispatch, and hooks/agy-repo-bridge.py.

Runs completely isolated in a temporary HOME with mock Orca JSON fixtures and
zero live network/Orca calls. Covers idempotency, bidirectional fast-forward,
3-way conflict refusal and --resolve, preservation, validation-before-write,
secret redaction, repo bridging, dynamic .claude/settings.json dispatch, bots,
agents, and repos scopes.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SYNC_PY = ROOT / "agy" / "sync.py"
BRIDGE_PY = ROOT / "hooks" / "agy-repo-bridge.py"


def run_sync(args, env, check_code=None):
    done = subprocess.run(
        [sys.executable, str(SYNC_PY)] + list(args),
        capture_output=True, text=True, env=env,
    )
    if check_code is not None and done.returncode != check_code:
        raise AssertionError(
            f"sync {args} exited {done.returncode}, expected {check_code}\n"
            f"STDOUT:\n{done.stdout}\nSTDERR:\n{done.stderr}"
        )
    return done


def run_hook_raw(hook_py, mode, payload, env):
    done = subprocess.run(
        [sys.executable, str(hook_py), mode],
        input=json.dumps(payload), capture_output=True, text=True, check=True, env=env,
    )
    out = json.loads(done.stdout) if done.stdout.strip() else None
    return out, done.stderr


def run_hook(hook_py, mode, payload, env):
    out, _ = run_hook_raw(hook_py, mode, payload, env)
    return out


def main():
    with tempfile.TemporaryDirectory() as tmp_str:
        home = Path(tmp_str)
        env = dict(os.environ, HOME=str(home))
        for k in ("ORCA_BOTS_JSON", "ORCA_REPOS_JSON", "ORCA_AUTOMATIONS_JSON"):
            env.pop(k, None)

        # Fake english-only guard in temp HOME.
        fake_eng = home / ".claude" / "hooks" / "english-only.py"
        fake_eng.parent.mkdir(parents=True)
        fake_eng.write_text("#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n", encoding="utf-8")

        # Claude source rule files.
        cc_main = home / "CLAUDE.md"
        cc_sub = home / ".claude" / "CLAUDE.md"
        cc_main.write_text(
            "# Rules\n"
            "- Memory: when I ask about my own notes, query claude-mem.\n"
            "  continued memory line.\n"
            "- Use AskUserQuestion tool's checkbox format.\n"
            "- Keep commits small.\n",
            encoding="utf-8",
        )
        cc_sub.write_text("# Extra\n- Local rule.\n", encoding="utf-8")

        # Claude skills: one active, one disabled via skillOverrides: "off".
        cc_skills = home / ".claude" / "skills"
        for sname in ("active-skill", "disabled-skill"):
            (cc_skills / sname).mkdir(parents=True)
            (cc_skills / sname / "SKILL.md").write_text(
                f"---\nname: {sname}\ndescription: Skill {sname}\n---\nBody.\n",
                encoding="utf-8",
            )
        (home / ".claude" / "settings.json").write_text(json.dumps({
            "skillOverrides": {"disabled-skill": "off"},
            "enabledPlugins": {},
        }), encoding="utf-8")

        # Pre-existing Orca-owned ~/.gemini/config/hooks.json (must NEVER be modified!).
        orca_hooks = home / ".gemini" / "config" / "hooks.json"
        orca_hooks.parent.mkdir(parents=True)
        orca_hooks_orig = json.dumps({"orca-status": {"Stop": [{"command": "orca status"}]}})
        orca_hooks.write_text(orca_hooks_orig, encoding="utf-8")

        # Pre-existing custom skills.json entry and inherits.
        user_skill_dir = home / "my-user-skills"
        (user_skill_dir / "u1").mkdir(parents=True)
        (user_skill_dir / "u1" / "SKILL.md").write_text(
            "---\nname: u1\ndescription: User skill\n---\nBody.\n", encoding="utf-8"
        )
        skills_json = home / ".gemini" / "config" / "skills.json"
        skills_json.write_text(json.dumps({
            "inherits": [{"path": "/team/shared/skills.json"}],
            "entries": [{"path": str(user_skill_dir)}],
        }), encoding="utf-8")

        # Pre-existing agy settings.json with billing key and custom permission.
        settings_json = home / ".gemini" / "antigravity-cli" / "settings.json"
        settings_json.parent.mkdir(parents=True)
        settings_json.write_text(json.dumps({
            "useG1Credits": True,
            "colorScheme": "dark",
            "permissions": {"ask": ["command(custom-ask)"]},
        }), encoding="utf-8")

        # Empty 0-byte mcp_config.json (real-world agy initial state) + ~/.claude.json with non-MCP key + secret MCP.
        agy_mcp = home / ".gemini" / "config" / "mcp_config.json"
        agy_mcp.write_text("", encoding="utf-8")
        cc_json = home / ".claude.json"
        secret_cc = "super-secret-cc-token-98765"
        secret_agy = "super-secret-agy-header-54321"
        cc_json.write_text(json.dumps({
            "numStartups": 42,
            "mcpServers": {
                "local-db": {
                    "type": "stdio",
                    "command": "python3",
                    "args": ["-m", "db_mcp"],
                    "env": {"DB_TOKEN": secret_cc},
                }
            },
        }), encoding="utf-8")

        # Build test config referencing isolated temp HOME and repo hooks/skills.
        conf = json.loads((ROOT / "agy" / "harness.json").read_text(encoding="utf-8"))
        conf["skills"]["plugin_skill_includes"] = {}
        conf_path = home / "harness.json"
        conf_path.write_text(json.dumps(conf), encoding="utf-8")

        # ------------------------------------------------------------------
        # 1. Pre-validation: malformed JSON or missing path aborts (exit 3) with ZERO writes.
        # ------------------------------------------------------------------
        settings_json.write_text("{malformed json", encoding="utf-8")
        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, check_code=3)
        assert not (home / ".gemini" / "config" / "rules").exists(), "malformed JSON must abort before writing rules"
        assert not (home / ".gemini" / "config" / "plugins" / "yw-harness").exists(), "malformed JSON must abort before plugin"
        # Restore valid settings.json.
        settings_json.write_text(json.dumps({
            "useG1Credits": True,
            "colorScheme": "dark",
            "permissions": {"ask": ["command(custom-ask)"]},
        }), encoding="utf-8")

        bad_conf = json.loads(json.dumps(conf))
        bad_conf["paths"]["english_only"] = str(home / "does-not-exist.py")
        bad_conf_path = home / "bad-harness.json"
        bad_conf_path.write_text(json.dumps(bad_conf), encoding="utf-8")
        run_sync(["--apply", "--scope", "global", "--config", str(bad_conf_path)], env, check_code=3)
        assert not (home / ".gemini" / "config" / "rules").exists(), "missing guard path must abort before writing"

        # ------------------------------------------------------------------
        # 2. Initial check -> apply -> idempotent re-check & re-apply (mtimes unchanged).
        # ------------------------------------------------------------------
        r_check1 = run_sync(["--check", "--scope", "global", "--config", str(conf_path), "--json"], env, check_code=1)
        assert secret_cc not in r_check1.stdout, "secret leaked in --check --json"

        r_apply1 = run_sync(["--apply", "--scope", "global", "--config", str(conf_path), "--json"], env, check_code=0)
        assert secret_cc not in r_apply1.stdout, "secret leaked in --apply --json"

        # Orca hooks.json untouched, custom skills & inherits preserved, disabled skill excluded.
        assert orca_hooks.read_text(encoding="utf-8") == orca_hooks_orig
        sk_doc = json.loads(skills_json.read_text(encoding="utf-8"))
        assert sk_doc["inherits"] == [{"path": "/team/shared/skills.json"}]
        by_path = {str(Path(e["path"]).resolve()): e for e in sk_doc["entries"]}
        assert str(user_skill_dir.resolve()) in by_path
        assert str((ROOT / "skills").resolve()) in by_path
        assert by_path[str(cc_skills.resolve())]["include_only"] == ["active-skill"]

        # Billing key preserved and MCP server synced cc -> agy.
        st_doc = json.loads(settings_json.read_text(encoding="utf-8"))
        assert st_doc["useG1Credits"] is True and st_doc["colorScheme"] == "dark"
        assert "command(custom-ask)" in st_doc["permissions"]["ask"]
        agy_mcp_doc = json.loads(agy_mcp.read_text(encoding="utf-8"))
        assert agy_mcp_doc["mcpServers"]["local-db"]["env"]["DB_TOKEN"] == secret_cc

        # Verify installed hooks.json records sys.executable (Python 3.11+ safe on macOS).
        installed_hooks = json.loads(
            (home / ".gemini" / "config" / "plugins" / "yw-harness" / "hooks.json").read_text(encoding="utf-8")
        )
        ss_cmd = installed_hooks["yw-guards"]["SessionStart"][0]["command"]
        assert sys.executable in ss_cmd, f"expected sys.executable in hooks.json command, got {ss_cmd!r}"
        for ev in ("PreInvocation", "PostInvocation"):
            ev_cmd = installed_hooks["yw-guards"][ev][0]["command"]
            assert sys.executable in ev_cmd, f"expected sys.executable in {ev} command, got {ev_cmd!r}"
        installed_paths = json.loads(
            (home / ".gemini" / "config" / "plugins" / "yw-harness" / "paths.json").read_text(encoding="utf-8")
        )
        assert installed_paths.get("antigravity_default_window") == 1000000

        # State file must contain ZERO raw secret values.
        state_file = home / ".gemini" / "yw-harness-state" / "sync-state.json"
        assert secret_cc not in state_file.read_text(encoding="utf-8"), "secret leaked into sync-state.json"

        # Second check is exit 0; second apply performs zero writes (mtimes stable).
        run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, check_code=0)
        rule01 = home / ".gemini" / "config" / "rules" / "yw-owner-01.md"
        mtimes_before = {
            p: p.stat().st_mtime_ns
            for p in (rule01, skills_json, settings_json, agy_mcp)
        }
        time.sleep(0.02)
        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, check_code=0)
        for p, old_mt in mtimes_before.items():
            assert p.stat().st_mtime_ns == old_mt, f"idempotent apply rewrote {p}"

        # ------------------------------------------------------------------
        # 3. Bidirectional fast-forward: agy -> cc (rules, custom rule, skills, MCP).
        # ------------------------------------------------------------------
        # Edit yw-owner-01.md on the agy side.
        r01_txt = rule01.read_text(encoding="utf-8")
        rule01.write_text(
            r01_txt.replace("- Keep commits small.", "- Keep commits small.\n- Added from agy."),
            encoding="utf-8",
        )
        # Add a custom rule on agy side.
        (home / ".gemini" / "config" / "rules" / "custom-note.md").write_text("# Note\nHello.\n", encoding="utf-8")
        # Add a new skill on agy side.
        agy_skill = home / ".gemini" / "config" / "skills" / "agy-skill"
        agy_skill.mkdir(parents=True)
        (agy_skill / "SKILL.md").write_text("---\nname: agy-skill\ndescription: From agy\n---\nBody.\n", encoding="utf-8")
        # Add a remote HTTP MCP server on agy side.
        agy_mcp_doc["mcpServers"]["remote-api"] = {
            "url": "https://example.test/mcp",
            "headers": {"Authorization": f"Bearer {secret_agy}"},
        }
        agy_mcp.write_text(json.dumps(agy_mcp_doc, indent=2) + "\n", encoding="utf-8")

        run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, check_code=1)
        r_ff = run_sync(["--apply", "--scope", "global", "--config", str(conf_path), "--json"], env, check_code=0)
        assert secret_agy not in r_ff.stdout and secret_agy not in state_file.read_text(encoding="utf-8")

        # Verify agy -> cc restored dropped Memory block AND reversed AskUserQuestion replacement!
        cc_after = cc_main.read_text(encoding="utf-8")
        assert "- Added from agy." in cc_after
        assert "- Memory: when I ask about my own notes, query claude-mem." in cc_after
        assert "  continued memory line." in cc_after
        assert "AskUserQuestion tool's checkbox format" in cc_after
        assert (home / ".claude" / "rules" / "custom-note.md").read_text(encoding="utf-8") == "# Note\nHello.\n"
        assert (cc_skills / "agy-skill").is_symlink() and (cc_skills / "agy-skill").resolve() == agy_skill.resolve()
        cc_doc_after = json.loads(cc_json.read_text(encoding="utf-8"))
        assert cc_doc_after["numStartups"] == 42, "non-MCP keys in ~/.claude.json must be preserved"
        assert cc_doc_after["mcpServers"]["remote-api"]["type"] == "http"
        assert cc_doc_after["mcpServers"]["remote-api"]["headers"]["Authorization"] == f"Bearer {secret_agy}"

        # Immediate --check after agy -> cc skill symlink must exit 0 (no double-registration).
        run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, check_code=0)
        sk_doc_after = json.loads(skills_json.read_text(encoding="utf-8"))
        by_path_after = {str(Path(e["path"]).resolve()): e for e in sk_doc_after["entries"]}
        assert "agy-skill" not in by_path_after[str(cc_skills.resolve())].get("include_only", [])

        # Regression (Finding 2): deleted dropped-block anchor must refuse agy -> cc with zero writes.
        plugin_hook = home / ".gemini" / "config" / "plugins" / "yw-harness" / "hook.py"
        cc_before_anchor = cc_main.read_text(encoding="utf-8")
        cc_mtime_before_anchor = cc_main.stat().st_mtime_ns
        r01_intact = rule01.read_text(encoding="utf-8")
        assert "<!-- yw-sync:dropped=0 -->" in r01_intact
        rule01.write_text(r01_intact.replace("<!-- yw-sync:dropped=0 -->\n", ""), encoding="utf-8")
        time.sleep(0.02)
        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, check_code=2)
        assert cc_main.read_text(encoding="utf-8") == cc_before_anchor
        assert cc_main.stat().st_mtime_ns == cc_mtime_before_anchor
        run_sync(["--apply", "--scope", "global", "--resolve", "prefer-agy", "--config", str(conf_path)], env, check_code=2)
        assert cc_main.read_text(encoding="utf-8") == cc_before_anchor
        assert cc_main.stat().st_mtime_ns == cc_mtime_before_anchor
        # Restore via prefer-cc.
        run_sync(["--apply", "--scope", "global", "--resolve", "prefer-cc", "--config", str(conf_path)], env, check_code=0)
        run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, check_code=0)

        # Regression (Finding 2): oversized (>24 KB) section in agy rule fails in Phase 1 (exit 3) with zero writes.
        cc_before_big = cc_main.read_text(encoding="utf-8")
        cc_mtime_before_big = cc_main.stat().st_mtime_ns
        r01_before_big = rule01.read_text(encoding="utf-8")
        rule01.write_text(
            r01_before_big.replace("- Keep commits small.", "- Keep commits small.\n- " + ("x" * 25000)),
            encoding="utf-8",
        )
        time.sleep(0.02)
        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, check_code=3)
        assert cc_main.read_text(encoding="utf-8") == cc_before_big, "oversized agy edit must not touch CLAUDE.md"
        assert cc_main.stat().st_mtime_ns == cc_mtime_before_big
        # Restore original agy rule and confirm clean sync.
        rule01.write_text(r01_before_big, encoding="utf-8")
        run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, check_code=0)

        # ------------------------------------------------------------------
        # 4. 3-way conflict refusal (exit 2, zero writes) and explicit --resolve.
        # ------------------------------------------------------------------
        cc_before_conflict = cc_main.read_text(encoding="utf-8") + "- CC conflicting edit.\n"
        cc_main.write_text(cc_before_conflict, encoding="utf-8")
        agy_before_conflict = rule01.read_text(encoding="utf-8").replace(
            "- Added from agy.", "- AGY conflicting edit."
        )
        rule01.write_text(agy_before_conflict, encoding="utf-8")

        # Conflict alone: --apply (default --resolve abort) must perform ZERO writes (including sync-state.json).
        state_before_conflict = state_file.read_text(encoding="utf-8")
        state_mtime_before = state_file.stat().st_mtime_ns
        time.sleep(0.02)
        run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, check_code=2)
        r_abort_only = run_sync(["--apply", "--scope", "global", "--config", str(conf_path), "--json"], env, check_code=2)
        assert json.loads(r_abort_only.stdout)["applied"] == []
        assert cc_main.read_text(encoding="utf-8") == cc_before_conflict, "conflict must not overwrite CC"
        assert rule01.read_text(encoding="utf-8") == agy_before_conflict, "conflict must not overwrite AGY"
        assert state_file.read_text(encoding="utf-8") == state_before_conflict
        assert state_file.stat().st_mtime_ns == state_mtime_before

        # Conflict WITH another drifted unit: --apply (default --resolve abort) must STILL write ZERO files.
        drifted_custom = home / ".gemini" / "config" / "rules" / "abort-check.md"
        drifted_custom.write_text("# Drifted\nMust not copy on abort.\n", encoding="utf-8")
        drifted_cc_target = home / ".claude" / "rules" / "abort-check.md"
        time.sleep(0.02)
        r_abort_mixed = run_sync(["--apply", "--scope", "global", "--config", str(conf_path), "--json"], env, check_code=2)
        assert json.loads(r_abort_mixed.stdout)["applied"] == []
        assert not drifted_cc_target.exists(), "--resolve abort must not write non-conflicting drifted units"
        assert state_file.read_text(encoding="utf-8") == state_before_conflict
        assert state_file.stat().st_mtime_ns == state_mtime_before

        # SessionStart must still warn while conflict remains unresolved after --resolve abort.
        ss_abort = run_hook(plugin_hook, "session-start", {"conversationId": "ss-abort", "cwd": str(home)}, env)
        joined_abort = "\n".join(s["systemMessage"]["systemMessage"] for s in (ss_abort or {}).get("injectSteps", []))
        assert "sync drift" in joined_abort.lower(), "SessionStart must warn on unresolved conflict after abort"
        drifted_custom.unlink()

        # Resolve with --resolve prefer-agy.
        run_sync(["--apply", "--scope", "global", "--resolve", "prefer-agy", "--config", str(conf_path)], env, check_code=0)
        assert "- AGY conflicting edit." in cc_main.read_text(encoding="utf-8")
        assert "- Memory: when I ask about my own notes" in cc_main.read_text(encoding="utf-8")
        assert list(home.glob("CLAUDE.md.bak-*")), "prefer-agy must back up CLAUDE.md"

        # Conflict again, resolve with --resolve prefer-cc.
        cc_main.write_text(cc_main.read_text(encoding="utf-8") + "- CC wins now.\n", encoding="utf-8")
        rule01.write_text(rule01.read_text(encoding="utf-8") + "\n- AGY loses now.\n", encoding="utf-8")
        run_sync(["--apply", "--scope", "global", "--resolve", "prefer-cc", "--config", str(conf_path)], env, check_code=0)
        assert "- CC wins now." in rule01.read_text(encoding="utf-8")
        assert list((home / ".gemini" / "config" / "rules").glob("yw-owner-01.md.bak-*"))

        # MCP per-server conflict isolation with --fast-forward-only.
        cc_d = json.loads(cc_json.read_text(encoding="utf-8"))
        agy_d = json.loads(agy_mcp.read_text(encoding="utf-8"))
        cc_d["mcpServers"]["local-db"]["args"] = ["-m", "db_cc"]
        agy_d["mcpServers"]["local-db"]["args"] = ["-m", "db_agy"]
        agy_d["mcpServers"]["isolated-srv"] = {"command": "echo", "args": ["ok"]}
        cc_json.write_text(json.dumps(cc_d, indent=2) + "\n", encoding="utf-8")
        agy_mcp.write_text(json.dumps(agy_d, indent=2) + "\n", encoding="utf-8")
        run_sync(["--apply", "--scope", "global", "--fast-forward-only", "--config", str(conf_path)], env, check_code=2)
        cc_d2 = json.loads(cc_json.read_text(encoding="utf-8"))
        assert cc_d2["mcpServers"]["local-db"]["args"] == ["-m", "db_cc"], "conflicting server must stay untouched"
        assert "isolated-srv" in cc_d2["mcpServers"], "non-conflicting server must still fast-forward"

        # SessionStart must STILL warn on unresolved MCP conflict after --fast-forward-only.
        ss_ff_conflict = run_hook(plugin_hook, "session-start", {"conversationId": "ss-ff", "cwd": str(home)}, env)
        joined_ff_conflict = "\n".join(
            s["systemMessage"]["systemMessage"] for s in (ss_ff_conflict or {}).get("injectSteps", [])
        )
        assert "sync drift" in joined_ff_conflict.lower(), "SessionStart must keep warning on unresolved --fast-forward-only conflict"

        # Resolve MCP conflict so global returns to clean in-sync state.
        run_sync(["--apply", "--scope", "global", "--resolve", "prefer-cc", "--config", str(conf_path)], env, check_code=0)
        run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, check_code=0)

        # Manual agy settings edit is preserved instead of silently clobbered.
        st_manual = json.loads(settings_json.read_text(encoding="utf-8"))
        st_manual["toolPermission"] = "ask"
        settings_json.write_text(json.dumps(st_manual, indent=2) + "\n", encoding="utf-8")
        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, check_code=0)
        assert json.loads(settings_json.read_text(encoding="utf-8"))["toolPermission"] == "ask"

        # Regression (#466): agy omits default-false keys such as allowNonWorkspaceAccess on save.
        st_false = json.loads(settings_json.read_text(encoding="utf-8"))
        st_false["allowNonWorkspaceAccess"] = False
        settings_json.write_text(json.dumps(st_false, indent=2) + "\n", encoding="utf-8")
        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, check_code=0)
        st_omitted = json.loads(settings_json.read_text(encoding="utf-8"))
        st_omitted.pop("allowNonWorkspaceAccess", None)
        settings_json.write_text(json.dumps(st_omitted, indent=2) + "\n", encoding="utf-8")
        r_omitted_chk = run_sync(["--check", "--scope", "global", "--config", str(conf_path), "--json"], env, check_code=0)
        omitted_units = {u["unit"]: u for u in json.loads(r_omitted_chk.stdout)["units"]}
        assert omitted_units["settings"]["status"] == "in_sync", omitted_units["settings"]

        # Explicit allowNonWorkspaceAccess: true is preserved on manual agy edit and conflicts without baseline.
        st_true = json.loads(settings_json.read_text(encoding="utf-8"))
        st_true["allowNonWorkspaceAccess"] = True
        settings_json.write_text(json.dumps(st_true, indent=2) + "\n", encoding="utf-8")
        r_true_chk = run_sync(["--check", "--scope", "global", "--config", str(conf_path), "--json"], env, check_code=0)
        true_units = {u["unit"]: u for u in json.loads(r_true_chk.stdout)["units"]}
        assert true_units["settings"]["status"] == "in_sync"
        assert "allowNonWorkspaceAccess" in true_units["settings"]["detail"]
        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, check_code=0)
        assert json.loads(settings_json.read_text(encoding="utf-8"))["allowNonWorkspaceAccess"] is True

        state_doc_466 = json.loads(state_file.read_text(encoding="utf-8"))
        state_doc_466["units"]["global:settings"]["keys"].pop("allowNonWorkspaceAccess", None)
        state_file.write_text(json.dumps(state_doc_466, indent=2) + "\n", encoding="utf-8")
        r_466_conflict = run_sync(["--check", "--scope", "global", "--config", str(conf_path), "--json"], env, check_code=2)
        conflict_units = {u["unit"]: u for u in json.loads(r_466_conflict.stdout)["units"]}
        assert conflict_units["settings"]["status"] == "conflict"
        assert "allowNonWorkspaceAccess" in conflict_units["settings"]["detail"]
        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, check_code=2)
        assert json.loads(settings_json.read_text(encoding="utf-8"))["allowNonWorkspaceAccess"] is True

        run_sync(["--apply", "--scope", "global", "--resolve", "prefer-cc", "--config", str(conf_path)], env, check_code=0)
        assert json.loads(settings_json.read_text(encoding="utf-8"))["allowNonWorkspaceAccess"] is False
        st_resaved = json.loads(settings_json.read_text(encoding="utf-8"))
        st_resaved.pop("allowNonWorkspaceAccess", None)
        settings_json.write_text(json.dumps(st_resaved, indent=2) + "\n", encoding="utf-8")
        run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, check_code=0)
        st_mtime_omitted = settings_json.stat().st_mtime_ns
        time.sleep(0.02)
        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, check_code=0)
        assert settings_json.stat().st_mtime_ns == st_mtime_omitted, "omitted default-false apply must not rewrite settings.json"
        assert "allowNonWorkspaceAccess" not in json.loads(settings_json.read_text(encoding="utf-8"))

        # Baseline cc=true, agy=true: toggling key off in agy (omitted) preserves toggle-off via ff_agy_to_cc.
        st_toggle_off = json.loads(settings_json.read_text(encoding="utf-8"))
        assert st_toggle_off.get("enableTerminalSandbox") is True
        st_toggle_off.pop("enableTerminalSandbox", None)
        settings_json.write_text(json.dumps(st_toggle_off, indent=2) + "\n", encoding="utf-8")
        r_off_chk = run_sync(["--check", "--scope", "global", "--config", str(conf_path), "--json"], env, check_code=0)
        off_units = {u["unit"]: u for u in json.loads(r_off_chk.stdout)["units"]}
        assert off_units["settings"]["status"] == "in_sync"
        assert "enableTerminalSandbox" in off_units["settings"]["detail"]
        st_mtime_off = settings_json.stat().st_mtime_ns
        time.sleep(0.02)
        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, check_code=0)
        assert settings_json.stat().st_mtime_ns == st_mtime_off, "omitted toggle-off apply must not overwrite settings.json"
        assert "enableTerminalSandbox" not in json.loads(settings_json.read_text(encoding="utf-8"))
        state_after_off = json.loads(state_file.read_text(encoding="utf-8"))
        assert state_after_off["units"]["global:settings"]["keys"]["enableTerminalSandbox"]["agy_hash"] != state_after_off["units"]["global:settings"]["keys"]["enableTerminalSandbox"]["cc_hash"]
        r_off_rechk = run_sync(["--check", "--scope", "global", "--config", str(conf_path), "--json"], env, check_code=0)
        off_rechk_units = {u["unit"]: u for u in json.loads(r_off_rechk.stdout)["units"]}
        assert off_rechk_units["settings"]["status"] == "in_sync"
        assert off_rechk_units["settings"]["detail"] == "in sync"

        # Two-sided divergence: baseline cc=false, agy=true; cc changes false->true while agy toggles true->omitted.
        st_base_true = json.loads(settings_json.read_text(encoding="utf-8"))
        st_base_true["allowNonWorkspaceAccess"] = True
        settings_json.write_text(json.dumps(st_base_true, indent=2) + "\n", encoding="utf-8")
        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, check_code=0)
        conf["settings"]["allowNonWorkspaceAccess"] = True
        conf_path.write_text(json.dumps(conf), encoding="utf-8")
        st_div_omitted = json.loads(settings_json.read_text(encoding="utf-8"))
        st_div_omitted.pop("allowNonWorkspaceAccess", None)
        settings_json.write_text(json.dumps(st_div_omitted, indent=2) + "\n", encoding="utf-8")
        st_mtime_div = settings_json.stat().st_mtime_ns
        st_text_div = settings_json.read_text(encoding="utf-8")
        time.sleep(0.02)
        r_div_chk = run_sync(["--check", "--scope", "global", "--config", str(conf_path), "--json"], env, check_code=2)
        div_units = {u["unit"]: u for u in json.loads(r_div_chk.stdout)["units"]}
        assert div_units["settings"]["status"] == "conflict"
        assert "allowNonWorkspaceAccess" in div_units["settings"]["detail"]
        r_div_apply = run_sync(["--apply", "--scope", "global", "--config", str(conf_path), "--json"], env, check_code=2)
        assert json.loads(r_div_apply.stdout)["applied"] == []
        assert settings_json.stat().st_mtime_ns == st_mtime_div
        assert settings_json.read_text(encoding="utf-8") == st_text_div
        assert "allowNonWorkspaceAccess" not in json.loads(settings_json.read_text(encoding="utf-8"))

        # Brand-new unbaselined True key on existing settings.json still drifts cc->agy and writes true.
        run_sync(["--apply", "--scope", "global", "--resolve", "prefer-agy", "--config", str(conf_path)], env, check_code=0)
        conf["settings"]["allowNonWorkspaceAccess"] = False
        conf["settings"]["newBoolFlag"] = True
        conf_path.write_text(json.dumps(conf), encoding="utf-8")
        r_new_chk = run_sync(["--check", "--scope", "global", "--config", str(conf_path), "--json"], env, check_code=1)
        new_units = {u["unit"]: u for u in json.loads(r_new_chk.stdout)["units"]}
        assert new_units["settings"]["status"] == "drift"
        assert new_units["settings"]["direction"] == "cc->agy"
        run_sync(["--apply", "--scope", "global", "--config", str(conf_path)], env, check_code=0)
        assert json.loads(settings_json.read_text(encoding="utf-8"))["newBoolFlag"] is True
        conf["settings"].pop("newBoolFlag", None)
        conf_path.write_text(json.dumps(conf), encoding="utf-8")
        run_sync(["--check", "--scope", "global", "--config", str(conf_path)], env, check_code=0)

        # ------------------------------------------------------------------
        # 5. SessionStart repo injection, freshness check, Claude bridge, dynamic repo hooks.
        # ------------------------------------------------------------------
        demo_repo = home / "repos" / "demo-app"
        demo_repo.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", "feat/test", str(demo_repo)], check=True)
        (demo_repo / "CLAUDE.md").write_text("# Demo Repo\nSENTINEL-CLAUDE-111\n", encoding="utf-8")
        (demo_repo / ".claude" / "rules").mkdir(parents=True)
        (demo_repo / ".claude" / "rules" / "r1.md").write_text("SENTINEL-RULE-222\n", encoding="utf-8")
        (demo_repo / ".claude" / "skills" / "demo-sk").mkdir(parents=True)
        (demo_repo / ".claude" / "skills" / "demo-sk" / "SKILL.md").write_text(
            "---\nname: demo-sk\ndescription: Demo repo skill\n---\nBody.\n", encoding="utf-8"
        )

        # Repo hooks in .claude/settings.json (PreToolUse, PostToolUse, Stop).
        post_marker = demo_repo / ".post-ran"
        (demo_repo / "repo_pre.py").write_text(
            "#!/usr/bin/env python3\nimport json, os, sys\n"
            "d = json.load(sys.stdin)\n"
            "assert os.environ.get('CLAUDE_PROJECT_DIR')\n"
            "if 'PII_LEAK' in d.get('tool_input', {}).get('command', ''):\n"
            "    sys.stderr.write('repo pii blocked')\n    sys.exit(2)\n",
            encoding="utf-8",
        )
        (demo_repo / "repo_post.py").write_text(
            "#!/usr/bin/env python3\nimport os, pathlib\n"
            "p = pathlib.Path(os.environ['CLAUDE_PROJECT_DIR']) / '.post-ran'\n"
            "p.write_text('ok')\n",
            encoding="utf-8",
        )
        (demo_repo / "repo_stop.py").write_text(
            "#!/usr/bin/env python3\nimport json, sys\n"
            "d = json.load(sys.stdin)\n"
            "if 'FORBIDDEN_REPO_WORD' in (d.get('last_assistant_message') or ''):\n"
            "    print(json.dumps({'decision': 'block', 'reason': 'repo stop hit'}))\n",
            encoding="utf-8",
        )
        (demo_repo / ".claude" / "settings.json").write_text(json.dumps({
            "hooks": {
                "PreToolUse": [{"matcher": "Bash", "hooks": [
                    {"type": "command", "command": f"{sys.executable} ${{CLAUDE_PROJECT_DIR}}/repo_pre.py"}
                ]}],
                "PostToolUse": [{"matcher": "Bash", "hooks": [
                    {"type": "command", "command": f"{sys.executable} ${{CLAUDE_PROJECT_DIR}}/repo_post.py"}
                ]}],
                "Stop": [{"hooks": [
                    {"type": "command", "command": f"{sys.executable} ${{CLAUDE_PROJECT_DIR}}/repo_stop.py"}
                ]}],
            }
        }), encoding="utf-8")

        # Agy SessionStart injects .claude/rules/r1.md and the unbridged .claude/skills
        # index, never CLAUDE.md. A repo with no AGENTS.md gets a warning.
        ss_out = run_hook(plugin_hook, "session-start", {"conversationId": "ss1", "cwd": str(demo_repo)}, env)
        joined = "\n".join(s["systemMessage"]["systemMessage"] for s in ss_out["injectSteps"])
        assert "SENTINEL-CLAUDE-111" not in joined, "CLAUDE.md must not be injected"
        assert f"WARNING: the repo at {demo_repo.resolve()} has no AGENTS.md" in joined, joined
        assert "cp CLAUDE.md AGENTS.md" in joined, joined
        assert "SENTINEL-RULE-222" in joined
        assert "demo-sk" in joined
        assert "sync drift" not in joined.lower()

        # AGENTS.md that holds only a path (a symlink checked out with
        # core.symlinks=false) warns too. A real copy is silent.
        agents_copy = demo_repo / "AGENTS.md"
        for cid, text, warns in (
            ("ss1-path", "CLAUDE.md", True),
            ("ss1-dir-path", "../shared/rules\n", True),
            ("ss1-copy", (demo_repo / "CLAUDE.md").read_text(encoding="utf-8"), False),
        ):
            agents_copy.write_text(text, encoding="utf-8")
            out = run_hook(plugin_hook, "session-start", {"conversationId": cid, "cwd": str(demo_repo)}, env)
            got = "\n".join(s["systemMessage"]["systemMessage"] for s in out["injectSteps"])
            assert ("holds only a file path" in got) is warns, (cid, got)
            assert ("WARNING" in got) is warns, (cid, got)
            assert "SENTINEL-CLAUDE-111" not in got, (cid, got)
        agents_copy.unlink()

        # A symlinked AGENTS.md warns, live or broken, and the fix removes the link
        # first: `cp` onto a link to CLAUDE.md fails.
        for cid, target in (("ss1-link", "CLAUDE.md"), ("ss1-dangling", "gone.md")):
            agents_copy.symlink_to(target)
            out = run_hook(plugin_hook, "session-start", {"conversationId": cid, "cwd": str(demo_repo)}, env)
            got = "\n".join(s["systemMessage"]["systemMessage"] for s in out["injectSteps"])
            assert "is a symlink" in got and "WARNING" in got, (cid, got)
            assert "rm AGENTS.md && cp CLAUDE.md AGENTS.md" in got, (cid, got)
            agents_copy.unlink()

        # Pointer CLAUDE.md (`@AGENTS.md`) is skipped on SessionStart.
        ptr_repo = home / "repos" / "ptr-app"
        ptr_repo.mkdir(parents=True)
        (ptr_repo / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        (ptr_repo / "AGENTS.md").write_text("# Agents\nPTR-SENTINEL\n", encoding="utf-8")
        ptr_out = run_hook(plugin_hook, "session-start", {"conversationId": "ss2", "cwd": str(ptr_repo)}, env)
        assert not (ptr_out or {}).get("injectSteps"), "@AGENTS.md pointer must not be re-injected"

        # Dynamic repo PreToolUse / PostToolUse / Stop dispatch.
        deny_res = run_hook(plugin_hook, "pre", {
            "conversationId": "p1", "cwd": str(demo_repo),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "echo PII_LEAK"}},
        }, env)
        assert deny_res["decision"] == "deny" and "repo pii blocked" in deny_res["reason"]
        assert run_hook(plugin_hook, "pre", {
            "conversationId": "p2", "cwd": str(demo_repo),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "echo safe"}},
        }, env) is None
        run_hook(plugin_hook, "post", {
            "conversationId": "p3", "cwd": str(demo_repo),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "echo safe"}},
        }, env)
        assert post_marker.is_file(), "repo PostToolUse hook must run with CLAUDE_PROJECT_DIR"
        tr_stop = home / "repo_stop.jsonl"
        tr_stop.write_text(
            json.dumps({"type": "USER_INPUT", "content": "hi"}) + "\n"
            + json.dumps({"type": "PLANNER_RESPONSE", "content": "FORBIDDEN_REPO_WORD"}) + "\n",
            encoding="utf-8",
        )
        stop_res = run_hook(plugin_hook, "stop", {
            "conversationId": "st1", "cwd": str(demo_repo),
            "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_stop),
        }, env)
        assert stop_res["decision"] == "continue" and "repo stop hit" in stop_res["reason"]

        # Malformed repo .claude/settings.json emits a warning to stderr instead of failing silently.
        bad_settings_repo = home / "repos" / "bad-settings"
        (bad_settings_repo / ".claude").mkdir(parents=True)
        (bad_settings_repo / ".claude" / "settings.json").write_text("{broken json", encoding="utf-8")
        _, bad_st_err = run_hook_raw(plugin_hook, "pre", {
            "conversationId": "bad-st", "cwd": str(bad_settings_repo),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "echo hi"}},
        }, env)
        assert "malformed" in bad_st_err.lower(), f"expected stderr warning on malformed settings.json, got {bad_st_err!r}"

        # Regression (Finding 4): handoff-freshness.py receives SessionStart event and forwards Stop advisory.
        hf_repo = home / "repos" / "hf-app"
        hf_repo.mkdir(parents=True)
        git_base = ["git", "-C", str(hf_repo)]
        git_commit = git_base + ["-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-q"]
        subprocess.run(["git", "init", "-q", "-b", "main", str(hf_repo)], check=True)
        (hf_repo / "docs").mkdir()
        (hf_repo / "docs" / "HANDOFF.md").write_text("# Old handoff without start here\n", encoding="utf-8")
        subprocess.run(git_base + ["add", "."], check=True)
        subprocess.run(git_commit + ["-m", "init"], check=True)
        subprocess.run(git_base + ["checkout", "-q", "-b", "feat/work"], check=True)
        (hf_repo / "app.py").write_text("print('hi')\n", encoding="utf-8")
        subprocess.run(git_base + ["add", "app.py"], check=True)
        subprocess.run(git_commit + ["-m", "add app"], check=True)

        hf_ss = run_hook(plugin_hook, "session-start", {"conversationId": "hf-sess-1", "cwd": str(hf_repo)}, env)
        hf_ss_text = "\n".join(s["systemMessage"]["systemMessage"] for s in (hf_ss or {}).get("injectSteps", []))
        assert "HANDOFF SHAPE" in hf_ss_text, f"SessionStart must emit HANDOFF SHAPE, got: {hf_ss_text!r}"
        assert "gh pr list" in hf_ss_text, "SessionStart must include migration check command"
        assert "HANDOFF NOTES" not in hf_ss_text, "SessionStart must not fall through to Stop HANDOFF NOTES"
        assert not (hf_repo / ".git" / "handoff-freshness-sent").exists(), "SessionStart must not burn send_once state"

        tr_clean = home / "hf_clean.jsonl"
        tr_clean.write_text(
            json.dumps({"type": "USER_INPUT", "content": "hi"}) + "\n"
            + json.dumps({"type": "PLANNER_RESPONSE", "content": "Done."}) + "\n",
            encoding="utf-8",
        )
        hf_stop_out, hf_stop_err = run_hook_raw(plugin_hook, "stop", {
            "conversationId": "hf-sess-1", "cwd": str(hf_repo),
            "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_clean),
        }, env)
        assert hf_stop_out == {"decision": ""}, "handoff-freshness warning must remain non-blocking on Stop"
        assert "HANDOFF NOTES" in hf_stop_err, f"Stop must forward handoff-freshness additionalContext to stderr, got: {hf_stop_err!r}"
        # Second Stop in the same session should not repeat once-per-session HANDOFF NOTES.
        _, hf_stop_err2 = run_hook_raw(plugin_hook, "stop", {
            "conversationId": "hf-sess-1", "cwd": str(hf_repo),
            "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_clean),
        }, env)
        assert "HANDOFF NOTES" not in hf_stop_err2, "send_once must suppress duplicate Stop warning"

        # Freshness drift warning on both agy SessionStart and Claude agy-repo-bridge.py.
        cc_main.write_text(cc_main.read_text(encoding="utf-8") + "- Drift line.\n", encoding="utf-8")
        ss_drift = run_hook(plugin_hook, "session-start", {"conversationId": "ss3", "cwd": str(demo_repo)}, env)
        joined_drift = "\n".join(s["systemMessage"]["systemMessage"] for s in ss_drift["injectSteps"])
        assert "sync drift" in joined_drift.lower()

        # Claude agy-repo-bridge.py injects AGENTS.md + detects drift.
        agy_only_repo = home / "repos" / "agy-only"
        agy_only_repo.mkdir(parents=True)
        (agy_only_repo / "AGENTS.md").write_text("# Agents\nAGY-BRIDGE-333\n", encoding="utf-8")
        br_done = subprocess.run(
            [sys.executable, str(BRIDGE_PY)],
            input=json.dumps({"source": "startup", "cwd": str(agy_only_repo)}),
            capture_output=True, text=True, check=True, env=env,
        )
        br_ctx = json.loads(br_done.stdout)["hookSpecificOutput"]["additionalContext"]
        assert "AGY-BRIDGE-333" in br_ctx and "sync drift" in br_ctx.lower()

        # auto_sync_fast_forward: true propagates 1-sided drift automatically on SessionStart.
        pjson = home / ".gemini" / "config" / "plugins" / "yw-harness" / "paths.json"
        pdoc = json.loads(pjson.read_text(encoding="utf-8"))
        pdoc["auto_sync_fast_forward"] = True
        pjson.write_text(json.dumps(pdoc, indent=2) + "\n", encoding="utf-8")
        ss_auto = run_hook(plugin_hook, "session-start", {"conversationId": "ss4", "cwd": str(demo_repo)}, env)
        joined_auto = "\n".join(s["systemMessage"]["systemMessage"] for s in ss_auto["injectSteps"])
        assert "synced global cc/agy drift automatically" in joined_auto.lower()
        assert "- Drift line." in rule01.read_text(encoding="utf-8")
        pdoc["auto_sync_fast_forward"] = False
        pjson.write_text(json.dumps(pdoc, indent=2) + "\n", encoding="utf-8")

        # Dynamic pii-env-guard.py inclusion when present in hooks dir.
        fake_hooks = home / "fake_hooks"
        fake_hooks.mkdir()
        for req in ("no-ai-attribution.py", "git-safety-guard.sh", "claude-md-guard.py"):
            os.symlink(ROOT / "hooks" / req, fake_hooks / req)
        (fake_hooks / "pii-env-guard.py").write_text(
            "#!/usr/bin/env python3\nimport json, sys\n"
            "d = json.load(sys.stdin)\n"
            "if 'HARDCODED_SECRET_ID' in json.dumps(d.get('tool_input') or {}):\n"
            "    sys.stderr.write('pii-env-guard blocked')\n    sys.exit(2)\n",
            encoding="utf-8",
        )
        env_pii = dict(env, AGY_HOOKS=str(fake_hooks))
        pii_w = run_hook(plugin_hook, "pre", {
            "conversationId": "pii1", "cwd": str(demo_repo),
            "toolCall": {"name": "write_file", "args": {"Path": "a.py", "Content": "x = 'HARDCODED_SECRET_ID'"}},
        }, env_pii)
        assert pii_w["decision"] == "deny" and "pii-env-guard blocked" in pii_w["reason"]
        pii_b = run_hook(plugin_hook, "pre", {
            "conversationId": "pii2", "cwd": str(demo_repo),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "echo HARDCODED_SECRET_ID"}},
        }, env_pii)
        assert pii_b["decision"] == "deny" and "pii-env-guard blocked" in pii_b["reason"]

        # ------------------------------------------------------------------
        # 6. Bots, Agents, and Repos scopes (isolated mock Orca fixtures).
        # ------------------------------------------------------------------
        bots_dir = home / ".orca" / "bots"
        bot_a = bots_dir / "bot-alpha"
        bot_b = bots_dir / "bot-beta"
        (bot_a / "skills" / "local-sk").mkdir(parents=True)
        (bot_a / "skills" / "local-sk" / "SKILL.md").write_text(
            "---\nname: local-sk\ndescription: Local bot skill\n---\nBody.\n", encoding="utf-8"
        )
        (bot_a / "skills" / "worker-start").mkdir(parents=True)
        (bot_a / "skills" / "worker-start" / "start.sh").write_text(
            "#!/usr/bin/env bash\norca worktree create --agent claude --model sonnet\n", encoding="utf-8"
        )
        (bot_a / ".claude" / "skills").mkdir(parents=True)
        os.symlink(bot_a / "skills" / "local-sk", bot_a / ".claude" / "skills" / "local-sk")
        (bot_a / ".agents" / "skills").mkdir(parents=True)
        os.symlink(bot_a / "skills" / "nonexistent", bot_a / ".agents" / "skills" / "local-sk")
        os.symlink(bot_a / "skills" / "truly-gone", bot_a / ".agents" / "skills" / "dead-link")
        (bot_a / "MEMORY.md").write_text("Use AskUserQuestion here.\n", encoding="utf-8")
        # Uncustomized legacy bot_hook.py (should be retired once global harness is active).
        (bot_a / ".agents" / "bot_hook.py").write_text(
            '"""Run bot-specific Claude Code guard hooks on Antigravity CLI (agy) events."""\n'
            "def main():\n    pass\n",
            encoding="utf-8",
        )
        (bot_a / ".agents" / "hooks.json").write_text(json.dumps({
            "legacy": {
                "PreToolUse": [{
                    "matcher": "*",
                    "hooks": [
                        {"command": "python3 ./bot_hook.py pre"},
                        {"command": "python3 ./sibling_guard.py pre"},
                    ],
                }],
                "Stop": [{"command": "python3 ./bot_hook.py stop"}],
            }
        }), encoding="utf-8")

        # Bot B has a UUID bot.json and a CUSTOMIZED bot_hook.py (must NEVER be retired or overwritten!).
        (bot_b / ".agents").mkdir(parents=True)
        (bot_b / "bot.json").write_text(json.dumps({"id": "uuid-bot-beta-999", "name": "Beta"}), encoding="utf-8")
        custom_bh = (
            '"""Run bot-specific Claude Code guard hooks on Antigravity CLI (agy) events."""\n'
            "def custom_guard():\n    return True\n"
            "def main():\n    custom_guard()\n"
        )
        (bot_b / ".agents" / "bot_hook.py").write_text(custom_bh, encoding="utf-8")

        # Repo with BOTH CLAUDE.md and AGENTS.md to test divergence detection + _archive repo.
        div_repo = home / "repos" / "div-app"
        div_repo.mkdir(parents=True)
        (div_repo / "CLAUDE.md").write_text("# Shared\nv1\n", encoding="utf-8")
        (div_repo / "AGENTS.md").write_text("# Shared\nv1\n", encoding="utf-8")
        (div_repo / ".claude" / "skills").mkdir(parents=True)
        os.symlink(div_repo / "missing-target", div_repo / ".claude" / "skills" / "broken-sk")
        arch_repo = home / "repos" / "_archive" / "old-app"
        arch_repo.mkdir(parents=True)

        env_scoped = dict(
            env,
            ORCA_BOTS_JSON=json.dumps({"result": {"bots": [
                {"id": "bot-alpha", "name": "Alpha", "agent": "antigravity"},
                {"id": "uuid-bot-beta-999", "name": "Beta", "agent": "antigravity"},
            ]}}),
            ORCA_AUTOMATIONS_JSON=json.dumps({"result": {"automations": [
                {"id": "a1", "name": "Daily", "agentId": "antigravity", "enabled": True, "bot": "bot-alpha"},
                {"id": "a2", "name": "Quota watchdog", "agentId": "antigravity", "enabled": True, "bot": {"botId": "bot-alpha", "runsIn": "chat"}},
            ]}}),
            ORCA_REPOS_JSON=json.dumps({"result": {"repos": [
                {"id": "r1", "displayName": "demo-app", "path": str(demo_repo)},
                {"id": "r2", "displayName": "div-app", "path": str(div_repo)},
                {"id": "r3", "displayName": "old-app", "path": str(arch_repo)},
            ]}}),
        )

        # Apply bots scope.
        run_sync(["--apply", "--scope", "bots", "--config", str(conf_path)], env_scoped, check_code=0)
        assert (bot_a / ".agents" / "rules" / "agy-notes.md").is_file()
        assert (bot_a / ".agents" / "skills" / "local-sk").resolve() == (bot_a / "skills" / "local-sk").resolve()
        assert not (bot_a / ".agents" / "bot_hook.py").exists(), "uncustomized bot_hook.py must be retired"
        assert list((bot_a / ".agents").glob("bot_hook.py.bak-*")), "retired bot_hook.py must be backed up"
        # Sibling handler sharing the same top-level hook set key must survive bot_hook.py retirement.
        bot_a_hooks = json.loads((bot_a / ".agents" / "hooks.json").read_text(encoding="utf-8"))
        assert "bot_hook.py" not in json.dumps(bot_a_hooks)
        assert "sibling_guard.py" in json.dumps(bot_a_hooks)
        assert "Stop" not in bot_a_hooks["legacy"], "event list emptied by bot_hook removal must be pruned"
        assert (bot_b / ".agents" / "bot_hook.py").read_text(encoding="utf-8") == custom_bh, "customized bot_hook.py must stay untouched"
        assert (bot_a / "MEMORY.md").read_text(encoding="utf-8") == "Use AskUserQuestion here.\n", "MEMORY.md must never be auto-edited"

        # Agents scope detects hardcoded --agent claude in bot-alpha start.sh and audits
        # automations against real tools/yw_models.py + tools/models.json.
        r_agents = run_sync(["--check", "--scope", "agents", "--config", str(conf_path), "--json"], env_scoped, check_code=1)
        agents_rep = json.loads(r_agents.stdout)
        agents_by_name = {u["unit"]: u for u in agents_rep["units"]}
        assert agents_by_name["yw-models"]["status"] == "in_sync"
        assert "loaded tools/yw_models.py" in agents_by_name["yw-models"]["detail"]
        assert agents_by_name["start-scripts"]["status"] == "drift"
        # Default preset in tools/models.json is claude, so the antigravity automation drifts.
        assert agents_by_name["automations"]["status"] == "drift"
        assert "Daily (antigravity != claude)" in agents_by_name["automations"]["detail"]
        assert "Quota watchdog" not in agents_by_name["automations"]["detail"]

        # Pinned Quota watchdog on claude drifts even under claude preset, while agy Quota watchdog stays clean.
        env_qw_claude = dict(
            env_scoped,
            ORCA_AUTOMATIONS_JSON=json.dumps({"result": {"automations": [
                {"id": "a1", "name": "Daily", "agentId": "claude", "enabled": True, "bot": "bot-alpha"},
                {"id": "a2", "name": "Quota watchdog", "agentId": "claude", "enabled": True, "bot": {"botId": "bot-alpha", "runsIn": "chat"}},
            ]}}),
        )
        r_qw_drift = run_sync(["--check", "--scope", "agents", "--config", str(conf_path), "--json"], env_qw_claude, check_code=1)
        qw_units = {u["unit"]: u for u in json.loads(r_qw_drift.stdout)["units"]}
        assert qw_units["automations"]["status"] == "drift"
        assert "Quota watchdog (claude != antigravity)" in qw_units["automations"]["detail"]
        env_qw_ok = dict(
            env_scoped,
            ORCA_AUTOMATIONS_JSON=json.dumps({"result": {"automations": [
                {"id": "a1", "name": "Daily", "agentId": "claude", "enabled": True, "bot": "bot-alpha"},
                {"id": "a2", "name": "Quota watchdog", "agentId": "antigravity", "enabled": True, "bot": {"botId": "bot-alpha", "runsIn": "chat"}},
            ]}}),
        )
        r_qw_ok = run_sync(["--check", "--scope", "agents", "--config", str(conf_path), "--json"], env_qw_ok, check_code=1)
        qw_ok_units = {u["unit"]: u for u in json.loads(r_qw_ok.stdout)["units"]}
        assert qw_ok_units["automations"]["status"] == "in_sync", qw_ok_units["automations"]

        # Switching temp HOME to the agy-week preset aligns the antigravity automation.
        yw_state = home / ".yw-models.json"
        yw_state.write_text(json.dumps({"preset": "agy-week"}), encoding="utf-8")
        r_agents_agy = run_sync(["--check", "--scope", "agents", "--config", str(conf_path), "--json"], env_scoped, check_code=1)
        agents_agy_by_name = {u["unit"]: u for u in json.loads(r_agents_agy.stdout)["units"]}
        assert agents_agy_by_name["automations"]["status"] == "in_sync", agents_agy_by_name["automations"]
        yw_state.unlink()

        # Regression: raw tools/models.json fallback (top-level roles is a list) must resolve
        # presets[default_preset] and plan_agents must never crash on a list-valued roles field.
        agy_dir = str(ROOT / "agy")
        if agy_dir not in sys.path:
            sys.path.insert(0, agy_dir)
        import sync_scopes
        raw_catalog = json.loads((ROOT / "tools" / "models.json").read_text(encoding="utf-8"))
        assert isinstance(raw_catalog["roles"], list), "tools/models.json top-level roles must stay covered as a list"
        fallback_preset = sync_scopes._active_preset_summary(object())
        assert isinstance(fallback_preset, dict) and isinstance(fallback_preset.get("roles"), dict)
        assert isinstance(fallback_preset["roles"].get("bot"), dict)
        # Also exercise plan_agents when _active_preset_summary returns a raw catalog dict directly.
        orig_summary = sync_scopes._active_preset_summary
        orig_auto = os.environ.get("ORCA_AUTOMATIONS_JSON")
        orig_bots = os.environ.get("ORCA_BOTS_JSON")
        try:
            sync_scopes._active_preset_summary = lambda _m: raw_catalog
            os.environ["ORCA_AUTOMATIONS_JSON"] = env_scoped["ORCA_AUTOMATIONS_JSON"]
            os.environ["ORCA_BOTS_JSON"] = env_scoped["ORCA_BOTS_JSON"]
            raw_plan = sync_scopes.plan_agents({}, {}, bots_list=[])
            raw_units = {u["unit"]: u for u in raw_plan["units"]}
            assert raw_units["automations"]["status"] == "drift"
            assert "Daily (antigravity != claude)" in raw_units["automations"]["detail"]
        finally:
            sync_scopes._active_preset_summary = orig_summary
            if orig_auto is None:
                os.environ.pop("ORCA_AUTOMATIONS_JSON", None)
            else:
                os.environ["ORCA_AUTOMATIONS_JSON"] = orig_auto
            if orig_bots is None:
                os.environ.pop("ORCA_BOTS_JSON", None)
            else:
                os.environ["ORCA_BOTS_JSON"] = orig_bots

        # Repos scope records baseline hashes, flags unbridged skill & broken symlink, and catches divergence.
        run_sync(["--apply", "--scope", "repos", "--config", str(conf_path)], env_scoped, check_code=0)
        (div_repo / "CLAUDE.md").write_text("# Shared\nv2 changed\n", encoding="utf-8")
        r_repos = run_sync(["--check", "--scope", "repos", "--config", str(conf_path), "--json"], env_scoped, check_code=1)
        repos_rep = json.loads(r_repos.stdout)
        units_by_name = {u["unit"]: u for u in repos_rep["units"]}
        assert "2 active repo(s), 1 archive/vendor" in units_by_name["coverage"]["detail"]
        assert "demo-app" in units_by_name["unbridged-skills"]["detail"]
        assert "div-app" in units_by_name["broken-symlinks"]["detail"]
        assert "div-app" in units_by_name["doc-divergence"]["detail"]
        # Verify demo_repo git status stayed completely clean (no untracked sync files written!).
        git_st = subprocess.run(
            ["git", "-C", str(demo_repo), "status", "--porcelain"],
            capture_output=True, text=True, check=True,
        ).stdout
        assert ".agents" not in git_st

    # ------------------------------------------------------------------
    # 7. core-bot profile: zero ~/.claude/ & ~/CLAUDE.md, --bot-home, --skills,
    #    --preset, ~/.handrail.toml, preservation, idempotency, Python 3.9 no tomllib.
    # ------------------------------------------------------------------
    with tempfile.TemporaryDirectory() as cb_str:
        cb_home = Path(cb_str)
        cb_env = dict(os.environ, HOME=str(cb_home))
        for k in ("ORCA_BOTS_JSON", "ORCA_REPOS_JSON", "ORCA_AUTOMATIONS_JSON"):
            cb_env.pop(k, None)

        # Pre-existing ~/.gemini/antigravity-cli/settings.json with billing + Vertex AI keys.
        cb_settings = cb_home / ".gemini" / "antigravity-cli" / "settings.json"
        cb_settings.parent.mkdir(parents=True)
        cb_settings_orig = {
            "useG1Credits": True,
            "vertexAi": {"project": "sample-proj", "location": "us-central1"},
            "gcpAuth": {"account": "bot@example.test"},
            "model": "Gemini 4 Neon (High)",
        }
        cb_settings.write_text(json.dumps(cb_settings_orig, indent=2) + "\n", encoding="utf-8")

        # Pre-existing ~/.gemini/config/skills.json with user entry and inherits.
        cb_user_skills = cb_home / "custom-skills"
        (cb_user_skills / "my-tool").mkdir(parents=True)
        (cb_user_skills / "my-tool" / "SKILL.md").write_text(
            "---\nname: my-tool\ndescription: Custom user skill\n---\nBody.\n", encoding="utf-8"
        )
        cb_skills_json = cb_home / ".gemini" / "config" / "skills.json"
        cb_skills_json.parent.mkdir(parents=True, exist_ok=True)
        cb_skills_json.write_text(json.dumps({
            "inherits": [{"path": "/shared/team/skills.json"}],
            "entries": [{"path": str(cb_user_skills)}],
        }, indent=2) + "\n", encoding="utf-8")

        # Pre-existing ~/.handrail.toml with user section, comment, and coding hook enabled.
        cb_handrail = cb_home / ".handrail.toml"
        cb_handrail_orig = (
            "# Owner policy\n"
            'policy_doc = "POLICY.md"\n\n'
            "[rules]\n"
            "negation = false\n"
            "require_review = true # old setting\n\n"
            "[context_handoff]\n"
            "first_percent = 25\n"
        )
        cb_handrail.write_text(cb_handrail_orig, encoding="utf-8")

        # Isolated bot home outside ~/.orca/bots/ with SOUL.md, MEMORY.md, custom memory, and docs.
        bot_home = cb_home / "workspaces" / "demo-bot"
        (bot_home / "memory").mkdir(parents=True)
        (bot_home / "docs").mkdir(parents=True)
        soul_orig = "# Demo Bot\nKeep this soul intact.\n"
        mem_orig = "# Memory\nKeep this memory intact.\n"
        custom_mem_orig = "User memory note.\n"
        doc_orig = "Workspace document content.\n"
        (bot_home / "SOUL.md").write_text(soul_orig, encoding="utf-8")
        (bot_home / "MEMORY.md").write_text(mem_orig, encoding="utf-8")
        (bot_home / "memory" / "custom-note.md").write_text(custom_mem_orig, encoding="utf-8")
        (bot_home / "docs" / "notes.md").write_text(doc_orig, encoding="utf-8")

        cb_conf = json.loads((ROOT / "agy" / "harness.json").read_text(encoding="utf-8"))
        cb_conf["skills"]["plugin_skill_includes"] = {}
        cb_conf_path = cb_home / "harness.json"
        cb_conf_path.write_text(json.dumps(cb_conf), encoding="utf-8")

        # Dry-run & check detect drift with zero writes and no ~/.claude/ created.
        r_cb_dry = run_sync(
            ["--dry-run", "--profile", "core-bot", "--bot-home", str(bot_home), "--config", str(cb_conf_path), "--json"],
            cb_env, check_code=1,
        )
        assert json.loads(r_cb_dry.stdout)["applied"] == []
        assert not (cb_home / ".claude").exists()
        assert not (cb_home / ".yw-models.json").exists()
        assert cb_handrail.read_text(encoding="utf-8") == cb_handrail_orig
        assert json.loads(cb_settings.read_text(encoding="utf-8")) == cb_settings_orig

        run_sync(
            ["--check", "--profile", "core-bot", "--bot-home", str(bot_home), "--config", str(cb_conf_path)],
            cb_env, check_code=1,
        )

        # Apply core-bot profile (zero ~/.claude/ and zero ~/CLAUDE.md).
        r_cb_apply = run_sync(
            ["--apply", "--profile", "core-bot", "--bot-home", str(bot_home), "--config", str(cb_conf_path), "--json"],
            cb_env, check_code=0,
        )
        cb_rep = json.loads(r_cb_apply.stdout)
        assert cb_rep["profile"] == "core-bot"
        assert not (cb_home / ".claude").exists(), "core-bot must never create ~/.claude/"
        assert not (cb_home / ".claude.json").exists(), "core-bot must never create ~/.claude.json"
        assert not (cb_home / "CLAUDE.md").exists(), "core-bot must never create ~/CLAUDE.md"
        assert not (bot_home / ".claude").exists(), "core-bot must never create <bot-home>/.claude/"

        # Verify agy-3tier preset and settings.json sync + preservation + daily backups.
        assert json.loads((cb_home / ".yw-models.json").read_text(encoding="utf-8"))["preset"] == "agy-3tier"
        cb_st_after = json.loads(cb_settings.read_text(encoding="utf-8"))
        assert cb_st_after["model"] == "Gemini 4 Hydrogen (High)"
        assert cb_st_after["useG1Credits"] is True
        assert cb_st_after["vertexAi"] == {"project": "sample-proj", "location": "us-central1"}
        assert cb_st_after["gcpAuth"] == {"account": "bot@example.test"}
        assert list(cb_settings.parent.glob("settings.json.bak-*")), "settings.json must be backed up"

        # Verify skills.json starter selection and user entry preservation.
        cb_sk_after = json.loads(cb_skills_json.read_text(encoding="utf-8"))
        assert cb_sk_after["inherits"] == [{"path": "/shared/team/skills.json"}]
        cb_by_path = {str(Path(e["path"]).resolve()): e for e in cb_sk_after["entries"]}
        assert str(cb_user_skills.resolve()) in cb_by_path
        repo_sk_entry = cb_by_path[str((ROOT / "skills").resolve())]
        for expected_sk in ("orca-bot", "eli5", "need-me", "handoff", "grill"):
            if (ROOT / "skills" / expected_sk / "SKILL.md").is_file():
                assert expected_sk in repo_sk_entry["include_only"]
                assert (bot_home / ".agents" / "skills" / expected_sk).resolve() == (ROOT / "skills" / expected_sk).resolve()

        # Verify paths.json disables english_only, ste_guard, and default_negation.
        cb_paths = json.loads(
            (cb_home / ".gemini" / "config" / "plugins" / "yw-harness" / "paths.json").read_text(encoding="utf-8")
        )
        assert cb_paths["english_only"] is None
        assert cb_paths["default_negation"] is False
        assert cb_paths["enable_ste_guard"] is False

        # Verify ~/.handrail.toml core-bot switches + preserved sections + backup.
        hr_after = cb_handrail.read_text(encoding="utf-8")
        assert list(cb_home.glob(".handrail.toml.bak-*")), "~/.handrail.toml must be backed up"
        assert 'policy_doc = "POLICY.md"' in hr_after
        assert "negation = false" in hr_after
        assert "[context_handoff]\nfirst_percent = 25" in hr_after
        for active_key in (
            "no_email_send",
            "pii_env_guard",
            "model_rule",
            "context_handoff",
            "bot_handover",
            "bot_delegation_guard",
            "branch_name_guard", "light_mode_only",
        ):
            assert f"{active_key} = true" in hr_after, f"{active_key} must be enabled in ~/.handrail.toml"
        for off_key in (
            "em_dash",
            "negation",
            "git_safety",
            "require_review",
            "ai_attribution",
            "zsh_traps",
            "issue_first_guard",
            "handoff_freshness",
            "handoff_shape",
            "ste_guard",
            "english_only",
            "slack_language", "module_size",
        ):
            assert f"{off_key} = false" in hr_after, f"{off_key} must be disabled in ~/.handrail.toml"
        assert "require_code_review" not in hr_after

        # Verify SOUL.md, MEMORY.md, custom memory, and docs untouched; starter memory seeded.
        assert (bot_home / "SOUL.md").read_text(encoding="utf-8") == soul_orig
        assert (bot_home / "MEMORY.md").read_text(encoding="utf-8") == mem_orig
        assert (bot_home / "memory" / "custom-note.md").read_text(encoding="utf-8") == custom_mem_orig
        assert (bot_home / "docs" / "notes.md").read_text(encoding="utf-8") == doc_orig
        assert (bot_home / ".agents" / "rules" / "agy-notes.md").is_file()
        assert (bot_home / "memory" / "feedback-delegate-fixes.md").is_file()

        # Clean re-check exits 0 and idempotent re-apply performs zero writes.
        run_sync(
            ["--check", "--profile", "core-bot", "--bot-home", str(bot_home), "--config", str(cb_conf_path)],
            cb_env, check_code=0,
        )
        cb_watched = (cb_settings, cb_skills_json, cb_handrail, cb_home / ".yw-models.json", bot_home / ".agents" / "rules" / "agy-notes.md")
        cb_mtimes = {p: p.stat().st_mtime_ns for p in cb_watched}
        time.sleep(0.02)
        run_sync(
            ["--apply", "--profile", "core-bot", "--bot-home", str(bot_home), "--config", str(cb_conf_path)],
            cb_env, check_code=0,
        )
        for p, old_mt in cb_mtimes.items():
            assert p.stat().st_mtime_ns == old_mt, f"idempotent core-bot apply rewrote {p}"

        # --skills override (including absent skill) and --preset override + --bot <name>.
        named_bot = cb_home / ".orca" / "bots" / "demo-named-bot"
        named_bot.mkdir(parents=True)
        (named_bot / "SOUL.md").write_text("# Named Bot\n", encoding="utf-8")
        run_sync(
            [
                "--apply", "--profile", "core-bot", "--preset", "agy-week",
                "--skills", "orca-bot,missing-skill-xyz", "--bot", "demo-named-bot",
                "--config", str(cb_conf_path),
            ],
            cb_env, check_code=0,
        )
        assert json.loads((cb_home / ".yw-models.json").read_text(encoding="utf-8"))["preset"] == "agy-week"
        assert json.loads(cb_settings.read_text(encoding="utf-8"))["model"] == "Gemini 4 Neon (High)"
        nb_skills = {p.name for p in (named_bot / ".agents" / "skills").iterdir()}
        assert nb_skills == {"orca-bot"}, nb_skills
        assert (named_bot / "SOUL.md").read_text(encoding="utf-8") == "# Named Bot\n"

        # Python 3.9 compatibility simulation: run sync.py with tomllib blocked from import.
        no_toml_script = (
            "import builtins, runpy, sys\n"
            "_orig_import = builtins.__import__\n"
            "def _block_tomllib(name, *args, **kwargs):\n"
            "    if name == 'tomllib':\n"
            "        raise ImportError('simulated Python 3.9 without tomllib')\n"
            "    return _orig_import(name, *args, **kwargs)\n"
            "builtins.__import__ = _block_tomllib\n"
            "sys.argv = [sys.argv[1]] + sys.argv[2:]\n"
            "runpy.run_path(sys.argv[0], run_name='__main__')\n"
        )
        r_notoml_chk = subprocess.run(
            [
                sys.executable, "-c", no_toml_script, str(SYNC_PY),
                "--check", "--profile", "core-bot", "--preset", "agy-week",
                "--skills", "orca-bot,missing-skill-xyz", "--bot", "demo-named-bot",
                "--config", str(cb_conf_path),
            ],
            capture_output=True, text=True, env=cb_env,
        )
        assert r_notoml_chk.returncode == 0, f"no-tomllib check failed: {r_notoml_chk.stdout}\n{r_notoml_chk.stderr}"

        # Edit ~/.handrail.toml without a handrail baseline and test --apply without tomllib.
        cb_state_file = cb_home / ".gemini" / "yw-harness-state" / "sync-state.json"
        cb_state_doc = json.loads(cb_state_file.read_text(encoding="utf-8"))
        cb_state_doc.get("units", {}).pop("global:handrail", None)
        cb_state_file.write_text(json.dumps(cb_state_doc, indent=2) + "\n", encoding="utf-8")
        cb_handrail.write_text("[rules]\nrequire_review = true\n", encoding="utf-8")
        r_notoml_app = subprocess.run(
            [
                sys.executable, "-c", no_toml_script, str(SYNC_PY),
                "--apply", "--profile", "core-bot", "--preset", "agy-3tier",
                "--bot", "demo-named-bot",
                "--config", str(cb_conf_path),
            ],
            capture_output=True, text=True, env=cb_env,
        )
        assert r_notoml_app.returncode == 0, f"no-tomllib apply failed: {r_notoml_app.stdout}\n{r_notoml_app.stderr}"
        assert "require_review = false" in cb_handrail.read_text(encoding="utf-8")

        # Malformed TOML without tomllib aborts in Phase 1 (exit 3) with zero writes.
        cb_handrail.write_text("[rules\nbroken = \n", encoding="utf-8")
        r_notoml_bad = subprocess.run(
            [
                sys.executable, "-c", no_toml_script, str(SYNC_PY),
                "--apply", "--profile", "core-bot", "--config", str(cb_conf_path),
            ],
            capture_output=True, text=True, env=cb_env,
        )
        assert r_notoml_bad.returncode == 3, f"malformed TOML without tomllib must exit 3, got {r_notoml_bad.returncode}"

        # Regression: multi-line arrays, triple-quoted strings, and [[items]] after [rules]
        # parse without error under Python 3.9 fallback and _merge_handrail_toml keeps [[items]] intact.
        complex_toml = (
            "[rules]\n"
            "negation = false\n\n"
            "[[items]]\n"
            "name = \"a\"\n"
            "require_review = true\n\n"
            "[pii_env_guard]\n"
            "allow_patterns = [\n"
            "  \"foo\",\n"
            "  \"bar\",\n"
            "]\n\n"
            "[notes]\n"
            "body = \"\"\"\n"
            "hello\n"
            "[rules]\n"
            "require_review = true\n"
            "\"\"\"\n"
            "raw = '''\n"
            "literal \\n text\n"
            "'''\n"
        )
        cb_state_doc = json.loads(cb_state_file.read_text(encoding="utf-8"))
        cb_state_doc.get("units", {}).pop("global:handrail", None)
        cb_state_file.write_text(json.dumps(cb_state_doc, indent=2) + "\n", encoding="utf-8")
        cb_handrail.write_text(complex_toml, encoding="utf-8")
        r_complex = subprocess.run(
            [
                sys.executable, "-c", no_toml_script, str(SYNC_PY),
                "--apply", "--profile", "core-bot", "--bot", "demo-named-bot",
                "--config", str(cb_conf_path),
            ],
            capture_output=True, text=True, env=cb_env,
        )
        assert r_complex.returncode == 0, f"complex TOML apply failed: {r_complex.stdout}\n{r_complex.stderr}"
        merged_complex = cb_handrail.read_text(encoding="utf-8")
        rules_part, items_part = merged_complex.split("[[items]]", 1)
        assert "require_review = false" in rules_part
        assert "name = \"a\"\nrequire_review = true" in items_part
        assert "model_rule = true" not in items_part
        assert "allow_patterns = [\n  \"foo\",\n  \"bar\",\n]" in merged_complex
        assert 'body = """\nhello\n[rules]\nrequire_review = true\n"""' in merged_complex
        assert "raw = '''\nliteral \\n text\n'''" in merged_complex

        # Verify shared _parse_handrail_rules matches tomllib on Python 3.11+ too.
        import sync_global
        parsed_rules = sync_global._parse_handrail_rules(complex_toml, cb_handrail)
        assert parsed_rules == {"negation": False}, parsed_rules

        # --preset agy-claude sets preset and syncs settings.json to Claude Opus 5.5 (High).
        run_sync(
            [
                "--apply", "--profile", "core-bot", "--preset", "agy-claude",
                "--bot", "demo-named-bot", "--config", str(cb_conf_path),
            ],
            cb_env, check_code=0,
        )
        assert json.loads((cb_home / ".yw-models.json").read_text(encoding="utf-8"))["preset"] == "agy-claude"
        assert json.loads(cb_settings.read_text(encoding="utf-8"))["model"] == "Claude Opus 5.5 (High)"
        run_sync(
            [
                "--check", "--profile", "core-bot", "--preset", "agy-claude",
                "--bot", "demo-named-bot", "--config", str(cb_conf_path),
            ],
            cb_env, check_code=0,
        )

    # ------------------------------------------------------------------
    # 8. --skills validation: reject empty, '.', '..', or path separators (exit 3, zero writes).
    # ------------------------------------------------------------------
    with tempfile.TemporaryDirectory() as sk_str:
        sk_home = Path(sk_str)
        sk_env = dict(os.environ, HOME=str(sk_home))
        for k in ("ORCA_BOTS_JSON", "ORCA_REPOS_JSON", "ORCA_AUTOMATIONS_JSON"):
            sk_env.pop(k, None)
        sk_bot = sk_home / "bot"
        sk_bot.mkdir(parents=True)
        sk_conf = json.loads((ROOT / "agy" / "harness.json").read_text(encoding="utf-8"))
        sk_conf["skills"]["plugin_skill_includes"] = {}
        sk_conf_path = sk_home / "harness.json"
        sk_conf_path.write_text(json.dumps(sk_conf), encoding="utf-8")

        def _tree_snapshot(root):
            # Exclude macOS /usr/bin/python3 stdlib bytecode cache under ~/Library/Caches/com.apple.python.
            return sorted(
                (str(p.relative_to(root)), p.is_dir(), p.stat().st_mtime_ns)
                for p in root.rglob("*")
                if p.relative_to(root).parts[0] != "Library"
            )

        snap_before = _tree_snapshot(sk_home)
        for bad_skills in ("../escape", "a/b", "a\\b", ".", "..", "", "orca-bot,"):
            for mode_flag in ("--check", "--apply"):
                r_bad_sk = run_sync(
                    [
                        mode_flag, "--profile", "core-bot",
                        "--bot-home", str(sk_bot),
                        "--skills", bad_skills,
                        "--config", str(sk_conf_path),
                    ],
                    sk_env, check_code=3,
                )
                assert "invalid skill name" in r_bad_sk.stderr, (
                    f"expected invalid skill name error for {bad_skills!r}, got: {r_bad_sk.stderr!r}"
                )
        r_bad_json = run_sync(
            [
                "--check", "--profile", "core-bot",
                "--skills", "../escape",
                "--config", str(sk_conf_path),
                "--json",
            ],
            sk_env, check_code=3,
        )
        assert json.loads(r_bad_json.stdout)["exit_code"] == 3
        assert _tree_snapshot(sk_home) == snap_before, "invalid --skills must make zero filesystem writes"

        import sync_state
        for bad_item in ("../escape", "a/b", "a\\b", ".", "..", "", "a\x00b"):
            for fn_name, fn in (
                ("validate_safe_name", lambda s=bad_item: sync_state.validate_safe_name(s, kind="skill")),
                ("plan_bots", lambda s=bad_item: sync_scopes.plan_bots(sk_conf, {}, selected_skills=[s])),
                ("_discover_managed_skills", lambda s=bad_item: sync_global._discover_managed_skills(
                    sk_conf, None, None, selected_skills=[s]
                )),
            ):
                raised = False
                try:
                    fn()
                except sync_state.ValidationError:
                    raised = True
                assert raised, f"{fn_name} did not raise ValidationError for {bad_item!r}"

        # POSIX execve forbids NUL bytes in argv; verify sync.run rejects embedded NUL directly.
        for mode_flag in ("--check", "--apply"):
            r_nul = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import sys; sys.path.insert(0, sys.argv[1]); import sync; "
                        "sys.exit(sync.run([sys.argv[2], '--profile', 'core-bot', "
                        "'--bot-home', sys.argv[3], '--skills', 'a\\x00b', '--config', sys.argv[4]]))"
                    ),
                    str(ROOT / "agy"),
                    mode_flag,
                    str(sk_bot),
                    str(sk_conf_path),
                ],
                capture_output=True, text=True, env=sk_env,
            )
            assert r_nul.returncode == 3, (
                f"sync.run {mode_flag} expected exit 3 for NUL skill name, got {r_nul.returncode}: {r_nul.stderr!r}"
            )
            assert "invalid skill name" in r_nul.stderr, (
                f"expected invalid skill name error for NUL skill name, got: {r_nul.stderr!r}"
            )
        assert _tree_snapshot(sk_home) == snap_before, "direct invalid --skills checks must make zero filesystem writes"

    print("agy sync self-test passed")


if __name__ == "__main__":
    main()
