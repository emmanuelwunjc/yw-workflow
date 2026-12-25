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
        env = dict(os.environ, HOME=tmp, USERPROFILE=tmp)
        state_file = Path(tmp) / ".yw-models.json"

        def run(*args):
            return subprocess.run([CLI, *args], env=env, capture_output=True, text=True)

        def state():
            return json.loads(state_file.read_text()) if state_file.exists() else {}

        # With --quota agy, the pinned claude worker is a no-op
        r_noop = run("failover", "worker", "--quota", "agy")
        check("pinned worker failover --quota agy is no-op",
              r_noop.returncode == 0 and "nothing to change" in r_noop.stdout and not state_file.exists(),
              r_noop.stdout + r_noop.stderr)

        r = run("failover", "worker", "--quota", "anthropic", "--dry-run")
        check("dry-run exits 0 and writes nothing", r.returncode == 0 and not state_file.exists(), r.stderr)
        check("dry-run names the target", "[dry-run]" in r.stdout, r.stdout)

        r = run("failover", "worker", "--quota", "anthropic")
        check("failover --quota anthropic exits 0", r.returncode == 0, r.stderr)
        check("override equals agy-week failover spec", state().get("overrides", {}).get("worker") == want, str(state()))
        flags = run("flags", "worker").stdout.split()
        check("flags worker now use the failover agent", flags[1] == want["agent"], str(flags))

        before = state_file.read_text()
        r = run("failover", "worker", "--quota", "anthropic")
        check("second run is idempotent", r.returncode == 0 and state_file.read_text() == before, r.stdout + r.stderr)
        check("second run reports nothing to change", "nothing to change" in r.stdout, r.stdout)

        # Other roles, preset, previous_preset and until stay untouched.
        state_file.write_text(json.dumps({"preset": "claude", "previous_preset": "claude", "until": "2099-01-01",
                                          "overrides": {"reviewer": {"effort": "low"}}}))
        r = run("failover", "worker", "--quota", "anthropic")
        st = state()
        check("other fields untouched",
              (st["preset"], st["previous_preset"], st["until"], st["overrides"]["reviewer"])
              == ("claude", "claude", "2099-01-01", {"effort": "low"}), str(st))
        check("worker override added", st["overrides"].get("worker") == want, str(st))

        r = run("failover", "nosuchrole")
        check("unknown role fails", r.returncode != 0, r.stdout)
        r = run("failover")
        check("missing role fails", r.returncode != 0, r.stdout)

        # Subagent role in agy-week is antigravity Gemini: failover subagent flips from claude sonnet to agy-week.
        state_file.write_text(json.dumps({"preset": "claude"}))
        want_sub = catalog["presets"][target]["roles"]["subagent"]
        r = run("failover", "subagent")
        check("subagent failover flips to agy-week",
              r.returncode == 0 and state().get("overrides", {}).get("subagent") == want_sub,
              r.stdout + r.stderr)
        check("subagent failover second run is idempotent",
              "nothing to change" in run("failover", "subagent").stdout)

        # Pinned worker on agy-claude / agy-3tier / hybrid: failover --quota agy is a no-op;
        # failover --quota anthropic flips to agy.
        state_file.write_text(json.dumps({"preset": "agy-claude"}))
        r_ac_agy = run("failover", "worker", "--quota", "agy")
        check("pinned worker failover --quota agy is idempotent no-op",
              r_ac_agy.returncode == 0 and "nothing to change" in r_ac_agy.stdout
              and json.loads(state_file.read_text()) == {"preset": "agy-claude"},
              r_ac_agy.stdout + r_ac_agy.stderr)
        state_file.write_text(json.dumps({"preset": "agy-3tier"}))
        r_3t = run("failover", "worker", "--quota", "agy")
        check("agy-3tier pinned worker failover --quota agy is idempotent no-op",
              r_3t.returncode == 0 and "nothing to change" in r_3t.stdout
              and json.loads(state_file.read_text()) == {"preset": "agy-3tier"},
              r_3t.stdout + r_3t.stderr)

        # Direct helper checks for failover_spec / apply_failover (using --quota anthropic for pinned worker).
        st = {"preset": "claude", "previous_preset": "claude", "until": "2099-01-01"}
        eff = yw_models.resolve(catalog, st)
        check("failover_spec returns agy spec for pinned worker with quota='anthropic'",
              yw_models.failover_spec(catalog, eff, "worker", quota="anthropic") == want)
        want_rev = catalog["presets"][target]["roles"]["reviewer"]
        got = yw_models.apply_failover(catalog, st, "worker", quota="anthropic")
        check("apply_failover sets worker and non-exhausted reviewer overrides",
              got == want and st["overrides"] == {"worker": want, "reviewer": want_rev})
        check("apply_failover second call returns None", yw_models.apply_failover(catalog, st, "worker", quota="anthropic") is None)

        # A written reviewer override is named in the output (#827).
        pools = (("claude", catalog["reviewer_pairing"]["non_claude_family"], True),
                 ("antigravity", catalog["reviewer_pairing"]["claude_family"], False))
        for role in ("worker", "all"):
            for dry in ([], ["--dry-run"]):
                for label, entry, expected in pools:
                    state_file.write_text(json.dumps(
                        {"preset": "claude", "role_pools": {"reviewer": [dict(entry, weight=1)]}}), encoding="utf-8")
                    out = run("failover", role, "--quota", "anthropic", "--no-automations", *dry)
                    check("%s with a %s-only reviewer pool %s a reviewer line" % (
                              " ".join(["failover", role, *dry]), label, "prints" if expected else "prints no"),
                          out.returncode == 0 and ("Failover reviewer -> " in out.stdout) == expected,
                          out.stdout + out.stderr)
        state_file.unlink()

        # hybrid preset + stale user-state role_pools: pinned worker ignores role_pools, clears on failover --quota anthropic
        state_file.write_text(json.dumps({
            "preset": "hybrid",
            "role_pools": {"worker": [
                {"agent": "claude", "model": "sonnet", "effort": "", "surface": "terminal", "weight": 1},
            ]},
        }))
        r_hyb_fo = run("failover", "worker", "--quota", "anthropic")
        st_hyb = state()
        check("hybrid failover --quota anthropic exits 0 and clears state role_pools",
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
              "nothing to change" in run("failover", "worker", "--quota", "anthropic").stdout)

        # failover all: sets overrides for all affected roles while preserving preset, syncs CLI,
        # updates automations with explicit --agent/--model, prints bot UI steps, and reset restores preset.
        orca_log = Path(tmp, "orca.log")
        fake_orca = Path(tmp, "orca")
        bots_json = json.dumps({"ok": True, "result": {"bots": [{"id": "b1", "name": "Dev Bot", "agent": "claude"}]}})
        autos_json = json.dumps({"ok": True, "result": {"automations": [
            {"id": "a1", "name": "Patrol", "bot": {"botId": "b1", "runsIn": "new"}},
            {"id": "a2", "name": "ChatJob", "bot": {"botId": "b1", "runsIn": "chat"}},
            {"id": "a3", "name": "Quota watchdog", "bot": {"botId": "b1", "runsIn": "new", "agentSetup": {"agent": "antigravity", "launch": {"model": "gemini-pro-orchestrator-neon"}}}},
        ]}})
        fake_orca.write_text(
            "#!/bin/sh\n"
            "echo \"$*\" >> '%s'\n"
            "case \"$1 $2\" in\n"
            "  'bot list') echo '%s' ;;\n"
            "  'automations list') echo '%s' ;;\n"
            "  'automations edit') echo '{\"ok\":true,\"result\":{}}' ;;\n"
            "  *) echo \"unexpected: $*\" >&2; exit 1 ;;\n"
            "esac\n" % (orca_log, bots_json, autos_json)
        )
        fake_orca.chmod(0o755)
        env_orca = dict(env, PATH=tmp + os.pathsep + env.get("PATH", ""))

        def run_orca(*args):
            return subprocess.run([CLI, *args], env=env_orca, capture_output=True, text=True)

        agy_cfg = Path(tmp, ".gemini", "antigravity-cli", "settings.json")
        agy_cfg.parent.mkdir(parents=True, exist_ok=True)
        agy_cfg.write_text(json.dumps({"model": "Old"}) + "\n")

        state_file.write_text(json.dumps({
            "preset": "hybrid",
            "role_pools": {"worker": [
                {"agent": "claude", "model": "sonnet", "effort": "", "surface": "terminal", "weight": 1},
            ]},
        }))
        r_dry_all = run_orca("failover", "all", "--dry-run")
        dry_edits = [ln for ln in (orca_log.read_text().splitlines() if orca_log.exists() else [])
                     if ln.startswith("automations edit ")]
        check("failover all --dry-run exits 0 and writes nothing",
              r_dry_all.returncode == 0
              and "[dry-run]" in r_dry_all.stdout
              and not dry_edits
              and json.loads(state_file.read_text()).get("overrides") is None,
              r_dry_all.stdout + r_dry_all.stderr)

        r_all = run_orca("failover", "all")
        st_all = state()
        want_all = {role: catalog["presets"][target]["roles"][role] for role in catalog["roles"]}
        want_hyb_fo = {
            role: catalog["presets"][target]["roles"][role]
            for role in catalog["roles"]
            if yw_models.resolve(catalog, {"preset": "hybrid"})["roles"][role]["agent"] == "claude"
        }
        want_hyb_overrides = dict(want_hyb_fo, reviewer=catalog["presets"][target]["roles"]["reviewer"])
        auto_spec = want_all["automation"]
        edits = [ln for ln in (orca_log.read_text().splitlines() if orca_log.exists() else [])
                 if ln.startswith("automations edit ")]
        check("failover all exits 0 and sets overrides for claude roles while keeping preset hybrid",
              r_all.returncode == 0
              and st_all.get("preset") == "hybrid"
              and st_all.get("overrides") == want_hyb_overrides,
              str(st_all) + "\n" + r_all.stdout + r_all.stderr)
        check("failover all syncs CLI settings to agy-week cli display model",
              json.loads(agy_cfg.read_text()).get("model") == "Gemini 4 Neon (High)",
              agy_cfg.read_text())
        check("failover all updates runsIn=new automation with explicit agent and model (never --agent bot) and skips Quota watchdog",
              edits == ["automations edit a1 --agent %s --model %s" % (auto_spec["agent"], auto_spec["model"])]
              and "Quota watchdog (Dev Bot): pinned to" in r_all.stdout,
              str(edits) + "\n" + r_all.stdout)
        check("failover all prints bot UI steps",
              "Orca bot settings (manual UI step" in r_all.stdout and "Dev Bot:" in r_all.stdout,
              r_all.stdout)
        check("failover all second run is idempotent no-op",
              "nothing to change" in run_orca("failover", "all").stdout)
        r_rst = run_orca("reset", "--no-automations")
        check("reset after failover all restores full hybrid preset and clears overrides",
              r_rst.returncode == 0
              and state().get("preset") == "hybrid"
              and "overrides" not in state()
              and yw_models.load_effective(tmp)["role_pools"] == {},
              str(state()))

        # --quota agy flips antigravity roles to claude and is idempotent
        state_file.write_text(json.dumps({"preset": "hybrid"}))
        r_q_agy = run_orca("failover", "all", "--quota", "agy", "--no-automations")
        st_qagy = state()
        want_claude_r = catalog["presets"]["claude"]["roles"]["reviewer"]
        check("failover all --quota agy flips only the hybrid reviewer to claude",
              r_q_agy.returncode == 0
              and st_qagy.get("overrides") == {"reviewer": want_claude_r},
              str(st_qagy))
        check("failover all --quota agy second run is idempotent no-op",
              "nothing to change" in run_orca("failover", "all", "--quota", "agy", "--no-automations").stdout)

        # --quota filtering on failover all and apply_failover_all (using subagent, which is not pinned)
        state_file.write_text(json.dumps({
            "preset": "claude",
            "overrides": {"subagent": {"agent": "antigravity", "model": "claude-sonnet-5-5-high", "effort": "", "surface": "terminal"}},
        }))
        r_q_anth = run_orca("failover", "all", "--quota", "anthropic", "--no-automations")
        st_qa = state()
        check("failover all --quota anthropic flips claude roles and leaves antigravity third-party subagent untouched",
              r_q_anth.returncode == 0
              and st_qa["overrides"]["cli"] == want_all["cli"]
              and st_qa["overrides"]["subagent"]["model"] == "claude-sonnet-5-5-high",
              str(st_qa))
        r_q_tp = run_orca("failover", "all", "--quota", "third-party", "--no-automations")
        st_qt = state()
        check("failover all --quota third-party flips antigravity third-party subagent to agy-week",
              r_q_tp.returncode == 0
              and st_qt["overrides"]["subagent"] == want_all["subagent"],
              str(st_qt))
        check("invalid --quota fails",
              run_orca("failover", "all", "--quota", "bogus", "--no-automations").returncode != 0)

        st_direct = {"preset": "hybrid"}
        changed = yw_models.apply_failover_all(catalog, st_direct)
        check("apply_failover_all returns claude roles and the written reviewer, and preserves preset",
              set(changed) == set(want_hyb_overrides)
              and st_direct["preset"] == "hybrid"
              and st_direct["overrides"] == want_hyb_overrides,
              str(changed))
        check("apply_failover_all second call returns empty dict",
              yw_models.apply_failover_all(catalog, st_direct) == {})

        # Per-role overrides persist across `use <preset>` and `failover`
        state_file.write_text(json.dumps({"preset": "claude"}))
        want_w = {"agent": "antigravity", "model": "gemini-4-hydrogen", "effort": "high", "surface": "terminal"}
        want_r = {"agent": "claude", "model": "sonnet", "effort": "high", "surface": "terminal"}
        run("set", "worker", "antigravity", "gemini-4-hydrogen", "high", "--no-automations")
        run("set", "reviewer", "claude", "sonnet", "high", "--no-automations")
        r_use_hyb = run("use", "hybrid", "--no-automations")
        st_after_use = state()
        check("use hybrid keeps worker and reviewer overrides",
              r_use_hyb.returncode == 0
              and st_after_use.get("preset") == "hybrid"
              and st_after_use.get("overrides", {}).get("worker") == want_w
              and st_after_use.get("overrides", {}).get("reviewer") == want_r,
              str(st_after_use))
        r_fo_tp = run_orca("failover", "all", "--quota", "third-party", "--no-automations")
        r_fo_w = run("failover", "worker", "--no-automations")
        st_after_fo = state()
        check("failover after use hybrid keeps both worker and reviewer overrides",
              r_fo_tp.returncode == 0 and r_fo_w.returncode == 0
              and st_after_fo.get("overrides", {}).get("worker") == want_w
              and st_after_fo.get("overrides", {}).get("reviewer") == want_r,
              str(st_after_fo))

    if failures:
        print("\n%d failure(s)" % len(failures))
        return 1
    print("\nall passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
