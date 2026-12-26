#!/usr/bin/env python3
"""Self-check of the installed agy setup: ask its guards one test question.

usage: python3 agy/probe.py [--plugin-dir <folder>] [--token <text>]   (default: plugin_dir of agy/harness.json)

Runs the PreToolUse command of the installed hooks.json, in the plugin folder, with one shell call, `echo yw-probe`.
The payload names a scratch git repo whose one repo hook denies with the reason `yw-probe`. Nothing runs the call.
Then runs the same command in a copy of the plugin folder whose hook.py ends with status 1, and
needs the fixed answer of the command.
Exit 0 only when both answers are as expected. Else exit 1, and the answer is printed.
With --token, one last line gives the result to agy/probe_remote.py, which reads it from a terminal.
"""
import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
if str(HERE) not in sys.path:  # `python3 -I` leaves the script folder out
    sys.path.insert(0, str(HERE))

from installed import HOOK_KEY, NO_ANSWER  # noqa: E402

TIME_LIMIT_SECONDS = 30
END_LIMIT_SECONDS = 5  # to collect a process after the kill
MARK = "yw-probe"
# A fixed id, so that the state files a guard writes for the check are easy to find.
CONVERSATION = "yw-probe"
SHOWN_CHARS = 600
RESULT_MARK = "yw-probe-result"


def scratch_base():
    """A temporary folder outside the home folder."""
    home = Path.home().resolve()
    for raw in (tempfile.gettempdir(), os.environ.get("PUBLIC"), os.environ.get("ProgramData"), "/tmp"):
        if raw and os.path.isdir(raw) and os.access(raw, os.W_OK):
            folder = Path(raw).resolve()
            if folder != home and home not in folder.parents:
                return folder
    raise OSError("no writable temporary folder outside the home folder")


def make_repo(repo):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True, env=env, timeout=TIME_LIMIT_SECONDS)
    hook = {"type": "command", "command": f"echo {MARK} >&2; exit 2"}
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [hook]}]}}), encoding="utf-8")


def end_tree(proc):
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        proc.wait(timeout=END_LIMIT_SECONDS)
    except subprocess.TimeoutExpired:
        pass


def run_command(command, folder, payload, env=None):
    """(exit status, stdout, stderr) of `command` run as agy runs a hook. TimeoutExpired at the time limit."""
    args = f"cmd.exe /d /c {command}" if os.name == "nt" else ["sh", "-c", command]
    proc = subprocess.Popen(args, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True, env=env)
    try:
        out, err = proc.communicate(json.dumps(payload).encode("utf-8"), timeout=TIME_LIMIT_SECONDS)
    except BaseException:
        end_tree(proc)
        raise
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def failure(plugin_dir):
    """Why the setup installed in `plugin_dir` does not pass, or None."""
    plugin_dir = Path(plugin_dir)
    hooks_file = plugin_dir / "hooks.json"
    try:
        spec = json.loads(hooks_file.read_text(encoding="utf-8"))[HOOK_KEY]
        command = spec["PreToolUse"][0]["hooks"][0]["command"]
    except (OSError, ValueError, KeyError, IndexError, TypeError) as why:
        return f"no PreToolUse command can be read from {hooks_file}: {why!r}"
    try:
        with tempfile.TemporaryDirectory(prefix="yw-probe-", dir=scratch_base()) as scratch:
            scratch_path = Path(scratch)
            repo = scratch_path / "repo"
            probe_home = scratch_path / "home"
            repo.mkdir()
            make_repo(repo)
            settings_file = probe_home / ".gemini" / "antigravity-cli" / "settings.json"
            settings_file.parent.mkdir(parents=True)
            settings_file.write_text(
                json.dumps({"trustedWorkspaces": [str(repo.resolve())]}), encoding="utf-8"
            )
            env = dict(os.environ, HOME=str(probe_home), USERPROFILE=str(probe_home))
            env.pop("ANTIGRAVITY_APP_DATA_DIR", None)
            payload = {"conversationId": CONVERSATION, "cwd": str(repo),
                       "toolCall": {"name": "run_command", "args": {"CommandLine": f"echo {MARK}", "Cwd": str(repo)}}}
            why = unexpected(command, plugin_dir, payload, MARK, env=env)
            if why:
                return why
            broken = scratch_path / "plugin"
            shutil.copytree(plugin_dir, broken)
            (broken / "hook.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
            why = unexpected(command, broken, payload, json.loads(NO_ANSWER)["reason"], env=env)
            return why and f"with a hook.py that ends with status 1, no fixed answer: {why}"
    except subprocess.TimeoutExpired:
        return f"`{command}` did not end within the time limit of {TIME_LIMIT_SECONDS} seconds"
    except (OSError, subprocess.SubprocessError) as why:
        return f"the check could not run `{command}`: {why}"


def unexpected(command, folder, payload, reason, env=None):
    """Why `command`, run in `folder`, gives no deny with `reason`. None when it does."""
    status, out, err = run_command(command, folder, payload, env=env)
    try:
        answer = json.loads(out)
        if status == 0 and answer["decision"] == "deny" and answer["reason"] == reason:
            return None
    except (ValueError, KeyError, TypeError):
        pass
    return (f"`{command}` ended with status {status}, stdout {out.strip()[-SHOWN_CHARS:]!r}, "
            f"stderr {err.strip()[-SHOWN_CHARS:]!r}")


def default_plugin_dir():
    conf = json.loads((HERE / "harness.json").read_text(encoding="utf-8"))
    return Path(conf["plugin_dir"]).expanduser()


def result_line(passed, token):
    """The token is in the typed command, so only its hash shows that a program made this line."""
    manifest = json.loads((HERE.parent / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    word = "passed" if passed else "failed"
    return f"{RESULT_MARK} {word} {manifest['version']} {hashlib.sha256(token.encode()).hexdigest()}"


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # the reason holds text that the hook command wrote
        getattr(stream, "reconfigure", lambda **_: None)(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description="Self-check of the installed agy setup.")
    parser.add_argument("--plugin-dir", help="Installed plugin folder (default: plugin_dir of harness.json).")
    parser.add_argument("--token", help="Add the result line, with the hash of this text.")
    args = parser.parse_args(argv)
    why = failure(Path(args.plugin_dir).expanduser() if args.plugin_dir else default_plugin_dir())
    print(f"agy self-check failed: {why}" if why else "agy self-check passed")
    if args.token:
        print(result_line(not why, args.token))
    return 1 if why else 0


if __name__ == "__main__":
    sys.exit(main())
