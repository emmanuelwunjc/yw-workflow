#!/usr/bin/env python3
"""Self-test for agy tool_calls in turn_entries, ask_question and [orca_bot] config."""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "hooks"))

failures = []


def check(name, ok, detail=""):
    if not ok:
        failures.append(f"{name}: {detail}")


def load_module(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_jsonl(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def planner(content=None, calls=None, **extra):
    row = {"type": "PLANNER_RESPONSE", **extra}
    if content is not None:
        row["content"] = content
    if calls is not None:
        row["tool_calls"] = calls
    return row


USER = {"type": "USER_INPUT", "content": "grill me"}
ASK = {"name": "ask_question", "args": {"questions": []}}
RUN = {"name": "run_command", "args": {"CommandLine": "ls"}}


def assistant_blocks(hook, tmp, rows):
    path = write_jsonl(tmp / "transcript.jsonl", [USER, *rows])
    entries = hook.turn_entries(str(path))
    found = [e for e in entries if (e.get("message") or {}).get("role") == "assistant"]
    check("assistant entry type", all(e.get("type") == "assistant" for e in found), found)
    return [b for e in found for b in e["message"]["content"]]


def use(call, key="args"):
    return {"type": "tool_use", "name": call["name"], "input": call[key]}


def test_turn_entries(hook, tmp):
    got = assistant_blocks(hook, tmp, [planner("Picking", [ASK, RUN])])
    check("text and tool_use", got == [{"type": "text", "text": "Picking"}, use(ASK), use(RUN)], got)

    for content in (None, ""):
        got = assistant_blocks(hook, tmp, [planner(content, [ASK]), planner("Done")])
        check(f"tool-only step, content={content!r}",
              got == [use(ASK), {"type": "text", "text": "Done"}], got)

    for key in ("args", "arguments", "input"):
        call = {"name": "run_command", key: json.dumps(RUN["args"])}
        got = assistant_blocks(hook, tmp, [planner(calls=[call])])
        check(f"JSON-string {key}", got == [use(RUN)], got)

    bad = [None, "x", 3, {}, {"name": 5}, {"name": ""},
           {"name": "a", "args": "{not json"}, {"name": "b", "args": "[1]"},
           {"name": "c", "args": None}, {"name": "d"}]
    got = assistant_blocks(hook, tmp, [planner(calls=bad)])
    check("malformed calls", got == [{"type": "tool_use", "name": n, "input": {}}
                                     for n in "abcd"], got)
    for calls in ("junk", {"name": "a"}, 7):
        got = assistant_blocks(hook, tmp, [planner("hi", calls)])
        check(f"non-list tool_calls {calls!r}", got == [{"type": "text", "text": "hi"}], got)
    check("empty step emits nothing", assistant_blocks(hook, tmp, [planner("", [])]) == [])


def test_truncated(hook, tmp):
    short = write_jsonl(tmp / "transcript.jsonl",
                        [USER, planner(calls=[], truncated_fields=["tool_calls"])])
    write_jsonl(tmp / "transcript_full.jsonl", [USER, planner(calls=[ASK])])
    steps = hook._load_steps(str(short))
    check("truncated tool_calls reads full", steps[-1].get("tool_calls") == [ASK], steps)


def test_guard(guard, hook, tmp):
    guard.STATE_DIR = tmp / "state"
    guard.STATE_DIR.mkdir()
    for tool, rows, blocked in (
        ("ask_question", [planner("Which one? A or B?", [ASK])], False),
        ("tool-only ask_question", [planner(calls=[ASK]), planner("Which one?")], False),
        ("prose only", [planner("Which one? A or B?")], True),
    ):
        sid = tool.replace(" ", "-")
        (guard.STATE_DIR / f"{sid}.grill").write_text("1")
        entries = hook.turn_entries(str(write_jsonl(tmp / "in.jsonl", [USER, *rows])))
        path = write_jsonl(tmp / "claude.jsonl", entries)
        got = guard.check({"transcript_path": str(path), "session_id": sid})
        check(f"grill guard: {tool}", (got.get("decision") == "block") is blocked, got)


def test_config(tmp):
    cfg = load_module("handrail_config", "hooks/handrail_config.py")
    home, repo = tmp / "home", tmp / "repo"
    home.mkdir()
    repo.mkdir()
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(home)
    keys = ("boss_bot", "boss_bot_names", "allow_bot_item_cjk", "cjk_bots",
            "cjk_repos")
    rules = ("bot_needs_you_guard", "bot_relay_sync_guard")

    policy = cfg.load(cwd=repo)
    check("rule defaults", all(policy.enabled(r) for r in rules))
    got = [policy.value("orca_bot", k) for k in keys]
    check("orca_bot defaults", got == ["", [], False, [], []], got)

    (home / ".handrail.toml").write_text(
        "[rules]\nbot_needs_you_guard = false\nbot_relay_sync_guard = false\n"
        '[orca_bot]\nboss_bot = "lead"\nboss_bot_names = ["lead", "chief"]\n'
        'allow_bot_item_cjk = true\ncjk_bots = ["demo-bot"]\n'
        'cjk_repos = ["demo-notes-repo"]\n', encoding="utf-8")
    with contextlib.redirect_stderr(io.StringIO()) as err:
        policy = cfg.load(cwd=repo)
    check("no unknown key warning", "unknown key" not in err.getvalue(), err.getvalue())
    check("rule overrides", not any(policy.enabled(r) for r in rules))
    got = [policy.value("orca_bot", k) for k in keys]
    check("orca_bot overrides",
          got == ["lead", ["lead", "chief"], True, ["demo-bot"], ["demo-notes-repo"]], got)


def main():
    hook = load_module("agy_hook", "agy/hook.py")
    guard = load_module("claude_md_guard", "hooks/claude-md-guard.py")
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        test_turn_entries(hook, tmp)
        test_truncated(hook, tmp)
        # Keeps the guard on defaults, whatever the machine's own config says.
        guard.handrail_config = None
        test_guard(guard, hook, tmp)
        test_config(tmp)
    for line in failures:
        print("FAIL", line)
    print(f"agy-turn-tools selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
