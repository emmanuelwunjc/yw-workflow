#!/usr/bin/env python3
"""Fake `orca` for the remote agy self-check (agy/probe_remote.py): one other computer with one terminal.

FAKE_REMOTE picks what that computer does. FAKE_LOG is a folder: remote.log gets one line per call.
"""
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

VERSION = "1.41.46"  # the version that the clone there reports
KEY = "github.com/emmanuelwunjc/yw-workflow"


def answer(result):
    print(json.dumps({"ok": True, "result": result}))


def repos(mode):
    def repo(path, key):
        return {"id": path, "path": path, "gitRemoteIdentity": {"canonicalKey": key}}

    clone = os.environ.get("FAKE_CLONE", "/clone/yw-workflow")
    found = [repo("/clone/alpha", "github.com/o/alpha"), {"id": "folder", "path": "/clone"}]
    if mode != "noclone":
        found.append(repo(clone, KEY))
    if mode == "twoclones":
        found.append(repo(clone + "-2", KEY))
    return found


def screen(mode, command):
    """(rows, tailRows) of the terminal, the typed command first."""
    token = re.search(r"--token (\w+)", command).group(1)
    rows = [f"C:\\clone>{command}"]
    if mode != "noline":
        word = "failed" if mode == "failed" else "passed"
        digest = hashlib.sha256((token if mode != "badhash" else token + "x").encode()).hexdigest()
        version = "1.0.0" if mode == "old" else VERSION
        rows.append("agy self-check failed: fake-guard-error" if mode == "failed" else "agy self-check passed")
        rows.append(f"yw-probe-result {word} {version} {digest}")
    info = [{"wrapped": False, "trailingSpaces": 0} for _ in rows]
    if mode == "split":  # break the result line twice: at a space, and inside the hash
        line = rows.pop()
        info.pop()
        rows += ["yw-probe-result passed", line[23:-30], line[-30:]]
        info += [{"wrapped": False, "trailingSpaces": 1}, {"wrapped": True, "trailingSpaces": 0},
                 {"wrapped": True, "trailingSpaces": 0}]
    return rows, info


def main(argv):
    mode = os.environ.get("FAKE_REMOTE", "pass")
    log = Path(os.environ["FAKE_LOG"])
    with open(log / "remote.log", "a", encoding="utf-8") as out:
        out.write(" ".join(argv) + "\n")
    verb = " ".join(argv[:2])
    if mode == "silent":
        sys.exit("the computer does not answer")
    if verb == "repo list":
        answer({"repos": repos(mode)})
    elif verb == "terminal create":
        (log / "command").write_text(argv[argv.index("--command") + 1], encoding="utf-8")
        if mode == "slowcreate":
            time.sleep(2)
        answer({"terminal": {"handle": "term_remote"}})
    elif verb == "terminal read":
        rows, info = screen(mode, (log / "command").read_text(encoding="utf-8"))
        answer({"terminal": {"handle": "term_remote", "tail": rows, "tailRows": info, "source": "screen"}})
    elif verb == "terminal close":
        answer({"close": {"handle": "term_remote"}})
    else:
        sys.exit(f"fake orca: no such call: {verb}")


if __name__ == "__main__":
    main(sys.argv[1:])
