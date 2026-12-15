#!/usr/bin/env python3
"""Hermetic offline self-test for hooks/bot-delegation-guard.py and agy integration."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bot_delegation_testkit import EnvFixture  # noqa: E402


def check_scope(fx):
    sid = "scope"
    # Default ~/.orca/bots/<bot> (without YW_ORCA_BOTS_DIR) is in scope.
    denied, _ = fx.run_guard({
        "session_id": sid, "cwd": str(fx.default_bot),
        "tool_name": "Write", "tool_input": {"file_path": str(fx.code / "a.py"), "content": "x"},
    }, use_bots_override=False)
    assert denied, "default ~/.orca/bots/<bot> must be in scope"

    # Subdir inside bot home is in scope.
    denied, _ = fx.run_guard({
        "session_id": sid, "cwd": str(fx.bot / "memory"),
        "tool_name": "Edit", "tool_input": {"file_path": str(fx.code / "a.py")},
    })
    assert denied, "subdir of bot home must be in scope"

    # Subagents and CLI workers bypass completely.
    for extra_payload, extra_env, label in (
        ({"agent_id": "sub-1"}, None, "agent_id"),
        ({"parentConversationId": "parent-1"}, None, "parentConversationId"),
        ({"parent_conversation_id": "parent-2"}, None, "parent_conversation_id"),
        ({}, {"ORCA_TERMINAL_ID": "term_abc123"}, "ORCA_TERMINAL_ID=term_*"),
        ({}, {"ORCA_TASK_ID": "task_123"}, "ORCA_TASK_ID"),
    ):
        for i in range(6):
            p = {
                "session_id": f"bypass-{label}", "cwd": str(fx.bot),
                "tool_name": "Write", "tool_input": {"file_path": str(fx.code / f"f{i}.py")},
            }
            p.update(extra_payload)
            denied, _ = fx.run_guard(p, extra_env=extra_env)
            assert not denied, f"{label} should bypass guard on call {i}"

    # Non-bot cwd and bot dir lacking bot.json bypass.
    no_json = fx.bots_dir / "no-json"
    no_json.mkdir()
    for cwd in (str(fx.code), str(fx.bots_dir), str(no_json)):
        denied, _ = fx.run_guard({
            "session_id": "nonbot", "cwd": cwd,
            "tool_name": "Write", "tool_input": {"file_path": str(fx.code / "a.py")},
        })
        assert not denied, f"non-bot cwd {cwd} must bypass"


def check_rule1(fx):
    sym_dir = fx.tmp / "sym_to_code"
    sym_dir.symlink_to(fx.code)
    rel_to_code = "../../home/code/demo-repo/rel.py"  # from fx.bot (bots_override/pm-bot)
    for tool, path in (
        ("Write", "~/code/demo-repo/new.py"),
        ("Edit", "$HOME/code/demo-repo/app.py"),
        ("NotebookEdit", "${HOME}/code/demo-repo/nb.ipynb"),
        ("Write", rel_to_code),
        ("Edit", str(sym_dir / "app.py")),
        ("write_file", str(fx.code / "agy.py")),
        ("edit_file", str(fx.code / "agy.py")),
    ):
        denied, msg = fx.run_guard({
            "session_id": "r1-files", "cwd": str(fx.bot),
            "tool_name": tool, "tool_input": {"file_path": path, "Path": path},
        })
        assert denied and ("CLI terminal worker" in msg or "PM bot" in msg), f"expected Rule 1 deny for {tool} {path}"

    deny_cmds = [
        f"git -C {fx.code} commit -m msg", "git -C ~/code/demo-repo push",
        "git -C $HOME/code/demo-repo add .", "git -C ~/code/demo-repo checkout -b x",
        "git -C ~/code/demo-repo switch main", "git -C ~/code/demo-repo merge feat",
        "git -C ~/code/demo-repo rebase main", "git -C ~/code/demo-repo cherry-pick abc",
        "git -C ~/code/demo-repo reset --hard", "git -C ~/code/demo-repo clean -fd",
        "git -C ~/code/demo-repo apply patch.diff", "git -C ~/code/demo-repo stash",
        "git -C ~/code/demo-repo rm app.py", "git -C ~/code/demo-repo mv app.py b.py",
        "git -C ~/code/demo-repo pull", "git -C ~/code/demo-repo tag v1",
        "git -C ~/code/demo-repo branch -D old", "cd ~/code/demo-repo && git branch -m a b",
        "rm ~/code/demo-repo/app.py", "mv ~/code/demo-repo/app.py /tmp/x",
        "cp /tmp/x ~/code/demo-repo/x.py", "mkdir ~/code/demo-repo/sub",
        "touch ~/code/demo-repo/t.txt", "chmod +x ~/code/demo-repo/app.py",
        "echo hi | tee ~/code/demo-repo/out.txt", "sed -i '' 's/1/2/' ~/code/demo-repo/app.py",
        "perl -pi -e 's/1/2/' ~/code/demo-repo/app.py",
        "echo hi > ~/code/demo-repo/out.txt", "echo hi >> $HOME/code/demo-repo/out.txt",
        "bash -c 'rm ~/code/demo-repo/app.py'",
        'echo "`rm ~/code/demo-repo/app.py`"',
        'orca bot item list "`rm ~/code/demo-repo/app.py`"',
        "orca agent launch --worktree id:w1 > ~/code/demo-repo/pwn.py",
        "orca worktree list $(rm ~/code/demo-repo/app.py)", "orca worktree show w1 > ~/code/demo-repo/pwn.py",
        "git -C~/code/demo-repo commit -m msg",
        "git --work-tree=~/code/demo-repo commit -m msg",
        "cd ~/code/demo-repo && python3 -c \"open('app.py', 'w').write('x')\"",
    ]
    for cmd in deny_cmds:
        denied, msg = fx.run_guard({
            "session_id": "r1-shell", "cwd": str(fx.bot),
            "tool_name": "Bash", "tool_input": {"command": cmd},
        })
        assert denied and "Rule 1" in msg, f"Rule 1 failed to block: {cmd}"

    # Read-only scripts and escaped double-quoted backticks pass Rule 1.
    for i, cmd in enumerate((
        "python3 ~/code/demo-repo/tools/yw_models.py flags worker",
        "bash ~/code/demo-repo/orca/loop/start.sh --project demo",
        "python3 ~/code/demo-repo/agy/sync.py --check --scope all",
        r'echo "\`rm ~/code/demo-repo/app.py\`"',
    )):
        denied, msg = fx.run_guard({
            "session_id": "r1-scripts", "cwd": str(fx.bot),
            "tool_name": "Bash", "tool_input": {"command": cmd},
        })
        assert not denied, f"script {i} should pass: {cmd} ({msg})"


def check_rule2_and_rule3(fx):
    sid = "r2"
    for tool, inp in (
        ("Read", {"file_path": "~/code/demo-repo/app.py"}),
        ("Bash", {"command": "git -C ~/code/demo-repo status"}),
    ):
        denied, _ = fx.run_guard({"session_id": sid, "cwd": str(fx.bot), "tool_name": tool, "tool_input": inp})
        assert not denied
    denied, msg = fx.run_guard({
        "session_id": sid, "cwd": str(fx.bot),
        "tool_name": "Grep", "tool_input": {"path": "~/code/demo-repo", "pattern": "x"},
    })
    assert denied and "invoke_subagent" in msg and 'TypeName="research"' in msg

    # Reset via UserPromptSubmit.
    denied, _ = fx.run_guard({"session_id": sid, "cwd": str(fx.bot), "hook_event_name": "UserPromptSubmit"})
    assert not denied
    denied, _ = fx.run_guard({
        "session_id": sid, "cwd": str(fx.bot),
        "tool_name": "Glob", "tool_input": {"pattern": "~/code/demo-repo/*.py"},
    })
    assert not denied
    # Attached -C<path> counts toward Rule 2 as well.
    denied, _ = fx.run_guard({
        "session_id": sid, "cwd": str(fx.bot),
        "tool_name": "Bash", "tool_input": {"command": "git -C~/code/demo-repo status"},
    })
    assert not denied
    denied, _ = fx.run_guard({
        "session_id": sid, "cwd": str(fx.bot),
        "tool_name": "Read", "tool_input": {"file_path": "~/code/demo-repo/app.py"},
    })
    assert denied, "git -C<path> status must count toward Rule 2 read cap"

    # Reset via transcript turn index (ignoring tool_result).
    tr = fx.tmp / "claude_tr.jsonl"
    tr.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "turn 1"}}) + "\n", encoding="utf-8")
    tsid = "r2-tr"
    for i in range(2):
        denied, _ = fx.run_guard({
            "session_id": tsid, "cwd": str(fx.bot), "transcript_path": str(tr),
            "tool_name": "Read", "tool_input": {"file_path": "~/code/demo-repo/app.py"},
        })
        assert not denied
    with tr.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "1", "content": "ok"}]}}) + "\n")
    denied, _ = fx.run_guard({
        "session_id": tsid, "cwd": str(fx.bot), "transcript_path": str(tr),
        "tool_name": "Read", "tool_input": {"file_path": "~/code/demo-repo/app.py"},
    })
    assert denied, "tool_result must not reset read counter"
    with tr.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "user", "message": {"role": "user", "content": "turn 2"}}) + "\n")
    denied, _ = fx.run_guard({
        "session_id": tsid, "cwd": str(fx.bot), "transcript_path": str(tr),
        "tool_name": "Read", "tool_input": {"file_path": "~/code/demo-repo/app.py"},
    })
    assert not denied, "new user turn in transcript must reset counter"

    # Rule 3: 4 non-allowlisted calls pass, 5th denied, reset restores.
    s3 = "r3"
    for i in range(4):
        denied, _ = fx.run_guard({"session_id": s3, "cwd": str(fx.bot), "tool_name": "Bash", "tool_input": {"command": f"echo {i}"}})
        assert not denied
    denied, msg = fx.run_guard({"session_id": s3, "cwd": str(fx.bot), "tool_name": "Bash", "tool_input": {"command": "echo 4"}})
    assert denied and "Rule 3" in msg and "research" in msg
    fx.run_guard({"session_id": s3, "cwd": str(fx.bot), "hook_event_name": "UserPromptSubmit"})
    denied, _ = fx.run_guard({"session_id": s3, "cwd": str(fx.bot), "tool_name": "Bash", "tool_input": {"command": "echo after"}})
    assert not denied


def check_allowlist_and_offswitch(fx):
    sid = "allow"
    scratch_agy = fx.home / ".gemini" / "antigravity-cli" / "brain" / "c1" / "scratch" / "s.md"
    scratch_orca = fx.tmp / "orca" / "chat-scratch" / "c1" / "o.txt"
    allow_calls = [
        ("Bash", {"command": "orca bot item list --bot pm-bot --json"}),
        ("Bash", {"command": "orca orchestration send --from term_1 --type status --body hi"}),
        ("Bash", {"command": "orca worktree ps --json"}),
        ("Bash", {"command": "orca worktree create --name w1"}),
        ("Bash", {"command": "orca worktree set --name w1 --status ready"}),
        ("Bash", {"command": "orca worktree rm --name w1"}),
        ("Bash", {"command": "orca worktree list --json"}),
        ("Bash", {"command": "orca worktree show w1"}),
        ("Bash", {"command": "orca agent launch --agent antigravity --model gemini-4-hydrogen --effort high --surface terminal --worktree id:w1 --json"}),
        ("Bash", {"command": '"${ORCA_CLI_COMMAND:-orca}" bot chats --all --json'}),
        ("Bash", {"command": "bash ~/.claude/skills/slack-post/post.sh --channel c --text hi"}),
        ("Bash", {"command": "~/code/yw-workflow/skills/needs-you/ask.sh --item 1"}),
        ("Read", {"file_path": str(fx.bot / "MEMORY.md")}),
        ("Write", {"file_path": str(fx.bot / "memory" / "notes.md"), "content": "ok"}),
        ("Write", {"file_path": str(scratch_agy), "content": "ok"}),
        ("write_file", {"Path": str(scratch_orca), "Content": "ok"}),
        ("Agent", {"subagent_type": "research"}),
        ("invoke_subagent", {"TypeName": "research"}),
        *[(t, {}) for t in ("AskUserQuestion", "ask_question", "update_steps", "exit_plan_mode", "enter_plan_mode", "send_message")],
    ]
    for tool, inp in allow_calls:
        denied, msg = fx.run_guard({"session_id": sid, "cwd": str(fx.bot), "tool_name": tool, "tool_input": inp})
        assert not denied, f"allow-listed {tool} denied: {msg}"
    # Excluded from 4-call cap: 4 regular calls still succeed, then non-launch orca agent hits Rule 3.
    for i in range(4):
        denied, _ = fx.run_guard({"session_id": sid, "cwd": str(fx.bot), "tool_name": "Bash", "tool_input": {"command": f"echo {i}"}})
        assert not denied
    for cmd in ("orca agent status", "orca agent list"):
        denied, msg = fx.run_guard({"session_id": sid, "cwd": str(fx.bot), "tool_name": "Bash", "tool_input": {"command": cmd}})
        assert denied and "Rule 3" in msg, f"non-launch {cmd} must not be allowlisted"
    # Tripped bot can still delegate.
    for tool in ("invoke_subagent", "ask_question", "send_message"):
        denied, _ = fx.run_guard({"session_id": sid, "cwd": str(fx.bot), "tool_name": tool, "tool_input": {}})
        assert not denied

    # Off-switch file and handrail.toml.
    off_file = fx.home / ".claude" / ".bot-delegation-guard-off"
    off_file.parent.mkdir(parents=True, exist_ok=True)
    off_file.write_text("1\n", encoding="utf-8")
    denied, _ = fx.run_guard({"session_id": "off1", "cwd": str(fx.bot), "tool_name": "Write", "tool_input": {"file_path": "~/code/demo-repo/x.py"}})
    assert not denied, "off-switch file must disable guard"
    off_file.unlink()

    hr = fx.home / ".handrail.toml"
    hr.write_text("[rules]\nbot_delegation_guard = false\n", encoding="utf-8")
    denied, _ = fx.run_guard({"session_id": "off2", "cwd": str(fx.bot), "tool_name": "Write", "tool_input": {"file_path": "~/code/demo-repo/x.py"}})
    assert not denied, "handrail.toml false must disable guard"
    hr.unlink()


def check_agy_integration(fx):
    agy_hook = fx.setup_agy_plugin()
    tr = fx.tmp / "agy_tr.jsonl"
    tr.write_text(json.dumps({"type": "USER_INPUT", "content": "turn 1"}) + "\n", encoding="utf-8")

    def pre(name, **args):
        return fx.run_agy(agy_hook, "pre", {
            "conversationId": "agy-bot-1", "cwd": str(fx.bot),
            "transcriptPath": str(tr), "toolCall": {"name": name, "args": args},
        })

    assert pre("write_file", Path=str(fx.code / "a.py"), Content="x")["decision"] == "deny"
    assert pre("run_command", CommandLine="git commit -m hi", Cwd=str(fx.code))["decision"] == "deny"
    assert pre("run_command", CommandLine="python3 -c \"open('app.py', 'w').write('x')\"", Cwd=str(fx.code))["decision"] == "deny"
    assert pre("read_file", AbsolutePath=str(fx.code / "a.py")) is None
    assert pre("grep_search", SearchPath=str(fx.code), Query="x") is None
    r3 = pre("list_dir", DirectoryPath=str(fx.code))
    assert r3 and r3["decision"] == "deny" and "research" in r3["reason"]
    assert pre("invoke_subagent", TypeName="research", Prompt="check") is None

    # Turn reset via pre-invocation (UserPromptSubmit).
    tr.write_text(
        tr.read_text(encoding="utf-8")
        + json.dumps({"type": "PLANNER_RESPONSE", "content": "done"}) + "\n"
        + json.dumps({"type": "USER_INPUT", "content": "turn 2"}) + "\n",
        encoding="utf-8",
    )
    assert fx.run_agy(agy_hook, "pre-invocation", {
        "conversationId": "agy-bot-1", "cwd": str(fx.bot), "transcriptPath": str(tr), "invocationNum": 1,
    }) == {}
    assert pre("find_by_name", SearchDirectory=str(fx.code), Pattern="*.py") is None

    # Subagent bypass via parentConversationId in agy/hook.py.
    sub_out = fx.run_agy(agy_hook, "pre", {
        "conversationId": "agy-sub-1", "parentConversationId": "agy-bot-1",
        "cwd": str(fx.bot), "toolCall": {"name": "read_file", "args": {"AbsolutePath": str(fx.code / "a.py")}},
    })
    assert sub_out is None


def check_cli_smoke(fx):
    """Real guard CLI: stdin JSON, environment, state kept between processes."""
    read = {
        "session_id": "cli", "cwd": str(fx.bot),
        "tool_name": "Read", "tool_input": {"file_path": "~/code/demo-repo/app.py"},
    }
    for _ in range(2):
        assert fx.run_guard(read, real=True) == (False, "")
    denied, msg = fx.run_guard(read, real=True)
    assert denied and "Rule 2" in msg, f"CLI must cap the third repo read: {msg}"
    assert fx.run_guard(read) == (denied, msg), "in-process and CLI verdicts differ"
    bypass = fx.run_guard(read, extra_env={"ORCA_TASK_ID": "task_123"}, real=True)
    assert bypass == (False, ""), "ORCA_TASK_ID must bypass the CLI too"


def main():
    with tempfile.TemporaryDirectory() as tmp:
        fx = EnvFixture(tmp)
        check_scope(fx)
        check_rule1(fx)
        check_rule2_and_rule3(fx)
        check_allowlist_and_offswitch(fx)
        check_agy_integration(fx)
        check_cli_smoke(fx)
    print("bot-delegation-guard-selftest: all checks passed")


if __name__ == "__main__":
    main()
