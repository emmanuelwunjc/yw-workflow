#!/usr/bin/env python3
"""Start the next worker where there is room.

usage: start_worker.py [--ticket <n>] [--lock-key <key>] [--repo <owner/name>] [--heavy] [--read-only]
       (--remote <start command with --on <host>> [--remote ...] | --remote-template <start command>)
       --local <start command for this machine>

One --remote uses its host only. Repeated --remote ranks the named hosts. --remote-template ranks the enabled
hosts of remote_hosts (config.local.json), else queue_remote_environment: `{host}` in an argument is replaced,
else `--on <host>` is appended. With no enabled host it logs a warning and runs --local. host_pool.py holds the pool.
With `--repo`, GH_REPO is set for the hooks. With `--ticket` and `--repo`, `tools/loop1_verdict.py` must say PASS before
placement (SKIP_LOOP1_GATE=1 skips it). When `--ticket` or `--lock-key` is given, runs `orca/loop/live_clash.py` across
this machine, each configured host and each `--on` host before placement, and propagates exit 10/11 without falling
back to `--local`. `--mac` is another name for `--local`.
A host that does not answer that check gets no start: log a line and go on. A remote host above its load or memory
limit gets no start either (host_pool.over_limits, read directly before each remote start).
This machine has room (cleanup.py --placement, with no load limit for a project in `exempt_projects`): run the
--local command. Else run the remote command of the best host, and when that fails or takes too long (TERM, then KILL),
check again for a late worker (`--ticket`, and `--lock-key` or else the `--name` of that command). A clash exits 10. Else try the next host, then --local. Only the wait queue
below holds a start back when no remote host can take it (owner, 2026-12-24). `--heavy` tries a remote host first also
when this machine has room: the caller decides that the work is heavy. Before each --local run, live_limit.py applies
the limit on agents in work (exit 12). After it, start_queue.py can make the start wait (exit 13): a --local command
that runs start.sh asks there itself, and gets YW_REMOTE_FAILED=1 when each target host did not answer, was busy,
was full or its start failed.
An antigravity worker starts only after the agy self-check. A --local command with `--agent antigravity` first runs it here
(agy/probe.py), and a failed check starts nothing. A remote command with `--agent antigravity` first runs it there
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
import host_pool
import live_limit
import start_queue
from host_pool import NO_CHECK, NO_REMOTE_NO_GH, flag_values

sys.path.insert(0, str(cleanup.HERE.parents[1] / "agy"))
import probe_remote  # noqa: E402

RULE = cleanup.HERE.parents[1] / "hooks" / "model-rule.py"
LIVE_CLASH = Path(__file__).resolve().parents[2] / "orca" / "loop" / "live_clash.py"
PLAN_GUARD = cleanup.HERE.parents[1] / "hooks" / "loop1-plan-guard.py"
VERDICT = cleanup.HERE.parents[1] / "tools" / "loop1_verdict.py"
PROBE = cleanup.HERE.parents[1] / "agy" / "probe.py"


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


def start_limit(command, seconds):
    """The time limit of the start on a remote host. start.sh can run the self-check inside it."""
    check = probe_remote.TIME_LIMIT_SECONDS + probe_remote.CLOSE_LIMIT_SECONDS
    return seconds + check * is_start_sh(command)


def check_live_clash(ticket, lock_key, repo, hosts, required):
    """(exit code, lower case names of the required hosts that did not answer) of live_clash.py across this
    machine and `hosts`. None with no ticket and no lock key: nothing to check."""
    if not ticket and not lock_key:
        return None
    envs = ["local", *(h for h in hosts if h.lower() != "local")]
    per_host = float(os.environ.get("LIVE_CLASH_TIMEOUT") or 20)
    cmd = [sys.executable, str(LIVE_CLASH), "--envs", ",".join(envs), "--timeout", str(per_host), "--allow-unreachable-remote"]
    for flag, value in (("--ticket", ticket), ("--lock-key", lock_key), ("--repo", repo),
                        *(("--require-env", name) for name in required)):
        if value:
            cmd += [flag, value]
    sys.stdout.flush()
    try:
        proc = subprocess.run(cmd, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
                              timeout=max(per_host * max(len(envs), 2) + 10, 60))
    except (OSError, subprocess.TimeoutExpired) as why:
        print(f"live clash check failed: {why}", file=sys.stderr)
        return 11, set()
    sys.stderr.write(proc.stderr)
    unseen = {line.split(":", 1)[1].strip().lower() for line in proc.stderr.splitlines() if line.startswith("UNSEEN_ENV:")}
    if proc.returncode == 14 and not unseen:  # no name: trust none of them
        unseen = {name.lower() for name in required}
    return (proc.returncode if proc.returncode in (0, 10, 11, 14) else 11), unseen


def parse_opts(argv):
    opts, i = {"--ticket": "", "--lock-key": "", "--repo": ""}, 0
    heavy, read_only = False, False
    while i < len(argv) and argv[i] not in ("--remote", "--remote-template"):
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
                if i + 1 >= len(argv) or not argv[i + 1] or argv[i + 1] in ("--remote", "--remote-template", "--local", "--mac"):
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
    parsed, local = host_pool.parse_remote_args(rest[:split]), rest[split + 1:]
    if not parsed or not local:
        print(__doc__, file=sys.stderr)
        return 2
    mode, commands = parsed
    cfg = cleanup.config()
    try:
        pool = start_queue.settings(cfg)
        found = host_pool.targets(pool, mode, commands)
        cli_hosts = [] if mode == "template" else [v for c in commands for v in flag_values(c, "--on")]
        hosts = host_pool.all_configured_hosts(pool, cli_hosts)
    except (OSError, ValueError) as why:
        print(f"remote hosts not read: {why} (no worker started)", file=sys.stderr)
        return 2
    for command in [*(c for _, c in found), local]:
        why = refused(command, opts["--repo"])
        if why:
            print(why, file=sys.stderr)
            return 2
    why = loop1_refused(opts["--ticket"], opts["--repo"])
    if why:
        print(why, file=sys.stderr)
        return 2
    ticket, lock_key, repo = opts["--ticket"], opts["--lock-key"], opts["--repo"]
    clash_code, unseen = check_live_clash(ticket, lock_key, repo, hosts, [h.name for h, _ in found]) or (0, set())
    if clash_code and clash_code != 14:  # 14: a target host does not answer, and all that was read is clean
        return clash_code
    # start.sh checks the wait queue itself. For another command this process does it.
    script = is_start_sh(local)
    wait = {"repo": repo, "ticket": ticket if repo else "", "lock_key": lock_key}

    def note(name, text, outcome="skipped"):
        print(f"{name} start failed: {text}" if outcome == "failed" else text, file=sys.stderr)
        log_start(cfg, name, outcome, text)

    def start(host, command):
        sys.stdout.flush()
        if antigravity(command) and not opts["--read-only"] and not is_start_sh(command):
            return NO_REMOTE_NO_GH
        over = host_pool.over_limits(host, pool, start_queue.timeout(pool))
        if over:
            return host_pool.Busy(over)
        if antigravity(command) and not remote_probe_passed(host.name):
            return NO_CHECK
        limit = start_limit(command, host.start_timeout_seconds or cfg["remote_start_timeout_seconds"])
        try:
            return run_limited(command, limit, cfg["kill_grace_seconds"], env=child_env(opts["--read-only"]))
        except (OSError, subprocess.TimeoutExpired) as why:
            return str(why).split("]")[-1] if isinstance(why, OSError) else "timed out"

    def late_check(command, names):
        key = lock_key or (flag_values(command, "--name") or [""])[-1]
        return check_live_clash(ticket, key, repo, hosts, names)

    outcomes = {}
    target = " ".join(x for x in (ticket and f"#{ticket.lstrip('#')}", lock_key and f"lock:{lock_key}") if x)
    for host, command in found:
        if host.name.lower() in unseen:
            outcomes[host.name] = "skipped" if antigravity(command) else "unreachable"
            note(host.name, f"{host.name} does not answer. Live workers there are not checked for {target}. No start there.")
    if not found:
        print(f"WARNING: {host_pool.no_hosts(pool)}, so no remote start. Set a host in {pool['state_dir']}/config.local.json.",
              file=sys.stderr)
    left = [t for t in found if t[0].name not in outcomes]
    known = (repo or os.environ.get("GH_REPO") or "").lower()
    exempt = {str(e).lower() for e in pool.get("exempt_projects") or []}  # the same rule as start_queue.py
    stays = known in exempt or (exempt and not known)
    here = {**cfg, "placement_max_load": 0 if stays else pool.get("placement_max_load", 0)}
    if left and (opts["--heavy"] or not local_has_room(here)):
        if mode != "single":  # one --remote starts with no count of the agents there
            try:
                left = host_pool.ranked(left, start_queue.timeout(pool), note, outcomes)
            except host_pool.VerificationError as why:
                print(f"VERIFICATION_FAILED: {why} (no worker started)", file=sys.stderr)
                return 11
        code = host_pool.failover(left, start, late_check, note, outcomes)
        if code == 0 and not script:
            start_queue.done(**wait)
        if code is not None:
            return code
    remote_failed = host_pool.all_failed(found, outcomes)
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
