#!/usr/bin/env python3
"""Self-test of the Windows form of the agy setup, and of the files that --apply installs.

Checks the hook command and hook.cmd that are written for Windows, the shell that
runs the .sh guards and repo hooks, and the line ends of the installed files.
It runs the written command with sh, on Windows with cmd.exe, and checks that
each end of it gives an answer in mode pre. Each case uses a fake HOME and
temporary folders. No agy session and no network.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from agy_plain_copy import ROOT

WINDOWS = os.name == "nt"
MODES = {"SessionStart": "session-start", "PreInvocation": "pre-invocation", "PostInvocation": "post-invocation",
         "PreToolUse": "pre", "PostToolUse": "post", "Stop": "stop"}
SETLOCAL = "setlocal DisableDelayedExpansion"
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "agy"))
import installed  # noqa: E402
from installed import NO_ANSWER, differing_files, hook_cmd_text, hook_spec, kept_python  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(f"ok   {name}" if ok else f"FAIL {name}: {detail}")
    if not ok:
        FAILS.append(name)


def commands(spec):
    return {event: (entries[0]["hooks"][0] if "hooks" in entries[0] else entries[0])["command"]
            for event, entries in spec.items()}


def for_windows(python):
    return hook_spec(python, windows=True)


ODD_NAME = "100% x (a&b^!)"  # space, brackets, `&`, `%`, `^` and `!`


def odd_python(tmp):
    """A Python 3 whose path holds ODD_NAME, elsewhere also a backslash."""
    if WINDOWS:
        import _winapi
        _winapi.CreateJunction(sys.base_prefix, str(tmp / ODD_NAME))
        return str(tmp / ODD_NAME / "python.exe")
    link = tmp / f"a\\b {ODD_NAME} python"
    link.symlink_to(sys.executable)
    return str(link)


def check_hook_command(tmp):
    answer = json.loads(NO_ANSWER)
    check("the fixed answer is a deny that names the adapter and probe.py",
          sorted(answer) == ["decision", "reason"] and answer["decision"] == "deny"
          and "the agy guard adapter gave no answer" in answer["reason"]
          and "run agy/probe.py" in answer["reason"], NO_ANSWER)
    check("the fixed answer is ASCII with no character that a shell reads",
          NO_ANSWER.isascii() and not set(NO_ANSWER) & set("&|<>^()%!'\\$`\r\n"), NO_ANSWER)
    got = commands(for_windows(sys.executable))
    wanted = {event: f".\\hook.cmd {mode}" for event, mode in MODES.items()}
    wanted["PreToolUse"] += f" || echo {NO_ANSWER}"
    check("Windows: each command is .\\hook.cmd <mode>, and pre has the fixed answer", got == wanted, got)
    got = commands(hook_spec("/opt/py thon", windows=False))
    wanted = {event: f"'/opt/py thon' ./hook.py {mode}" for event, mode in MODES.items()}
    wanted["PreToolUse"] += f" || echo '{NO_ANSWER}'"
    check("elsewhere: each command names the interpreter, and pre has the fixed answer", got == wanted, got)
    check("the default follows the computer", hook_spec("p") == hook_spec("p", windows=WINDOWS))

    text = hook_cmd_text("C:\\A 100%\\python.exe")
    lines = text.split("\n")
    run = '"C:\\A 100%%\\python.exe" "%~dp0hook.py" %*'
    end = ["if %errorlevel% equ 0 exit /b 0", 'if not "%~1"=="pre" exit /b %errorlevel%',
           f"echo {NO_ANSWER}", "exit /b 0"]
    check("hook.cmd: quoted interpreter, doubled %, arguments, then the exit status",
          lines == ["@echo off", SETLOCAL, run, *end, ""], lines)
    check("hook.cmd: setlocal comes before the interpreter", text.index(SETLOCAL) < text.index("python.exe"))

    python, plugin = odd_python(tmp), tmp / "kept"
    plugin.mkdir()
    (plugin / "hook.cmd").write_bytes(hook_cmd_text(python).encode("utf-8"))
    got = kept_python(for_windows(python), plugin)
    check("kept_python returns the path of hook.cmd", got == python and "\\" in got, (got, python))
    check("kept_python without a plugin folder", kept_python(for_windows(python)) is None)


def check_git_shell(tmp):
    from yw_shell import git_shell

    git = tmp / "Git"
    for part in ("cmd/git.exe", "mingw64/bin/git.exe", "bin/bash.exe", "bin/sh.exe"):
        (git / part).parent.mkdir(parents=True, exist_ok=True)
        (git / part).write_bytes(b"")
    for start in ("cmd", "mingw64/bin"):
        for name in ("bash", "sh"):
            got = git_shell(name, windows=True, git=str(git / start / "git.exe"))
            check(f"git_shell finds {name} from {start}", Path(got) == git / "bin" / f"{name}.exe", got)
    check("git_shell elsewhere returns the name", git_shell("bash", windows=False) == "bash")
    for label, start in (("no shell beside git", str(tmp / "other" / "cmd" / "git.exe")), ("relative git", "git.exe")):
        try:
            got = git_shell("sh", windows=True, git=start)
        except FileNotFoundError as why:
            got = str(why)
        check(f"git_shell: {label}", "no Git Bash was found" in got, got)


def check_module_load(tmp):
    """Without a yw_shell.py that loads, the installed hook.py denies the call and names the file."""
    payload = json.dumps({"conversationId": "t", "cwd": str(tmp),
                          "toolCall": {"name": "run_command", "args": {"CommandLine": "echo hello"}}})
    for label, module in (("is missing", None), ("has a syntax error", "def ("), ("is empty", "")):
        folder = tmp / f"module {label}"
        folder.mkdir()
        (folder / "hook.py").write_bytes((ROOT / "agy" / "hook.py").read_bytes())
        if module is not None:
            (folder / "yw_shell.py").write_text(module, encoding="utf-8")
        done = subprocess.run([sys.executable, str(folder / "hook.py"), "pre"], input=payload.encode("utf-8"),
                              capture_output=True, timeout=60)
        try:
            answer = json.loads(done.stdout)
            ok = done.returncode == 0 and answer["decision"] == "deny" and "yw_shell.py" in answer["reason"]
        except (ValueError, KeyError, TypeError):
            ok = False
        check(f"yw_shell.py {label}: the call is denied", ok, (done.returncode, done.stdout, done.stderr[-200:]))


def shell_run(command, folder, payload=b"", env=None):
    """`command` as agy runs a hook: cmd.exe on Windows, else sh."""
    args = f"cmd.exe /d /c {command}" if WINDOWS else ["sh", "-c", command]
    return subprocess.run(args, cwd=folder, env=env, input=payload, capture_output=True, timeout=60)


def one_answer(out):
    """The JSON object that stdout holds, or None when it holds no single object."""
    try:
        answer = json.loads(out)
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None


def write_setup(plugin, python, hooks):
    """The installed files for `python`, in the form of this computer."""
    plugin.mkdir()
    spec = hook_spec(python)
    for name, data in installed.plugin_files(ROOT / "agy", python, spec).items():
        (plugin / name).write_bytes(data.encode("utf-8"))
    (plugin / "paths.json").write_text(json.dumps({"hooks": str(hooks)}), encoding="utf-8")
    return commands(spec)


def shell_call(repo):
    return json.dumps({"conversationId": "t", "cwd": str(repo), "toolCall": {
        "name": "run_command", "args": {"CommandLine": "echo hello", "Cwd": str(repo)}}}).encode("utf-8")


def make_repo(repo, command):
    """A git repo whose one PreToolUse repo hook runs `command`."""
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True, timeout=60)
    (repo / ".claude").mkdir()
    hook = {"type": "command", "command": command}
    (repo / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [hook]}]}}), encoding="utf-8")
    return shell_call(repo)


def says(**answer):
    return f"echo {shlex.quote(json.dumps(answer))}"


def decides(decision):
    return says(hookSpecificOutput={"permissionDecision": decision, "permissionDecisionReason": "yw-test"})


def quiet_guards(hooks):
    """The two guards that hook.py starts for every shell call, each one passing."""
    hooks.mkdir(parents=True, exist_ok=True)
    (hooks / "no-ai-attribution.py").write_text("", encoding="utf-8")
    (hooks / "git-safety-guard.sh").write_text("exit 0\n", encoding="utf-8")


def check_each_end(tmp, python):
    """The written command: the usual answers, then each way to end with no answer."""
    hooks = tmp / "quiet-hooks"
    quiet_guards(hooks)
    env = dict(os.environ, HOME=str(tmp), USERPROFILE=str(tmp))
    allow = make_repo(tmp / "allow", "exit 0")
    deny = make_repo(tmp / "deny", "echo yw-test >&2; exit 2")
    plugin = tmp / "usual"
    command = write_setup(plugin, python, hooks)["PreToolUse"]
    done = shell_run(command, plugin, allow, env)
    check("a usual allow: no bytes, status 0", (done.returncode, done.stdout) == (0, b""), (done.stdout, done.stderr))
    done = shell_run(command, plugin, deny, env)
    usual = (json.dumps({"decision": "deny", "reason": "yw-test"}) + os.linesep).encode("utf-8")
    check("a usual deny: the same bytes, status 0", (done.returncode, done.stdout) == (0, usual),
          (done.returncode, done.stdout, done.stderr))

    def fixed(label, name, python=python, change=lambda plugin: None):
        plugin = tmp / name
        command = write_setup(plugin, python, hooks)["PreToolUse"]
        change(plugin)
        done = shell_run(command, plugin, allow, env)
        check(f"{label}: the fixed answer, status 0",
              done.returncode == 0 and one_answer(done.stdout) == json.loads(NO_ANSWER),
              (done.returncode, done.stdout, done.stderr[-300:]))

    def adapter(code):
        return lambda plugin: (plugin / "hook.py").write_text(code, encoding="utf-8")

    fixed("no hook.py", "no-adapter", change=lambda plugin: (plugin / "hook.py").unlink())
    fixed("no interpreter", "no-python", python=str(tmp / "nowhere" / "python"))
    fixed("hook.py ends with status 1", "status-1", change=adapter("raise SystemExit(1)\n"))
    fixed("hook.py ends with a negative status", "negative", change=adapter("import os\nos._exit(-1)\n"))
    if WINDOWS:
        fixed("no hook.cmd", "no-cmd", change=lambda plugin: (plugin / "hook.cmd").unlink())

    plugin = tmp / "other-modes"
    write_setup(plugin, python, hooks)
    (plugin / "hook.py").write_text("raise SystemExit(5)\n", encoding="utf-8")
    for event, command in commands(hook_spec(python)).items():
        if event != "PreToolUse":
            done = shell_run(command, plugin, b"{}", env)
            check(f"{event}: the status of the interpreter stays", (done.returncode, done.stdout) == (5, b""),
                  (done.returncode, done.stdout))


def check_adapter_faults(tmp):
    """hook.py itself answers deny when something in mode pre raises or exits."""
    repo = tmp / "fault-repo"
    deny = make_repo(repo, "echo yw-test >&2; exit 2")
    env = dict(os.environ, HOME=str(tmp), USERPROFILE=str(tmp))

    def adapter(name, module=None, guards=None):
        folder = tmp / name / "plugin"
        hooks, tools = tmp / name / "hooks", tmp / name / "tools"
        for path in (folder, tools):
            path.mkdir(parents=True)
        quiet_guards(hooks)
        for file in installed.COPIED:
            (folder / file).write_bytes((ROOT / "agy" / file).read_bytes())
        (folder / "paths.json").write_text(json.dumps({"hooks": str(hooks)}), encoding="utf-8")
        if module is not None:
            (folder / "yw_shell.py").write_text(module, encoding="utf-8")
        for file, code in (guards or {}).items():
            (tmp / name / file).write_text(code, encoding="utf-8")
        return folder / "hook.py"

    def run(hook, payload=deny, before="", mode="pre"):
        start = f"import runpy, sys; {before}sys.argv = [{str(hook)!r}, {mode!r}]; " \
                f"runpy.run_path({str(hook)!r}, run_name='__main__')"
        return subprocess.run([sys.executable, "-c", start], input=payload, capture_output=True, env=env, timeout=60)

    def denied(label, hook, payload=deny):
        done = run(hook, payload)
        answer = one_answer(done.stdout)
        check(f"{label}: deny", done.returncode == 0 and bool(answer) and answer.get("decision") == "deny",
              (done.returncode, done.stdout, done.stderr[-300:]))

    shell = "def git_shell(name):\n    return name\n\n\ndef decided(*args, **kwargs):\n    "
    handrail = "DEFAULTS = {}\n"
    denied("yw_shell.py exits at import", adapter("exit-shell", module="import sys\nsys.exit()\n"))
    denied("handrail_config.py exits at import",
           adapter("exit-config", guards={"hooks/handrail_config.py": "raise SystemExit(0)\n"}))
    denied("local_review.py exits at import", adapter("exit-review", guards={
        "hooks/handrail_config.py": handrail + "def load(cwd=None):\n    return None\n",
        "tools/local_review.py": "raise SystemExit(0)\n"}))
    denied("a function raises SystemExit", adapter("call-exit", module=shell + "raise SystemExit(0)\n"))
    denied("a function raises an error", adapter("call-error", module=shell + "raise RuntimeError('yw')\n"))
    denied("a function raises a BaseException", adapter("call-base", module=shell + "raise KeyboardInterrupt\n"))

    hook = adapter("usual")
    done = run(hook, before="sys.stderr = None; ")
    check("no stderr: the usual deny", done.returncode == 0 and one_answer(done.stdout)
          == {"decision": "deny", "reason": "yw-test"}, (done.returncode, done.stdout))
    warns = make_repo(tmp / "warns", says(systemMessage="yw-warning"))
    done = run(hook, warns, before="sys.stderr = None; ")
    check("no stderr: a warning stays out of the answer", (done.returncode, done.stdout) == (0, b""),
          (done.returncode, done.stdout))
    done = run(hook, before="sys.stdout = None; ")
    check("no stdout: status 0 and no error", (done.returncode, done.stderr) == (0, b""),
          (done.returncode, done.stderr[-300:]))
    done = run(hook, mode="bogus")
    check("an unknown mode: status 2 and no stdout", (done.returncode, done.stdout) == (2, b""),
          (done.returncode, done.stdout, done.stderr))

    for number, decision in enumerate(("deny", "DENY", "Deny", "dEnY")):
        denied(f"a repo hook says {decision}", hook, make_repo(tmp / f"case-{number}", decides(decision)))
        rule = adapter(f"rule-{number}", guards={
            "hooks/model-rule.py": f"print('{{\"decision\": \"{decision}\", \"reason\": \"yw\"}}')\n"})
        denied(f"model-rule.py says {decision}", rule, shell_call(tmp))


def check_update(env, plugin, sync, python):
    """--apply over the setup of 1.41.36 keeps its interpreter."""
    old = hook_spec(python)
    start = ".\\hook.cmd " if WINDOWS else f"{shlex.quote(python)} ./hook.py "
    old["PreToolUse"][0]["hooks"][0]["command"] = start + "pre"
    (plugin / "hooks.json").write_text(json.dumps({installed.HOOK_KEY: old}, indent=2), encoding="utf-8")
    if WINDOWS:
        quoted = python.replace("%", "%%")
        (plugin / "hook.cmd").write_bytes(
            f'@echo off\n{SETLOCAL}\n"{quoted}" "%~dp0hook.py" %*\n'.encode("utf-8"))
    check("the interpreter of the old form is read", kept_python(old, plugin) == python, kept_python(old, plugin))
    done = sync("--apply", "--resolve", "prefer-cc")
    spec = json.loads((plugin / "hooks.json").read_text(encoding="utf-8"))[installed.HOOK_KEY]
    check("apply over 1.41.36 keeps the interpreter",
          done.returncode == 0 and spec == hook_spec(python) and kept_python(spec, plugin) == python,
          (done.returncode, done.stdout, done.stderr, spec))
    sync("--apply")
    check("a second apply shows no drift", not differing_files(plugin, ROOT), differing_files(plugin, ROOT))


def fake_home(home):
    hooks = home / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "english-only.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    (home / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    (home / "CLAUDE.md").write_text("# Rules\n- Memory: when I ask about my own notes, query it.\n"
                                    "- Use AskUserQuestion tool's checkbox format.\n", encoding="utf-8")
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    for key in ("AGY_STATE", "ORCA_BOTS_JSON", "ORCA_REPOS_JSON", "ORCA_AUTOMATIONS_JSON"):
        env.pop(key, None)
    return env


def check_installed(tmp):
    home = tmp / "home"
    env = fake_home(home)
    plugin = home / ".gemini" / "config" / "plugins" / "yw-harness"

    def sync(*args):
        return subprocess.run([sys.executable, str(ROOT / "agy" / "sync.py"), *args, "--scope", "global"],
                              capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=120)

    def plugin_unit():
        done = sync("--check", "--json")
        return next(u["status"] for u in json.loads(done.stdout)["units"] if u["unit"] == "plugin")

    done = sync("--apply")
    check("apply passes its self-check", done.returncode == 0, done.stdout + done.stderr)
    for name in installed.COPIED:
        source = (ROOT / "agy" / name).read_bytes()
        check(f"installed {name} has the bytes of its source", (plugin / name).read_bytes() == source)
    check("hook.cmd is written only for Windows", (plugin / "hook.cmd").exists() == WINDOWS)

    for name in installed.COPIED:
        (plugin / name).unlink()
    check("no yw_shell.py: both checks see it",
          plugin_unit() == "drift" and "yw_shell.py" in differing_files(plugin, ROOT), differing_files(plugin, ROOT))
    out = sync("--apply", "--resolve", "prefer-cc").stdout
    check("apply writes yw_shell.py before hook.py", -1 < out.find("yw_shell.py") < out.find("hook.py"), out)

    for name in installed.COPIED:
        path = plugin / name
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        check(f"{name} with other line ends: both checks see it",
              plugin_unit() == "drift" and name in differing_files(plugin, ROOT), differing_files(plugin, ROOT))
        sync("--apply")
        check(f"{name} with other line ends: apply repairs it",
              plugin_unit() == "in_sync" and not differing_files(plugin, ROOT), differing_files(plugin, ROOT))
    return env, plugin, sync


def check_windows_files(plugin):
    """differing_files with the Windows form, on any computer."""
    hooks_file, cmd = plugin / "hooks.json", plugin / "hook.cmd"
    hooks_file.write_text(json.dumps({installed.HOOK_KEY: for_windows(sys.executable)}), encoding="utf-8")
    good = hook_cmd_text(sys.executable).encode("utf-8")
    cmd.write_bytes(good)
    got = differing_files(plugin, ROOT, for_windows)
    check("a good hook.cmd is no difference", got == [], got)
    cmd.write_bytes(good + b"rem edited\n")
    got = differing_files(plugin, ROOT, for_windows)
    check("a changed hook.cmd is a difference", got == ["hook.cmd"], got)
    cmd.unlink()
    got = differing_files(plugin, ROOT, for_windows)
    check("a missing hook.cmd is a difference", got == ["hook.cmd"], got)


def check_cmd_runs(env, plugin, sync):
    """Each written command starts hook.py, which reads its input and answers."""
    before = (plugin / "hook.cmd").read_bytes()
    done = sync("--apply")
    check("a second apply keeps hook.cmd", (plugin / "hook.cmd").read_bytes() == before and done.returncode == 0,
          done.stdout)
    spec = json.loads((plugin / "hooks.json").read_text(encoding="utf-8"))[installed.HOOK_KEY]
    for event, command in commands(spec).items():
        done = subprocess.run(f"cmd.exe /d /c {command}", cwd=plugin, env=env, input=b"not JSON",
                              capture_output=True, timeout=60)
        try:
            answer = json.loads(done.stdout)
        except ValueError:
            answer = None
        check(f"cmd.exe runs the {event} command", done.returncode == 0 and isinstance(answer, dict),
              (done.returncode, done.stdout, done.stderr))


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as raw:
        tmp = Path(raw).resolve()
        check_hook_command(tmp)
        check_git_shell(tmp)
        check_module_load(tmp)
        env, plugin, sync = check_installed(tmp)
        if WINDOWS:
            check_cmd_runs(env, plugin, sync)
        else:
            print("skip: the cmd.exe checks need Windows")
        python = str(tmp / ODD_NAME / "python.exe") if WINDOWS else str(tmp / f"a\\b {ODD_NAME} python")
        check_each_end(tmp, python)
        check_adapter_faults(tmp)
        check_update(env, plugin, sync, python)
        check_windows_files(plugin)
        if WINDOWS:  # remove the junction itself, never what it points to
            os.rmdir(tmp / ODD_NAME)
    print(f"{len(FAILS)} failure(s)" if FAILS else "all checks passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
