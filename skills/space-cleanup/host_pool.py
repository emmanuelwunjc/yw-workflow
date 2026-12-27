"""The pool of remote hosts: the remote_hosts entries, the command forms of start_worker.py, the probe, the
load and memory limits, the ranking and the failover.

Each function takes settings that the caller already merged (start_queue.settings()), and the start of a command
is a function that the caller passes in. So this module imports neither start_queue.py nor start_worker.py.
"""
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "orca" / "loop"))
import live_clash  # noqa: E402

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
NO_CHECK = 15  # start.sh: the worker would be antigravity, and the self-check on that computer failed
NO_REMOTE_NO_GH = 16  # start.sh: writing antigravity worker cannot run on a remote host without no-gh support
SKIPPED = {NO_CHECK: "The agy self-check did not pass, so no antigravity worker starts on {}.",
           NO_REMOTE_NO_GH: "Writing antigravity workers require no-GitHub-login launch, so no worker starts on {}."}
NOT_AVAILABLE = {"full": "is full", "busy": "is busy", "unreachable": "does not answer",
                 "unreadable": "gives a list that cannot be trusted"}
LIMITS = ("max_load_per_core", "max_memory_percent")  # in an entry. remote_<name> in the config is for the other hosts


class VerificationError(Exception):
    """A list that the host answers and that cannot be trusted."""


class Busy(str):
    """What is above its limit on a host, so no start ran there."""


class Host(NamedTuple):
    name: str
    priority: int = 100  # lower runs first
    enabled: bool = True
    max_live_agents: int = 0  # 0 means no limit
    start_timeout_seconds: float = None  # None means remote_start_timeout_seconds
    max_load_per_core: float = None  # None means remote_max_load_per_core, and 0 means no limit
    max_memory_percent: float = None  # None means remote_max_memory_percent, and 0 means no limit


def _number(value):
    """A finite number of 0 or more. A comparison with NaN is false."""
    return type(value) in (int, float) and 0 <= value < math.inf


def _entry(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or not NAME.fullmatch(raw["name"]):
        raise ValueError(f"remote_hosts: each entry needs a name (letters, digits, . _ -), not {raw!r}")
    host = Host(**{field: raw[field] for field in Host._fields if field in raw})
    timeout = host.start_timeout_seconds
    for field, good in (("priority", type(host.priority) is int), ("enabled", type(host.enabled) is bool),
                        ("max_live_agents", type(host.max_live_agents) is int and host.max_live_agents >= 0),
                        ("start_timeout_seconds", timeout is None or (type(timeout) in (int, float) and timeout > 0)),
                        *((name, getattr(host, name) is None or _number(getattr(host, name))) for name in LIMITS)):
        if not good:
            raise ValueError(f"remote_hosts: {host.name}: bad {field}: {getattr(host, field)!r}")
    return host


def entries(cfg):
    """Each remote_hosts entry, checked. A bad one raises ValueError, and so does a bad remote_max_* limit."""
    for key in (f"remote_{name}" for name in LIMITS):
        if not _number(cfg.get(key, 0)):
            raise ValueError(f"{key} is not a number of 0 or more: {cfg[key]!r}")
    raw = cfg.get("remote_hosts", [])
    if not isinstance(raw, list):
        raise ValueError("remote_hosts is not a list")
    hosts = [_entry(e) for e in raw]
    if len({h.name.lower() for h in hosts}) < len(hosts):
        raise ValueError("remote_hosts names one host two times")
    return hosts


def enabled_hosts(cfg):
    """The hosts that may get work. With an empty pool, the queue_remote_environment host."""
    pool, single = entries(cfg), cfg.get("queue_remote_environment")
    if pool:
        return [h for h in pool if h.enabled]
    return [Host(single)] if single else []


def all_configured_hosts(cfg, cli_hosts=()):
    """Each host name that can hold a live worker: disabled and full ones too, and the --on hosts."""
    names = [*(h.name for h in entries(cfg)), cfg.get("queue_remote_environment"), *cli_hosts]
    found = {}
    for name in filter(None, names):
        found.setdefault(name.lower(), name)
    return list(found.values())


def lookup(cfg, name):
    return next((h for h in entries(cfg) if h.name.lower() == name.lower()), Host(name))


def no_hosts(cfg):
    """Why enabled_hosts() is empty."""
    if cfg.get("remote_hosts"):
        return "remote_hosts has no enabled host"
    return "queue_remote_environment is empty and remote_hosts lists no host"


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


def parse_remote_args(args):
    """("single" | "repeated", commands) or ("template", [template]) of the arguments before --local, else None."""
    if "--remote-template" in args:
        ok = args[0] == "--remote-template" and len(args) > 1 and args.count("--remote-template") == 1
        return ("template", [args[1:]]) if ok and "--remote" not in args else None
    if args[:1] != ["--remote"]:
        return None
    commands = []
    for arg in args:
        if arg == "--remote":
            commands.append([])
        else:
            commands[-1].append(arg)
    on = [flag_values(c, "--on")[-1:] for c in commands]
    if not all(on) or not all(v[0] for v in on) or len({v[0].lower() for v in on}) < len(on):
        return None
    return ("single" if len(commands) == 1 else "repeated"), commands


def expand_template(template, host):
    if any("{host}" in arg for arg in template):
        return [arg.replace("{host}", host) for arg in template]
    return [*template, "--on", host]


def targets(cfg, mode, commands):
    """[(Host, command)]. --remote names its hosts, so `enabled` does not stop one. A template uses the pool."""
    if mode == "template":
        return [(h, expand_template(commands[0], h.name)) for h in enabled_hosts(cfg)]
    found = [(lookup(cfg, flag_values(c, "--on")[-1]), c) for c in commands]
    for host, _ in found:
        if mode == "repeated" and not host.enabled:
            print(f"{host.name} has enabled: false in remote_hosts. --remote names it, so it is used.", file=sys.stderr)
    return found


def probe_host(host, timeout):
    """("ok" | "full" | "unreachable", agents in work there, detail). Raises VerificationError."""
    result, retryable, error = live_clash.query_host(host.name, timeout)
    if error:
        if retryable:
            return "unreachable", 0, error
        raise VerificationError(error)
    own = {"local", host.name.lower()}  # a computer calls its own rows local. Rows of a third host add no load there.
    active = sum(live_clash.agent_state(a) not in live_clash.FINISHED_STATES
                 for w in result["worktrees"] if isinstance(w, dict) and str(w.get("hostId") or "local").lower() in own
                 for top in w.get("agents") or [] if isinstance(top, dict)
                 for a in live_clash.iter_agents(top))
    full = host.max_live_agents and active >= host.max_live_agents
    return ("full" if full else "ok"), active, f"{active} agents in work, limit {host.max_live_agents}"


def _reading(name, timeout):
    """(result.host of `orca diagnostics memory` on that host, why it is empty)."""
    cmd = [shutil.which("orca") or "orca", "diagnostics", "memory", "--environment", name, "--json"]
    try:
        out = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout, check=True)
        host = json.loads(out.stdout)["result"]["host"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as why:
        return {}, f"{type(why).__name__}: {why}"
    return (host, "") if isinstance(host, dict) else ({}, "host is not an object")


def over_limits(host, cfg, timeout):
    """Each value of the host that is above its limit, or "". A value that cannot be read gives a WARNING line and
    is no reason to skip the host, because a broken check must not stop all work."""
    max_load, max_memory = (cfg.get(f"remote_{name}", 0) if getattr(host, name) is None else getattr(host, name)
                            for name in LIMITS)
    if not max_load and not max_memory:
        return ""
    read, why = _reading(host.name, timeout)
    load, cores, memory = (read.get(key) if _number(read.get(key)) else None
                           for key in ("loadAverage1m", "cpuCoreCount", "memoryUsagePercent"))
    over, unread = [], []
    if max_load and (load is None or not cores):
        unread.append("load")
    elif max_load and load > max_load * cores:
        over.append(f"load {load:g} on {cores} cores, limit {max_load:g} for each core")
    if max_memory and memory is None:
        unread.append("memory")
    elif max_memory and memory > max_memory:
        over.append(f"memory {memory:g}%, limit {max_memory:g}%")
    if unread:
        print(f"WARNING: {host.name}: {' and '.join(unread)} not read ({why or 'no usable value'}). "
              "This does not stop a start there.", file=sys.stderr)
    return ", ".join(over)


def rank_candidates(probed):
    """The hosts that can take work, best first, of [(Host, state, agents in work)]."""
    free = [(host.priority, active, host.name, host) for host, state, active in probed if state == "ok"]
    return [entry[-1] for entry in sorted(free)]


def ranked(candidates, timeout, note, outcomes):
    """candidates with a host that is free, best first. The others get a line and an outcome."""
    probed = []
    for host, _ in candidates:
        state, active, detail = probe_host(host, timeout)
        probed.append((host, state, active))
        if state != "ok":
            outcomes[host.name] = state
            note(host.name, f"{host.name} {NOT_AVAILABLE[state]} ({detail}). No start there.")
    command = {host.name: c for host, c in candidates}
    return [(host, command[host.name]) for host in rank_candidates(probed)]


def all_remotes_unavailable(cfg, timeout):
    """Why no enabled host can take work, or "" when one can or none is enabled."""
    why = []
    for host in enabled_hosts(cfg):
        try:
            state = probe_host(host, timeout)[0]
        except VerificationError:
            state = "unreadable"  # not proof of room, so the hold stays
        if state == "ok" and not over_limits(host, cfg, timeout):
            return ""
        state = "busy" if state == "ok" else state
        why.append(f"{host.name} {NOT_AVAILABLE[state]}")
    return ", ".join(why)


def failover(candidates, start, late_check, note, outcomes):
    """Try each (Host, command) in order. Returns 0 after a start, 10 or 11 to stop with no start anywhere,
    else None: the caller starts on this computer.

    start(host, command) gives an exit code, or the text of why the command did not run. Busy: nothing ran there.
    late_check(command, names) gives (exit code, lower case names that did not answer), or None with nothing
    to check."""
    waiting = list(candidates)
    while waiting:
        host, command = waiting.pop(0)
        code = start(host, command)
        if code in (10, 11):
            return code
        if code in SKIPPED:
            outcomes[host.name] = "skipped"
            note(host.name, SKIPPED[code].format(host.name))
            continue
        if isinstance(code, Busy):
            outcomes[host.name] = "busy"
            note(host.name, f"{host.name} {NOT_AVAILABLE['busy']} ({code}). No start there.")
            continue
        if code == 0:
            return 0
        failure = code if isinstance(code, str) else f"exit {code}"
        outcomes[host.name] = "failed"
        # A start that failed or timed out can still arrive there, so look again before the next start.
        checked = late_check(command, [host.name, *(h.name for h, _ in waiting)])
        late, unseen = checked or (0, set())
        if late == 10:
            note(host.name, f"{failure}. A late worker runs, so it was not started on this machine.", "failed")
            return 10
        if late == 11:
            waiting = []  # the check stops at a bad list, so the hosts after it are not read
        for other, _ in [w for w in waiting if w[0].name.lower() in unseen]:
            outcomes[other.name] = "unreachable"
            note(other.name, f"{other.name} does not answer. No start there.")
        waiting = [w for w in waiting if w[0].name.lower() not in unseen]
        then = f"Trying {waiting[0][0].name}" if waiting else "Started on this machine"
        text = f"{failure}. {then}. Check {host.name} for a late worker."
        if checked is None:
            text += " No ticket, lock key or name: no late worker check."
        elif late == 11 or host.name.lower() in unseen:
            text += " The late worker check was not possible."
        note(host.name, text, "failed")
    return None


def all_failed(found, outcomes):
    """True when there is a target and each one failed, did not answer, is busy or is full. A skip is no failure."""
    return bool(found) and all(outcomes.get(h.name) in ("failed", "unreachable", "busy", "full") for h, _ in found)
