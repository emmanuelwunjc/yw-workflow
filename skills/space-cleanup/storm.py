"""Storm alarm: this computer has too much to do. It reads and reports, and it stops no process.

Two alarms, each with a key that names it in storms.json (key -> time of the last report):
  load             the 1-minute load is above storm_load_per_core times the CPU cores
  <pid> <lstart>   an agent process has more than storm_tree_processes child processes, at any depth
The start time in the key makes a pid that is used again a new alarm. A limit of 0 turns its alarm off.
"""
import json
import os
import sys
import time
from collections import Counter

import processes
import state_io

FILENAME = "storms.json"


def recorded(cfg):
    """key -> time of each alarm that was reported inside storm_repeat_minutes. A bad file reads as empty."""
    rows, now = state_io._read_raw(state_io.state_dir(cfg) / FILENAME), time.time()
    if not isinstance(rows, dict):
        return {}
    # Compare and do not subtract: a huge number in a bad file overflows a subtraction.
    return {key: at for key, at in rows.items()
            if isinstance(at, (int, float)) and now - cfg["storm_repeat_minutes"] * 60 < at <= now}


def record(cfg, keys):
    """Add keys to storms.json. The apply lock lets one writer in, so one temporary name is enough."""
    target = state_io.state_dir(cfg) / FILENAME
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps({**recorded(cfg), **dict.fromkeys(keys, time.time())}), encoding="utf-8")
    os.replace(temp, target)


def _load(cfg):
    cores = os.cpu_count() or 0
    limit = cfg["storm_load_per_core"] * cores
    try:
        load = os.getloadavg()[0]
    except OSError as why:
        print(f"load check failed: {why}", file=sys.stderr)
        return
    if 0 < limit < load:
        yield "load", f"load {load:.1f} is above {limit:g} ({cores} cores)"


def _trees(cfg, known):
    limit = cfg["storm_tree_processes"]
    if limit <= 0:
        return
    try:
        procs = processes.table()
    except RuntimeError as why:  # the load alarm and the rest of the run still work
        print(f"process count failed: {why}", file=sys.stderr)
        return
    sizes = Counter()
    for pid in procs:
        # The last agent on the way up is the outer one, so an agent inside its tree gives no second alarm.
        agents = [p for p in processes.ancestors(pid, procs) if procs[p]["name"] in cfg["agent_process_names"]]
        if agents and agents[-1] != pid:
            sizes[agents[-1]] += 1
    for pid, size in sizes.items():
        key = f"{pid} {procs[pid]['lstart']}"
        if size > limit and key not in known:
            where = processes.cwd_of(pid) or "an unknown folder"
            yield key, f"pid {pid} {procs[pid]['name']} has {size} child processes (limit {limit}) in {where}"


def find(cfg, known=()):
    """[(key, text)] of each alarm of this moment that is not in known."""
    return [(key, text) for key, text in (*_load(cfg), *_trees(cfg, known)) if key not in known]
