#!/usr/bin/env python3
"""Stand-in orca, gh and git for model-rule-selftest.py.

`fake_tools(esc_dir, replies)` returns a function for
inprocess_hook_testkit.patch_run. It answers the calls the hook makes, so a case
that runs in the test's own process starts no child process:

- `orca <a> <b> ...` returns the JSON in `replies[(a, b)]`, e.g. ("bot", "list"),
  or nothing. FAKE_ORCA_FAIL=1 fails every orca call. With `check=True` it then
  raises, as the real call would.
- `gh api repos/...` reads the JSON file named by FAKE_GH_DATA. FAKE_GH_FAIL=1,
  an unknown path or a missing FAKE_GH_DATA fails.
- `git -C <path> ...` fails as "not a repository", except inside `esc_dir`,
  where it returns None so the real git runs.

Anything else returns None, so the real command runs.
"""
import json
import os
import subprocess
from pathlib import Path


def fake_tools(esc_dir, replies):
    def fake(cmd, **kw):
        prog, args, code, out, err = cmd[0], list(cmd[1:]), 0, "", ""
        if prog == "orca":
            reply = replies.get(tuple(args[:2]))
            code, out = (1, "") if os.environ.get("FAKE_ORCA_FAIL") else (0, json.dumps(reply) + "\n" if reply else "")
        elif prog == "git" and args[:1] == ["-C"]:
            if Path(args[1]).resolve().is_relative_to(Path(esc_dir).resolve()):
                return None
            code, err = 128, "fatal: not a git repository\n"
        elif prog == "gh":
            data = json.load(open(os.environ["FAKE_GH_DATA"], encoding="utf-8")) if os.environ.get("FAKE_GH_DATA") else {}
            path = next((a for a in args if a.startswith("repos/")), None)
            if os.environ.get("FAKE_GH_FAIL") or args[:1] != ["api"] or path not in data:
                code, err = (2 if args[:1] != ["api"] else 1), "gh timed out\n"
            else:
                out = json.dumps([data[path]] if "--slurp" in args else data[path]) + "\n"
        else:
            return None
        if code and kw.get("check"):
            raise subprocess.CalledProcessError(code, cmd)
        return subprocess.CompletedProcess(cmd, code, out, err)

    return fake
