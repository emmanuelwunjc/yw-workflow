#!/usr/bin/env python3
"""Run the agy self-check (agy/probe.py) on a paired computer, before a worker starts there.

usage: python3 agy/probe_remote.py --on <environment>

Finds the one clone of this repo on that computer, opens one terminal in it, runs `agy/probe.py --token <random>`
there, reads the screen until the result line comes, and closes the terminal. It keeps no record.
Exit 0 only when the line says passed, holds the hash of this run's token, and comes from a version that has this
check. Else exit 1, and the reason is printed.
"""
import argparse
import hashlib
import json
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
if str(HERE) not in sys.path:  # `python3 -I` leaves the script folder out
    sys.path.insert(0, str(HERE))

from probe import RESULT_MARK, SHOWN_CHARS  # noqa: E402

TIME_LIMIT_SECONDS = 90  # from the first call until the result line
CLOSE_LIMIT_SECONDS = 8  # below kill_grace_seconds of space cleanup, so a cut start still closes the terminal
POLL_SECONDS = 1
FIRST_VERSION = "1.41.46"  # the first version whose probe.py takes --token
# The lookahead: the hash ends there, so a version and a hash with no space between them split correctly.
RESULT = re.compile(RESULT_MARK + r"\s*(passed|failed)\s*(\d+\.\d+\.\d+)\s*([0-9a-f]{64})(?![0-9a-f])")
STOPPED = []  # the TERM or INT signals received. No handler raises, so a terminal is never left without its handle.


class Refused(Exception):
    """Why no worker may start on that computer."""


def orca(timeout, *args, own_group=False):
    """The result of one orca call. `own_group` keeps a signal to this process group away from the call."""
    try:
        done = subprocess.run([shutil.which("orca") or "orca", *args, "--json"], capture_output=True, encoding="utf-8",
                              errors="replace", timeout=timeout, start_new_session=own_group)
        if done.returncode:
            raise Refused(f"`orca {args[0]} {args[1]}` failed: {(done.stdout + done.stderr).strip()[-SHOWN_CHARS:]}")
        return json.loads(done.stdout)["result"]
    except subprocess.TimeoutExpired:
        raise Refused(f"`orca {args[0]} {args[1]}` did not answer in time") from None
    except (OSError, ValueError, KeyError, TypeError) as why:
        raise Refused(f"`orca {args[0]} {args[1]}` gave no usable answer: {why!r}") from None


def left(deadline):
    seconds = deadline - time.monotonic()
    if STOPPED:
        raise Refused("stopped by a signal")
    if seconds <= 0:
        raise Refused(f"no result line within {TIME_LIMIT_SECONDS} seconds")
    return seconds


def clone_path(environment, deadline):
    """The folder of the one clone of this repo on `environment`."""
    manifest = json.loads((HERE.parent / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    key = manifest["repository"].split("://", 1)[-1].removesuffix(".git").lower()
    repos = orca(left(deadline), "repo", "list", "--environment", environment).get("repos") or []
    paths = [r["path"] for r in repos
             if ((r.get("gitRemoteIdentity") or {}).get("canonicalKey") or "").lower() == key]
    if len(paths) != 1:
        raise Refused(f"{len(paths)} clones of {key} there, and the check needs exactly one")
    return paths[0]


def screen_text(terminal):
    """The rows of the screen, with each wrapped row joined to the row before it."""
    rows, info = terminal.get("tail") or [], terminal.get("tailRows") or []
    text = ""
    for i, row in enumerate(rows):
        if i and len(info) == len(rows):
            text += " " * info[i - 1].get("trailingSpaces", 0) if info[i].get("wrapped") else "\n"
        text += row
    return text


def read_result(environment, handle, deadline):
    """(match of the result line, screen text), as soon as the line is on the screen."""
    text, error = "", ""
    while True:
        try:
            seconds = left(deadline)
        except Refused as why:
            raise Refused(f"{why}. Last screen: {text[-SHOWN_CHARS:]!r} {error}".rstrip()) from None
        try:
            text = screen_text(orca(min(seconds, CLOSE_LIMIT_SECONDS), "terminal", "read", "--environment",
                                    environment, "--terminal", handle, "--screen")["terminal"])
            found = RESULT.search(text)
            if found:
                return found, text
        except (Refused, KeyError, TypeError) as why:  # one failed read is tried again until the limit
            error = str(why)
        time.sleep(POLL_SECONDS)


def check(environment):
    """Raise Refused unless the self-check passes on `environment`."""
    deadline = time.monotonic() + TIME_LIMIT_SECONDS
    clone = clone_path(environment, deadline)
    windows = re.match(r"[A-Za-z]:|\\\\", clone)
    token = secrets.token_hex(8)
    command = f"{'python' if windows else 'python3'} agy/probe.py --token {token}"
    # Without --worktree, orca picks the workspace of the caller, which the other computer does not have.
    created = orca(left(deadline), "terminal", "create", "--environment", environment, "--worktree", f"path:{clone}",
                   *(["--shell", "cmd.exe"] if windows else []), "--command", command, own_group=True)
    handle = (created.get("terminal") or {}).get("handle")
    if not handle:
        raise Refused(f"`orca terminal create` gave no terminal handle: {created}")
    try:
        found, text = read_result(environment, handle, deadline)
    finally:
        try:
            orca(CLOSE_LIMIT_SECONDS, "terminal", "close", "--environment", environment, "--terminal", handle,
                 own_group=True)
        except Refused as why:
            print(f"WARNING: close terminal {handle} on {environment} by hand: {why}", file=sys.stderr)
    word, version, digest = found.groups()
    if digest != hashlib.sha256(token.encode()).hexdigest():
        raise Refused("the result line holds an incorrect hash of the token")
    if tuple(map(int, version.split("."))) < tuple(map(int, FIRST_VERSION.split("."))):
        raise Refused(f"the clone there is version {version}, and the check needs {FIRST_VERSION} or later")
    if word != "passed":
        raise Refused(f"the check there did not pass: {text[-SHOWN_CHARS:]!r}")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # the reason holds text that the other computer wrote
        getattr(stream, "reconfigure", lambda **_: None)(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description="Run the agy self-check on a paired computer.")
    parser.add_argument("--on", required=True, help="The Orca environment of that computer.")
    environment = parser.parse_args(argv).on
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda number, _: STOPPED.append(number))
    try:
        check(environment)
        if STOPPED:
            raise Refused("stopped by a signal")
    except Refused as why:
        print(f"agy self-check on {environment} failed: {why}")
        return 1
    print(f"agy self-check on {environment} passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
