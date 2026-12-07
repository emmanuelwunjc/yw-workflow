#!/usr/bin/env python3
"""Self-test for `yw-models failover` (tools/yw_models.py failover_spec, apply_failover).

Uses a temp HOME. Never touches real user config.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = str(ROOT / "tools" / "yw-models")
sys.path.insert(0, str(ROOT / "tools"))
import yw_models


def main():
    failures = []

    def check(name, cond, detail=""):
        print("%s %s" % ("PASS" if cond else "FAIL", name))
        if not cond:
            failures.append("%s: %s" % (name, detail))

    catalog = yw_models.load_catalog()
    target = catalog["failover_presets"]["claude"]
    want = catalog["presets"][target]["roles"]["worker"]
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, HOME=tmp)
        state_file = Path(tmp) / ".yw-models.json"

        def run(*args):
            return subprocess.run([CLI, *args], env=env, capture_output=True, text=True)

        def state():
            return json.loads(state_file.read_text()) if state_file.exists() else {}

        r = run("failover", "worker", "--dry-run")
        check("dry-run exits 0 and writes nothing", r.returncode == 0 and not state_file.exists(), r.stderr)
        check("dry-run names the target", "[dry-run]" in r.stdout, r.stdout)

        r = run("failover", "worker")
        check("failover exits 0", r.returncode == 0, r.stderr)
        check("override equals target preset spec", state().get("overrides", {}).get("worker") == want, str(state()))
        flags = run("flags", "worker").stdout.split()
        check("flags worker now use the target agent", flags[1] == want["agent"], str(flags))

        before = state_file.read_text()
        r = run("failover", "worker")
        check("second run is idempotent", r.returncode == 0 and state_file.read_text() == before, r.stdout + r.stderr)
        check("second run reports nothing to change", "nothing to change" in r.stdout, r.stdout)

        # Other roles, preset, previous_preset and until stay untouched.
        state_file.write_text(json.dumps({"preset": "claude", "previous_preset": "claude", "until": "2099-01-01",
                                          "overrides": {"reviewer": {"effort": "low"}}}))
        r = run("failover", "worker")
        st = state()
        check("other fields untouched",
              (st["preset"], st["previous_preset"], st["until"], st["overrides"]["reviewer"])
              == ("claude", "claude", "2099-01-01", {"effort": "low"}), str(st))
        check("worker override added", st["overrides"].get("worker") == want, str(st))

        r = run("failover", "nosuchrole")
        check("unknown role fails", r.returncode != 0, r.stdout)
        r = run("failover")
        check("missing role fails", r.returncode != 0, r.stdout)

        # Subagent role stays on claude in agy-week: failover_spec returns None (idempotent).
        state_file.write_text(json.dumps({"preset": "claude"}))
        r = run("failover", "subagent")
        check("subagent failover is idempotent no-op",
              r.returncode == 0 and "nothing to change" in r.stdout and json.loads(state_file.read_text()) == {"preset": "claude"},
              r.stdout + r.stderr)

        # agy-claude runs on antigravity: failover worker is an idempotent no-op.
        state_file.write_text(json.dumps({"preset": "agy-claude"}))
        r_ac = run("failover", "worker")
        check("agy-claude worker failover is idempotent no-op",
              r_ac.returncode == 0 and "nothing to change" in r_ac.stdout
              and json.loads(state_file.read_text()) == {"preset": "agy-claude"},
              r_ac.stdout + r_ac.stderr)

        # Direct helper checks for failover_spec / apply_failover.
        st = {"preset": "claude", "previous_preset": "claude", "until": "2099-01-01"}
        eff = yw_models.resolve(catalog, st)
        check("failover_spec returns target spec for claude worker", yw_models.failover_spec(catalog, eff, "worker") == want)
        got = yw_models.apply_failover(catalog, st, "worker")
        check("apply_failover sets worker override", got == want and st["overrides"] == {"worker": want})
        check("apply_failover second call returns None", yw_models.apply_failover(catalog, st, "worker") is None)

        # hybrid preset + user-state role_pools failover: clears state role_pools[worker] and locks flags --seed to agy
        state_file.write_text(json.dumps({
            "preset": "hybrid",
            "role_pools": {"worker": [
                {"agent": "claude", "model": "sonnet", "effort": "", "surface": "terminal", "weight": 1},
            ]},
        }))
        r_hyb_fo = run("failover", "worker")
        st_hyb = state()
        check("hybrid failover exits 0 and clears state role_pools",
              r_hyb_fo.returncode == 0
              and "role_pools" not in st_hyb
              and st_hyb.get("overrides", {}).get("worker") == want,
              str(st_hyb))
        f0, f1 = run("flags", "worker", "--seed", "0"), run("flags", "worker", "--seed", "1")
        check("hybrid flags --seed 0 and --seed 1 both follow failover override",
              f0.returncode == 0 and f1.returncode == 0
              and len(f0.stdout.split()) > 1 and len(f1.stdout.split()) > 1
              and f0.stdout.split()[1] == want["agent"]
              and f1.stdout.split()[1] == want["agent"],
              f0.stdout + f0.stderr)
        check("hybrid second failover is idempotent no-op",
              "nothing to change" in run("failover", "worker").stdout)

    if failures:
        print("\n%d failure(s)" % len(failures))
        return 1
    print("\nall passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
