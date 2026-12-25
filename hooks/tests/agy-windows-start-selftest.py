#!/usr/bin/env python3
"""Self-test of the Windows form of the agy setup, and of the files that --apply installs.

Checks the hook command and hook.cmd that are written for Windows, the shell that
runs the .sh guards and repo hooks, and the line ends of the installed files.
On Windows it also runs each written command with cmd.exe. Each case uses a fake
HOME and temporary folders. No agy session and no network.
"""
import json
import os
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
from installed import differing_files, hook_cmd_text, hook_spec, kept_python  # noqa: E402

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


def odd_python(tmp):
    """A Python 3 whose path holds a backslash and `%`."""
    if WINDOWS:
        import _winapi
        _winapi.CreateJunction(sys.base_prefix, str(tmp / "100% x"))
        return str(tmp / "100% x" / "python.exe")
    link = tmp / "a\\b 100% python"
    link.symlink_to(sys.executable)
    return str(link)


def check_hook_command(tmp):
    got = commands(for_windows(sys.executable))
    check("Windows: each command is .\\hook.cmd <mode>",
          got == {event: f".\\hook.cmd {mode}" for event, mode in MODES.items()}, got)
    got = commands(hook_spec("/opt/py thon", windows=False))
    check("elsewhere: each command names the interpreter",
          got == {event: f"'/opt/py thon' ./hook.py {mode}" for event, mode in MODES.items()}, got)
    check("the default follows the computer", hook_spec("p") == hook_spec("p", windows=WINDOWS))

    text = hook_cmd_text("C:\\A 100%\\python.exe")
    lines = text.split("\n")
    run = '"C:\\A 100%%\\python.exe" "%~dp0hook.py" %*'
    check("hook.cmd: quoted interpreter, doubled %, arguments", lines == ["@echo off", SETLOCAL, run, ""], lines)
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
        check_windows_files(plugin)
        if WINDOWS:  # remove the junction itself, never what it points to
            os.rmdir(tmp / "100% x")
    print(f"{len(FAILS)} failure(s)" if FAILS else "all checks passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
