#!/usr/bin/env python3
"""Self-test: hooks read their input as UTF-8, whatever the encoding of the computer is.

Each hook runs as a child process whose standard input has another encoding.
Its answer for text outside ASCII must be its answer for plain ASCII. The last
part checks tools/stdin_check.py, which check-repo.py uses.

Run: python3 hooks/tests/hook-input-utf8-selftest.py
"""
import importlib.util
import itertools
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOKS = ROOT / "hooks"
sys.path.insert(0, str(ROOT / "agy"))
import installed  # noqa: E402

FOLDER = tempfile.TemporaryDirectory(prefix="hook-input-utf8-")
TMP = Path(os.path.realpath(FOLDER.name))
HOME, REPO = TMP / "home", TMP / "repo"
BOT = HOME / ".orca" / "bots" / "helper"
CHIEF = TMP / "chief"
AGY = TMP / "agy" / "hook.py"  # a copy beside its own paths.json, as an install has it
# One string holds all the test characters. Keep this order.
WORD = "\U0001f389\u00e9\u4e2d\u2019"
PLAIN = "a"
# These give a notice: for them, to act is to say something.
NOTICE = ("agy-repo-bridge.py", "bot-handover.py", "context-handoff.py", "handoff-freshness.py", "module-size.py")
ORCA = TMP / "orca"  # a fake CLI, for the hooks that ask Orca
SESSIONS = itertools.count()
FAILS = []


def git(*args):
    subprocess.run(["git", "-C", str(REPO), "-c", "user.name=t", "-c", "user.email=t@t",
                    "-c", "commit.gpgsign=false", "-c", "core.hooksPath=", *args],
                   check=True, capture_output=True)


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def lines(*entries):
    return "".join(json.dumps(entry) + "\n" for entry in entries)


def setup():
    REPO.mkdir(parents=True)
    git("init", "-q", "-b", "main")
    git("remote", "add", "origin", "git@github.com:acme/demo.git")
    put(REPO / "CLAUDE.md", "one\n")
    put(REPO / "AGENTS.md", "two\n")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("checkout", "-q", "-b", "feat/x")
    put(REPO / "a.py", "x = 1\n")
    git("add", "a.py")
    git("commit", "-q", "-m", "work")
    put(REPO / ".env", "A=1\n")
    put(REPO / "big.py", "x = 1\n" * 401)  # module-size.py counts the saved file
    put(REPO / "small.py", "x = 1\n")
    put(HOME / ".handrail.toml",
        '[rules]\nslack_language = true\n[orca_bot]\nboss_bot = "chief"\n')
    for folder, name in ((BOT, "helper"), (CHIEF, "chief")):
        put(folder / "bot.json", json.dumps({"name": name}))
        put(folder / "SOUL.md", "soul\n")
    put(BOT / "MEMORY.md", "# Memory\n\n- [FACT] first\n")
    (HOME / "code" / "demo-repo").mkdir(parents=True)
    put(TMP / "asks.jsonl", lines(
        {"type": "user", "uuid": "u1", "message": {"role": "user", "content": "look"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}}))
    put(TMP / "full.jsonl", lines({"type": "assistant", "isSidechain": False, "message": {
        "role": "assistant", "model": "claude-opus-5-5", "usage": {
            "input_tokens": 900000, "output_tokens": 1}}}))
    item = {"number": 7, "title": "t", "status": "needs_you"}
    put(ORCA, "#!%s\nprint(%r)\n" % (sys.executable,
                                     json.dumps({"result": {"items": [item], "nextCursor": None}})))
    ORCA.chmod(0o755)
    put(TMP / "bin" / "gh", "#!/bin/sh\nexit 1\n").chmod(0o755)
    for name in installed.COPIED:
        put(AGY.parent / name, (ROOT / "agy" / name).read_text(encoding="utf-8"))
    put(AGY.parent / "paths.json", json.dumps({
        "hooks": str(HOOKS), "claude_hooks_dir": str(TMP / "none"), "english_only": None,
        "state": str(TMP / "state"), "sync_script": str(ROOT / "agy" / "sync.py"),
        "default_negation": False, "enable_ste_guard": False}))


def environment():
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ORCA_", "YW_", "AGY_", "GH_", "CLAUDE_", "SKIP_"))
           and k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    env.update(HOME=str(HOME), USERPROFILE=str(HOME), PYTHONIOENCODING="gbk:surrogateescape",
               PYTHONDONTWRITEBYTECODE="1", YW_HARNESS_STATE_DIR=str(TMP / "state"),
               YW_ISSUE_TEMPLATE_NO_REMOTE="1", YW_PR_TEMPLATE_NO_REMOTE="1",
               ORCA_CLI_COMMAND=str(ORCA), TMPDIR=str(TMP), GH_HOST="invalid.invalid", GH_TOKEN="x",
               PATH=str(TMP / "bin") + os.pathsep + env.get("PATH", ""))
    return env


def bash(command, **extra):
    return dict({"tool_name": "Bash", "cwd": str(REPO), "tool_input": {"command": command}}, **extra)


def tool(name, cwd=REPO, **tool_input):
    return {"tool_name": name, "cwd": str(cwd), "tool_input": tool_input}


def agy(command):
    return {"toolCall": {"name": "run_command", "args": {"CommandLine": command, "Cwd": str(REPO)}},
            "workspacePaths": [str(REPO)]}


def stop(cwd, transcript, message, **extra):
    return dict({"hook_event_name": "Stop", "cwd": str(cwd), "last_assistant_message": message,
                 "transcript_path": str(TMP / transcript)}, **extra)


# (hook, arguments, payload it acts on, payload it leaves alone)
def command_row(hook, command, harmless="echo ok", args=()):
    return (hook, args, lambda w: bash("echo %s| %s" % (w, command)),
            lambda w: bash("echo %s| %s" % (w, harmless)))


def rows():
    table = [
        command_row("branch-name-guard.py", "git checkout -b Bad_Name", "git status"),
        command_row("tmp-body-guard.py", "gh pr create --body-file /tmp/b.md", "gh pr list"),
        command_row("zsh-trap-guard.py", "for v in $VAR; do :; done"),
        command_row("run-length-guard.py", "go test -fuzz=FuzzParse ./p", "go test -fuzz=FuzzParse -fuzztime=9s ./p"),
        command_row("needs-you-atomicity-guard.py",
                    "orca bot item set 7 --status needs-you --ask 'Keep A? Or pick B?'",
                    "orca bot item set 7 --status needs-you --ask 'Keep A?'"),
        command_row("issue-template-guard.py", "gh issue create -t x", "gh issue list"),
        command_row("pr-template-guard.py", "gh pr create -t x", "gh pr list"),
        command_row("loop1-plan-guard.py", "git checkout -b fix/6-x", "git status"),
        command_row("no-email-send.py", "curl smtp://smtp.gmail.com"),
        command_row("require-code-review.py", 'cd "$DIR" && gh pr merge 1', "gh pr list"),
        command_row("no-ai-attribution.py",
                    'git commit -m "x\n\nCo-Authored-By: Claude <noreply@anthropic.com>"',
                    'git commit -m "x"'),
        command_row("pii-env-guard.py", "git add -f .env", "git status"),
        command_row("git-safety-guard.sh", "git push --force origin main", "git status"),
        command_row("slack-language.py", "orca slack post '#general' --text '\u4f60\u597d\u4e16\u754c'",
                    "orca slack post '#general' --text 'hello'"),
        ("model-rule.py", (), lambda w: tool("Agent", prompt=w, subagent_type="fork"),
         lambda w: tool("Read", file_path=w)),
        ("light-mode-only.py", (),
         lambda w: tool("Write", file_path=str(REPO / "a.css"),
                        content="/* %s */ @media (prefers-color-scheme: dark) {}" % w),
         lambda w: tool("Write", file_path=str(REPO / "a.css"), content="/* %s */" % w)),
        ("module-size.py", (),
         lambda w: dict(tool("Write", file_path=str(REPO / "big.py"), content=w),
                        hook_event_name="PostToolUse"),
         lambda w: dict(tool("Write", file_path=str(REPO / "small.py"), content=w),
                        hook_event_name="PostToolUse")),
        ("memory-write-guard.py", (),
         lambda w: tool("Write", BOT, file_path=str(BOT / "MEMORY.md"), content=w),
         lambda w: tool("Write", BOT, file_path=str(BOT / "notes.md"), content=w)),
        ("bot-delegation-guard.py", (),
         lambda w: tool("Write", BOT, file_path=str(HOME / "code" / "demo-repo" / "a.py"), content=w),
         lambda w: tool("Read", BOT, file_path=str(BOT / "notes.md"), content=w)),
        ("claude-md-guard.py", ("check",),
         lambda w: stop(REPO, "asks.jsonl", "%s \u2014 b" % w),
         lambda w: stop(REPO, "asks.jsonl", "%s." % w)),
        ("handoff-freshness.py", (),
         lambda w: stop(REPO, "asks.jsonl", w), lambda w: stop(HOME, "asks.jsonl", w)),
        ("context-handoff.py", (),
         lambda w: {"hook_event_name": "UserPromptSubmit", "prompt": w,
                    "transcript_path": str(TMP / "full.jsonl")},
         lambda w: {"hook_event_name": "UserPromptSubmit", "prompt": w}),
        ("bot-handover.py", (),
         lambda w: {"hook_event_name": "SessionStart", "cwd": str(BOT), "prompt": w},
         lambda w: {"hook_event_name": "SessionStart", "cwd": str(REPO), "prompt": w}),
        ("agy-repo-bridge.py", (),
         lambda w: {"cwd": str(REPO), "prompt": w}, lambda w: {"cwd": str(HOME), "prompt": w}),
        (str(AGY), ("pre",),
         lambda w: agy("echo %s| git checkout -b Bad_Name" % w),
         lambda w: agy("echo %s| git status" % w)),
    ]
    if os.name != "nt":  # these two ask the fake CLI, which Windows cannot start
        table += [
            ("bot-needs-you-guard.py", (),
             lambda w: stop(BOT, "asks.jsonl", "%s. Should I merge it now?" % w),
             lambda w: stop(BOT, "asks.jsonl", "%s. Done." % w)),
            command_row("bot-relay-sync-guard.py",
                        "orca orchestration send --to bot:peer --type handoff --subject s"),
        ]
        relay = table[-1]
        table[-1] = (relay[0], relay[1], *(
            lambda w, make=make: dict(make(w), cwd=str(CHIEF)) for make in relay[2:]))
    return table


def answer(hook, args, payload, escaped, note):
    """Did the hook act: refuse, block, or (for a notice hook) say something."""
    payload = dict(payload, session_id="s%d" % next(SESSIONS))
    if note is not None:
        payload["note"] = note + '"'
    script = HOOKS / hook
    command = ["bash", str(script)] if script.suffix == ".sh" else [sys.executable, str(script)]
    done = subprocess.run(command + list(args), env=environment(),
                          cwd=TMP if hook == "agy-repo-bridge.py" else payload.get("cwd") or REPO,
                          input=json.dumps(payload, ensure_ascii=escaped).encode("utf-8"),
                          capture_output=True, timeout=60)
    out = done.stdout.decode("utf-8", errors="replace")
    if b"Traceback" in done.stderr:
        return "crash"
    if hook in NOTICE:
        return bool(out.strip())
    return done.returncode == 2 or '"deny"' in out or '"block"' in out


def check(case):
    name, want, call = case
    got = answer(*call)
    if got != want:
        FAILS.append("%s: want %s, got %s" % (name, want, got))


def cases():
    for hook, args, acts, leaves in rows():
        for kind, make, want in (("acts", acts, True), ("leaves", leaves, False)):
            yield "%s %s plain" % (hook, kind), want, (hook, args, make(PLAIN), True, None)
            for escaped in (False, True):
                label = "%s %s %s" % (Path(hook).name, kind, "escaped" if escaped else "raw")
                yield label, want, (hook, args, make(PLAIN), escaped, WORD)
                yield label + " in place", want, (hook, args, make(WORD), escaped, None)


def check_the_repo_check():
    path = ROOT / "tools" / "stdin_check.py"
    spec = importlib.util.spec_from_file_location("stdin_check", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fake = TMP / "fake"
    put(fake / "hooks" / "bad.py", "import json, sys\njson.load(sys.stdin)\n")
    put(fake / "hooks" / "good.py", "import sys\nsys.stdin.buffer.read()\n")
    put(fake / "hooks" / "hook_io.py", "import sys\nsys.stdin.read()\n")
    put(fake / "hooks" / "tests" / "t.py", "import sys\nsys.stdin.read()\n")
    put(fake / "agy" / "hook.py", "import sys\n\nsys.stdin.read()\n")
    got = module.text_reads(fake)
    if got != ["agy/hook.py:3", "hooks/bad.py:2"]:
        FAILS.append("stdin_check on a fake repo: %s" % got)
    if module.text_reads(ROOT):
        FAILS.append("stdin_check on this repo: %s" % module.text_reads(ROOT))


def main():
    with FOLDER:
        setup()
        table = list(cases())
        with ThreadPoolExecutor(os.cpu_count() or 4) as pool:
            list(pool.map(check, table))
        try:
            check_the_repo_check()
        except FileNotFoundError as err:
            FAILS.append("tools/stdin_check.py is missing: %s" % err)
    for line in sorted(FAILS):
        print("FAIL " + line)
    print("%d cases, %d failed" % (len(table), len(FAILS)))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
