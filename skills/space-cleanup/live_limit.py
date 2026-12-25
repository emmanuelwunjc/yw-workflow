#!/usr/bin/env python3
"""One limit on agents in work on this computer, for every project.

usage: live_limit.py [--repo <owner/name>]    (else GH_REPO)
Prints the load, the free memory and the count. Load and memory never change the exit code.
Exit 0: the start may continue. Exit 12: agents in work are at or above `live_agents_max` and the project is not in
`exempt_projects`. A broken check (orca, or a config file) warns and exits 0.
Settings: config.json beside this file (SPACE_CLEANUP_CONFIG names another), then <state_dir>/config.local.json over
it. `live_agents_max` 0 or missing turns the limit off. With no `agent_count_timeout_seconds`, the limit is 30 seconds.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "orca" / "loop")]
import live_clash  # noqa: E402
import workspaces  # noqa: E402

AT_LIMIT = 12
DEFAULT_TIMEOUT_SECONDS = 30


def read_object(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object")
    return data


def checked(cfg):
    """(limit, time limit, exempt repos in lower case). A wrong type raises."""
    limit = cfg.get("live_agents_max", 0)
    timeout = cfg.get("agent_count_timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    exempt = cfg.get("exempt_projects", [])
    if type(limit) is not int or limit < 0:
        raise ValueError("live_agents_max is not a whole number of 0 or more")
    if type(timeout) not in (int, float) or not timeout > 0:
        raise ValueError("agent_count_timeout_seconds is not a number above 0")
    if not isinstance(exempt, list) or not all(isinstance(e, str) for e in exempt):
        raise ValueError("exempt_projects is not a list of names")
    return limit, timeout, {e.lower() for e in exempt}


def agents_in_work(timeout):
    result, _, error = live_clash.query_host("local", timeout)
    if error:
        raise RuntimeError(error)
    # The list can hold rows of other hosts. Their agents add no load here.
    return sum(live_clash.agent_state(a) not in live_clash.FINISHED_STATES
               for w in result["worktrees"] if w.get("hostId") in (None, "local")
               for a in workspaces.agents(w))


def free_memory(timeout):
    try:
        out = subprocess.run(["memory_pressure", "-Q"], capture_output=True, text=True, timeout=timeout, check=True)
        last = out.stdout.strip().splitlines()[-1]
        return last.split(":")[1].strip() if "free percentage:" in last else "unknown"
    except Exception:  # a report value only
        return "unknown"


def load_per_core():
    try:
        return " / ".join(f"{load / os.cpu_count():.1f}" for load in os.getloadavg())
    except Exception:  # a report value only
        return "unknown"


def check(repo=""):
    """Print the report line. Return 0 to continue the start, or AT_LIMIT."""
    repo = repo or os.environ.get("GH_REPO") or ""
    limit, timeout, count, broken = None, DEFAULT_TIMEOUT_SECONDS, None, ""
    known = None  # the number in config.json, for the warning
    try:
        cfg = read_object(Path(os.environ.get("SPACE_CLEANUP_CONFIG") or HERE / "config.json"))
        known = cfg.get("live_agents_max")
        local = Path(os.path.expanduser(cfg["state_dir"])) / "config.local.json"
        if os.path.lexists(local):
            cfg = {**cfg, **read_object(local)}
        limit, timeout, exempt = checked(cfg)
    except Exception as why:
        broken = str(why)
    try:
        count = agents_in_work(timeout)
    except Exception as why:
        broken = broken or str(why)
    shown = "unknown" if count is None else count
    total = f"{shown}, limit off" if limit == 0 else shown if limit is None else f"{shown}/{limit}"
    print(f"LOAD per core {load_per_core()} (1, 5, 15 min), free memory {free_memory(timeout)}, agents in work {total}")
    if limit == 0:
        return 0
    if broken:
        name = f" of {known}" if type(known) is int and known > 0 else ""
        print(f"WARNING: {broken}. The limit{name} is NOT checked. The start continues.", flush=True)
        return 0
    if count < limit:
        return 0
    at = f"AT LIMIT: {count} agents in work, limit {limit}."
    if repo.lower() in exempt:
        print(f"{at} {repo} is exempt, so the start continues.", flush=True)
    elif exempt and not repo:
        print(f"WARNING: {at} No repo is known, so pass --repo. The start continues.", flush=True)
    else:
        print(f"{at} No worker started. Start again when one is done.", flush=True)
        return AT_LIMIT
    return 0


def main(argv):
    parser = argparse.ArgumentParser(description="The limit on agents in work.")
    parser.add_argument("--repo", default="")
    return check(parser.parse_args(argv).repo)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    sys.exit(main(sys.argv[1:]))
