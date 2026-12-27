#!/usr/bin/env python3
"""Facts about the installed agy plugin, shared by sync.py and hooks/agy-repo-bridge.py.

agy runs the guards from the folder that installed it, so that folder must last.
Stdlib only and no side effects on import: a SessionStart hook loads it.
"""
import json
import os
import shlex
import subprocess
import tempfile
from pathlib import Path

CACHE_PARTS = (".claude", "plugins", "cache")  # where Claude Code unpacks plugins
HOOK_KEY = "yw-guards"
COPIED = ("yw_shell.py", "tool_calls.py", "repo_root.py", "repo_hooks.py", "pre_dispatch.py", "context_hook.py", "hook.py")  # installed as in agy/; hook.py imports the others
CMD_START = ".\\hook.cmd "  # the Windows command; hook.cmd names the interpreter
CMD_END = ' "%~dp0hook.py" %*'
# The answer of mode `pre` when hook.py gives none. No character in it is read by cmd.exe or sh.
NO_ANSWER = json.dumps({"decision": "deny", "reason": "the agy guard adapter gave no answer: run agy/probe.py"})


def hook_spec(python, windows=os.name == "nt"):
    """The yw-guards block of the plugin hooks.json, run by interpreter `python`."""
    start = CMD_START if windows else f"{shlex.quote(python)} ./hook.py "

    def command(mode, timeout):
        text = start + mode
        if mode == "pre":
            text += f" || echo {NO_ANSWER}" if windows else f" || echo {shlex.quote(NO_ANSWER)}"
        return {"type": "command", "command": text, "timeout": timeout}

    return {
        "SessionStart": [command("session-start", 15)],
        "PreInvocation": [command("pre-invocation", 30)],
        "PostInvocation": [command("post-invocation", 30)],
        "PreToolUse": [{"matcher": "*", "hooks": [command("pre", 60)]}],
        "PostToolUse": [{"matcher": "*", "hooks": [command("post", 30)]}],
        "Stop": [command("stop", 30)],
    }


def uses_hook_cmd(spec):
    return spec["Stop"][0]["command"].startswith(CMD_START)


def hook_cmd_text(python):
    """The hook.cmd that starts hook.py with `python` on Windows."""
    quoted = python.replace("%", "%%")  # cmd.exe reads %% as one %
    return "\n".join((
        "@echo off",
        "setlocal DisableDelayedExpansion",
        f'"{quoted}"{CMD_END}',
        "if %errorlevel% equ 0 exit /b 0",  # `neq 0` also holds for a negative status
        'if not "%~1"=="pre" exit /b %errorlevel%',
        f"echo {NO_ANSWER}",
        "exit /b 0",
        "",
    ))


def _cmd_python(plugin_dir):
    """The interpreter that hook.cmd in `plugin_dir` names, or None."""
    for line in (Path(plugin_dir) / "hook.cmd").read_text(encoding="utf-8").splitlines():
        if line.startswith('"') and line.endswith('"' + CMD_END):
            return line[1:-len('"' + CMD_END)].replace("%%", "%")
    return None


def kept_python(spec, plugin_dir=None):
    """The interpreter `spec` names (absolute or a bare name), when it starts and is a Python 3. Else None.

    A Windows command names it in hook.cmd of `plugin_dir`.
    """
    try:
        python = _cmd_python(plugin_dir) if uses_hook_cmd(spec) else shlex.split(spec["Stop"][0]["command"])[0]
        if not (os.path.isabs(python) or os.path.basename(python) == python):
            return None  # a relative path would run a file of whatever folder is open
        done = subprocess.run([python, "-c", "import sys; print(sys.version_info[0])"],
                              capture_output=True, text=True, timeout=5)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, OSError, subprocess.SubprocessError):
        return None
    return python if done.returncode == 0 and done.stdout.strip() == "3" else None


def disposable_copy(root):
    """Why `root` must not be applied, or None for a primary clone."""
    root = Path(root).resolve()
    parts = [part.lower() for part in root.parts]  # this disk may ignore case
    # The second test covers a ~/.claude that is a link: the resolved path then has no `.claude`.
    cache = [part.lower() for part in Path.home().joinpath(*CACHE_PARTS).resolve().parts]
    if CACHE_PARTS in zip(parts, parts[1:], parts[2:]) or parts[:len(cache)] == cache:
        return "a plugin cache copy"
    git = root / ".git"
    if git.is_dir():  # a primary clone
        return None
    try:
        link = git.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError):
        return "a copy whose .git file cannot be read"
    if link.startswith("gitdir:") and Path(link[len("gitdir:"):].strip()).parent.name == "worktrees":
        return "a linked git worktree"
    return None


def clone_script(plugin_dir):
    """`sync_script` of the installed paths.json, when it is in a primary clone. Else None."""
    try:
        paths = json.loads((Path(plugin_dir) / "paths.json").read_text(encoding="utf-8"))
        script = Path(paths["sync_script"]).resolve()
        if script.is_file() and not disposable_copy(script.parent.parent):
            return script
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        pass
    return None


def clone_command(plugin_dir, args):
    """The command that runs the installed clone script with `args`, or None."""
    script = clone_script(plugin_dir)
    return f"`python3 {shlex.quote(str(script))} {args}`" if script else None


def config_args(plugin_dir):
    """('--config <quoted>', exists) for a non-default config_path in paths.json, else ('', True)."""
    try:
        paths = json.loads((Path(plugin_dir) / "paths.json").read_text(encoding="utf-8"))
        if not isinstance(paths, dict):
            return "", True
        raw_cfg = paths.get("config_path")
        if not isinstance(raw_cfg, str) or not raw_cfg:
            return "", True
        cfg = Path(raw_cfg).expanduser().resolve()
        raw_sync = paths.get("sync_script")
        default = (
            Path(raw_sync).expanduser().resolve().parent / "harness.json"
            if isinstance(raw_sync, str) and raw_sync
            else None
        )
        if cfg == default:
            return "", True
        return "--config " + shlex.quote(str(cfg)), cfg.is_file()
    except (OSError, ValueError, TypeError, RuntimeError):
        return "", True


def plugin_files(agy_dir, python, spec):
    """{name: text} of the files that are installed beside hooks.json for `spec`."""
    files = {name: (agy_dir / name).read_bytes().decode("utf-8") for name in COPIED}
    if uses_hook_cmd(spec):
        files["hook.cmd"] = hook_cmd_text(python)
    return files


def installed_files(plugin_dir, names):
    """{name: text} of those files that are there. Any line end reads as \\n."""
    return {name: (plugin_dir / name).read_text(encoding="utf-8") for name in names if (plugin_dir / name).is_file()}


def holds(path, text):
    """True when the file at `path` holds exactly the bytes of `text`."""
    try:
        return path.read_bytes() == text.encode("utf-8")
    except OSError:
        return False


def put_exact(path, text, backup):
    """Write `text` with its own line ends, atomically. Returns (changed, backup path or None)."""
    if holds(path, text):
        return False, None
    made = backup(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-ywsync-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(text.encode("utf-8"))
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return True, made


def differing_files(plugin_dir, root, spec_of=hook_spec):
    """Which of the installed files are not what the repo at `root` installs."""
    differ = []
    for name in COPIED:
        source = root / "agy" / name
        if name != "hook.py" and not source.is_file():
            continue  # an older clone has no such module
        try:
            if (plugin_dir / name).read_bytes() != source.read_bytes():
                differ.append(name)
        except OSError:
            differ.append(name)
    try:
        spec = json.loads((plugin_dir / "hooks.json").read_text(encoding="utf-8"))[HOOK_KEY]
        python = kept_python(spec, plugin_dir)
        wanted = spec_of(python or "python")
        by_cmd = uses_hook_cmd(wanted)
        if by_cmd and not (python and holds(plugin_dir / "hook.cmd", hook_cmd_text(python))):
            differ.append("hook.cmd")
        if spec != wanted or not (python or by_cmd):
            differ.append("hooks.json")
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        differ.append("hooks.json")
    return differ


def version_of(root):
    """The plugin version of the repo at `root` as numbers, or () when it cannot be read."""
    try:
        manifest = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        return tuple(int(part) for part in manifest["version"].split("."))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ()
