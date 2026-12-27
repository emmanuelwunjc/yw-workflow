#!/usr/bin/env python3
"""Self-test for run_workflow calls in mode `pre` of agy/hook.py, and for one reading of a hook answer (#1086).

Most cases call pre() in this process with a stub for each guard. The stub writes
down its name and the text it got. Two cases run a copy of the adapter as its own
program. HOME and the folders are temporary. No agy session and no network.

Run: python3 hooks/tests/agy-workflow-calls-selftest.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from agy_adapter_faults import make_repo, one_answer, quiet_guards
from agy_batch_cases import GUARDS
from agy_plain_copy import ROOT

sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "agy"))
import installed  # noqa: E402
import tool_calls  # noqa: E402
import yw_shell  # noqa: E402

_spec = importlib.util.spec_from_file_location("agy_hook", ROOT / "agy" / "hook.py")
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)
LIMIT = getattr(tool_calls, "MAX_WORKFLOW_BYTES", 1024 * 1024)
FORCED = "git push --force origin main"
ARGV = "['git', 'push', '--force', 'origin', 'main']"
FAILS = []


def check(name, ok, detail=""):
    print(f"ok   {name}" if ok else f"FAIL {name}: {detail}")
    if not ok:
        FAILS.append(name)


class Adapter:
    """pre() with stub guards. `seen` holds (guard, its text, its payload) of the last call."""

    def __init__(self, tmp):
        self.repo, self.hooks, self.seen = tmp / "repo", tmp / "hooks", []
        (self.repo / "sub").mkdir(parents=True)
        self.hooks.mkdir()
        for name in GUARDS | {"git-safety-guard.sh"}:
            (self.hooks / name).write_text("", encoding="utf-8")
        hook.load_config = lambda: {"hooks": self.hooks}
        hook.run_guard = self.guard
        hook.run_agy_model_rule = lambda script, data: self.guard(script, data)[0]

    def guard(self, script, payload, env_extra=None):
        given = payload.get("tool_input") or payload["toolCall"]["args"]
        text = next((given[k] for k in ("command", "CommandLine", "Script", "new_string") if k in given), None)
        self.seen.append((script.name, text, payload))
        denied = script.name == "git-safety-guard.sh" and "--force" in str(text)
        return ("stub: forced push" if denied else None), None

    def pre(self, name="run_workflow", **args):
        self.seen = []
        return hook.pre({"conversationId": "t", "cwd": str(self.repo), "agentId": "a1",
                         "toolCall": {"name": name, "args": args}})

    def names(self, text):
        return [name for name, given, _ in self.seen if given == text]

    def commands(self):
        """The text of each program start: what the git guard got."""
        return [text for name, text, _ in self.seen if name == "git-safety-guard.sh"]


def is_deny(answer, *parts):
    return bool(answer) and answer.get("decision") == "deny" and all(p in answer["reason"] for p in parts)


def script_path(adapter, tmp):
    """ScriptPath gives the answer of the same text in Script. A path that cannot be read is a deny."""
    path = adapter.repo / "sub" / "flow.py"
    for label, text in (("allowed", "print('clean python')\n"),
                        ("refused", f"import subprocess\nsubprocess.run({ARGV})\n")):
        path.write_text(text, encoding="utf-8")
        inline = adapter.pre(Script=text)
        want = [row[:2] for row in adapter.seen]
        for how, args in (("absolute", {"ScriptPath": str(path)}),
                          ("in the payload folder", {"ScriptPath": "sub/flow.py"}),
                          ("in args.Cwd", {"ScriptPath": "flow.py", "Cwd": str(path.parent)}),
                          ("with an empty Script", {"ScriptPath": str(path), "Script": ""}),
                          ("with a null Script", {"ScriptPath": str(path), "Script": None})):
            answer = adapter.pre(**args)
            check(f"ScriptPath {how}, {label}: the answer and guards of Script",
                  answer == inline and [row[:2] for row in adapter.seen] == want and bool(want),
                  (answer, inline, adapter.seen))
            check(f"ScriptPath {how}, {label}: the delegation check gets the text",
                  adapter.names(text)[:1] == ["bot-delegation-guard.py"], adapter.seen[:1])
    check("the refused script is refused by the git guard", is_deny(inline, "stub: forced push"), inline)
    check("an empty ScriptPath beside Script is a Script call", adapter.pre(Script="x = 1", ScriptPath="") is None)

    latin, large, exact = (adapter.repo / name for name in ("latin.py", "large.py", "exact.py"))
    latin.write_bytes("x = '\u00e9'".encode("latin-1"))
    large.write_bytes(b"#" * (LIMIT + 1))
    exact.write_bytes(b"#" * LIMIT)
    bad = [("missing", {"ScriptPath": str(tmp / "none.py")}, "none.py"),
           ("a folder", {"ScriptPath": str(adapter.repo)}, "regular file"),
           ("not UTF-8", {"ScriptPath": str(latin)}, "UTF-8"),
           ("too large", {"ScriptPath": str(large)}, str(LIMIT)),
           ("beside a Script", {"ScriptPath": str(path), "Script": "x = 1"}, "both"),
           ("a list", {"ScriptPath": [str(path)]}, "text"),
           ("with a null byte", {"ScriptPath": "a\0b"}, "cannot be read")]
    if hasattr(os, "mkfifo"):
        os.mkfifo(adapter.repo / "pipe")
        bad.append(("a pipe", {"ScriptPath": str(adapter.repo / "pipe")}, "regular file"))
    for label, args, part in bad:
        answer = adapter.pre(**args)
        check(f"ScriptPath {label}: a deny that names the problem", is_deny(answer, "run_workflow", part), answer)
        check(f"ScriptPath {label}: it does not read as a broken adapter",
              bool(answer) and "adapter failed" not in answer["reason"], answer)
    check("ScriptPath at the size limit is read", adapter.pre(ScriptPath=str(exact)) is None and bool(adapter.seen))


def guard_list(adapter):
    """A program start gets each guard that the same text gets in run_command."""
    adapter.pre("run_command", CommandLine="git status")
    plain = [(name, text) for name, text, _ in adapter.seen]
    names, all_names = adapter.names("git status")[1:], {row[0] for row in plain}
    adapter.pre(Script="import subprocess\nsubprocess.run(['git', 'status'])")
    check("the start gets the guards of run_command, in the same order", adapter.names("git status") == names,
          (adapter.names("git status"), names))  # without the first one: it judges the whole script, one time
    check("the whole call leaves out no guard of run_command", all_names <= {row[0] for row in adapter.seen},
          all_names - {row[0] for row in adapter.seen})
    for name in ("git-safety-guard.sh", "require-code-review.py", "loop1-plan-guard.py", "branch-name-guard.py",
                 "model-rule.py"):
        check(f"{name} is in the list", name in adapter.names("git status"), adapter.names("git status"))
    payload = next((p for name, text, p in adapter.seen if name == "git-safety-guard.sh"), {})
    check("the payload is the one of a shell call", payload.get("tool_name") == "Bash" and "_from_workflow" not in payload
          and payload.get("cwd") == str(adapter.repo) and payload.get("agent_id") == "a1", payload)


# A script, and the commands that the guards must see.
STARTS = (
    ("a text", "import subprocess\nsubprocess.run('git status', shell=True)", ["git status"]),
    ("a tuple", "import subprocess\nsubprocess.check_output(('git', 'log'))", ["git log"]),
    ("a word with a space", "import subprocess\nsubprocess.call(['echo', 'a b'])", ["echo 'a b'"]),
    ("Popen in with", "import subprocess\nwith subprocess.Popen(['ls'], stdout=-1) as p: pass", ["ls"]),
    ("shell=False", "import subprocess\nsubprocess.run(['ls'], shell=False, cwd=None)", ["ls"]),
    ("args=", "import subprocess\nsubprocess.run(args=['git', 'status'], check=True)", ["git status"]),
    ("cmd=", "import subprocess\nsubprocess.getoutput(cmd='git status')", ["git status"]),
    ("a module alias", "import subprocess as sp\nsp.run(['ls'])", ["ls"]),
    ("a name alias", "from subprocess import run as go\ngo(['ls'])", ["ls"]),
    ("a star import", "from os import *\nsystem('ls')", ["ls"]),
    ("a late import", "def f():\n    import os\n    os.system('ls')\nf()", ["ls"]),
    ("a name with two imports", "try:\n    from subprocess import run\nexcept ImportError:\n    from x import run\nrun(['ls'])",
     ["ls"]),
    ("os.popen", "import os\nos.popen('git log', 'r')", ["git log"]),
    ("await exec", "import asyncio\np = await asyncio.create_subprocess_exec('git', 'log', stdout=-1)", ["git log"]),
    ("await shell", "import asyncio\nawait asyncio.create_subprocess_shell('git log')", ["git log"]),
    ("asyncio.subprocess", "from asyncio import subprocess as s\nawait s.create_subprocess_exec('ls', '-l')", ["ls -l"]),
    ("asyncio.subprocess with a stdin by place",
     "import asyncio\nawait asyncio.subprocess.create_subprocess_shell('ls', -1)", ["ls"]),
    ("execv", "import os\nos.execv('/bin/git', ['x', 'log'])", ["/bin/git log"]),
    ("execvpe", "import os\nos.execvpe('git', ['x', 'log'], {})", ["git log"]),
    ("execlp", "import os\nos.execlp('git', 'x', 'log')", ["git log"]),
    ("execle", "import os\nos.execle('/bin/git', 'x', 'log', {})", ["/bin/git log"]),
    ("spawnlp", "import os\nos.spawnlp(os.P_WAIT, 'git', 'x', 'log')", ["git log"]),
    ("spawnvp", "import os\nos.spawnvp(os.P_WAIT, 'git', ['x', 'log'])", ["git log"]),
    ("posix_spawn", "import os\nos.posix_spawn('/bin/git', ['x', 'log'], {})", ["/bin/git log"]),
    ("pty.spawn", "import pty\npty.spawn(['git', 'log'])", ["git log"]),
    ("two starts", "import os\nos.system('ls')\nos.system('pwd')", ["ls", "pwd"]),
    ("the same start twice", "import os\nos.system('ls')\nos.system('ls')", ["ls"]),
    ("a start before return", "import os\nos.system('ls')\nreturn 1", ["ls"]),
    ("no start", "print('clean python')", []),
    ("a text about a start", "x = \"subprocess.run(['git', 'push', '--force'])\"", []),
    ("another run", "class A:\n    def run(self, x): return x\nA().run(input())", []),
    ("the module for its errors", "import subprocess\ntry: pass\nexcept subprocess.CalledProcessError: pass", []),
)
# A script that is refused, because no guard can see what it starts.
REFUSED = (
    ("a name", "import subprocess\nc = ['ls']\nsubprocess.run(c)"),
    ("one word that is a name", "import subprocess, sys\nsubprocess.run([sys.executable, 'x.py'])"),
    ("an f-string", "import os\nos.system(f'git {1}')"),
    ("no command", "import subprocess\nsubprocess.run()"),
    ("a command given twice", "import subprocess\nsubprocess.run(['ls'], args=['git'])"),
    ("starred words", "import asyncio\nawait asyncio.create_subprocess_exec('git', *args)"),
    ("a starred mode", "import os\nos.spawnv(*args, 'git', ['git'])"),
    ("starred keywords", "import subprocess\nsubprocess.run(['ls'], **args)"),
    ("a folder that is a name", "import subprocess\nsubprocess.run(['ls'], cwd=args['d'])"),
    ("a list with shell=True", "import subprocess\nsubprocess.run(['git push', 'x'], shell=True)"),
    ("a list with shell=name", "import subprocess\nsubprocess.run(['git push'], shell=args)"),
    ("another program in executable=", "import subprocess\nsubprocess.run(['x', 'push'], executable='git')"),
    ("options by place", "import subprocess\nsubprocess.Popen(['x', 'push'], -1, 'git')"),
    ("a start by another name", "import subprocess\ngo = subprocess.run\ngo(['ls'])"),
    ("a start as an argument", "import asyncio, os\nawait asyncio.to_thread(os.system, 'ls')"),
    ("os.chdir before a start", "import os\nos.chdir('sub')\nos.system('ls')"),
)


def scripts(adapter):
    for label, script, want in STARTS:
        answer = adapter.pre(Script=script)
        check(f"starts, {label}: the guards see each command", answer is None and adapter.commands() == want,
              (answer, adapter.commands()))
    for label, script in REFUSED:
        answer = adapter.pre(Script=script)
        check(f"refused, {label}: a deny that names run_command", is_deny(answer, "run_workflow", "`run_command`", "line"),
              answer)
    for label, script in (("a syntax error", "def f(:"), ("a null byte", "x = 1\0"), ("half a character", "x = '\ud800'")):
        answer = adapter.pre(Script=script)
        check(f"a script with {label}: a deny", is_deny(answer, "does not parse", "`run_command`"), answer)
    for label, code, want in (("a relative cwd=", "cwd='sub'", adapter.repo / "sub"),
                              ("an absolute cwd=", f"cwd={str(adapter.hooks)!r}", adapter.hooks)):
        adapter.pre(Script=f"import subprocess\nsubprocess.run(['ls'], {code})")
        folders = {p["cwd"] for name, text, p in adapter.seen if text == "ls" and "cwd" in p and "toolCall" not in p}
        check(f"{label} sets the folder of the payload", folders == {str(want)}, folders)
    answer = adapter.pre(Script=f"import os, subprocess\nos.chdir('sub')\nsubprocess.run(['ls'], cwd={str(adapter.hooks)!r})")
    check("os.chdir and an absolute cwd=: allow", answer is None and adapter.commands() == ["ls"], answer)


def shell_marks(adapter):
    """On Windows a joined list is no PowerShell text. A command text stays as run_command has it."""
    echo = [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"]
    for label, command, want in (("a list", "['git', 'add', 'a b\\\\c']", "bash"), ("a text", "'git status'", "powershell")):
        adapter.pre(Script=f"import subprocess\nsubprocess.run({command})")
        payload = next((p for name, _, p in adapter.seen if name == "git-safety-guard.sh"), {"tool_name": "none"})
        mark = json.loads(yw_shell.decided(echo, payload, windows=True).stdout).get("command_shell")
        check(f"Windows reads {label} as {want}", mark == want, payload)
        native = next((p for name, _, p in adapter.seen if name == "model-rule.py"), {})
        check(f"Windows, the model rule reads {label} as {want}",
              yw_shell.shell_mark(native).get("command_shell") == want and bool(native), native)


def answers():
    """parse_pre_output: one rule for the answer of a hook that ends with status 0."""
    def read(out, status=0, err=""):
        try:
            return yw_shell.parse_pre_output("yw-hook", subprocess.CompletedProcess(["x"], status, out, err))
        except RuntimeError as why:
            return f"raised {why}"
        except Exception as why:
            return f"wrong error {type(why).__name__}"

    for word in ("block", "deny", "BLOCK", "Deny"):
        check(f"decision {word}: a refusal with its reason",
              read(json.dumps({"decision": word, "reason": "why"})) == ("why", None))
        for label, more in (("no", {}), ("an empty", {"reason": ""}), ("a null", {"reason": None})):
            check(f"decision {word}, {label} reason: a refusal that names the hook",
                  read(json.dumps(dict(more, decision=word))) == ("yw-hook blocked this call", None))
    check("decision comes before permissionDecision", read(json.dumps({"decision": "block", "reason": "top",
          "hookSpecificOutput": {"permissionDecision": "deny", "permissionDecisionReason": "in"}})) == ("top", None))
    check("permissionDecision still refuses", read(json.dumps({"hookSpecificOutput": {
        "permissionDecision": "deny", "permissionDecisionReason": "in"}})) == ("in", None))
    check("exit code 2 comes first", read('{"decision": "block", "reason": "no"}', 2, "err") == ("err", None))
    for label, out, want in (("{}", "{}", (None, None)), ("no text", "", (None, None)),
                             ("a message", '{"systemMessage": "m"}', (None, "m")),
                             ("decision approve", '{"decision": "approve", "reason": "x"}', (None, None))):
        check(f"{label}: it passes", read(out) == want, read(out))
    for out in ("[]", "null", '"deny"', "1"):
        check(f"the answer {out}: an error that names the hook", str(read(out)).startswith("raised yw-hook"), read(out))


def programs(tmp):
    """The adapter as its own program, with a repo hook that writes down each call."""
    folder, log = tmp / "program", tmp / "program" / "log"
    plugin, hooks = folder / "plugin", folder / "hooks"
    plugin.mkdir(parents=True)
    quiet_guards(hooks)
    for name in installed.COPIED:
        (plugin / name).write_bytes((ROOT / "agy" / name).read_bytes())
    (plugin / "paths.json").write_text(json.dumps({"hooks": str(hooks)}), encoding="utf-8")
    make_repo(folder / "repo", "exit 0", trust_home=folder)
    settings = folder / "repo" / ".claude" / "settings.json"
    env = dict(os.environ, HOME=str(folder), USERPROFILE=str(folder))

    def run(mode, command, script):
        entry = [{"matcher": "*", "hooks": [{"type": "command", "command": command}]}]
        settings.write_text(json.dumps({"hooks": {"PreToolUse": entry, "PostToolUse": entry}}), encoding="utf-8")
        data = {"conversationId": "t", "cwd": str(folder / "repo"),
                "toolCall": {"name": "run_workflow", "args": {"Script": script}}}
        return subprocess.run([sys.executable, str(plugin / "hook.py"), mode], input=json.dumps(data).encode("utf-8"),
                              capture_output=True, env=env, timeout=60)

    start = "import os\nos.system('ls')"
    for mode, want in (("post", 2), ("pre", 3)):
        log.write_text("", encoding="utf-8")
        done = run(mode, f"echo x >> '{log.as_posix()}'", start)
        check(f"mode {mode}: a repo hook gets {want} payloads", log.read_text().count("x") == want,
              (log.read_text(), done))
    done = run("pre", "echo '{\"decision\": \"block\", \"reason\": \"yw-repo\"}'", "x = 1")
    check("a repo hook that answers block with status 0: a deny", is_deny(one_answer(done.stdout), "yw-repo"), done)


def main():
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder).resolve()
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(tmp)
        adapter = Adapter(tmp)
        script_path(adapter, tmp)
        guard_list(adapter)
        scripts(adapter)
        shell_marks(adapter)
        answers()
        programs(tmp)
    print(f"agy-workflow-calls: {len(FAILS)} failed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
