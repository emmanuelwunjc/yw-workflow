#!/usr/bin/env python3
"""Start the next worker where there is room.

usage: start_worker.py [--ticket <n>] [--lock-key <key>] [--repo <owner/name>] [--heavy] [--read-only] --remote <start command with --on <host>> --local <start command for this machine>

With `--repo`, GH_REPO is set for the hooks. With `--ticket` and `--repo`, `tools/loop1_verdict.py` must say PASS before
placement (SKIP_LOOP1_GATE=1 skips it). When `--ticket` or `--lock-key` is given, runs `orca/loop/live_clash.py` across local and remote `--on`
hosts before placement and propagates exit 10/11 without falling back to `--local`. `--mac` is another name for `--local`.
When the --on computer does not answer that check, the --remote command does not run: log a line and run --local.
This machine has room (cleanup.py --placement): run the --local command. Else run the --remote command, and
when that fails or takes too long (TERM, then KILL), check again for a late worker (`--ticket`, and `--lock-key` or else
the `--name` of the --remote command). A clash exits 10. Else run the --local command and log a line. Only the wait queue
below holds a start back when the remote host does not answer (owner, 2026-12-24). `--heavy` tries --remote first also when this machine has room: the caller decides that the
work is heavy. Before each --local run, live_limit.py applies the limit on agents in work (exit 12). After it,
start_queue.py can make the start wait (exit 13): a --local command that runs start.sh asks there itself, and gets
YW_REMOTE_FAILED=1 when the --on computer did not answer or the start there failed.
An antigravity worker starts only after the agy self-check. A --local command with `--agent antigravity` first runs it here
(agy/probe.py), and a failed check starts nothing. A --remote command with `--agent antigravity` first runs it there
(agy/probe_remote.py). After a failed check that command does not run, and one that ends with 15 (start.sh: the check
there failed) counts as not tried. Exit code: that of the last command (or 10/11 on clash/verification failure).
2: nothing was started.
"""
import json
import os
import shlex
import signal
import subprocess
import sys
from pathlib import Path

import cleanup
import live_limit
import start_queue

sys.path.insert(0, str(cleanup.HERE.parents[1] / "agy"))
import probe_remote  # noqa: E402

RULE = cleanup.HERE.parents[1] / "hooks" / "model-rule.py"
LIVE_CLASH = Path(__file__).resolve().parents[2] / "orca" / "loop" / "live_clash.py"
PLAN_GUARD = cleanup.HERE.parents[1] / "hooks" / "loop1-plan-guard.py"
VERDICT = cleanup.HERE.parents[1] / "tools" / "loop1_verdict.py"
PROBE = cleanup.HERE.parents[1] / "agy" / "probe.py"
NO_CHECK = 15  # start.sh: the worker would be antigravity, and the self-check on the --on computer failed
NO_REMOTE_NO_GH = 16  # start.sh: writing antigravity worker cannot run on --on without no-gh support


def refused(command, repo=""):
    """The hooks see only what a shell starts, so ask the model rule and the Loop 1 plan guard about each command here.
    GH_REPO names the GitHub repo, because a bot home has no git remote to read it from."""
    payload = {"tool_name": "Bash", "tool_input": {"command": shlex.join(command)}, "cwd": os.getcwd()}
    env = {**os.environ, **({"GH_REPO": repo} if repo else {})}
    for hook, failed in ((RULE, "the model rule hook failed"), (PLAN_GUARD, "the Loop 1 plan guard failed")):
        out = subprocess.run([sys.executable, str(hook)], input=json.dumps(payload), capture_output=True, encoding="utf-8", errors="replace", env=env)
        if out.returncode:
            return out.stderr.strip() or failed
    return None


def loop1_refused(ticket, repo):
    """Why a builder may not start on `ticket`, or None. Asks tools/loop1_verdict.py when both are known."""
    if not ticket or not repo:
        return None
    if os.environ.get("SKIP_LOOP1_GATE") == "1":
        print(f"SKIP_LOOP1_GATE=1 skips the Loop 1 plan-review check for #{ticket}", file=sys.stderr)
        return None
    out = subprocess.run([sys.executable, str(VERDICT), ticket.lstrip("#"), "-R", repo], capture_output=True, encoding="utf-8", errors="replace")
    return f"#{ticket}: Loop 1 is not PASS: {(out.stdout + out.stderr).strip()} (no worker started)" if out.returncode else None


def local_has_room(cfg):
    try:
        return cleanup.placement(cfg) == 0
    except Exception as why:  # not measured: try the remote host first
        print(f"placement failed: {why}", file=sys.stderr)
        return False


def flag_values(command, flag):
    """Each value of `flag x` or `flag=x` in command."""
    values, i = [], 0
    while i < len(command):
        if command[i] == flag and i + 1 < len(command):
            values.append(command[i + 1])
            i += 2
        elif command[i].startswith(flag + "="):
            values.append(command[i].split("=", 1)[1])
            i += 1
        else:
            i += 1
    return values


def antigravity(command):
    return "antigravity" in flag_values(command, "--agent")


def is_start_sh(command):
    return any(os.path.basename(a) == "start.sh" for a in command)


def child_env(read_only, extra=None):
    env = dict(os.environ)
    if read_only:
        env["YW_AGY_READ_ONLY"] = "1"
    else:
        env.pop("YW_AGY_READ_ONLY", None)
    if extra:
        env.update(extra)
    return env


def probe_refused():
    """Why no antigravity worker may start on this computer, or None. Asks agy/probe.py."""
    out = subprocess.run([sys.executable, str(PROBE)], capture_output=True, encoding="utf-8", errors="replace")
    return f"{(out.stdout + out.stderr).strip()} (no worker started)" if out.returncode else None


def remote_probe_passed(name):
    """Ask agy/probe_remote.py about computer `name`. Its reason goes to stderr."""
    out = subprocess.run([sys.executable, probe_remote.__file__, "--on", name],
                         capture_output=True, encoding="utf-8", errors="replace")
    if out.returncode:
        print((out.stdout + out.stderr).strip(), file=sys.stderr)
    return not out.returncode


def start_limit(command, cfg):
    """The time limit of the start on the --on computer. start.sh can run the self-check inside it."""
    check = probe_remote.TIME_LIMIT_SECONDS + probe_remote.CLOSE_LIMIT_SECONDS
    return cfg["remote_start_timeout_seconds"] + check * is_start_sh(command)


def check_live_clash(ticket, lock_key, repo, remote):
    """Run live_clash.py across local + remote --on hosts."""
    if not ticket and not lock_key:
        return 0
    envs, seen, on = [], set(), flag_values(remote, "--on")
    for env in ["local"] + on:
        if env and env.lower() not in seen:
            seen.add(env.lower())
            envs.append(env)
    per_host = float(os.environ.get("LIVE_CLASH_TIMEOUT") or 20)
    cmd = [sys.executable, str(LIVE_CLASH), "--envs", ",".join(envs), "--timeout", str(per_host),
           "--allow-unreachable-remote", "--require-env", on[-1]]
    if ticket:
        cmd += ["--ticket", ticket]
    if lock_key:
        cmd += ["--lock-key", lock_key]
    if repo:
        cmd += ["--repo", repo]
    try:
        proc = subprocess.run(cmd, timeout=max(per_host * max(len(envs), 2) + 10, 60))
    except (OSError, subprocess.TimeoutExpired) as why:
        print(f"live clash check failed: {why}", file=sys.stderr)
        return 11
    return proc.returncode if proc.returncode in (0, 10, 11, 14) else 11


def parse_opts(argv):
    opts, i = {"--ticket": "", "--lock-key": "", "--repo": ""}, 0
    heavy, read_only = False, False
    while i < len(argv) and argv[i] != "--remote":
        arg = argv[i]
        if arg == "--heavy":
            heavy, i = True, i + 1
            continue
        if arg == "--read-only":
            read_only, i = True, i + 1
            continue
        matched = False
        for flag in opts:
            if arg == flag:
                if i + 1 >= len(argv) or not argv[i + 1] or argv[i + 1] in ("--remote", "--local", "--mac"):
                    return None, argv[i:]
                opts[flag] = argv[i + 1]
                i += 2
                matched = True
                break
            if arg.startswith(flag + "="):
                val = arg.split("=", 1)[1]
                if not val:
                    return None, argv[i:]
                opts[flag] = val
                i += 1
                matched = True
                break
        if not matched:
            return None, argv[i:]
    return {**opts, "--heavy": heavy, "--read-only": read_only}, argv[i:]


def run_limited(command, timeout, grace, env=None):
    """Exit code of command. A cut run gets TERM on its whole process group, so a start script can
    free its lock, and KILL after `grace` seconds."""
    proc = subprocess.Popen(command, start_new_session=True, env=env)
    # The command has its own group, so pass a TERM of this process on to it.
    before = signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        return proc.wait(timeout=timeout)
    except BaseException:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
                proc.wait(timeout=grace)
            except (OSError, subprocess.TimeoutExpired):
                pass
        raise
    finally:
        signal.signal(signal.SIGTERM, before)


def log_start(cfg, target, outcome, note):
    try:
        cleanup.log(cfg, "start", target, outcome, note)
    except OSError as why:  # a full disk must not stop the start
        print(f"ledger not written: {why}", file=sys.stderr)


def main(argv):
    opts, rest = parse_opts(argv)
    if opts is None:
        print(__doc__, file=sys.stderr)
        return 2
    split = next((i for i, a in enumerate(rest) if a in ("--local", "--mac")), 0)
    remote, local = rest[1:split], rest[split + 1:]
    if rest[:1] != ["--remote"] or not local or not any(a == "--on" or a.startswith("--on=") for a in remote):
        print(__doc__, file=sys.stderr)
        return 2
    for command in (remote, local):
        why = refused(command, opts["--repo"])
        if why:
            print(why, file=sys.stderr)
            return 2
    why = loop1_refused(opts["--ticket"], opts["--repo"])
    if why:
        print(why, file=sys.stderr)
        return 2
    clash_code = check_live_clash(opts["--ticket"], opts["--lock-key"], opts["--repo"], remote)
    silent = clash_code == 14  # the --on computer does not answer: all that was read is clean
    if clash_code and not silent:
        return clash_code
    cfg = cleanup.config()
    remote_failed = silent and not antigravity(remote)
    # start.sh checks the wait queue itself. For another command this process does it.
    script = is_start_sh(local)
    wait = {"repo": opts["--repo"], "ticket": opts["--ticket"] if opts["--repo"] else "", "lock_key": opts["--lock-key"]}
    name = flag_values(remote, "--on")[-1]
    if silent:
        target = " ".join(x for x in (opts["--ticket"] and f"#{opts['--ticket'].lstrip('#')}",
                                      opts["--lock-key"] and f"lock:{opts['--lock-key']}") if x)
        note = f"{name} does not answer. Live workers there are not checked for {target}. No start there."
        print(note, file=sys.stderr)
        log_start(cfg, name, "skipped", note)
    elif opts["--heavy"] or not local_has_room(cfg):
        sys.stdout.flush()
        if antigravity(remote) and not opts["--read-only"] and not is_start_sh(remote):
            code, failure = NO_REMOTE_NO_GH, None
        else:
            code, failure = NO_CHECK if antigravity(remote) and not remote_probe_passed(name) else None, None
        if code is None:
            try:
                code = run_limited(remote, start_limit(remote, cfg), cfg["kill_grace_seconds"], env=child_env(opts["--read-only"]))
                if code in (10, 11):
                    return code
                failure = f"exit {code}" if code else None
            except (OSError, subprocess.TimeoutExpired) as why:
                failure = str(why).split("]")[-1] if isinstance(why, OSError) else "timed out"
        if code == NO_CHECK:
            note = f"The agy self-check did not pass, so no antigravity worker starts on {name}."
            print(note, file=sys.stderr)
            log_start(cfg, name, "skipped", note)
        elif code == NO_REMOTE_NO_GH:
            note = f"Writing antigravity workers require no-GitHub-login launch, so no worker starts on {name}."
            print(note, file=sys.stderr)
            log_start(cfg, name, "skipped", note)
        elif not failure:
            if not script:
                start_queue.done(**wait)
            return 0
        else:
            remote_failed = True
            # A start that failed or timed out can still arrive there, so look again before the local start.
            lock_key = opts["--lock-key"] or (flag_values(remote, "--name") or [""])[-1]
            sys.stdout.flush()
            late = check_live_clash(opts["--ticket"], lock_key, opts["--repo"], remote)
            if late == 10:
                note = f"{failure}. A late worker runs, so it was not started on this machine."
            else:
                note = f"{failure}. Started on this machine. Check {name} for a late worker."
                if not opts["--ticket"] and not lock_key:
                    note += " No ticket, lock key or name: no late worker check."
                elif late:
                    note += " The late worker check was not possible."
            print(f"{name} start failed: {note}", file=sys.stderr)
            log_start(cfg, name, "failed", note)
            if late == 10:
                return late
    code = live_limit.check(opts["--repo"])
    if code:
        return code
    why = None
    if antigravity(local):
        if not opts["--read-only"] and not is_start_sh(local):
            why = "writing antigravity workers need no GitHub login: use orca/loop/start.sh, agy/no_gh_launch.py, or --read-only (no worker started)"
        elif flag_values(local, "--on"):
            why = "a --local command with --on runs no agy self-check (no worker started)"
        else:
            why = probe_refused()
    if why:
        print(why, file=sys.stderr)
        return 2
    env = child_env(opts["--read-only"], {"YW_REMOTE_FAILED": "1"} if remote_failed else None)
    if not script:
        os.environ.update(env)
        if start_queue.check(writer="helper", **wait):
            return start_queue.WAIT
        if start_queue.identify(**wait)[0]:  # with no key, a wrapper that runs start.sh is checked there
            env["YW_WAIT_CHECKED"] = "1"
    sys.stdout.flush()
    code = subprocess.run(local, env=env).returncode
    if not code and not script:
        start_queue.done(**wait)
    return code


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # the messages hold text that this program read
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main(sys.argv[1:]))
