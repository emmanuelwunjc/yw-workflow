#!/usr/bin/env python3
"""Self-test of agy/probe.py, and of the self-check that agy/sync.py --apply runs.

Each case uses a fake HOME and a fake plugin folder. No agy session and no network.
"""
import hashlib
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from agy_plain_copy import ROOT

PROBE = ROOT / "agy" / "probe.py"
SYNC = ROOT / "agy" / "sync.py"
REMOTE = ROOT / "agy" / "probe_remote.py"
FAKE_ORCA = ROOT / "hooks" / "tests" / "fake_remote_orca.py"
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "agy"))
from installed import HOOK_KEY, hook_spec  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(f"ok   {name}" if ok else f"FAIL {name}: {detail}")
    if not ok:
        FAILS.append(name)


def set_command(plugin, command):
    plugin.mkdir(parents=True, exist_ok=True)
    spec = hook_spec(sys.executable)
    spec["PreToolUse"][0]["hooks"][0]["command"] = command
    (plugin / "hooks.json").write_text(json.dumps({HOOK_KEY: spec}), encoding="utf-8")


def good_plugin(plugin):
    """The adapter of this repo, installed with the guards of this repo."""
    set_command(plugin, hook_spec(sys.executable)["PreToolUse"][0]["hooks"][0]["command"])
    (plugin / "yw_shell.py").write_bytes((ROOT / "agy" / "yw_shell.py").read_bytes())
    (plugin / "tool_calls.py").write_bytes((ROOT / "agy" / "tool_calls.py").read_bytes())
    (plugin / "repo_root.py").write_bytes((ROOT / "agy" / "repo_root.py").read_bytes())
    (plugin / "repo_hooks.py").write_bytes((ROOT / "agy" / "repo_hooks.py").read_bytes())
    (plugin / "hook.py").write_bytes((ROOT / "agy" / "hook.py").read_bytes())
    (plugin / "paths.json").write_text(json.dumps({"hooks": str(ROOT / "hooks")}), encoding="utf-8")


def answering(plugin, code):
    """A hook command that runs `code`."""
    set_command(plugin, f"{shlex.quote(sys.executable)} ./answer.py")
    (plugin / "answer.py").write_text(code, encoding="utf-8")


def probe(env, *args, cwd=None):
    return subprocess.run([sys.executable, "-I", str(PROBE), *args], capture_output=True, encoding="utf-8",
                          errors="replace", env=env, cwd=cwd, timeout=120)


def alive(pid):
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat.rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        if Path("/proc").is_dir():
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def probe_cases(tmp, env):
    broken = tmp / "broken"
    set_command(broken, "/no/such/program ./hook.py pre")
    done = probe(env, "--plugin-dir", str(broken))
    check("a command that cannot run: exit 1", done.returncode == 1, done.stdout + done.stderr)
    check("a command that cannot run: the reason is printed", "/no/such/program" in done.stdout, done.stdout)

    missing = probe(env, "--plugin-dir", str(tmp / "nothing"))
    check("no hooks.json: exit 1 with the reason", missing.returncode == 1 and "hooks.json" in missing.stdout,
          missing.stdout + missing.stderr)

    good = tmp / "good"
    good_plugin(good)
    done = probe(env, "--plugin-dir", str(good))
    check("a good setup: exit 0", done.returncode == 0, done.stdout + done.stderr)

    bot = tmp / "bot"
    bot.mkdir()
    (bot / "bot.json").write_text("{}", encoding="utf-8")
    done = probe(dict(env, BOT_HOME=str(bot)), "--plugin-dir", str(good), cwd=bot)
    check("a good setup, run from a bot home: exit 0", done.returncode == 0, done.stdout + done.stderr)

    plain = tmp / "plain"
    good_plugin(plain)
    set_command(plain, f"{shlex.quote(sys.executable)} ./hook.py pre")
    done = probe(env, "--plugin-dir", str(plain))
    check("a command with no fixed answer: exit 1", done.returncode == 1 and "fixed answer" in done.stdout,
          done.stdout + done.stderr)
    check("the check leaves the installed hook.py as it is",
          (plain / "hook.py").read_bytes() == (ROOT / "agy" / "hook.py").read_bytes())

    default = Path(env["HOME"]) / ".gemini" / "config" / "plugins" / "yw-harness"
    good_plugin(default)
    done = probe(env)
    check("the default plugin folder is the one of harness.json", done.returncode == 0, done.stdout + done.stderr)

    for name, code in (
        ("another reason", 'print(\'{"decision": "deny", "reason": "yw-probe and more"}\')'),
        ("an allow", 'print(\'{"decision": "allow", "reason": "yw-probe"}\')'),
        ("no answer", "pass"),
        ("a failed command", 'print(\'{"decision": "deny", "reason": "yw-probe"}\'); raise SystemExit(1)'),
    ):
        answering(tmp / "answer", code)
        done = probe(env, "--plugin-dir", str(tmp / "answer"))
        check(f"{name} does not pass", done.returncode == 1, done.stdout + done.stderr)

    seen = tmp / "seen.json"
    answering(tmp / "look", f"""
import json, os, sys
from pathlib import Path
data = json.load(sys.stdin)
repo = Path(data["cwd"])
Path({str(seen)!r}).write_text(json.dumps({{"data": data, "folder": os.getcwd(), "git": (repo / ".git").is_dir(),
    "settings": json.loads((repo / ".claude" / "settings.json").read_text())}}))
""")
    probe(env, "--plugin-dir", str(tmp / "look"))
    got = json.loads(seen.read_text(encoding="utf-8"))
    call, repo = got["data"]["toolCall"], Path(got["data"]["cwd"])
    check("the payload is one shell call", (call["name"], call["args"]["CommandLine"]) == ("run_command", "echo yw-probe"), call)
    check("the command runs in the plugin folder", Path(got["folder"]) == (tmp / "look").resolve(), got["folder"])
    check("the scratch folder is a git repo", got["git"], got)
    hooks = [h["command"] for g in got["settings"]["hooks"]["PreToolUse"] for h in g["hooks"]]
    check("the scratch repo has one repo hook", hooks == ["echo yw-probe >&2; exit 2"], hooks)
    check("the scratch repo is outside the home folder", not repo.is_relative_to(Path(env["HOME"]).resolve()), repo)
    check("the scratch repo is removed", not repo.exists(), repo)

    pid_file = tmp / "child.pid"
    answering(tmp / "slow", f"""
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open({str(pid_file)!r}, "w").write(str(child.pid))
time.sleep(60)
""")
    script = (f"import sys; sys.path.insert(0, {str(ROOT / 'agy')!r}); sys.dont_write_bytecode = True; "
              f"import probe; probe.TIME_LIMIT_SECONDS = 3; "
              f"sys.exit(probe.main(['--plugin-dir', {str(tmp / 'slow')!r}]))")
    start = time.monotonic()
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, encoding="utf-8", env=env, timeout=120)
    took = time.monotonic() - start
    check("a command that does not end: exit 1", done.returncode == 1 and "time limit" in done.stdout,
          done.stdout + done.stderr)
    check("it ends within the time limit", took < 30, took)
    child = int(pid_file.read_text())
    for _ in range(100):
        if not alive(child):
            break
        time.sleep(0.05)
    check("no child process stays", not alive(child), child)


def token_cases(tmp, env):
    """--token adds the result line that a caller on another computer reads."""
    version = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    digest = hashlib.sha256(b"abc123").hexdigest()
    good_plugin(tmp / "token")
    for word, folder, status in (("passed", tmp / "token", 0), ("failed", tmp / "nothing", 1)):
        done = probe(env, "--plugin-dir", str(folder), "--token", "abc123")
        last = done.stdout.strip().splitlines()[-1]
        check(f"--token, a check that {word}: the result line is last",
              (done.returncode, last) == (status, f"yw-probe-result {word} {version} {digest}"),
              done.stdout + done.stderr)


def remote_cases(tmp, env):
    """agy/probe_remote.py with a fake orca on PATH."""
    bin_dir, log = tmp / "bin", tmp / "remote"
    bin_dir.mkdir()
    orca = bin_dir / "orca"
    orca.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(FAKE_ORCA))} "$@"\n',
                    encoding="utf-8")
    orca.chmod(0o755)
    env = dict(env, PATH=f"{bin_dir}{os.pathsep}{env['PATH']}", FAKE_LOG=str(log))
    short = (f"import sys; sys.path.insert(0, {str(ROOT / 'agy')!r}); sys.dont_write_bytecode = True; "
             f"import probe_remote; probe_remote.TIME_LIMIT_SECONDS = 3; "
             f"sys.exit(probe_remote.main(['--on', 'PC2']))")

    def fresh():
        shutil.rmtree(log, ignore_errors=True)
        log.mkdir()

    def calls(verb=""):
        path = log / "remote.log"
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        return [line for line in lines if line.startswith(verb)]

    def run(mode, short_limit=False, **extra):
        fresh()
        command = [sys.executable, "-c", short] if short_limit else [sys.executable, "-I", str(REMOTE), "--on", "PC2"]
        return subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace",
                              env=dict(env, FAKE_REMOTE=mode, **extra), timeout=120)

    done = run("pass")
    check("remote: a passed check exits 0", done.returncode == 0, done.stdout + done.stderr)
    create = calls("terminal create")
    check("remote: one terminal, in the clone, that runs probe.py with a token",
          len(create) == 1 and "--environment PC2 --worktree path:/clone/yw-workflow " in create[0]
          and "--command python3 agy/probe.py --token " in create[0] and "--shell" not in create[0], create)
    check("remote: the terminal is closed", len(calls("terminal close")) == 1, calls())
    first = create[0]
    run("pass")
    check("remote: the token is new for each run", calls("terminal create")[0] != first, first)

    done = run("pass", FAKE_CLONE="C:/code/yw-workflow")
    create = calls("terminal create")
    check("remote: a Windows clone gets cmd.exe and python",
          done.returncode == 0 and "--shell cmd.exe" in create[0] and "--command python agy/probe.py " in create[0],
          create)

    done = run("split")
    check("remote: a broken result line is read as one line", done.returncode == 0, done.stdout + done.stderr)

    for mode, reason, opened in (("failed", "fake-guard-error", 1), ("noline", "no result line", 1),
                                 ("badhash", "hash", 1), ("old", "version 1.0.0", 1),
                                 ("silent", "does not answer", 0), ("noclone", "0 clones", 0),
                                 ("twoclones", "2 clones", 0)):
        done = run(mode, short_limit=mode == "noline")
        check(f"remote {mode}: exit 1 with the reason", done.returncode == 1 and reason in done.stdout,
              done.stdout + done.stderr)
        check(f"remote {mode}: terminals opened and closed",
              (len(calls("terminal create")), len(calls("terminal close"))) == (opened, opened), calls())

    for mode, wait_for in (("noline", "terminal read"), ("slowcreate", "terminal create")):
        fresh()
        proc = subprocess.Popen([sys.executable, "-I", str(REMOTE), "--on", "PC2"], env=dict(env, FAKE_REMOTE=mode),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        for _ in range(200):
            if calls(wait_for):
                break
            time.sleep(0.05)
        os.killpg(proc.pid, signal.SIGTERM)
        out = proc.communicate(timeout=30)[0]
        check(f"remote: TERM during `{wait_for}` closes the terminal and does not pass",
              proc.returncode != 0 and len(calls("terminal close")) == 1, f"{proc.returncode} {calls()} {out}")


def end_case():
    """end_tree also waits, so the killed process is collected when it returns."""
    import probe as module
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    module.end_tree(proc)
    check("end_tree waits for the process that it killed", proc.returncode is not None, proc.pid)
    proc.wait(timeout=30)


def sync_cases(tmp, env):
    """--apply runs the check after its writes. --check and --dry-run run none."""
    home = Path(env["HOME"])
    eng = home / ".claude" / "hooks" / "english-only.py"
    eng.parent.mkdir(parents=True, exist_ok=True)
    eng.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    (home / "CLAUDE.md").write_text("# Rules\n- Keep commits small.\n", encoding="utf-8")
    conf = json.loads((ROOT / "agy" / "harness.json").read_text(encoding="utf-8"))
    conf["skills"]["plugin_skill_includes"] = {}
    conf["rules"]["drop"], conf["rules"]["drop_sources"] = [], {}
    conf["plugin_dir"] = str(tmp / "synced")
    good_conf = tmp / "good.json"
    good_conf.write_text(json.dumps(conf), encoding="utf-8")
    conf["paths"]["hooks"] = str(tmp / "other-hooks")  # exists, so the plan passes, but the probe cannot
    shutil.copytree(ROOT / "hooks", tmp / "other-hooks")
    (tmp / "other-hooks" / "model-rule.py").write_text("import sys\nsys.exit(1)\n", encoding="utf-8")
    bad_conf = tmp / "bad.json"
    bad_conf.write_text(json.dumps(conf), encoding="utf-8")

    def sync(config, *mode):
        return subprocess.run([sys.executable, str(SYNC), *mode, "--scope", "global", "--config", str(config)],
                              capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=120)

    for mode in ("--check", "--dry-run"):
        done = sync(bad_conf, mode)
        check(f"sync {mode} runs no self-check", done.returncode == 1 and "self-check" not in done.stdout + done.stderr,
              done.stdout + done.stderr)
    done = sync(bad_conf, "--apply")
    check("sync --apply with a failed self-check: exit 4",
          done.returncode == 4 and "applied, but the self-check failed" in done.stderr, done.stdout + done.stderr)
    state = Path(env["HOME"]) / ".gemini" / "yw-harness-state" / "sync-state.json"
    check("the written files and the state stay", (tmp / "synced" / "hooks.json").is_file() and state.is_file())
    done = sync(good_conf, "--apply", "--resolve", "prefer-cc")
    check("sync --apply with a good setup: exit 0", done.returncode == 0, done.stdout + done.stderr)

    # A conflict: the same rules changed on the two sides.
    rules = sorted((home / ".gemini" / "config" / "rules").glob("yw-owner-*.md"))[0]
    rules.write_text(rules.read_text(encoding="utf-8") + "- A rule from the agy side.\n", encoding="utf-8")
    (home / "CLAUDE.md").write_text("# Rules\n- Keep commits very small.\n", encoding="utf-8")
    done = sync(bad_conf, "--apply", "--fast-forward-only")
    check("conflicts give exit 2, also when the self-check does not pass",
          done.returncode == 2 and "the self-check failed" in done.stderr,
          f"{done.returncode} {done.stdout}{done.stderr}")


def main():
    if os.name == "nt":
        print("skip: the fake setups of this test need sh")
        return 0
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str).resolve()
        home = tmp / "home"
        home.mkdir()
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
        probe_cases(tmp, env)
        token_cases(tmp, env)
        remote_cases(tmp, env)
        end_case()
        sync_cases(tmp, env)
    print(f"{len(FAILS)} failure(s)")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
