#!/usr/bin/env python3
"""Shared fixtures for hooks/bot-handover-selftest.py (issue #336, #458).

Each Env() makes a temp HOME with one bot home at ~/.orca/bots/demo-app/, a
fake transcript, and a stub `orca` (through ORCA_CLI_COMMAND) that answers
`orca bot chats --all --json` the way Orca does from inside a bot's chat.
run() calls the hook's main(stdin_text, now) the way Claude Code calls it.
For speed, run() loads the hook once, answers the stub's routine calls in
process and skips handrail_config's git lookup. The stub still runs as a real
subprocess for the first call, a "fail" chat and a hang.
The name has no `-selftest.` in it, so the CI loop over
./hooks/*-selftest.* never runs this file on its own.
"""
import atexit
import functools
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import types

HOOK = pathlib.Path(__file__).resolve().parent.parent / "bot-handover.py"
LIMIT = 300000   # the wind-down line: 30% of the 1M window of MODEL
MODEL = "claude-opus-5-5"
NEAR = 250000    # past near_percent (80) of the limit, under the limit
HOUR = 3600
T0 = 1_790_000_000.0
NEW_CHAT = "orca bot new-chat"
FILE = "HANDOFF.md"

failures = []
cases = 0
_stub_smoked = False  # has one call gone through the real stub yet?
_MISSING = object()   # a hook attribute that did not exist before a patch

# What `orca bot chats --all --json` says about the chat it runs from.
SELF_ROWS = {
    "home": {"home": True, "self": True, "closed": False},
    "side": {"home": False, "self": True, "closed": False},
    "replaced": {"home": False, "self": True, "closed": True},
    "closed_home": {"home": True, "self": True, "closed": True},
    "no_self": {"home": True, "self": False, "closed": False},
}


@functools.lru_cache(maxsize=None)
def load_hook():
    """The hook module, one per process. Env.run_raw() undoes its patches."""
    spec = importlib.util.spec_from_file_location("bot_handover", HOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))


def usage_line(tokens, model=MODEL):
    return json.dumps({"type": "assistant", "timestamp": iso(T0), "message": {
        "role": "assistant", "model": model,
        "content": [{"type": "text", "text": "ok"}],
        "usage": {"input_tokens": 4, "cache_creation_input_tokens": 1000,
                  "cache_read_input_tokens": tokens - 1004}}})


class Env:
    """A temp HOME with a bot home, its memory folder, transcript, and stub
    orca. `chat` is a SELF_ROWS key, or "fail" for an orca that errors."""

    def __init__(self, tokens, chat_age_hours, chat="home", start_stamp=None,
                 model=MODEL, prompt="hi"):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        atexit.register(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.bot = self.home / ".orca" / "bots" / "demo-app"
        (self.bot / "memory").mkdir(parents=True)
        (self.bot / "bot.json").write_text('{"name": "DemoBot"}')
        (self.bot / "SOUL.md").write_text("# DemoBot\n")
        (self.bot / "MEMORY.md").write_text("# Memory\n")
        self.start = T0 - chat_age_hours * HOUR
        first = json.dumps({"type": "user",
                            "timestamp": start_stamp or iso(self.start),
                            "message": {"role": "user", "content": prompt}})
        self.transcript = self.tmp / "t.jsonl"
        self.transcript.write_text(first + "\n" + usage_line(tokens, model) + "\n")
        self.orca = self.tmp / "orca"
        self.calls = self.tmp / "orca-calls"
        self.set_chat(chat)

    def set_chat(self, chat, extra_rows=(), hang=False):
        """`chat` is a SELF_ROWS key, or "fail". extra_rows are added as they
        are. hang makes the stub sleep before it answers."""
        if chat == "fail":
            body = '{"ok": false, "error": {"code": "invalid_argument"}}'
        else:
            rows = [{"id": "other", "title": "Home" if chat != "home" else "x",
                     "home": chat != "home", "self": False, "closed": False},
                    dict(SELF_ROWS[chat], id="me", title="this chat"),
                    *extra_rows]
            body = json.dumps({"ok": True, "result": {"bot": "DemoBot",
                                                      "chats": rows}})
        # What run_raw() answers in process. None: the real stub must run.
        self.answer = None if chat == "fail" or hang else body + "\n"
        self.orca.write_text("#!/bin/sh\necho \"$*\" >> '%s'\n%scat <<'END'\n"
                             "%s\nEND\n" % (self.calls, "exec sleep 5\n" * hang, body))
        self.orca.chmod(0o755)

    def config(self, text):
        (self.home / ".handrail.toml").write_text(text)

    def handoff(self, name=FILE, age_hours=0.5, pointer=True,
                content="# Handoff\n"):
        path = self.bot / "memory" / name
        path.write_text(content)
        mtime = T0 - age_hours * HOUR
        os.utime(path, (mtime, mtime))
        if pointer:
            with open(self.bot / "MEMORY.md", "a") as fh:
                fh.write("- Current Home Chat handover: memory/%s\n" % name)

    def orca_calls(self):
        return self.calls.read_text().count("\n") if self.calls.exists() else 0

    def _run_hook_command(self, argv, **kwargs):
        """The hook's subprocess.run. A routine stub call is answered here and
        recorded in the calls file as the stub would record it."""
        global _stub_smoked
        real = (not _stub_smoked or self.answer is None
                or argv[0] != str(self.orca))
        _stub_smoked = True
        if real:
            return subprocess.run(argv, **kwargs)
        with open(self.calls, "a") as fh:
            fh.write(" ".join(argv[1:]) + "\n")
        return subprocess.CompletedProcess(argv, 0, stdout=self.answer)

    def run_raw(self, cwd=None, event="UserPromptSubmit", hook_attrs=None,
                **extra):
        data = {"session_id": "s1", "transcript_path": str(self.transcript),
                "cwd": str(cwd or self.bot), "hook_event_name": event}
        data.update(extra)
        saved = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE", "ORCA_CLI_COMMAND")}
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(self.home)
        os.environ["ORCA_CLI_COMMAND"] = str(self.orca)
        hook = load_hook()
        fake = types.SimpleNamespace(run=self._run_hook_command,
                                     SubprocessError=subprocess.SubprocessError)
        patches = dict({"subprocess": fake}, **(hook_attrs or {}))
        attrs = {k: getattr(hook, k, _MISSING) for k in patches}
        config = hook.handrail_config  # shared with context_handoff_windows
        git_root = config._git_root
        try:
            config._git_root = lambda start: None  # no git spawn per load()
            for key, val in patches.items():
                setattr(hook, key, val)
            out = hook.main(json.dumps(data), T0)
        finally:
            config._git_root = git_root
            for key, val in attrs.items():
                if val is _MISSING:
                    delattr(hook, key)
                else:
                    setattr(hook, key, val)
            for key, val in saved.items():
                if val is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = val
        return json.loads(out) if out else None

    def run(self, cwd=None, event="UserPromptSubmit", hook_attrs=None,
            **extra):
        parsed = self.run_raw(cwd=cwd, event=event, hook_attrs=hook_attrs,
                              **extra)
        if not parsed:
            return None
        return parsed["hookSpecificOutput"]["additionalContext"]

    def append_entries(self, *entries):
        with open(self.transcript, "a") as fh:
            for entry in entries:
                fh.write(json.dumps(entry) + "\n")

    def add_reply_tool(self, cmd, ok=True, result="messageId=msg_1", tool_id="t1"):
        self.append_entries(
            {"type": "assistant", "timestamp": iso(T0), "message": {
                "role": "assistant", "model": MODEL,
                "content": [{"type": "tool_use", "id": tool_id, "name": "Bash",
                             "input": {"command": cmd}}]}},
            {"type": "user", "timestamp": iso(T0), "message": {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": tool_id,
                             "is_error": not ok, "content": result}]}})

    def run_pre(self, cmd, cwd=None, **extra):
        parsed = self.run_raw(cwd=cwd, event="PreToolUse", tool_name="Bash",
                              tool_input={"command": cmd}, **extra)
        if not parsed:
            return None, None
        out = parsed["hookSpecificOutput"]
        return out.get("permissionDecision"), out.get("permissionDecisionReason")


def check(name, cond, detail=""):
    global cases
    cases += 1
    failures.extend([] if cond else ["%s %s" % (name, detail)])


def finish():
    if failures:
        print("bot-handover-selftest: %d of %d cases failed"
              % (len(failures), cases))
        for f in failures:
            print("  FAIL " + f)
        sys.exit(1)
    print("bot-handover-selftest: %d cases pass" % cases)


def asks_file(text):
    return (text is not None and "memory/HANDOFF.md" in text
            and "memory/archive/handoff-" in text and NEW_CHAT not in text)


def asks_new_chat(text, name=FILE):
    return text is not None and NEW_CHAT in text and "memory/" + name in text


NEW_CHAT_MATCH_CASES = (
    "orca bot new-chat",
    "/usr/local/bin/orca bot new-chat",
    "ORCA_FOO=1 orca bot new-chat",
    '"${ORCA_CLI_COMMAND:-orca}" bot new-chat',
    "orca bot new-chat --bot x",
    "orca --bot x bot new-chat",
    "orca --bot=x bot new-chat",
    "echo hi && orca bot new-chat",
    "false || orca bot new-chat",
    "echo hi&&orca bot new-chat",
    "false||orca bot new-chat",
    "echo hi |& orca bot new-chat",
    "case x in y) echo a ;; esac; orca bot new-chat",
    "(echo hi && orca bot new-chat)",
    "$(orca bot new-chat)",
    "echo a || (echo b && orca bot new-chat)",
    "echo hi 2>&1 && orca bot new-chat",
    "echo foo#bar && orca bot new-chat",
    "# comment && ignored\norca bot new-chat",
)

NEW_CHAT_NOMATCH_CASES = (
    "# comment && orca bot new-chat",
    "# comment || orca bot new-chat",
    "# comment ; orca bot new-chat",
    "# comment |& orca bot new-chat",
    "echo hi # comment && orca bot new-chat",
    'echo "&&" orca bot new-chat',
    "echo '||' orca bot new-chat",
    'echo ";" orca bot new-chat',
    'echo "|" orca bot new-chat',
    r"echo \&\& orca bot new-chat",
    '"echo hi && orca bot new-chat"',
    "echo hi && orca bot list",
    "echo hi && orca bot new-chat --help",
    "echo hi && echo orca bot new-chat",
    'echo hi || grep "orca bot new-chat"',
)
