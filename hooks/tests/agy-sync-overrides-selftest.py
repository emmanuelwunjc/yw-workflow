#!/usr/bin/env python3
"""Self-test: agy/sync.py preset sync (Unit 7) keeps user overrides in ~/.yw-models.json.

Runs offline in a temporary HOME per case.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from agy_plain_copy import ROOT
SYNC_PY = ROOT / "agy" / "sync.py"
OVERRIDES = {"worker": {"agent": "claude", "model": "haiku", "effort": "", "surface": "terminal"}}
SCOPED = [{"id": "repo-scope", "match": {"repo": "example-org/sample-web"},
           "roles": {"worker": OVERRIDES["worker"]}}]
BAD_SCOPED = [{"bad": "rule"}]


def sync(home, args):
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    for key in ("ORCA_BOTS_JSON", "ORCA_REPOS_JSON", "ORCA_AUTOMATIONS_JSON"):
        env.pop(key, None)
    conf = json.loads((ROOT / "agy" / "harness.json").read_text(encoding="utf-8"))
    conf["skills"]["plugin_skill_includes"] = {}
    conf_path = home / "harness.json"
    conf_path.write_text(json.dumps(conf), encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(SYNC_PY), *args, "--profile", "core-bot",
         "--preset", "agy-3tier", "--config", str(conf_path)],
        capture_output=True, text=True, env=env,
    )
    assert done.returncode == 0, f"sync {args} exited {done.returncode}\n{done.stdout}\n{done.stderr}"


def apply_and_check(initial):
    """Apply the preset over `initial` state, then require a clean --check."""
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        state_file = home / ".yw-models.json"
        if initial is not None:
            state_file.write_text(json.dumps(initial), encoding="utf-8")
        sync(home, ["--apply"])
        written = json.loads(state_file.read_text(encoding="utf-8"))
        sync(home, ["--check"])
        sync_state = home / ".gemini" / "yw-harness-state" / "sync-state.json"
        base = json.loads(sync_state.read_text(encoding="utf-8"))["units"]["global:yw-models"]
        assert written["preset"] == "agy-3tier", written
        return written, base


def main():
    written, base = apply_and_check(
        {"preset": "claude", "overrides": OVERRIDES, "scoped_overrides": SCOPED})
    assert written.get("overrides") == OVERRIDES, written
    assert written.get("scoped_overrides") == SCOPED, written
    assert base["agy_hash"] != base["cc_hash"], base

    written, _ = apply_and_check(
        {"preset": "agy-week", "previous_preset": "claude", "until": "2020-01-01",
         "overrides": OVERRIDES, "scoped_overrides": SCOPED})
    assert "overrides" not in written and "until" not in written, written
    assert written.get("scoped_overrides") == SCOPED, written

    for initial in (
        None,
        {"preset": "claude", "overrides": {}, "scoped_overrides": []},
        {"preset": "claude", "overrides": {"no-such-role": {}}},
        {"preset": "claude", "scoped_overrides": BAD_SCOPED},
        {"preset": "claude", "overrides": OVERRIDES, "scoped_overrides": BAD_SCOPED},
    ):
        written, base = apply_and_check(initial)
        assert set(written) == {"preset", "previous_preset"}, (initial, written)
        assert base["agy_hash"] == base["cc_hash"], (initial, base)

    print("OK: preset sync keeps valid overrides and drops expired or invalid ones")


if __name__ == "__main__":
    main()
