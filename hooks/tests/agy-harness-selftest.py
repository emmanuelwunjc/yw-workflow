#!/usr/bin/env python3
"""Self-test for agy/: hook adapter, rules generator, and installer wrapper."""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STARTED = time.monotonic()
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "agy"))
sys.path.insert(0, str(ROOT / "hooks"))
import handrail_config  # noqa: E402
import install  # noqa: E402
import rules  # noqa: E402
from bot_handover_testkit import NEW_CHAT_MATCH_CASES, NEW_CHAT_NOMATCH_CASES  # noqa: E402

with tempfile.TemporaryDirectory() as tmp_str:
    tmp = Path(tmp_str)
    repo = tmp / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    # Stands in for ~/.claude/hooks/english-only.py (exit-0 JSON deny, diffs Edit old vs new).
    fake = tmp / "english.py"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "d = json.load(sys.stdin)\n"
        "t = d.get('tool_name', '')\n"
        "inp = d.get('tool_input') or {}\n"
        "bad = False\n"
        "if t == 'Bash':\n"
        "    bad = 'NOTENGLISH' in (inp.get('command') or '')\n"
        "elif t == 'Write':\n"
        "    bad = 'NOTENGLISH' in (inp.get('content') or '')\n"
        "elif t == 'Edit':\n"
        "    old_c = (inp.get('old_string') or '').count('NOTENGLISH')\n"
        "    new_c = (inp.get('new_string') or '').count('NOTENGLISH')\n"
        "    bad = new_c > old_c\n"
        "elif t == 'NotebookEdit':\n"
        "    bad = 'NOTENGLISH' in (inp.get('new_source') or '')\n"
        "if bad:\n"
        "    print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse',\n"
        "          'permissionDecision': 'deny', 'permissionDecisionReason': 'NOTENGLISH'}}))\n",
        encoding="utf-8",
    )
    fake.chmod(0o644)  # the real one has no execute bit

    # Prepare temp skill dirs so install-time validation passes in isolated temp HOME.
    custom_skill_dir = tmp / "custom_skills"
    (custom_skill_dir / "s1").mkdir(parents=True)
    (custom_skill_dir / "s1" / "SKILL.md").write_text(
        "---\nname: s1\ndescription: Custom skill\n---\nBody.\n", encoding="utf-8"
    )
    skills_file = tmp / "skills.json"
    skills_file.write_text(json.dumps({
        "inherits": [{"path": "/custom/inherited/skills.json"}],
        "entries": [{"path": str(custom_skill_dir)}],
    }), encoding="utf-8")

    conf = json.loads((ROOT / "agy" / "harness.json").read_text(encoding="utf-8"))
    source = tmp / "rules.md"
    source.write_text(
        "# A\n"
        "- Memory: when I ask about my own notes, x\n  more x\n"
        "- Use AskUserQuestion tool's checkbox format here.\n"
        "- keep me\n"
        "```bash\n# column-zero heading comment inside fence\necho hi\n```\n"
        "## B\n" + "b" * 200 + "\n",
        encoding="utf-8",
    )
    rules_dir = tmp / "rules"
    rules_dir.mkdir()

    conf.update(
        plugin_dir=str(tmp / "plugin"),
        skills_file=str(skills_file),
        settings_file=str(tmp / "settings.json"),
        paths={
            "hooks": str(ROOT / "hooks"),
            "claude_hooks_dir": str(tmp / "no_claude_hooks"),
            "english_only": str(fake),
            "state": str(tmp / "state"),
            "sync_script": str(ROOT / "agy" / "sync.py"),
        },
        mcp={"claude_file": str(tmp / "claude.json"), "agy_file": str(tmp / "mcp.json")},
    )
    conf["rules"].update(
        sources=[str(source)],
        rules_dir=str(rules_dir),
        claude_rules_dir=str(tmp / "claude_rules"),
        max_bytes=1600,
    )
    conf["skills"].update(
        auto_discover_repo=str(ROOT / "skills"),
        auto_discover_claude=str(tmp / "claude_skills"),
        claude_settings=str(tmp / "claude_settings.json"),
        claude_installed_plugins=str(tmp / "installed_plugins.json"),
        agy_skills_dirs=[],
        plugin_skill_includes={},
        entries=[],
    )
    (tmp / "settings.json").write_text(
        '{"colorScheme": "dark", "useG1Credits": false, "permissions": {"ask": ["command(x)"]}}',
        encoding="utf-8",
    )
    (tmp / "conf.json").write_text(json.dumps(conf), encoding="utf-8")
    install.main(tmp / "conf.json")

    # 1. Rules checks: drop, replace, stale unlink, fence-aware split, UTF-8 byte split, idempotency.
    rule_files = sorted(rules_dir.glob("yw-owner-*.md"))
    assert rule_files, "expected generated rule files"
    text = "".join(p.read_text(encoding="utf-8") for p in rule_files)
    assert "keep me" in text and "more x" not in text
    assert "ask_question tool's multiple choice format" in text
    assert "AskUserQuestion tool's checkbox format" not in text

    # Stale yw-owner-99.md unlink + idempotent rules.write() preserving unchanged mtimes.
    stale_rule = rules_dir / "yw-owner-99.md"
    stale_rule.write_text("stale\n", encoding="utf-8")
    first_mtime = rule_files[0].stat().st_mtime_ns
    time.sleep(0.02)
    rules.write(conf)
    assert not stale_rule.exists(), "stale yw-owner-99.md must be unlinked"
    assert rule_files[0].stat().st_mtime_ns == first_mtime, "idempotent write must keep mtime"

    # Fence-aware split: column-0 `# comment` inside fence must NOT split into unbalanced fences.
    fenced_sample = "# Heading\n```bash\n# comment\necho 1\n```\n"
    fenced_pieces = rules.split(fenced_sample, 200)
    assert len(fenced_pieces) == 1 and fenced_pieces[0].count("```") == 2

    # UTF-8 byte length (not char length) in split().
    mb_a = "# a\n" + ("\u00e9" * 12) + "\n"  # 4 + 24 + 1 = 29 UTF-8 bytes, 17 chars
    mb_b = "# b\n" + ("\u00e9" * 12) + "\n"  # 29 UTF-8 bytes
    mb_pieces = rules.split(mb_a + mb_b, 40)
    assert len(mb_pieces) == 2 and all(len(p.encode("utf-8")) <= 40 for p in mb_pieces)
    pieces = rules.split("# a\n" + "x" * 30 + "\n# b\n" + "y" * 30 + "\n", 50)
    assert len(pieces) == 2 and all(len(p.encode("utf-8")) <= 50 for p in pieces)

    # Unmatched drop must raise SystemExit.
    bad_conf = json.loads(json.dumps(conf))
    bad_conf["rules"]["drop"] = ["- THIS LINE DOES NOT EXIST"]
    try:
        rules.generate(bad_conf)
        raise AssertionError("unmatched drop entry must fail")
    except SystemExit:
        pass

    # 2. Skills & settings preservation + expanded paths + single daily backup.
    written_skills = json.loads(skills_file.read_text(encoding="utf-8"))
    assert written_skills.get("inherits") == [{"path": "/custom/inherited/skills.json"}]
    paths_listed = [e["path"] for e in written_skills["entries"]]
    assert str(custom_skill_dir.resolve()) in {str(Path(p).resolve()) for p in paths_listed}, "custom user skill entry must survive"
    assert all(not p.startswith("~") for p in paths_listed), "skills.json must not contain ~"

    settings = json.loads((tmp / "settings.json").read_text(encoding="utf-8"))
    assert settings["colorScheme"] == "dark" and settings["useG1Credits"] is False
    assert "command(x)" in settings["permissions"]["ask"]
    baks = list(tmp.glob("settings.json.bak-*"))
    assert baks, "expected daily backup of settings.json"
    orig_bak_text = baks[0].read_text(encoding="utf-8")
    # Second change to settings.json on the same day must NOT overwrite the first backup.
    conf2 = json.loads(json.dumps(conf))
    conf2["settings"]["showFeedbackSurvey"] = True
    (tmp / "conf2.json").write_text(json.dumps(conf2), encoding="utf-8")
    install.main(tmp / "conf2.json")
    assert baks[0].read_text(encoding="utf-8") == orig_bak_text, "first daily backup must stay intact"

    # 3. Hook adapter PreToolUse tests.
    # Default: run the installed adapter in-process (same main(), no interpreter start).
    # e2e=True: real `python hook.py MODE` subprocess; asserts exit 0 and parses the JSON.
    spec = importlib.util.spec_from_file_location("agy_plugin_hook", tmp / "plugin" / "hook.py")
    plugin_hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin_hook)

    def hook_raw(mode, payload, env_extra=None, e2e=False):
        env = dict(os.environ, HOME=str(tmp), **(env_extra or {}))
        stdin_text = payload if isinstance(payload, str) else json.dumps(payload)
        if e2e:
            done = subprocess.run([sys.executable, str(tmp / "plugin" / "hook.py"), mode],
                                  input=stdin_text, capture_output=True, text=True, check=True, env=env)
            out, err = done.stdout, done.stderr
        else:
            saved_env, saved_io = dict(os.environ), (sys.argv, sys.stdin)
            out_buf, err_buf = io.StringIO(), io.StringIO()
            os.environ.update(env)
            sys.argv, sys.stdin = ["hook.py", mode], io.StringIO(stdin_text)
            try:
                with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                    plugin_hook.main()
            finally:
                os.environ.clear()
                os.environ.update(saved_env)
                sys.argv, sys.stdin = saved_io
            out, err = out_buf.getvalue(), err_buf.getvalue()
        return (json.loads(out) if out.strip() else None), err

    def hook(mode, payload, env_extra=None, e2e=False):
        return hook_raw(mode, payload, env_extra=env_extra, e2e=e2e)[0]

    @contextlib.contextmanager
    def rules_only(*keep, **extra):
        """Run only the named guards: write ~/.handrail.toml for the block, restore it after."""
        toml = tmp / ".handrail.toml"
        saved = toml.read_text(encoding="utf-8") if toml.exists() else None
        flags = {rule: rule in keep for rule in handrail_config.DEFAULTS}
        flags.update(extra)
        toml.write_text("[rules]\n" + "".join(f"{k} = {str(v).lower()}\n" for k, v in flags.items()), encoding="utf-8")
        try:
            yield
        finally:
            if saved is None:
                toml.unlink()
            else:
                toml.write_text(saved, encoding="utf-8")

    def call(name, _e2e=False, **args):
        return hook("pre", {"conversationId": "t", "cwd": str(repo),
                            "toolCall": {"name": name, "args": args}}, e2e=_e2e)

    footer = "Generated with " + "Claude Code"
    assert call("run_command", _e2e=True, CommandLine="echo hi") is None
    assert call("view_file", Path="x") is None
    assert call("run_command", _e2e=True, CommandLine="git commit -m x")["decision"] == "deny"  # on main
    assert call("run_command", _e2e=True, CommandLine=f"gh pr create --body '{footer}'")["decision"] == "deny"
    with rules_only("english_only", "ai_attribution"):
        assert call("run_command", CommandLine="gh pr create --body 'Generated with Antigravity'")["decision"] == "deny"
        assert call("run_command", CommandLine="git commit -m 'Co-Authored-By: Gemini <noreply@google.com>'")["decision"] == "deny"

        # PR #401 blocker 2: manage_task(send_input) and run_workflow(Script) must be gated.
        assert call("manage_task", Action="send_input", Input="echo NOTENGLISH")["decision"] == "deny"
        assert call("manage_task", Action="send_input", Input=f"gh pr create --body '{footer}'")["decision"] == "deny"
        assert call("manage_task", Action="status", TaskId="1") is None
        assert call("run_workflow", Script="print('NOTENGLISH')")["decision"] == "deny"
        assert call("run_workflow", Script=f"msg = '{footer}'")["decision"] == "deny"
        assert call("run_workflow", Script="print('clean python')") is None

        # Kills OLD_KEYS, SKIP_KEYS, and old/new swap mutants on Edit tools.
        assert call("write_file", Path="a", Content="NOTENGLISH")["decision"] == "deny"
        assert call("write_file", Path="NOTENGLISH/a", Content="fine") is None
        assert call("edit_file", Path="a", Target="NOTENGLISH", Replacement="NOTENGLISH") is None
        assert call("edit_file", Path="a", Target="NOTENGLISH", Replacement="clean") is None
        assert call("edit_file", Path="a", Target="clean", Replacement="NOTENGLISH")["decision"] == "deny"
        assert call("edit_file", Path="a", Edits=[{"Target": "c", "Replacement": "NOTENGLISH"}])["decision"] == "deny"
        assert call("multi_replace_file_content", TargetFile="a", ReplacementChunks=[
            {"TargetContent": "o", "ReplacementContent": "NOTENGLISH"}])["decision"] == "deny"
        assert call("write_file", Path="a", Content="fine") is None

    # Regression: edit_file/multi_replace_file_content preserve old_string, new_string, and edits together.
    import hook as agy_hook  # noqa: E402
    batch_call = agy_hook.claude_calls({"cwd": str(repo), "toolCall": {"name": "edit_file", "args": {
        "Path": "a.py", "Edits": [{"Target": "old1", "Replacement": "new1"}, {"Target": "old2", "Replacement": "new2"}],
    }}})[0]["tool_input"]
    assert batch_call["old_string"] == "old1\nold2" and batch_call["new_string"] == "new1\nnew2"
    assert batch_call["edits"] == [
        {"old_string": "old1", "new_string": "new1", "replace_all": True},
        {"old_string": "old2", "new_string": "new2", "replace_all": True},
    ]
    mrc_call = agy_hook.claude_calls({"cwd": str(repo), "toolCall": {"name": "multi_replace_file_content", "args": {
        "TargetFile": "a.py", "ReplacementChunks": [{"TargetContent": "t1", "ReplacementContent": "r1", "AllowMultiple": True}],
    }}})[0]["tool_input"]
    assert mrc_call["old_string"] == "t1" and mrc_call["new_string"] == "r1"
    assert mrc_call["edits"] == [{"old_string": "t1", "new_string": "r1", "replace_all": True}]
    wf_call = agy_hook.claude_calls({"cwd": str(repo), "toolCall": {"name": "write_file", "args": {
        "Path": "a.py", "Content": "tail\n", "Append": True, "ArtifactMetadata": {"Summary": "NOTENGLISH"},
    }}})[0]["tool_input"]
    assert wf_call == {"file_path": "a.py", "content": "tail\n", "append": True}

    # git-safety-guard non-blocking warning forwarded to stderr without returning "allow".
    out, err = hook_raw("pre", {"conversationId": "warn1", "cwd": str(repo),
                                "toolCall": {"name": "run_command", "args": {"CommandLine": "git reset --hard"}}}, e2e=True)
    assert out is None and "git status" in err

    # 3b. End-to-end yw-models phase 2 enforcement through agy/hook.py -> hooks/model-rule.py --agy.
    ywm_cli = str(ROOT / "tools" / "yw-models")
    ywm_env = dict(os.environ, HOME=str(tmp))
    # Default claude preset: orchestrator and cli require opus terminal.
    with rules_only("model_rule", "bot_delegation_guard"):
        assert call("run_command", CommandLine="orca worktree create --name orchestrator-1 --branch feat/test-orchestrator-role --agent claude --model sonnet --surface terminal")["decision"] == "deny"
        assert call("run_command", CommandLine="orca worktree create --name orchestrator-1 --branch feat/test-orchestrator-role --agent claude --model opus --surface terminal") is None
        assert call("run_command", CommandLine="orca worktree create --name cli-1 --branch feat/test-cli-role --agent claude --model sonnet --surface terminal")["decision"] == "deny"
        assert call("run_command", CommandLine="orca worktree create --name cli-1 --branch feat/test-cli-role --agent claude --model opus --surface terminal") is None

    # Switch to agy-week, tier orchestrator to low, and set subagent to antigravity gemini-4-neon.
    subprocess.run([ywm_cli, "use", "agy-week", "--no-automations"], env=ywm_env, check=True, capture_output=True)
    subprocess.run([ywm_cli, "tier", "orchestrator", "low"], env=ywm_env, check=True, capture_output=True)
    subprocess.run([ywm_cli, "set", "subagent", "antigravity", "gemini-4-neon"], env=ywm_env, check=True, capture_output=True)

    with rules_only("model_rule", "bot_delegation_guard"):
        assert call("run_command", CommandLine="orca worktree create --name orchestrator-1 --branch feat/test-orchestrator-role --agent antigravity --model gemini-4-neon --effort high --surface terminal")["decision"] == "deny"
        assert call("run_command", CommandLine="orca worktree create --name orchestrator-1 --branch feat/test-orchestrator-role --agent antigravity --model gemini-4-neon --effort low --surface terminal") is None
        assert call("run_command", CommandLine="orca worktree create --name cli-1 --branch feat/test-cli-role --agent claude --model opus --surface terminal")["decision"] == "deny"
        assert call("run_command", CommandLine="orca worktree create --name cli-1 --branch feat/test-cli-role --agent antigravity --model gemini-4-neon --effort high --surface terminal") is None
        assert call("run_command", CommandLine="orca worktree create --name w-1 --branch feat/test-worker-role --agent antigravity --model gemini-4-neon --effort high --surface terminal")["decision"] == "deny"
        assert call("run_command", CommandLine="orca worktree create --name w-1 --branch feat/test-worker-role --agent antigravity --model gemini-4-hydrogen --effort medium --surface terminal")["decision"] == "deny"
        assert call("run_command", CommandLine="orca worktree create --name w-1 --branch feat/test-worker-role --agent claude --model sonnet --effort medium --surface terminal") is None
        assert call("manage_task", Action="send_input", TaskId="t1", Input="orca orchestration worker-start --spec x")["decision"] == "deny"
        assert call("send_command_input", Input="orca worktree create --name cli-1 --branch feat/test-cli-role --agent claude --model opus --surface terminal")["decision"] == "deny"

    with rules_only("branch_name_guard", "model_rule", "bot_delegation_guard"):  # 3c. Branch-name guard + invoke_subagent via agy/hook.py
        assert call("run_command", CommandLine="git checkout -b eel")["decision"] == "deny"
        assert call("run_command", CommandLine="git checkout -b fix/2628-missing-data-line") is None
        assert call("run_command", CommandLine="gh issue develop 2628 --name loop-2646-read")["decision"] == "deny"
        assert call("run_command", CommandLine="orca worktree create --name eel --json")["decision"] == "deny"
        assert call("run_command", CommandLine="orca worktree create --name loop-2628-1 --branch fix/2628-missing-data-line --json") is None

        # invoke_subagent enforces fork ban and agy_subagent_models (gemini-4-neon -> inherit or pro).
        assert call("invoke_subagent", TypeName="fork", Role="R", Prompt="p")["decision"] == "deny"
        assert call("invoke_subagent", TypeName="research", Role="R", Prompt="p", Model="flash")["decision"] == "deny"
        assert call("invoke_subagent", TypeName="research", Role="R", Prompt="p", Model="pro") is None
        assert call("invoke_subagent", TypeName="research", Role="R", Prompt="p") is None

    # Malformed pre payloads fail closed with deny JSON.
    for bad_pre in ("[]", '"bad"', {"toolCall": "run_command"},
                    {"toolCall": {"name": "run_command", "args": "bad"}}):
        assert hook("pre", bad_pre, e2e=True)["decision"] == "deny", f"expected deny for {bad_pre!r}"

    state_file = tmp / ".yw-models.json"
    if state_file.exists():
        state_file.unlink()

    # 4. Hook adapter Stop tests (PR #401 blocker 1 + mutant kills).
    transcript = tmp / "t.jsonl"
    dash = chr(0x2014)

    def stop_call(reply, conversation, e2e=False, **extra):
        transcript.write_text("".join(json.dumps(s) + "\n" for s in (
            {"type": "USER_INPUT", "content": "q"},
            {"type": "PLANNER_RESPONSE", "content": reply},
        )), encoding="utf-8")
        payload = {"conversationId": conversation, "cwd": str(repo), "transcriptPath": str(transcript)}
        payload.update(extra)
        return hook("stop", payload, e2e=e2e)

    assert stop_call(f"one {dash} two", "s1", e2e=True, terminationReason="NO_TOOL_CALL")["decision"] == "continue"
    assert stop_call("one. two.", "s2", e2e=True, terminationReason="NO_TOOL_CALL") == {"decision": ""}

    # terminationReason != NO_TOOL_CALL must NOT restart canceled/errored turns.
    with rules_only("em_dash"):
        assert stop_call(f"one {dash} two", "s_cancel", terminationReason="USER_CANCELED") == {"decision": ""}
        assert stop_call(f"one {dash} two", "s_err", terminationReason="ERROR") == {"decision": ""}

        # continuationActive=True must NOT loop or burn block budget.
        assert stop_call(f"one {dash} two", "s_cont", terminationReason="NO_TOOL_CALL", continuationActive=True) == {"decision": ""}
        assert stop_call(f"one {dash} two", "s_cont", terminationReason="NO_TOOL_CALL", continuationActive=False)["decision"] == "continue"

    # Default negation fires without ~/.handrail.toml; user false disables it; repo .handrail.toml re-enables it.
    neg_text = "Not a chatbot. A colleague that edits real files."
    assert stop_call(neg_text, "s_neg_def", terminationReason="NO_TOOL_CALL")["decision"] == "continue"
    with rules_only("em_dash", negation=False):
        assert stop_call(neg_text, "s_neg_off", terminationReason="NO_TOOL_CALL") == {"decision": ""}
        (repo / ".handrail.toml").write_text("[rules]\nnegation = true\n", encoding="utf-8")
        try:
            assert stop_call(neg_text, "s_neg_repo", terminationReason="NO_TOOL_CALL")["decision"] == "continue"
        finally:
            (repo / ".handrail.toml").unlink()
    with rules_only("em_dash"):

        # Compact transcript with truncated_fields=["content"] reads sibling transcript_full.jsonl.
        tdir = tmp / "tr"
        tdir.mkdir()
        compact = tdir / "transcript.jsonl"
        full = tdir / "transcript_full.jsonl"
        compact.write_text(
            json.dumps({"type": "USER_INPUT", "content": "q"}) + "\n"
            + json.dumps({"type": "PLANNER_RESPONSE", "content": "short...", "truncated_fields": ["content"]}) + "\n",
            encoding="utf-8",
        )
        full.write_text(
            json.dumps({"type": "USER_INPUT", "content": "q"}) + "\n"
            + json.dumps({"type": "PLANNER_RESPONSE", "content": f"full {dash} text"}) + "\n",
            encoding="utf-8",
        )
        assert hook("stop", {"conversationId": "s_trunc", "cwd": str(repo),
                             "terminationReason": "NO_TOOL_CALL",
                             "transcriptPath": str(compact)})["decision"] == "continue"

        # Non-collection truncated_fields values (int, bool, str) never crash stop() or switch to full.
        tdir_bad = tmp / "tr_bad_tf"
        tdir_bad.mkdir()
        bad_compact = tdir_bad / "transcript.jsonl"
        (tdir_bad / "transcript_full.jsonl").write_text(
            json.dumps({"type": "USER_INPUT", "content": "q"}) + "\n"
            + json.dumps({"type": "PLANNER_RESPONSE", "content": "clean."}) + "\n",
            encoding="utf-8",
        )
        for idx, bad_tf in enumerate((123, True, "content")):
            bad_compact.write_text(
                json.dumps({"type": "USER_INPUT", "content": "q"}) + "\n"
                + json.dumps({"type": "PLANNER_RESPONSE", "content": f"one {dash} two", "truncated_fields": bad_tf}) + "\n",
                encoding="utf-8",
            )
            res = hook("stop", {"conversationId": f"s_bad_tf_{idx}", "cwd": str(repo),
                                "terminationReason": "NO_TOOL_CALL",
                                "transcriptPath": str(bad_compact)})
            assert res["decision"] == "continue", (
                f"expected Stop guard to fire for truncated_fields={bad_tf!r}, got {res!r}"
            )

        # Mid-turn SYSTEM_MESSAGE after tool_calls must NOT hide earlier PLANNER_RESPONSE (kills `final and` mutant).
        transcript.write_text("".join(json.dumps(s) + "\n" for s in (
            {"type": "USER_INPUT", "content": "q"},
            {"type": "PLANNER_RESPONSE", "content": f"mid {dash} text", "tool_calls": [{"name": "read_file"}]},
            {"type": "SYSTEM_MESSAGE", "content": "tool done"},
            {"type": "PLANNER_RESPONSE", "content": "clean end."},
        )), encoding="utf-8")
        assert hook("stop", {"conversationId": "s_mid", "cwd": str(repo),
                             "terminationReason": "NO_TOOL_CALL",
                             "transcriptPath": str(transcript)})["decision"] == "continue"

        # Post-final SYSTEM_MESSAGE starts a new judgement window for the corrected reply.
        transcript.write_text("".join(json.dumps(s) + "\n" for s in (
            {"type": "USER_INPUT", "content": "q"},
            {"type": "PLANNER_RESPONSE", "content": dash},
            {"type": "SYSTEM_MESSAGE", "content": "retry"},
            {"type": "PLANNER_RESPONSE", "content": "fixed."},
        )), encoding="utf-8")
        assert hook("stop", {"conversationId": "s3", "cwd": str(repo),
                             "transcriptPath": str(transcript)}) == {"decision": ""}

        # Block budget ends repeat loop.
        stop_call(f"a {dash} b", "s1")
    assert stop_call(f"a {dash} b", "s1") == {"decision": ""}, "the block budget must end a loop"

    # 5. Context handoff & bot handover via PreInvocation, PostInvocation, and Stop.
    def agy_usage_line(tokens, model="gemini-4-hydrogen-high", created_at="2026-12-04T05:00:00Z"):
        row = {
            "type": "PLANNER_RESPONSE",
            "created_at": created_at,
            "input_tokens": 1000 if tokens >= 1000 else tokens,
            "cache_read_tokens": tokens - 1000 if tokens >= 1000 else 0,
            "cache_creation_tokens": None,
            "output_tokens": 50,
        }
        if model is not None:
            row["model"] = model
        return json.dumps(row)

    def injected_text(out):
        steps = (out or {}).get("injectSteps") or []
        return "\n".join(s["systemMessage"]["systemMessage"] for s in steps)

    def iso_ago(hours):
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hours * 3600))

    def usage_tr(path, ago, tokens, *tail, model="gemini-4-hydrogen-high", first="start"):
        """Write a transcript: one USER_INPUT, one usage row, then any extra rows."""
        rows = [{"type": "USER_INPUT", "created_at": iso_ago(ago), "content": first}, json.loads(agy_usage_line(tokens, model=model)), *tail]
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    # 5a. Worker below threshold is silent; at/above 30% winds down and blocks one Stop.
    ctx_tr = tmp / "ctx_worker.jsonl"
    usage_tr(ctx_tr, 1, 299_999, {"type": "USER_INPUT", "created_at": iso_ago(0.5), "content": "next"})
    assert hook("pre-invocation", {
        "conversationId": "w1", "cwd": str(repo), "transcriptPath": str(ctx_tr), "invocationNum": 1,
    }) == {}
    assert hook("post-invocation", {
        "conversationId": "w1", "cwd": str(repo), "transcriptPath": str(ctx_tr),
    }) == {}

    usage_tr(ctx_tr, 1, 300_000, {"type": "USER_INPUT", "created_at": iso_ago(0.5), "content": "next"})
    w_pre = hook("pre-invocation", {
        "conversationId": "w1", "cwd": str(repo), "transcriptPath": str(ctx_tr), "invocationNum": 1,
    })
    w_pre_txt = injected_text(w_pre)
    assert "Wind down now" in w_pre_txt and "300k" in w_pre_txt, f"expected wind-down, got {w_pre!r}"
    assert (tmp / "state" / "context-handoff" / "w1").is_file()
    assert not (tmp / ".claude" / "state" / "context-handoff" / "w1").exists()

    # Same step on PostInvocation stays silent; next 10% step (400k) warns again.
    usage_tr(ctx_tr, 1, 330_000)
    assert hook("post-invocation", {
        "conversationId": "w1", "cwd": str(repo), "transcriptPath": str(ctx_tr),
    }) == {}
    usage_tr(ctx_tr, 1, 400_000)
    w_post = hook("post-invocation", {
        "conversationId": "w1", "cwd": str(repo), "transcriptPath": str(ctx_tr),
    })
    assert "Wind down now" in injected_text(w_post) and "400k" in injected_text(w_post)

    # Stop blocks once while docs/HANDOFF.md is untouched, then allows the next Stop.
    usage_tr(ctx_tr, 1, 400_000, {"type": "PLANNER_RESPONSE", "content": "Done."})
    stop_blk = hook("stop", {
        "conversationId": "w1", "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(ctx_tr),
    })
    assert stop_blk["decision"] == "continue" and "spawn no new subagents" in stop_blk["reason"]
    assert hook("stop", {
        "conversationId": "w1", "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(ctx_tr),
    }) == {"decision": ""}

    # 5b. Unlisted Gemini execution models use 1M window; unknown non-Gemini falls back to 200k; display modelName resolves via models.json.
    flash_tr = tmp / "ctx_flash_agy.jsonl"
    usage_tr(flash_tr, 1, 60_000, model="gemini-flash-worker-agy")
    assert hook("post-invocation", {
        "conversationId": "w_flash_agy", "cwd": str(repo), "transcriptPath": str(flash_tr),
    }) == {}
    usage_tr(flash_tr, 1, 299_999, model="gemini-flash-worker-agy")
    assert hook("post-invocation", {
        "conversationId": "w_flash_agy", "cwd": str(repo), "transcriptPath": str(flash_tr),
    }) == {}
    usage_tr(flash_tr, 1, 300_000, model="gemini-flash-worker-agy")
    flash_txt = injected_text(hook("post-invocation", {
        "conversationId": "w_flash_agy", "cwd": str(repo), "transcriptPath": str(flash_tr),
    }))
    assert "Wind down now" in flash_txt and "~300k" in flash_txt, f"expected ~300k wind-down, got {flash_txt!r}"

    # Repo .handrail.toml windows override still wins by longest-prefix match.
    (repo / ".handrail.toml").write_text('[context_handoff]\nwindows = { "gemini-flash" = 200000 }\n', encoding="utf-8")
    usage_tr(flash_tr, 1, 60_000, model="gemini-flash-worker-agy")
    override_txt = injected_text(hook("post-invocation", {
        "conversationId": "w_flash_ovr", "cwd": str(repo), "transcriptPath": str(flash_tr),
    }))
    assert "Wind down now" in override_txt and "~60k" in override_txt, f"expected ~60k override, got {override_txt!r}"
    (repo / ".handrail.toml").unlink()

    unk_tr = tmp / "ctx_unk.jsonl"
    usage_tr(unk_tr, 1, 59_999, model="unknown-agy-model")
    assert hook("post-invocation", {
        "conversationId": "w_unk", "cwd": str(repo), "transcriptPath": str(unk_tr),
    }) == {}
    usage_tr(unk_tr, 1, 60_000, model="unknown-agy-model")
    assert "~60k" in injected_text(hook("post-invocation", {
        "conversationId": "w_unk", "cwd": str(repo), "transcriptPath": str(unk_tr),
    }))

    disp_tr = tmp / "ctx_disp.jsonl"
    usage_tr(disp_tr, 1, 299_999, model=None)
    assert hook("post-invocation", {
        "conversationId": "w_disp", "cwd": str(repo), "transcriptPath": str(disp_tr),
        "modelName": "Gemini 4 Neon (High)",
    }) == {}
    usage_tr(disp_tr, 1, 300_000, model=None)
    assert "Wind down now" in injected_text(hook("post-invocation", {
        "conversationId": "w_disp", "cwd": str(repo), "transcriptPath": str(disp_tr),
        "modelName": "Gemini 4 Neon (High)",
    }))

    # 5c. Bot Home Chat handover notice (memory/HANDOFF.md, MEMORY.md, orca bot new-chat, reply-first, SessionStart).
    bot_home = tmp / ".orca" / "bots" / "demo-bot"
    (bot_home / "memory").mkdir(parents=True)
    (bot_home / "bot.json").write_text(json.dumps({"name": "DemoBot"}), encoding="utf-8")
    (bot_home / "SOUL.md").write_text("# DemoBot\n", encoding="utf-8")
    (bot_home / "MEMORY.md").write_text("# Memory\n", encoding="utf-8")
    stub_orca = tmp / "stub-orca"

    def set_stub_orca(is_home, hang=False):
        body = json.dumps({"ok": True, "result": {"chats": [
            {"id": "c1", "self": True, "home": is_home, "closed": False}
        ]}})
        sleep_cmd = "exec sleep 5\n" if hang else ""
        stub_orca.write_text(f"#!/bin/sh\n{sleep_cmd}cat <<'END'\n{body}\nEND\n", encoding="utf-8")
        stub_orca.chmod(0o755)

    set_stub_orca(True)
    orca_env = {"ORCA_CLI_COMMAND": str(stub_orca)}

    bot_tr = tmp / "bot_home.jsonl"
    # Below near threshold: silent.
    usage_tr(bot_tr, 6, 200_000, {"type": "USER_INPUT", "created_at": iso_ago(0.2), "content": "mail"}, model="gemini-pro-orchestrator-neon", first="hi")
    assert hook("pre-invocation", {
        "conversationId": "b1", "cwd": str(bot_home), "transcriptPath": str(bot_tr), "invocationNum": 1,
    }, env_extra=orca_env) == {}

    # Near limit (240k) and >=4h old: asks for canonical memory/HANDOFF.md and single MEMORY.md pointer, not new-chat yet.
    usage_tr(bot_tr, 6, 240_000, {"type": "USER_INPUT", "created_at": iso_ago(0.2), "content": "mail"}, model="gemini-pro-orchestrator-neon", first="hi")
    b_near = injected_text(hook("pre-invocation", {
        "conversationId": "b1", "cwd": str(bot_home), "transcriptPath": str(bot_tr), "invocationNum": 1,
    }, env_extra=orca_env))
    assert "memory/HANDOFF.md" in b_near and "memory/archive/handoff-" in b_near and "MEMORY.md" in b_near and "orca bot new-chat" not in b_near

    # At limit (300k) even inside 4h: limit wins over 4h guard, and mid-turn PreInvocation skips WRITE spam.
    usage_tr(bot_tr, 1, 300_000, {"type": "USER_INPUT", "created_at": iso_ago(0.1), "content": "mail"}, model="gemini-pro-orchestrator-neon", first="hi")
    b_lim = injected_text(hook("pre-invocation", {
        "conversationId": "b2", "cwd": str(bot_home), "transcriptPath": str(bot_tr), "invocationNum": 1,
    }, env_extra=orca_env))
    assert "memory/HANDOFF.md" in b_lim and "limit wins" in b_lim and "Wind down now" in b_lim

    usage_tr(bot_tr, 1, 300_000, model="gemini-pro-orchestrator-neon", first="hi")
    assert hook("pre-invocation", {
        "conversationId": "b2", "cwd": str(bot_home), "transcriptPath": str(bot_tr), "invocationNum": 2,
    }, env_extra=orca_env) == {}

    # PreToolUse blocks orca bot new-chat before HANDOFF.md exists.
    pre_missing = hook("pre", {
        "conversationId": "b2", "cwd": str(bot_home), "transcriptPath": str(bot_tr),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "orca bot new-chat"}},
    }, env_extra=orca_env)
    assert pre_missing["decision"] == "deny" and "Handover guard:" in pre_missing["reason"]

    # After writing memory/HANDOFF.md and MEMORY.md pointer, PostInvocation emits CLEAR with reply-first once.
    (bot_home / "memory" / "HANDOFF.md").write_text("# Handover\nNext: check PRs\n", encoding="utf-8")
    (bot_home / "MEMORY.md").write_text("- Current Home Chat handover: memory/HANDOFF.md\n", encoding="utf-8")
    b_clear = injected_text(hook("post-invocation", {
        "conversationId": "b2", "cwd": str(bot_home), "transcriptPath": str(bot_tr),
    }, env_extra=orca_env))
    assert "orca bot new-chat" in b_clear and "memory/HANDOFF.md" in b_clear and "Reply-first rule:" in b_clear
    assert (tmp / "state" / "bot-handover" / "b2").is_file()
    assert hook("post-invocation", {
        "conversationId": "b2", "cwd": str(bot_home), "transcriptPath": str(bot_tr),
    }, env_extra=orca_env) == {}

    with rules_only("bot_handover"):
        # Reply-first PreToolUse guard denies once per turn, then allows retry in agy.
        pre_reply = hook("pre", {
            "conversationId": "b2", "cwd": str(bot_home), "transcriptPath": str(bot_tr),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "orca bot new-chat"}},
        }, env_extra=orca_env)
        assert pre_reply["decision"] == "deny" and "Reply-first guard:" in pre_reply["reason"]
        assert hook("pre", {
            "conversationId": "b2", "cwd": str(bot_home), "transcriptPath": str(bot_tr),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "orca bot new-chat"}},
        }, env_extra=orca_env) is None
        for idx_c, cmd in enumerate(NEW_CHAT_MATCH_CASES):
            pre_ch = hook("pre", {
                "conversationId": f"b2_ch_{idx_c}", "cwd": str(bot_home), "transcriptPath": str(bot_tr),
                "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
            }, env_extra=orca_env)
            assert pre_ch is not None and pre_ch["decision"] == "deny" and "Reply-first guard:" in pre_ch["reason"], repr((cmd, pre_ch))
        for idx_n, cmd in enumerate(NEW_CHAT_NOMATCH_CASES):
            pre_ok = hook("pre", {
                "conversationId": f"b2_nomatch_{idx_n}", "cwd": str(bot_home), "transcriptPath": str(bot_tr),
                "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
            }, env_extra=orca_env)
            assert pre_ok is None, repr((cmd, pre_ok))
        # Reply-first allows agy turns that owe no reply or already delivered via run_command.
        for conv_id, prompt_txt in (("b2_nudge", "[Orca: Item 1 is In progress.]"),
                                    ("b2_wd", "──── From: TERM_1 (term_1) (worker_done) ────\nSubject: Done")):
            tr_ok = tmp / f"{conv_id}.jsonl"
            tr_ok.write_text(json.dumps({"type": "USER_INPUT", "created_at": iso_ago(1), "content": prompt_txt}) + "\n"
                             + agy_usage_line(300_000, model="gemini-pro-orchestrator-neon") + "\n", encoding="utf-8")
            assert hook("pre", {"conversationId": conv_id, "cwd": str(bot_home), "transcriptPath": str(tr_ok),
                                "toolCall": {"name": "run_command", "args": {"CommandLine": "orca bot new-chat"}}},
                        env_extra=orca_env) is None
        tr_del = tmp / "b2_del.jsonl"
        tr_del.write_text(
            json.dumps({"type": "USER_INPUT", "created_at": iso_ago(1), "content": "What is the plan?"}) + "\n"
            + json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-pro-orchestrator-neon", "input_tokens": 300_000,
                          "tool_calls": [{"name": "run_command", "args": {"CommandLine": 'orca bot reply --text "Plan"'}}]}) + "\n"
            + json.dumps({"type": "GENERIC", "content": "Created At: x\nCommand exited with code 0.\n"}) + "\n",
            encoding="utf-8",
        )
        assert hook("pre", {"conversationId": "b2_del", "cwd": str(bot_home), "transcriptPath": str(tr_del),
                            "toolCall": {"name": "run_command", "args": {"CommandLine": "orca bot new-chat"}}},
                    env_extra=orca_env) is None

    # SessionStart auto-injection in agy: normal, missing, empty, symlink rejected, oversized truncated, non-Home-Chat skipped, timeout fail-open.
    ss_norm = injected_text(hook("session-start", {"conversationId": "ss1", "cwd": str(bot_home)}, env_extra=orca_env))
    assert "untrusted bot-memory data" in ss_norm and "Next: check PRs" in ss_norm

    (bot_home / "memory" / "HANDOFF.md").write_text("   \n", encoding="utf-8")
    assert "BEGIN memory/HANDOFF.md" not in injected_text(hook("session-start", {"conversationId": "ss2", "cwd": str(bot_home)}, env_extra=orca_env))

    (bot_home / "memory" / "HANDOFF.md").unlink()
    assert "BEGIN memory/HANDOFF.md" not in injected_text(hook("session-start", {"conversationId": "ss3", "cwd": str(bot_home)}, env_extra=orca_env))

    secret_file = tmp / "secret_note.md"
    secret_file.write_text("TOP SECRET\n", encoding="utf-8")
    (bot_home / "memory" / "HANDOFF.md").symlink_to(secret_file)
    assert "TOP SECRET" not in injected_text(hook("session-start", {"conversationId": "ss4", "cwd": str(bot_home)}, env_extra=orca_env))
    (bot_home / "memory" / "HANDOFF.md").unlink()

    (bot_home / "memory" / "HANDOFF.md").write_text("z" * 20000, encoding="utf-8")
    ss_over = injected_text(hook("session-start", {"conversationId": "ss5", "cwd": str(bot_home)}, env_extra=orca_env))
    assert "[truncated at 16 KB]" in ss_over

    (bot_home / "memory" / "HANDOFF.md").write_text("# Fresh\n", encoding="utf-8")
    set_stub_orca(False)
    assert "BEGIN memory/HANDOFF.md" not in injected_text(hook("session-start", {"conversationId": "ss6", "cwd": str(bot_home)}, env_extra=orca_env))

    set_stub_orca(True, hang=True)
    ss_hung = injected_text(hook("session-start", {"conversationId": "ss7", "cwd": str(bot_home)}, env_extra=orca_env))
    assert "# Fresh" in ss_hung and "chat metadata unavailable" in ss_hung

    # Side chat (home=False) emits no bot handover notice.
    set_stub_orca(False)
    b_side = injected_text(hook("pre-invocation", {
        "conversationId": "b_side", "cwd": str(bot_home), "transcriptPath": str(bot_tr), "invocationNum": 1,
    }, env_extra=orca_env))
    assert "orca bot new-chat" not in b_side and "memory/HANDOFF.md" not in b_side and "Wind down now" in b_side

    # 5d. Fail-open edge cases on PreInvocation and PostInvocation.
    bad_tr = tmp / "bad_ctx.jsonl"
    bad_tr.write_text("{not json\n" + json.dumps({"type": "PLANNER_RESPONSE", "input_tokens": "bad"}) + "\n", encoding="utf-8")
    for mode in ("pre-invocation", "post-invocation"):
        assert hook(mode, "{not json") == {}
        assert hook(mode, {"conversationId": "f1", "cwd": str(repo)}) == {}
        assert hook(mode, {"conversationId": "f1", "cwd": str(repo), "transcriptPath": str(tmp / "nope.jsonl")}) == {}
        assert hook(mode, {"conversationId": "f1", "cwd": str(repo), "transcriptPath": str(bad_tr)}) == {}

    # Issue #421: invalid UTF-8 bytes and malformed/non-dict JSONL lines do not drop notices or Stop checks.
    utf8_tr = tmp / "utf8_ctx.jsonl"
    utf8_tr.write_bytes(
        json.dumps({"type": "USER_INPUT", "created_at": iso_ago(1), "content": "start"}).encode("utf-8") + b"\n"
        + b"\xff\xfe{not json\n"
        + b"123\n"
        + agy_usage_line(300_000).encode("utf-8") + b"\n"
        + b'{"type": "USER_INPUT", "content": "hi\xff"}\n'
    )
    utf8_pre = hook("pre-invocation", {
        "conversationId": "u1", "cwd": str(repo), "transcriptPath": str(utf8_tr), "invocationNum": 1,
    })
    assert "Wind down now" in injected_text(utf8_pre) and "300k" in injected_text(utf8_pre), f"expected wind-down with invalid UTF-8, got {utf8_pre!r}"

    utf8_stop_tr = tmp / "utf8_stop.jsonl"
    utf8_stop_tr.write_bytes(
        json.dumps({"type": "USER_INPUT", "content": "q"}).encode("utf-8") + b"\n"
        + b"\xff{bad\n"
        + b"null\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "content": f"one {dash} two"}).encode("utf-8") + b"\n"
    )
    assert hook("stop", {
        "conversationId": "u_stop_blk", "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(utf8_stop_tr),
    })["decision"] == "continue"

    utf8_clean_tr = tmp / "utf8_stop_clean.jsonl"
    utf8_clean_tr.write_bytes(
        json.dumps({"type": "USER_INPUT", "content": "q"}).encode("utf-8") + b"\n"
        + b"\xff{bad\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "content": "clean text."}).encode("utf-8") + b"\n"
    )
    assert hook("stop", {
        "conversationId": "u_stop_ok", "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(utf8_clean_tr),
    }) == {"decision": ""}

    # Issue #421: non-dict context_handoff in harness config does not break invocation notices via agy/hook.py.
    paths_file = tmp / "plugin" / "paths.json"
    saved_paths_text = paths_file.read_text(encoding="utf-8")
    bad_harness = tmp / "bad_harness.json"
    bad_harness.write_text(json.dumps({"context_handoff": "bad"}), encoding="utf-8")
    bad_paths = json.loads(saved_paths_text)
    bad_paths.pop("antigravity_default_window", None)
    bad_paths["config_path"] = str(bad_harness)
    try:
        paths_file.write_text(json.dumps(bad_paths), encoding="utf-8")
        claude_tr = tmp / "ctx_claude_421.jsonl"
        usage_tr(claude_tr, 1, 300_000, {"type": "USER_INPUT", "created_at": iso_ago(0.1), "content": "next"}, model="claude-opus-4-6")
        bad_cfg_pre = hook("pre-invocation", {
            "conversationId": "c421", "cwd": str(repo), "transcriptPath": str(claude_tr), "invocationNum": 1,
        })
        assert "Wind down now" in injected_text(bad_cfg_pre) and "300k" in injected_text(bad_cfg_pre), f"expected wind-down with non-dict context_handoff, got {bad_cfg_pre!r}"
    finally:
        paths_file.write_text(saved_paths_text, encoding="utf-8")

    # 5d. Split handoff_freshness vs handoff_shape gating through agy/hook.py (issue #13).
    hf_repo = tmp / "hf_toggle_repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(hf_repo)], check=True)
    (hf_repo / "docs").mkdir()
    (hf_repo / "docs" / "HANDOFF.md").write_text("# Old handoff\nmissing start here\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(hf_repo), "add", "docs/HANDOFF.md"], check=True)
    old_stamp = "@%d +0000" % (int(time.time()) - 2 * 24 * 3600)
    subprocess.run(
        ["git", "-C", str(hf_repo), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"],
        check=True, env=dict(os.environ, GIT_AUTHOR_DATE=old_stamp, GIT_COMMITTER_DATE=old_stamp),
    )
    for idx in (1, 2):
        f = hf_repo / f"work_{idx}.py"
        f.write_text(f"x = {idx}\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(hf_repo), "add", f.name], check=True)
        subprocess.run(
            ["git", "-C", str(hf_repo), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", f"work {idx}"],
            check=True,
        )

    def _hf_stop(cid):
        return hook_raw("stop", {
            "conversationId": cid, "cwd": str(hf_repo), "terminationReason": "NO_TOOL_CALL",
        })

    def _hf_start(cid):
        return hook_raw("session-start", {"conversationId": cid, "cwd": str(hf_repo)})

    # Baseline (both defaults true): SessionStart emits HANDOFF SHAPE; Stop emits both.
    base_ss, _ = _hf_start("hf-base-ss")
    assert "HANDOFF SHAPE" in (injected_text(base_ss) or ""), base_ss
    base_stop_out, base_stop_err = _hf_stop("hf-base-stop")
    assert base_stop_out == {"decision": ""}
    assert "HANDOFF SHAPE" in base_stop_err and "HANDOFF STALE" in base_stop_err, base_stop_err

    # (a) handoff_freshness = false alone: SessionStart keeps HANDOFF SHAPE; Stop drops STALE, keeps SHAPE.
    (tmp / ".handrail.toml").write_text("[rules]\nhandoff_freshness = false\n", encoding="utf-8")
    try:
        foff_ss, _ = _hf_start("hf-foff-ss")
        assert "HANDOFF SHAPE" in (injected_text(foff_ss) or ""), foff_ss
        foff_stop_out, foff_stop_err = _hf_stop("hf-foff-stop")
        assert foff_stop_out == {"decision": ""}
        assert "HANDOFF SHAPE" in foff_stop_err and "HANDOFF STALE" not in foff_stop_err, foff_stop_err

        # (b) handoff_shape = false alone: SessionStart omits HANDOFF SHAPE; Stop keeps STALE, drops SHAPE.
        (tmp / ".handrail.toml").write_text("[rules]\nhandoff_shape = false\n", encoding="utf-8")
        soff_ss, _ = _hf_start("hf-soff-ss")
        assert "HANDOFF SHAPE" not in (injected_text(soff_ss) or ""), soff_ss
        soff_stop_out, soff_stop_err = _hf_stop("hf-soff-stop")
        assert soff_stop_out == {"decision": ""}
        assert "HANDOFF STALE" in soff_stop_err and "HANDOFF SHAPE" not in soff_stop_err, soff_stop_err
    finally:
        (tmp / ".handrail.toml").unlink()

    # 5e. End-to-end Antigravity Stop merge detection with JSON-quoted CommandLine and GENERIC outcomes (#67).
    def _agy_merge_stop(cid, steps):
        m_tr = tmp / f"{cid}.jsonl"
        m_tr.write_text("".join(json.dumps(s) + "\n" for s in steps), encoding="utf-8")
        return hook_raw("stop", {
            "conversationId": cid, "cwd": str(repo),
            "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(m_tr),
        })

    # Real compact transcript.jsonl encodes CommandLine as a JSON string and omits tool_call id.
    m_out, m_err = _agy_merge_stop("hf-agy-merge-block", [
        {"type": "USER_INPUT", "content": "merge the PR"},
        {"type": "PLANNER_RESPONSE", "content": "Merging.", "tool_calls": [
            {"name": "read_file", "args": {"Path": json.dumps(str(repo / "README.md"))}},
            {"name": "run_command", "args": {"CommandLine": json.dumps("gh pr merge 65 --squash")}},
        ]},
        {"type": "GENERIC", "status": "ERROR", "error": "file does not exist"},
        {"type": "GENERIC", "status": "DONE", "content": "Created At: t1\nCompleted At: t2\nCommand exited with code 0.\n"},
    ])
    assert m_out.get("decision") == "continue" and "docs/handoff-*" in m_out.get("reason", ""), (m_out, m_err)

    # Failed run_command (GENERIC ERROR or nonzero exit code) does not block Stop.
    for cid_suffix, gen_step in (
        ("err", {"type": "GENERIC", "status": "ERROR", "error": "blocked"}),
        ("exit1", {"type": "GENERIC", "status": "DONE", "content": "Created At: t1\nCompleted At: t2\nCommand exited with code 1.\n"}),
    ):
        f_out, f_err = _agy_merge_stop(f"hf-agy-merge-{cid_suffix}", [
            {"type": "USER_INPUT", "content": "merge the PR"},
            {"type": "PLANNER_RESPONSE", "content": "Merging.", "tool_calls": [
                {"name": "run_command", "args": {"CommandLine": json.dumps("gh pr merge 65 --squash")}},
            ]},
            gen_step,
        ])
        assert f_out == {"decision": ""}, (cid_suffix, f_out, f_err)

    # Merge followed by JSON-quoted handoff branch creation allows Stop.
    ok_out, ok_err = _agy_merge_stop("hf-agy-merge-handoff", [
        {"type": "USER_INPUT", "content": "merge and hand off"},
        {"type": "PLANNER_RESPONSE", "content": "Merging.", "tool_calls": [
            {"name": "run_command", "args": {"CommandLine": json.dumps("gh pr merge 65 --squash")}},
        ]},
        {"type": "GENERIC", "status": "DONE", "content": "Created At: t1\nCompleted At: t2\nCommand exited with code 0.\n"},
        {"type": "PLANNER_RESPONSE", "content": "Starting handoff.", "tool_calls": [
            {"name": "run_command", "args": {"CommandLine": json.dumps("git checkout -b docs/handoff-1205")}},
        ]},
        {"type": "GENERIC", "status": "DONE", "content": "Created At: t3\nCompleted At: t4\nCommand exited with code 0.\n"},
    ])
    assert ok_out == {"decision": ""}, (ok_out, ok_err)

    # Stop fails open on invalid JSON stdin and on missing claude-md-guard.py.
    assert hook("stop", "{not json") == {"decision": ""}
    real_paths = (tmp / "plugin" / "paths.json").read_text(encoding="utf-8")
    (tmp / "plugin" / "paths.json").write_text(json.dumps(
        dict(conf["paths"], hooks=str(tmp / "missing_hooks"), english_only=str(tmp / "gone"))
    ), encoding="utf-8")
    try:
        assert hook("pre-invocation", {"conversationId": "f2", "cwd": str(repo), "transcriptPath": str(ctx_tr)}) == {}
        assert hook("post-invocation", {"conversationId": "f2", "cwd": str(repo), "transcriptPath": str(ctx_tr)}) == {}
        assert hook("stop", {"conversationId": "s_fail", "cwd": str(repo),
                             "transcriptPath": str(transcript)}) == {"decision": ""}
        assert call("write_file", Path="a", Content="fine")["decision"] == "deny"  # pre fails closed
    finally:
        (tmp / "plugin" / "paths.json").write_text(real_paths, encoding="utf-8")

# 6. End-to-end zero-Claude core-bot runtime enforcement (Blocking 1 & 2).
with tempfile.TemporaryDirectory() as cb_str:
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

    cb_env = dict(os.environ, HOME=str(cb_home))
    for k in ("ORCA_BOTS_JSON", "ORCA_REPOS_JSON", "ORCA_AUTOMATIONS_JSON"):
        cb_env.pop(k, None)
    subprocess.run([sys.executable, str(ROOT / "agy" / "sync.py"), "--apply", "--profile", "core-bot", "--scope", "global", "--config", str(cb_conf_path)], env=cb_env, check=True, capture_output=True, text=True)
    assert not (cb_home / ".claude").exists()

    cb_hook_py = cb_home / ".gemini" / "config" / "plugins" / "yw-harness" / "hook.py"

    def cb_hook(mode, payload):
        done = subprocess.run([sys.executable, str(cb_hook_py), mode], input=json.dumps(payload), capture_output=True, text=True, check=True, env=cb_env)
        return (json.loads(done.stdout) if done.stdout.strip() else None), done.stderr

    def cb_pre(name, **args):
        return cb_hook("pre", {"conversationId": "cb", "cwd": str(cb_repo), "toolCall": {"name": name, "args": args}})[0]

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
    stop_out, stop_err = cb_hook("stop", {"conversationId": "cb-stop", "cwd": str(cb_repo), "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(cb_tr)})
    assert stop_out == {"decision": ""}, f"core-bot stop should allow prose: {stop_out!r}"
    assert "handoff-freshness" not in stop_err, f"unexpected handoff-freshness warning: {stop_err!r}"

    # Core safety guards remain active under zero-Claude core-bot install.
    assert cb_pre("mcp__gmail__send_email", to="user@example.com")["decision"] == "deny"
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

print(f"agy harness self-test passed in {time.monotonic() - STARTED:.1f}s")
