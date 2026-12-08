#!/usr/bin/env python3
"""Start the next worker where there is room.

usage: start_worker.py --eg377 <start command with --on EG377> --mac <start command for this machine>

The Mac has room (cleanup.py --placement): run the --mac command. Else run the --eg377 command, and
when that fails or takes too long (TERM, then KILL), run the --mac command at once and log a line. It never waits for
EG377 (owner, 2026-12-08). Exit code: that of the last command. 2: nothing was started.
"""
import json
import os
import shlex
import signal
import subprocess
import sys

import cleanup

RULE = cleanup.HERE.parents[1] / "hooks" / "model-rule.py"


def refused(command):
    """The model rule hook sees only what a shell starts, so ask it about each command here."""
    payload = {"tool_name": "Bash", "tool_input": {"command": shlex.join(command)}, "cwd": os.getcwd()}
    out = subprocess.run([sys.executable, str(RULE)], input=json.dumps(payload), capture_output=True, text=True)
    return out.stderr.strip() or "the model rule hook failed" if out.returncode else None


def mac_has_room(cfg):
    try:
        return cleanup.placement(cfg) == 0
    except Exception as why:  # not measured: try EG377 first
        print(f"placement failed: {why}", file=sys.stderr)
        return False


def run_limited(command, timeout, grace):
    """Exit code of command. A cut run gets TERM on its whole process group, so a start script can
    free its lock, and KILL after `grace` seconds."""
    proc = subprocess.Popen(command, start_new_session=True)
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


def main(argv):
    split = argv.index("--mac") if "--mac" in argv else 0
    eg377, mac = argv[1:split], argv[split + 1:]
    if argv[:1] != ["--eg377"] or not mac or not any(a == "--on" or a.startswith("--on=") for a in eg377):
        print(__doc__, file=sys.stderr)
        return 2
    for command in (eg377, mac):
        why = refused(command)
        if why:
            print(why, file=sys.stderr)
            return 2
    cfg = cleanup.config()
    if not mac_has_room(cfg):
        sys.stdout.flush()
        try:
            code = run_limited(eg377, cfg["eg377_start_timeout_seconds"], cfg["kill_grace_seconds"])
            failure = f"exit {code}" if code else None
        except (OSError, subprocess.TimeoutExpired) as why:
            failure = str(why).split("]")[-1] if isinstance(why, OSError) else "timed out"
        if not failure:
            return 0
        # A start that timed out can still arrive on EG377, so the line says to look there.
        note = f"{failure}. Started on the Mac. Check EG377 for a late worker."
        print(f"EG377 start failed: {note}", file=sys.stderr)
        try:
            cleanup.log(cfg, "start", "EG377", "failed", note)
        except OSError as why:  # a full disk must not stop the start
            print(f"ledger not written: {why}", file=sys.stderr)
    sys.stdout.flush()
    return subprocess.run(mac).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
