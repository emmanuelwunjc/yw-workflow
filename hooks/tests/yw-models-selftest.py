#!/usr/bin/env python3
"""Self-test for yw-models (tools/yw_models.py and tools/models.json).

Uses a temp HOME and a fake `orca` on PATH. Never touches real user config or
real Orca automations.
"""
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = str(ROOT / "tools" / "yw-models")
CATALOG = ROOT / "tools" / "models.json"

sys.path.insert(0, str(ROOT / "tools"))
import yw_models

BOTS = {"ok": True, "result": {"bots": [
    {"id": "b-alpha", "name": "Bot A", "agent": "claude"},
    {"id": "b-beta", "name": "Bot B", "agent": "claude"},
    {"id": "b-gamma", "name": "Bot C", "agent": "claude"},
]}}
AUTOMATIONS = {"ok": True, "result": {"automations": [
    {"id": "a-alpha-new", "name": "Space cleanup", "bot": {"botId": "b-alpha", "runsIn": "new"}},
    {"id": "a-alpha-chat", "name": "Reminder", "bot": {"botId": "b-alpha", "runsIn": "chat"}},
    {
        "id": "a-beta-new",
        "name": "Gap check",
        "bot": {
            "botId": "b-beta",
            "runsIn": "new",
            "agentSetup": {"agent": "antigravity", "launch": {"model": "gemini-4-neon", "options": {"effort": "high"}}},
        },
    },
    {"id": "a-beta-chat", "name": "Recheck", "bot": {"botId": "b-beta", "runsIn": "chat"}},
    {
        "id": "a-qw",
        "name": "Quota watchdog",
        "bot": {
            "botId": "b-alpha",
            "runsIn": "new",
            "agentSetup": {"agent": "antigravity", "launch": {"model": "gemini-pro-orchestrator-neon"}},
        },
    },
    {"id": "a-proj", "name": "Project job"},
]}}


def main():
    failures = []
    passed = 0

    def check(name, cond, detail=""):
        nonlocal passed
        if cond:
            passed += 1
        else:
            failures.append("%s%s" % (name, (": " + str(detail)) if detail else ""))

    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp, "orca.log")
        orca = Path(tmp, "orca")
        orca.write_text(
            "#!/bin/sh\n"
            "if [ \"$FAIL_ORCA\" = \"$1 $2\" ]; then\n"
            "  echo \"simulated failure on $1 $2\" >&2\n"
            "  exit 1\n"
            "fi\n"
            "case \"$1 $2\" in\n"
            "  'bot list') echo '%s' ;;\n"
            "  'automations list') echo '%s' ;;\n"
            "  'automations edit')\n"
            "    if [ \"$3\" = \"a-alpha-new\" ] && echo \"$*\" | grep -q -- '--agent bot'; then\n"
            "      echo 'The bot this automation runs as is gone.' >&2\n"
            "      exit 1\n"
            "    fi\n"
            "    echo \"$*\" >> '%s' ;;\n"
            "  *) echo \"unexpected: $*\" >&2; exit 1 ;;\n"
            "esac\n" % (json.dumps(BOTS), json.dumps(AUTOMATIONS), log)
        )
        orca.chmod(0o755)
        env = dict(os.environ, HOME=tmp, PATH=tmp + os.pathsep + os.environ.get("PATH", ""))

        def run(*args, custom_env=None):
            return subprocess.run([CLI, *args], env=custom_env or env, capture_output=True, text=True)

        # 1. Default show and show --json
        r = run("show")
        check("show default exits 0", r.returncode == 0, r.stderr)
        check("show default lists claude", "Active preset: claude" in r.stdout, r.stdout)
        show_hdr = next((ln for ln in r.stdout.splitlines() if ln.startswith("ROLE ")), "")
        check("show header has QUOTA column",
              all(col in show_hdr for col in ("ROLE", "AGENT", "MODEL", "EFFORT", "SURFACE", "QUOTA")),
              show_hdr)
        quota_col = show_hdr.find("QUOTA")
        for role in ("cli", "orchestrator", "bot", "plan", "grill", "worker", "reviewer", "subagent", "automation"):
            m_role = re.search(r"^%s\b.*$" % role, r.stdout, re.M)
            check("show lists role " + role, m_role is not None, r.stdout)
            if m_role and quota_col >= 0:
                check("show aligns QUOTA for " + role,
                      m_role.group(0)[quota_col:].strip() == "anthropic", m_role.group(0))

        rj = run("show", "--json")
        data = json.loads(rj.stdout) if rj.returncode == 0 else {}
        check("show --json default is claude", data.get("preset") == "claude", rj.stdout)
        check("show --json default roles carry quota anthropic",
              all(data.get("roles", {}).get(rn, {}).get("quota") == "anthropic"
                  for rn in ("cli", "orchestrator", "bot", "plan", "grill", "worker", "reviewer", "subagent", "automation")),
              data.get("roles"))
        raw_cat = yw_models.load_catalog()
        raw_eff = yw_models.resolve(raw_cat, {})
        check("resolve() keeps FIELDS unchanged on roles",
              tuple(raw_eff["roles"]["worker"].keys()) == yw_models.FIELDS,
              list(raw_eff["roles"]["worker"].keys()))
        check("catalog agent_quotas maps antigravity and claude",
              raw_cat.get("agent_quotas") == {"antigravity": "agy", "claude": "anthropic"},
              raw_cat.get("agent_quotas"))
        check("claude preset description names Anthropic subscription",
              "Anthropic subscription" in raw_cat["presets"]["claude"]["description"],
              raw_cat["presets"]["claude"]["description"])
        check("role_quota helper reads agent_quotas",
              yw_models.role_quota({"agent": "antigravity"}, raw_cat) == "agy"
              and yw_models.role_quota({"agent": "claude"}, raw_cat) == "anthropic",
              raw_cat.get("agent_quotas"))

        # 2. flags subcommand (including cli and orchestrator)
        rf = run("flags", "worker")
        check("flags worker in claude",
              rf.returncode == 0 and rf.stdout.splitlines() == ["--agent", "claude", "--model", "sonnet", "--surface", "terminal"],
              rf.stdout)
        rf_g = run("flags", "grill")
        check("flags grill in claude",
              rf_g.returncode == 0 and rf_g.stdout.splitlines() == ["--agent", "claude", "--model", "opus", "--surface", "terminal"],
              rf_g.stdout)
        rf_o = run("flags", "orchestrator")
        check("flags orchestrator in claude",
              rf_o.returncode == 0 and rf_o.stdout.splitlines() == ["--agent", "claude", "--model", "opus", "--surface", "terminal"],
              rf_o.stdout)
        rf_c = run("flags", "cli")
        check("flags cli in claude",
              rf_c.returncode == 0 and rf_c.stdout.splitlines() == ["--agent", "claude", "--model", "opus", "--surface", "terminal"],
              rf_c.stdout)
        check("flags unknown role fails", run("flags", "nope").returncode != 0)

        # 3. use agy-week --until 2099-01-01
        ru = run("use", "agy-week", "--until", "2099-01-01")
        check("use agy-week exits 0", ru.returncode == 0, ru.stderr)
        edits = log.read_text().splitlines() if log.exists() else []
        check("agy-week edits only the runsIn=new automation with agentSetup",
              edits == ["automations edit a-beta-new --agent bot"], edits)
        check("agy-week skips automation without agentSetup (no 'bot is gone' error)",
              "already follows bot default" in ru.stdout, ru.stdout)
        check("agy-week skips chat automations and project automations",
              all("chat" not in e and "a-proj" not in e for e in edits), edits)
        check("agy-week skips pinned Quota watchdog automation",
              all("a-qw" not in e for e in edits) and "Quota watchdog (Bot A): pinned to" in ru.stdout,
              ru.stdout)
        check("pinned_automation_spec returns Quota watchdog spec",
              yw_models.pinned_automation_spec(raw_eff, "Quota watchdog") == {
                  "agent": "antigravity", "model": "gemini-pro-orchestrator-neon", "effort": "", "surface": "chat",
              },
              raw_eff.get("pinned_automations"))
        check("use prints manual bot settings for Bot A and Bot B",
              "Bot A: antigravity / gemini-pro-orchestrator-neon" in ru.stdout
              and "Bot B: antigravity / gemini-pro-orchestrator-neon" in ru.stdout,
              ru.stdout)
        check("use prints until reminder", "2099-01-01" in ru.stdout, ru.stdout)

        rf_agy = run("flags", "worker")
        check("flags worker in agy-week",
              rf_agy.stdout.splitlines() == ["--agent", "antigravity", "--model", "gemini-4-hydrogen", "--effort", "high", "--surface", "terminal"],
              rf_agy.stdout)
        rf_rev = run("flags", "reviewer")
        check("flags reviewer in agy-week",
              rf_rev.stdout.splitlines() == ["--agent", "antigravity", "--model", "gemini-4-hydrogen", "--effort", "high", "--surface", "terminal"],
              rf_rev.stdout)
        rf_bot = run("flags", "bot")
        check("flags bot in agy-week",
              rf_bot.stdout.splitlines() == ["--agent", "antigravity", "--model", "gemini-pro-orchestrator-neon", "--surface", "chat"],
              rf_bot.stdout)
        rf_auto = run("flags", "automation")
        check("flags automation in agy-week",
              rf_auto.stdout.splitlines() == ["--agent", "antigravity", "--model", "gemini-pro-orchestrator-neon", "--surface", "chat"],
              rf_auto.stdout)
        show_agy = json.loads(run("show", "--json").stdout)
        check("agy-week sets subagent to antigravity gemini-4-hydrogen",
              show_agy["roles"]["subagent"] == {
                  "agent": "antigravity", "model": "gemini-4-hydrogen", "effort": "high", "surface": "terminal",
                  "quota": "agy",
              },
              show_agy["roles"]["subagent"])
        check("agy-week show --json reports agy quota for worker and subagent",
              show_agy["roles"]["worker"].get("quota") == "agy"
              and show_agy["roles"]["subagent"].get("quota") == "agy",
              show_agy["roles"])
        check("agy-week sets Plan subagent to antigravity gemini-4-neon",
              yw_models.subagent_spec(show_agy, "Plan") == {
                  "agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "terminal",
              },
              show_agy["subagent_types"])

        # 3b. Repeat use of the same preset preserves previous_preset
        ru_repeat = run("use", "agy-week", "--until", "2099-02-01", "--no-automations")
        saved_repeat = json.loads(Path(tmp, ".yw-models.json").read_text())
        check("repeat use agy-week preserves previous_preset claude",
              ru_repeat.returncode == 0
              and saved_repeat.get("previous_preset") == "claude"
              and saved_repeat.get("until") == "2099-02-01",
              saved_repeat)
        # 3c. agy-3tier preset: Tier 1 orchestrator-neon chat, Tier 2 neon high terminal, Tier 3 hydrogen high terminal (including cli/subagent)
        if log.exists():
            log.unlink()
        agy_cfg_early = Path(tmp, ".gemini", "antigravity-cli", "settings.json")
        agy_cfg_early.parent.mkdir(parents=True, exist_ok=True)
        agy_cfg_early.write_text(json.dumps({
            "model": "Gemini 4 Neon (High)",
            "useG1Credits": True,
            "vertexAi": {"project": "sample-proj", "location": "us-central1"},
        }, indent=2) + "\n", encoding="utf-8")
        r3t = run("use", "agy-3tier")
        check("use agy-3tier exits 0", r3t.returncode == 0, r3t.stderr)
        check("agy-3tier prints manual bot settings",
              "Orca bot settings (manual UI step; `orca bot` has no edit CLI):" in r3t.stdout
              and "Bot A: antigravity / gemini-pro-orchestrator-neon" in r3t.stdout,
              r3t.stdout)
        check("agy-3tier edits runsIn=new automation with agentSetup to bot default",
              (log.read_text().splitlines() if log.exists() else []) == ["automations edit a-beta-new --agent bot"],
              log.read_text() if log.exists() else "")
        got_3t_cfg = json.loads(agy_cfg_early.read_text())
        check("agy-3tier syncs agy settings to Gemini 4 Hydrogen (High) and preserves keys",
              got_3t_cfg.get("model") == "Gemini 4 Hydrogen (High)"
              and got_3t_cfg.get("useG1Credits") is True
              and got_3t_cfg.get("vertexAi") == {"project": "sample-proj", "location": "us-central1"},
              got_3t_cfg)
        show_3t = json.loads(run("show", "--json").stdout)
        check("agy-3tier automations_follow_bot is true and bots is empty",
              show_3t.get("automations_follow_bot") is True and show_3t.get("bots") == {},
              show_3t)
        for role_name in ("bot", "automation"):
            check("agy-3tier Tier 1 " + role_name,
                  show_3t["roles"][role_name] == {
                      "agent": "antigravity", "model": "gemini-pro-orchestrator-neon", "effort": "", "surface": "chat",
                      "quota": "agy",
                  },
                  show_3t["roles"][role_name])
        for role_name in ("plan", "grill", "orchestrator"):
            check("agy-3tier Tier 2 " + role_name,
                  show_3t["roles"][role_name] == {
                      "agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "terminal",
                      "quota": "agy",
                  },
                  show_3t["roles"][role_name])
        for role_name in ("worker", "reviewer", "cli", "subagent"):
            check("agy-3tier Tier 3 " + role_name,
                  show_3t["roles"][role_name] == {
                      "agent": "antigravity", "model": "gemini-4-hydrogen", "effort": "high", "surface": "terminal",
                      "quota": "agy",
                  },
                  show_3t["roles"][role_name])
        check("agy-3tier Plan subagent uses Tier 2 neon high terminal",
              yw_models.subagent_spec(show_3t, "Plan") == {
                  "agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "terminal"
              },
              yw_models.subagent_spec(show_3t, "Plan"))

        # 3d. agy-claude preset: Claude models in Antigravity (agy quota), display_models dicts, agy_subagent_models
        if log.exists():
            log.unlink()
        for bak_f in agy_cfg_early.parent.glob("settings.json.bak-*"):
            bak_f.unlink()
        agy_cfg_early.write_text(json.dumps({
            "model": "Gemini 4 Hydrogen (High)",
            "useG1Credits": True,
            "vertexAi": {"project": "sample-proj", "location": "us-central1"},
        }, indent=2) + "\n", encoding="utf-8")
        rac = run("use", "agy-claude")
        check("use agy-claude exits 0", rac.returncode == 0, rac.stdout + rac.stderr)
        check("agy-claude edits runsIn=new automation with agentSetup to bot default",
              (log.read_text().splitlines() if log.exists() else []) == ["automations edit a-beta-new --agent bot"],
              log.read_text() if log.exists() else "")
        got_ac_cfg = json.loads(agy_cfg_early.read_text())
        check("agy-claude syncs agy settings to Claude Opus 5.5 (High) and preserves keys",
              got_ac_cfg.get("model") == "Claude Opus 5.5 (High)"
              and got_ac_cfg.get("useG1Credits") is True
              and got_ac_cfg.get("vertexAi") == {"project": "sample-proj", "location": "us-central1"},
              got_ac_cfg)
        show_ac_txt = run("show").stdout
        ac_hdr = next((ln for ln in show_ac_txt.splitlines() if ln.startswith("ROLE ")), "")
        ac_qcol = ac_hdr.find("QUOTA")
        check("agy-claude show prints QUOTA column", ac_qcol > 0, show_ac_txt)
        for rn in ("cli", "orchestrator", "bot", "plan", "grill", "worker", "reviewer", "subagent", "automation"):
            m_ac = re.search(r"^%s\b.*$" % rn, show_ac_txt, re.M)
            check("agy-claude show aligns QUOTA for " + rn,
                  m_ac is not None and ac_qcol > 0 and m_ac.group(0)[ac_qcol:].strip() == "agy",
                  m_ac.group(0) if m_ac else show_ac_txt)
        show_ac = json.loads(run("show", "--json").stdout)
        check("agy-claude automations_follow_bot is true and bots is empty",
              show_ac.get("automations_follow_bot") is True and show_ac.get("bots") == {},
              show_ac)
        for role_name in ("bot", "automation"):
            check("agy-claude chat " + role_name,
                  show_ac["roles"][role_name] == {
                      "agent": "antigravity", "model": "claude-opus-5-5-high", "effort": "", "surface": "chat",
                      "quota": "agy",
                  },
                  show_ac["roles"][role_name])
        for role_name in ("cli", "orchestrator", "plan", "grill"):
            check("agy-claude opus terminal " + role_name,
                  show_ac["roles"][role_name] == {
                      "agent": "antigravity", "model": "claude-opus-5-5-high", "effort": "", "surface": "terminal",
                      "quota": "agy",
                  },
                  show_ac["roles"][role_name])
        for role_name in ("worker", "reviewer", "subagent"):
            check("agy-claude sonnet terminal " + role_name,
                  show_ac["roles"][role_name] == {
                      "agent": "antigravity", "model": "claude-sonnet-5-5-high", "effort": "", "surface": "terminal",
                      "quota": "agy",
                  },
                  show_ac["roles"][role_name])
        check("agy-claude Plan subagent uses claude-opus-5-5-high terminal",
              yw_models.subagent_spec(show_ac, "Plan") == {
                  "agent": "antigravity", "model": "claude-opus-5-5-high", "effort": "", "surface": "terminal"
              },
              yw_models.subagent_spec(show_ac, "Plan"))
        check("flags worker in agy-claude",
              run("flags", "worker").stdout.splitlines() == [
                  "--agent", "antigravity", "--model", "claude-sonnet-5-5-high", "--surface", "terminal"])
        check("flags cli in agy-claude",
              run("flags", "cli").stdout.splitlines() == [
                  "--agent", "antigravity", "--model", "claude-opus-5-5-high", "--surface", "terminal"])
        check("model_family resolves antigravity claude-opus-5-5-high to opus",
              yw_models.model_family("claude-opus-5-5-high", "antigravity", raw_cat) == "opus",
              yw_models.model_family("claude-opus-5-5-high", "antigravity", raw_cat))
        check("model_family resolves antigravity claude-sonnet-5-5-high to sonnet",
              yw_models.model_family("claude-sonnet-5-5-high", "antigravity", raw_cat) == "sonnet",
              yw_models.model_family("claude-sonnet-5-5-high", "antigravity", raw_cat))
        agy_disp = raw_cat["cli_targets"]["antigravity"]["display_models"]
        check("all antigravity display_models entries are dicts",
              all(isinstance(v, dict) for v in agy_disp.values()),
              agy_disp)
        for fam, title in (("opus", "Claude Opus 5.5"), ("sonnet", "Claude Sonnet 5.5")):
            base_id = "claude-%s-5-5" % fam
            check("display_models base %s" % base_id,
                  agy_disp.get(base_id) == {
                      "low": "%s (Low)" % title,
                      "medium": "%s (Medium)" % title,
                      "high": "%s (High)" % title,
                  },
                  agy_disp.get(base_id))
            for lvl, lbl in (("low", "Low"), ("medium", "Medium"), ("high", "High")):
                mid = "%s-%s" % (base_id, lvl)
                check("display_models %s" % mid,
                      agy_disp.get(mid) == {"": "%s (%s)" % (title, lbl)},
                      agy_disp.get(mid))
                check("agy_subagent_models %s" % mid,
                      raw_cat.get("agy_subagent_models", {}).get(mid) == ["inherit", "pro"],
                      raw_cat.get("agy_subagent_models", {}).get(mid))
            check("agy_subagent_models %s" % base_id,
                  raw_cat.get("agy_subagent_models", {}).get(base_id) == ["inherit", "pro"],
                  raw_cat.get("agy_subagent_models", {}).get(base_id))
        agy_cfg_early.unlink()
        for bak_f in agy_cfg_early.parent.glob("settings.json.bak-*"):
            bak_f.unlink()

        # 3e. hybrid preset and role_pools (worker split pool, flags --seed/--pick, show, state overrides)
        if log.exists():
            log.unlink()
        r_hyb = run("use", "hybrid")
        check("use hybrid exits 0", r_hyb.returncode == 0, r_hyb.stderr)
        show_hyb = json.loads(run("show", "--json").stdout)
        check("hybrid resolves with worker role_pools and strict 4 FIELDS on roles",
              show_hyb.get("preset") == "hybrid"
              and show_hyb.get("automations_follow_bot") is True
              and len(show_hyb.get("role_pools", {}).get("worker", [])) == 2
              and tuple(yw_models.resolve(raw_cat, {"preset": "hybrid"})["roles"]["worker"].keys()) == yw_models.FIELDS,
              show_hyb)
        for role_name in ("cli", "orchestrator", "plan", "grill"):
            check("hybrid opus terminal " + role_name,
                  show_hyb["roles"][role_name] == {
                      "agent": "claude", "model": "opus", "effort": "", "surface": "terminal", "quota": "anthropic",
                  },
                  show_hyb["roles"][role_name])
        for role_name in ("bot", "automation"):
            check("hybrid opus chat " + role_name,
                  show_hyb["roles"][role_name] == {
                      "agent": "claude", "model": "opus", "effort": "", "surface": "chat", "quota": "anthropic",
                  },
                  show_hyb["roles"][role_name])
        for role_name in ("worker", "reviewer", "subagent"):
            check("hybrid sonnet terminal " + role_name,
                  show_hyb["roles"][role_name] == {
                      "agent": "claude", "model": "sonnet", "effort": "", "surface": "terminal", "quota": "anthropic",
                  },
                  show_hyb["roles"][role_name])
        check("hybrid Plan subagent uses claude opus terminal",
              yw_models.subagent_spec(show_hyb, "Plan") == {
                  "agent": "claude", "model": "opus", "effort": "", "surface": "terminal",
              },
              yw_models.subagent_spec(show_hyb, "Plan"))
        show_hyb_txt = run("show").stdout
        check("hybrid show prints Role pools block with weights and quotas",
              "Role pools:" in show_hyb_txt
              and "weight 1" in show_hyb_txt
              and "anthropic" in show_hyb_txt
              and "agy" in show_hyb_txt,
              show_hyb_txt)
        eff_hyb = yw_models.resolve(raw_cat, {"preset": "hybrid"})
        check("role_specs returns 2-entry pool for hybrid worker and 1-entry for reviewer",
              len(yw_models.role_specs(eff_hyb, "worker")) == 2
              and yw_models.role_specs(eff_hyb, "reviewer") == [eff_hyb["roles"]["reviewer"]],
              yw_models.role_specs(eff_hyb, "worker"))
        check("bare flags worker in hybrid stays backward-compatible",
              run("flags", "worker").stdout.splitlines() == [
                  "--agent", "claude", "--model", "sonnet", "--surface", "terminal",
              ])
        check("flags worker --seed 0 selects claude",
              run("flags", "worker", "--seed", "0").stdout.splitlines() == [
                  "--agent", "claude", "--model", "sonnet", "--surface", "terminal",
              ])
        check("flags worker --seed 1 selects antigravity",
              run("flags", "worker", "--seed", "1").stdout.splitlines() == [
                  "--agent", "antigravity", "--model", "gemini-4-hydrogen", "--effort", "high", "--surface", "terminal",
              ])
        check("flags worker --pick claude selects claude",
              run("flags", "worker", "--pick", "claude").stdout.splitlines() == [
                  "--agent", "claude", "--model", "sonnet", "--surface", "terminal",
              ])
        check("flags worker --pick antigravity selects antigravity",
              run("flags", "worker", "--pick", "antigravity").stdout.splitlines() == [
                  "--agent", "antigravity", "--model", "gemini-4-hydrogen", "--effort", "high", "--surface", "terminal",
              ])
        check("flags worker --pick unknown fails", run("flags", "worker", "--pick", "codex").returncode != 0)
        check("pick_role_spec deterministic for string seeds",
              yw_models.pick_role_spec(eff_hyb, "worker", seed="ticket-562")
              == yw_models.pick_role_spec(eff_hyb, "worker", seed="ticket-562"))
        # Weighted selection (2:1) distributes deterministically over numeric seeds 0..5
        weighted_eff = yw_models.resolve(raw_cat, {
            "preset": "claude",
            "role_pools": {
                "worker": [
                    {"agent": "claude", "model": "sonnet", "effort": "", "surface": "terminal", "weight": 2},
                    {"agent": "antigravity", "model": "gemini-4-hydrogen", "effort": "high", "surface": "terminal", "weight": 1},
                ],
            },
        })
        picks_6 = [yw_models.pick_role_spec(weighted_eff, "worker", seed=str(i))["agent"] for i in range(6)]
        check("weighted pool 2:1 picks 4 claude and 2 antigravity across 0..5",
              picks_6.count("claude") == 4 and picks_6.count("antigravity") == 2,
              picks_6)
        # Pool validation failures
        for bad_pool in (
            {"nope": [{"agent": "claude", "model": "sonnet", "effort": "", "surface": "terminal"}]},
            {"worker": []},
            {"worker": "not-a-list"},
            {"worker": [{"agent": "claude", "model": "sonnet", "effort": "", "surface": "terminal", "weight": 0}]},
            {"worker": [{"agent": "claude", "model": "sonnet", "effort": "", "surface": "terminal", "weight": True}]},
            {"worker": [{"agent": "claude", "model": "sonnet", "effort": "bogus", "surface": "terminal"}]},
        ):
            bad_caught = False
            try:
                yw_models.resolve(raw_cat, {"preset": "claude", "role_pools": bad_pool})
            except ValueError:
                bad_caught = True
            check("invalid role_pools rejected: %r" % (bad_pool,), bad_caught)
        # User-state role_pools cleared on set <role>, reset, and use; explicit override supersedes role_pools
        hyb_state = Path(tmp, ".yw-models.json")
        hyb_state.write_text(json.dumps({
            "preset": "hybrid",
            "role_pools": {"worker": [
                {"agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "terminal", "weight": 1},
            ]},
        }))
        check("user-state role_pools overrides preset pool",
              run("flags", "worker", "--seed", "0").stdout.splitlines() == [
                  "--agent", "antigravity", "--model", "gemini-4-neon", "--effort", "high", "--surface", "terminal",
              ])
        run("set", "worker", "claude", "haiku", "--no-automations")
        saved_after_set = json.loads(hyb_state.read_text())
        check("set worker clears user-state role_pools[worker] and supersedes pool",
              "role_pools" not in saved_after_set
              and run("flags", "worker", "--seed", "1").stdout.splitlines() == [
                  "--agent", "claude", "--model", "haiku", "--surface", "terminal",
              ],
              saved_after_set)
        hyb_state.write_text(json.dumps({
            "preset": "hybrid",
            "role_pools": {"worker": [
                {"agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "terminal", "weight": 1},
            ]},
        }))
        run("reset", "worker", "--no-automations")
        check("reset worker clears user-state role_pools[worker]",
              "role_pools" not in json.loads(hyb_state.read_text()),
              hyb_state.read_text())
        hyb_state.write_text(json.dumps({
            "preset": "hybrid",
            "role_pools": {"worker": [
                {"agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "terminal", "weight": 1},
            ]},
        }))
        run("reset", "--no-automations")
        check("reset all clears user-state role_pools",
              "role_pools" not in json.loads(hyb_state.read_text()),
              hyb_state.read_text())
        hyb_state.write_text(json.dumps({
            "preset": "hybrid",
            "role_pools": {"worker": [
                {"agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "terminal", "weight": 1},
            ]},
        }))
        run("use", "hybrid", "--no-automations")
        check("use hybrid clears user-state role_pools",
              "role_pools" not in json.loads(hyb_state.read_text()),
              hyb_state.read_text())

        # 3f. builder-ab trial: 10-start twenty-only alternation, concurrency, failover, reset, and stop
        state_path = Path(tmp, ".yw-models.json")
        run("use", "claude", "--no-automations")
        run("set", "reviewer", "claude", "sonnet", "high", "--no-automations")
        run("set", "worker", "claude", "haiku", "--no-automations")
        r_tr_dry = run("trial", "start", "builder-ab", "--dry-run")
        check("trial start --dry-run exits 0 and writes no trial",
              r_tr_dry.returncode == 0
              and "[dry-run]" in r_tr_dry.stdout
              and "trial" not in json.loads(state_path.read_text()),
              r_tr_dry.stdout + r_tr_dry.stderr)
        r_tr_start = run("trial", "start", "builder-ab")
        st_tr = json.loads(state_path.read_text())
        check("trial start builder-ab writes state, clears worker override, keeps reviewer override",
              r_tr_start.returncode == 0
              and "cleared prior worker override" in r_tr_start.stdout
              and st_tr.get("trial", {}).get("project") == "twenty"
              and st_tr.get("trial", {}).get("count") == 10
              and st_tr.get("trial", {}).get("position") == 0
              and "after" not in st_tr.get("trial", {})
              and "worker" not in st_tr.get("overrides", {})
              and st_tr.get("overrides", {}).get("reviewer", {}).get("effort") == "high",
              r_tr_start.stdout + "\n" + str(st_tr))
        check("show includes Trial section", "Trial:" in run("show").stdout and "0/10" in run("show").stdout)
        check("trial status --json reports active trial",
              json.loads(run("trial", "status", "--json").stdout).get("project") == "twenty")

        # Unrelated project, bare flags without --project, and reviewer stay unchanged and consume no slot
        r_other = run("flags", "worker", "--project", "beta", "--json")
        r_bare = run("flags", "worker", "--json")
        r_rev_tr = run("flags", "reviewer", "--project", "twenty", "--json")
        d_other = json.loads(r_other.stdout)
        d_bare = json.loads(r_bare.stdout)
        d_rev_tr = json.loads(r_rev_tr.stdout)
        check("other project beta unaffected and consumes no slot",
              d_other["spec"] == {"agent": "claude", "model": "sonnet", "effort": "", "surface": "terminal"}
              and d_other["label"] == ""
              and json.loads(state_path.read_text())["trial"]["position"] == 0,
              d_other)
        check("bare flags worker unaffected and consumes no slot",
              d_bare["spec"] == {"agent": "claude", "model": "sonnet", "effort": "", "surface": "terminal"}
              and d_bare["label"] == ""
              and json.loads(state_path.read_text())["trial"]["position"] == 0,
              d_bare)
        check("twenty reviewer stays claude sonnet high and consumes no slot",
              d_rev_tr["spec"] == {"agent": "claude", "model": "sonnet", "effort": "high", "surface": "terminal"}
              and d_rev_tr["label"] == ""
              and json.loads(state_path.read_text())["trial"]["position"] == 0,
              d_rev_tr)

        # Two concurrent flags lookups for twenty take different slots (1/10 and 2/10)
        p1 = subprocess.Popen([CLI, "flags", "worker", "--project", "twenty", "--json"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        p2 = subprocess.Popen([CLI, "flags", "worker", "--project", "twenty", "--json"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        o1, e1 = p1.communicate(timeout=15)
        o2, e2 = p2.communicate(timeout=15)
        d1, d2 = json.loads(o1), json.loads(o2)
        labels_12 = sorted([d1["label"], d2["label"]])
        agents_12 = sorted([d1["spec"]["agent"], d2["spec"]["agent"]])
        check("two concurrent starts take distinct slots 1/10 and 2/10",
              p1.returncode == 0 and p2.returncode == 0
              and labels_12 == ["trial 1/10", "trial 2/10"]
              and agents_12 == ["antigravity", "claude"],
              (d1, d2, e1, e2))

        # Failover during active trial: logs failover, uses agy-week worker, consumes no slot, reset resumes
        r_fo_tr = run("failover", "worker", "--no-automations")
        d_fo_tr = json.loads(run("flags", "worker", "--project", "twenty", "--json").stdout)
        check("failover during trial uses agy-week worker, returns label failover, keeps position 2",
              r_fo_tr.returncode == 0
              and d_fo_tr["spec"] == {"agent": "antigravity", "model": "gemini-4-hydrogen", "effort": "high", "surface": "terminal"}
              and d_fo_tr["label"] == "failover"
              and d_fo_tr["source"] == "failover"
              and json.loads(state_path.read_text())["trial"]["position"] == 2,
              (d_fo_tr, state_path.read_text()))
        run("reset", "worker", "--no-automations")

        # Remaining 8 slots (3/10 .. 10/10) alternate claude/sonnet/high and agy/gemini-4-hydrogen/high
        seq_rest = []
        for _ in range(8):
            seq_rest.append(json.loads(run("flags", "worker", "--project", "twenty", "--json").stdout))
        want_seq = [
            ("claude", "sonnet", "high", "trial 3/10"),
            ("antigravity", "gemini-4-hydrogen", "high", "trial 4/10"),
            ("claude", "sonnet", "high", "trial 5/10"),
            ("antigravity", "gemini-4-hydrogen", "high", "trial 6/10"),
            ("claude", "sonnet", "high", "trial 7/10"),
            ("antigravity", "gemini-4-hydrogen", "high", "trial 8/10"),
            ("claude", "sonnet", "high", "trial 9/10"),
            ("antigravity", "gemini-4-hydrogen", "high", "trial 10/10"),
        ]
        got_seq = [(d["spec"]["agent"], d["spec"]["model"], d["spec"]["effort"], d["label"]) for d in seq_rest]
        check("slots 3..10 alternate Sonnet high and Hydrogen high", got_seq == want_seq, got_seq)

        # 11th start falls back to active preset (claude/sonnet/"") and position stays 10
        d_after = json.loads(run("flags", "worker", "--project", "twenty", "--json").stdout)
        check("11th start after trial finishes falls back to active preset",
              d_after["spec"] == {"agent": "claude", "model": "sonnet", "effort": "", "surface": "terminal"}
              and d_after["label"] == ""
              and d_after["source"] == "preset"
              and json.loads(state_path.read_text())["trial"]["position"] == 10,
              d_after)

        # trial stop clears trial from state; invalid trials rejected
        r_tr_stop = run("trial", "stop")
        check("trial stop clears trial",
              r_tr_stop.returncode == 0 and "trial" not in json.loads(state_path.read_text()),
              r_tr_stop.stdout + state_path.read_text())

        # Active failover override before trial start is kept in place and keeps winning
        run("use", "claude", "--no-automations")
        run("failover", "worker", "--no-automations")
        r_tr_keep_fo = run("trial", "start", "builder-ab")
        st_keep_fo = json.loads(state_path.read_text())
        d_keep_fo = json.loads(run("flags", "worker", "--project", "twenty", "--json").stdout)
        check("trial start keeps active failover override and failover wins",
              r_tr_keep_fo.returncode == 0
              and "active failover override" in r_tr_keep_fo.stdout
              and st_keep_fo.get("overrides", {}).get("worker", {}).get("agent") == "antigravity"
              and d_keep_fo["label"] == "failover"
              and json.loads(state_path.read_text())["trial"]["position"] == 0,
              (r_tr_keep_fo.stdout, st_keep_fo, d_keep_fo))
        run("trial", "stop")
        for bad_trial in (
            "not-a-dict",
            {"project": "", "roles": [{"agent": "claude", "model": "sonnet", "effort": "high", "surface": "terminal"}], "count": 10},
            {"project": "twenty", "roles": [], "count": 10},
            {"project": "twenty", "roles": [{"agent": "claude", "model": "sonnet", "effort": "high", "surface": "terminal"}], "count": 0},
            {"project": "twenty", "roles": [{"agent": "claude", "model": "sonnet", "effort": "high", "surface": "terminal"}], "count": 10, "position": -1},
            {"project": "twenty", "roles": [{"agent": "claude", "model": "sonnet", "effort": "high", "surface": "terminal"}], "count": 10, "after": {"agent": "claude"}},
        ):
            bad_tr_caught = False
            try:
                yw_models.resolve(raw_cat, {"preset": "claude", "trial": bad_trial})
            except ValueError:
                bad_tr_caught = True
            check("invalid trial rejected: %r" % (bad_trial,), bad_tr_caught)

        # 3g. trial --after and trial set-after: end override applied on last slot, position preserved on set-after
        run("use", "hybrid", "--no-automations")
        run("reset", "--no-automations")
        r_after_dry = run("trial", "start", "builder-ab", "--count", "2", "--after", "antigravity", "gemini-4-hydrogen", "high", "--dry-run")
        check("trial start --after --dry-run exits 0 and writes no trial",
              r_after_dry.returncode == 0
              and "[dry-run]" in r_after_dry.stdout
              and "trial" not in json.loads(state_path.read_text()),
              r_after_dry.stdout + r_after_dry.stderr)
        r_after_start = run("trial", "start", "builder-ab", "--count", "2", "--after", "antigravity", "gemini-4-hydrogen", "high", "terminal")
        st_after = json.loads(state_path.read_text())
        want_after = {"agent": "antigravity", "model": "gemini-4-hydrogen", "effort": "high", "surface": "terminal"}
        check("trial start --after stores after spec",
              r_after_start.returncode == 0
              and st_after.get("trial", {}).get("after") == want_after,
              r_after_start.stdout + r_after_start.stderr + "\n" + str(st_after))
        r_after_status = run("trial", "status")
        check("trial status shows after spec",
              r_after_status.returncode == 0
              and "after: antigravity / gemini-4-hydrogen / effort high (terminal)" in r_after_status.stdout,
              r_after_status.stdout)
        check("show includes trial after spec",
              "after: antigravity / gemini-4-hydrogen / effort high (terminal, quota agy)" in run("show").stdout)
        check("trial status --json includes after spec",
              (json.loads(run("trial", "status", "--json").stdout) or {}).get("after") == want_after)
        d_s1 = json.loads(run("flags", "worker", "--project", "twenty", "--seed", "0", "--json").stdout)
        check("slot 1/2 does not write worker override yet",
              d_s1["label"] == "trial 1/2"
              and "worker" not in json.loads(state_path.read_text()).get("overrides", {}),
              d_s1)
        d_s2 = json.loads(run("flags", "worker", "--project", "twenty", "--seed", "0", "--json").stdout)
        st_s2 = json.loads(state_path.read_text())
        check("slot 2/2 (last slot) writes overrides[worker] = after in same locked write",
              d_s2["label"] == "trial 2/2"
              and d_s2["spec"] == want_after
              and st_s2["trial"]["position"] == 2
              and st_s2.get("overrides", {}).get("worker") == want_after,
              (d_s2, st_s2))
        d_post = json.loads(run("flags", "worker", "--project", "twenty", "--seed", "0", "--json").stdout)
        d_post_bare = json.loads(run("flags", "worker", "--json").stdout)
        check("next pick after last slot returns after override (even under hybrid --seed 0)",
              d_post["spec"] == want_after
              and d_post["label"] == ""
              and d_post["source"] == "override"
              and d_post_bare["spec"] == want_after
              and d_post_bare["source"] == "override",
              (d_post, d_post_bare))
        check("trial set-after on complete trial fails",
              run("trial", "set-after", "claude", "sonnet").returncode != 0)
        run("trial", "stop")
        check("trial set-after with no active trial fails",
              run("trial", "set-after", "claude", "sonnet").returncode != 0)
        run("reset", "--no-automations")

        # trial set-after on a running trial keeps position and takes effect on last slot
        run("use", "hybrid", "--no-automations")
        run("trial", "start", "builder-ab", "--count", "3")
        d_r1 = json.loads(run("flags", "worker", "--project", "twenty", "--json").stdout)
        check("running trial advances to position 1 before set-after",
              d_r1["label"] == "trial 1/3" and json.loads(state_path.read_text())["trial"]["position"] == 1)
        r_sa_dry = run("trial", "set-after", "antigravity", "gemini-4-hydrogen", "high", "--dry-run")
        st_sa_dry = json.loads(state_path.read_text())
        check("trial set-after --dry-run keeps state and position untouched",
              r_sa_dry.returncode == 0
              and "[dry-run]" in r_sa_dry.stdout
              and "after" not in st_sa_dry["trial"]
              and st_sa_dry["trial"]["position"] == 1,
              r_sa_dry.stdout + str(st_sa_dry))
        r_sa = run("trial", "set-after", "antigravity", "gemini-4-hydrogen", "high")
        st_sa = json.loads(state_path.read_text())
        check("trial set-after updates running trial without touching position",
              r_sa.returncode == 0
              and st_sa["trial"]["position"] == 1
              and st_sa["trial"].get("after") == want_after,
              r_sa.stdout + r_sa.stderr + "\n" + str(st_sa))
        check("trial status after set-after shows after spec",
              "after: antigravity / gemini-4-hydrogen / effort high (terminal)" in run("trial", "status").stdout)
        d_r2 = json.loads(run("flags", "worker", "--project", "twenty", "--json").stdout)
        d_r3 = json.loads(run("flags", "worker", "--project", "twenty", "--json").stdout)
        d_r4 = json.loads(run("flags", "worker", "--project", "twenty", "--seed", "0", "--json").stdout)
        check("running trial finishes at 3/3 then returns after override",
              d_r2["label"] == "trial 2/3"
              and d_r3["label"] == "trial 3/3"
              and json.loads(state_path.read_text()).get("overrides", {}).get("worker") == want_after
              and d_r4["spec"] == want_after
              and d_r4["label"] == ""
              and d_r4["source"] == "override",
              (d_r2, d_r3, d_r4))
        run("trial", "stop")
        run("reset", "--no-automations")

        # Concurrent race on last slot (count=1) with --after: one gets trial 1/1, one gets after override
        run("trial", "start", "builder-ab", "--count", "1", "--after", "antigravity", "gemini-4-hydrogen", "high", "terminal")
        pr1 = subprocess.Popen([CLI, "flags", "worker", "--project", "twenty", "--json"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        pr2 = subprocess.Popen([CLI, "flags", "worker", "--project", "twenty", "--json"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        po1, pe1 = pr1.communicate(timeout=15)
        po2, pe2 = pr2.communicate(timeout=15)
        pd1, pd2 = json.loads(po1), json.loads(po2)
        check("concurrent race on last slot gives one trial 1/1 and one after override",
              pr1.returncode == 0 and pr2.returncode == 0
              and sorted([pd1["label"], pd2["label"]]) == ["", "trial 1/1"]
              and sorted([pd1["source"], pd2["source"]]) == ["override", "trial"],
              (pd1, pd2, pe1, pe2))
        run("trial", "stop")
        check("trial start --after with too few args fails",
              run("trial", "start", "builder-ab", "--after", "antigravity").returncode != 0)
        check("trial start --after with bad effort fails",
              run("trial", "start", "builder-ab", "--after", "antigravity", "gemini-4-hydrogen", "ultra").returncode != 0)
        check("trial set-after with bad surface fails",
              run("trial", "set-after", "antigravity", "gemini-4-hydrogen", "high", "web").returncode != 0)
        run("reset", "--no-automations")

        # 3g. 4-round escalation across routes, trial skip, failover precedence, and proof lifecycle
        fake_gh = Path(tmp, "gh")
        gh_data_path = Path(tmp, "gh-data.json")
        fake_gh.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "args = sys.argv[1:]\n"
            "data = json.load(open(os.environ['FAKE_GH_DATA']))\n"
            "if args[:1] == ['api']:\n"
            "    p = next((a for a in args if a.startswith('repos/')), None)\n"
            "    if p not in data: sys.exit(1)\n"
            "    print(json.dumps([data[p]] if '--slurp' in args else data[p]))\n"
            "    sys.exit(0)\n"
            "if args[:2] == ['issue', 'view']:\n"
            "    k = 'issue:' + args[2]\n"
            "    if k not in data: sys.exit(1)\n"
            "    print(json.dumps(data[k]))\n"
            "    sys.exit(0)\n"
            "sys.exit(2)\n",
            encoding="utf-8",
        )
        fake_gh.chmod(0o755)
        gh_data_path.write_text(json.dumps({
            "repos/o/r/pulls/43/reviews": [
                {"state": "COMMENTED", "body": "BLOCK 2", "submitted_at": "2026-12-07T01:00:00Z"},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T02:00:00Z"},
                {"state": "COMMENTED", "body": "REVIEW 0", "submitted_at": "2026-12-07T03:00:00Z"},
                {"state": "PENDING", "body": "BLOCK 1", "submitted_at": None},
            ],
            "repos/o/r/pulls/44/reviews": [
                {"state": "COMMENTED", "body": "BLOCK 3", "submitted_at": "2026-12-07T01:00:00Z"},
                {"state": "COMMENTED", "body": "BLOCK 2", "submitted_at": "2026-12-07T02:00:00Z"},
                {"state": "COMMENTED", "body": "REVIEW 0", "submitted_at": "2026-12-07T03:00:00Z"},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T04:00:00Z"},
            ],
            "repos/o/r/pulls/569/reviews": [
                {"state": "COMMENTED", "body": "BLOCK 3", "submitted_at": "2026-12-07T01:00:00Z"},
                {"state": "COMMENTED", "body": "BLOCK 2", "submitted_at": "2026-12-07T02:00:00Z"},
                {"state": "COMMENTED", "body": "BLOCK 2", "submitted_at": "2026-12-07T03:00:00Z"},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T04:00:00Z"},
                {"state": "COMMENTED", "body": "PASS", "submitted_at": "2026-12-07T05:00:00Z"},
            ],
            "issue:600": {"body": "Split follow-up.\nParent PR: #569\n"},
            "issue:601": {"body": "Normal ticket.\n"},
        }), encoding="utf-8")
        esc_env = dict(env, FAKE_GH_DATA=str(gh_data_path))

        def run_esc(*args):
            return subprocess.run([CLI, *args], env=esc_env, capture_output=True, text=True)

        run("use", "claude", "--no-automations")
        r_3 = json.loads(run_esc("flags", "worker", "--pr", "43", "--repo", "o/r", "--json").stdout)
        check("round-3 PR stays on sonnet and writes no proof",
              r_3["spec"]["model"] == "sonnet" and not r_3["escalated"] and r_3["proof_id"] is None
              and not yw_models.proof_path(tmp).exists(),
              r_3)
        r_4 = json.loads(run_esc("flags", "worker", "--pr", "44", "--repo", "o/r", "--json").stdout)
        check("round-4 PR escalates claude sonnet -> opus and writes proof",
              r_4["spec"] == {"agent": "claude", "model": "opus", "effort": "", "surface": "terminal"}
              and r_4["escalated"] is True and r_4["source"] == "escalation" and bool(r_4["proof_id"])
              and yw_models.proof_path(tmp).exists(),
              r_4)
        check("clear-proof removes escalation proof",
              run("clear-proof", r_4["proof_id"]).returncode == 0 and not yw_models.proof_path(tmp).exists())

        # Follow-up ticket inherits parent PR count; normal ticket does not; reviewer stays unescalated
        r_t600 = json.loads(run_esc("flags", "worker", "--ticket", "600", "--repo", "o/r", "--json").stdout)
        check("follow-up ticket 600 inherits Parent PR #569 escalation",
              r_t600["spec"]["model"] == "opus" and r_t600["escalated"] is True and r_t600["pr"] == 569,
              r_t600)
        run("clear-proof", r_t600["proof_id"])
        r_t601 = json.loads(run_esc("flags", "worker", "--ticket", "601", "--repo", "o/r", "--json").stdout)
        check("normal ticket 601 stays on sonnet",
              r_t601["spec"]["model"] == "sonnet" and r_t601["escalated"] is False, r_t601)
        r_rev4 = json.loads(run_esc("flags", "reviewer", "--pr", "44", "--repo", "o/r", "--json").stdout)
        check("reviewer role never escalates on round-4 PR",
              r_rev4["spec"]["model"] == "sonnet" and r_rev4["escalated"] is False, r_rev4)

        # antigravity routes: agy-week -> gemini-4-neon high terminal; agy-claude -> claude-opus-5-5-high; unmapped stays unchanged
        run("use", "agy-week", "--no-automations")
        r_agy4 = json.loads(run_esc("flags", "worker", "--pr", "44", "--repo", "o/r", "--json").stdout)
        check("round-4 PR escalates agy-week hydrogen -> gemini-4-neon high terminal",
              r_agy4["spec"] == {"agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "terminal"}
              and r_agy4["escalated"] is True,
              r_agy4)
        run("clear-proof", r_agy4["proof_id"])
        run("use", "agy-claude", "--no-automations")
        r_ac4 = json.loads(run_esc("flags", "worker", "--pr", "44", "--repo", "o/r", "--json").stdout)
        check("round-4 PR escalates agy-claude sonnet -> claude-opus-5-5-high",
              r_ac4["spec"] == {"agent": "antigravity", "model": "claude-opus-5-5-high", "effort": "", "surface": "terminal"}
              and r_ac4["escalated"] is True,
              r_ac4)
        run("clear-proof", r_ac4["proof_id"])
        run("set", "worker", "claude", "haiku", "--no-automations")
        r_unmapped = json.loads(run_esc("flags", "worker", "--pr", "44", "--repo", "o/r", "--json").stdout)
        check("unmapped worker spec stays unchanged on round-4 PR",
              r_unmapped["spec"]["model"] == "haiku" and r_unmapped["escalated"] is False, r_unmapped)
        run("reset", "--no-automations")

        # builder-ab trial: round-4 escalation uses no trial slot; failover wins over escalation
        run("use", "claude", "--no-automations")
        run("trial", "start", "builder-ab")
        r_esc_tr = json.loads(run_esc("flags", "worker", "--project", "twenty", "--pr", "44", "--repo", "o/r", "--json").stdout)
        tr_st = json.loads(run("trial", "status", "--json").stdout)
        check("round-4 escalated start does not advance builder-ab trial",
              r_esc_tr["spec"]["model"] == "opus" and r_esc_tr["escalated"] is True
              and r_esc_tr["slot"] is None and tr_st["position"] == 0,
              (r_esc_tr, tr_st))
        run("clear-proof", r_esc_tr["proof_id"])
        run("failover", "worker", "--no-automations")
        r_fo_esc = json.loads(run_esc("flags", "worker", "--project", "twenty", "--pr", "44", "--repo", "o/r", "--json").stdout)
        tr_st2 = json.loads(run("trial", "status", "--json").stdout)
        check("failover wins over round-4 escalation and keeps trial position",
              r_fo_esc["spec"] == {"agent": "antigravity", "model": "gemini-4-hydrogen", "effort": "high", "surface": "terminal"}
              and r_fo_esc["escalated"] is False and r_fo_esc["failover_won"] is True
              and r_fo_esc["label"] == "failover" and tr_st2["position"] == 0,
              (r_fo_esc, tr_st2))
        run("trial", "stop")
        run("reset", "--no-automations")
        fake_gh.unlink()
        gh_data_path.unlink()

        # 4. use claude edits only automations with agentSetup and skips ones already on bot default
        log.unlink()
        rc = run("use", "claude")
        check("use claude exits 0", rc.returncode == 0, rc.stderr)
        edits_c = log.read_text().splitlines() if log.exists() else []
        check("claude clears agentSetup only on a-beta-new and skips a-alpha-new",
              edits_c == ["automations edit a-beta-new --agent bot"], edits_c)
        check("use claude skips pinned Quota watchdog automation",
              all("a-qw" not in e for e in edits_c) and "Quota watchdog (Bot A): pinned to" in rc.stdout,
              rc.stdout)
        check("use claude prints bot settings for claude opus",
              "Bot B: claude / opus" in rc.stdout, rc.stdout)

        # 5. Expiration fallback on or after until date
        state_path = Path(tmp, ".yw-models.json")
        today = datetime.date.today().isoformat()
        state_path.write_text(json.dumps({
            "preset": "agy-week", "previous_preset": "claude", "until": today,
            "overrides": {"worker": {"agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "terminal"}},
        }))
        rs = run("show")
        check("expired on until date falls back to claude", "Active preset: claude" in rs.stdout, rs.stdout)
        check("expired show reminds to rerun use with CLI defaults",
              "yw-models use claude" in rs.stdout and "CLI defaults" in rs.stdout, rs.stdout)
        check("expired flags use fallback preset",
              run("flags", "worker").stdout.splitlines() == ["--agent", "claude", "--model", "sonnet", "--surface", "terminal"])

        # 5a. single-role reset after expiration clears stale until and overrides
        r_rst_exp = run("reset", "worker")
        saved_after_rst_exp = json.loads(state_path.read_text())
        check("single-role reset after expiration clears stale until and overrides",
              r_rst_exp.returncode == 0
              and "until" not in saved_after_rst_exp
              and "overrides" not in saved_after_rst_exp
              and saved_after_rst_exp.get("preset") == "claude",
              saved_after_rst_exp)
        state_path.write_text(json.dumps({
            "preset": "agy-week", "previous_preset": "claude", "until": today,
            "overrides": {"worker": {"agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "terminal"}},
        }))

        # 5b. set after expiration clears stale until and applies the new override
        r_set_exp = run("set", "worker", "claude", "haiku")
        saved_after_exp = json.loads(state_path.read_text())
        eff_after_exp = yw_models.resolve(yw_models.load_catalog(), saved_after_exp)
        check("set after expiration clears until and applies override",
              r_set_exp.returncode == 0
              and "until" not in saved_after_exp
              and not eff_after_exp["expired"]
              and eff_after_exp["roles"]["worker"]["model"] == "haiku"
              and run("flags", "worker").stdout.splitlines() == ["--agent", "claude", "--model", "haiku", "--surface", "terminal"],
              saved_after_exp)
        # 6. Validation errors on use
        check("use unknown preset fails", run("use", "missing").returncode != 0)
        check("use bad date fails", run("use", "agy-week", "--until", "2026-99-99").returncode != 0)
        check("use past date fails", run("use", "agy-week", "--until", "2000-01-01").returncode != 0)

        # 7. set subcommand
        state_path.unlink()
        check("set worker updates model and keeps surface",
              run("set", "worker", "claude", "haiku").returncode == 0)
        check("flags after set worker",
              run("flags", "worker").stdout.splitlines() == ["--agent", "claude", "--model", "haiku", "--surface", "terminal"])
        check("set reviewer with effort and surface",
              run("set", "reviewer", "antigravity", "gemini-4-neon", "high", "chat").returncode == 0)
        check("flags after set reviewer",
              run("flags", "reviewer").stdout.splitlines() == ["--agent", "antigravity", "--model", "gemini-4-neon", "--effort", "high", "--surface", "chat"])
        check("set reviewer clears effort with -",
              run("set", "reviewer", "antigravity", "gemini-4-neon", "-", "--surface", "terminal").returncode == 0)
        check("flags after clearing effort",
              run("flags", "reviewer").stdout.splitlines() == ["--agent", "antigravity", "--model", "gemini-4-neon", "--surface", "terminal"])

        if log.exists():
            log.unlink()
        ra = run("set", "automation", "antigravity", "gemini-4-neon", "high")
        set_auto_edits = log.read_text().splitlines() if log.exists() else []
        check("set automation applies to runsIn=new automations and skips pinned Quota watchdog",
              ra.returncode == 0 and len(set_auto_edits) == 2 and all("a-qw" not in e for e in set_auto_edits),
              ra.stderr + str(set_auto_edits))
        check("set unknown role fails", run("set", "nope", "claude", "sonnet").returncode != 0)
        check("set bad effort fails", run("set", "worker", "claude", "sonnet", "ultra").returncode != 0)
        check("set bad surface fails", run("set", "worker", "claude", "sonnet", "-", "web").returncode != 0)
        check("set unknown short flag fails", run("set", "worker", "claude", "sonnet", "-x").returncode != 0)

        # 7b. set bot overrides preset bot exceptions (tested with synthetic catalog) and prints manual bot settings
        run("use", "agy-week", "--no-automations")
        rb = run("set", "bot", "antigravity", "gemini-4-neon", "high")
        eff_bot = yw_models.load_effective(tmp)
        check("set bot exits 0 and prints manual bot settings",
              rb.returncode == 0
              and "Orca bot settings (manual UI step; `orca bot` has no edit CLI):" in rb.stdout
              and "Bot A: antigravity / gemini-4-neon / effort high" in rb.stdout,
              rb.stdout + rb.stderr)
        check("bot_spec follows bot override",
              yw_models.bot_spec(eff_bot, "Bot A") == {
                  "agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "chat"
              },
              yw_models.bot_spec(eff_bot, "Bot A"))

        # 7c. Per-bot exceptions in catalog remain supported when bots is populated
        base_catalog = yw_models.load_catalog()
        syn_catalog = json.loads(json.dumps(base_catalog))
        syn_catalog["presets"]["alt"] = json.loads(json.dumps(base_catalog["presets"]["agy-week"]))
        syn_catalog["presets"]["alt"]["automations_follow_bot"] = False
        syn_catalog["presets"]["alt"]["bots"] = {
            "Boss Bot": {"agent": "claude", "model": "opus", "effort": "", "surface": "chat"}
        }
        eff_ex = yw_models.resolve(syn_catalog, {"preset": "alt"})
        check("synthetic bot exception overrides Boss Bot only",
              yw_models.bot_spec(eff_ex, "Boss Bot")["model"] == "opus"
              and yw_models.bot_spec(eff_ex, "Bot B")["model"] == "gemini-pro-orchestrator-neon"
              and yw_models.automation_uses_bot_default(eff_ex, "Boss Bot") is True
              and yw_models.automation_uses_bot_default(eff_ex, "Bot B") is False,
              eff_ex["bots"])
        eff_ex_override = yw_models.resolve(syn_catalog, {
            "preset": "alt",
            "overrides": {"bot": {"agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "chat"}},
        })
        check("bot role override supersedes synthetic preset bot exception",
              yw_models.bot_spec(eff_ex_override, "Boss Bot") == {
                  "agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "chat"
              },
              yw_models.bot_spec(eff_ex_override, "Boss Bot"))

        # 8. Missing orca on PATH does not prevent saving preset
        no_orca_env = dict(os.environ, HOME=tmp, PATH="/usr/bin:/bin")
        r_no = subprocess.run([sys.executable, str(ROOT / "tools" / "yw_models.py"), "use", "agy-week"],
                              env=no_orca_env, capture_output=True, text=True)
        check("use without orca saves state and exits 0",
              r_no.returncode == 0 and json.loads(state_path.read_text()).get("preset") == "agy-week",
              r_no.stderr)

        # 8b. Failing orca calls return exit code 1
        for fail_cmd in ("bot list", "automations list", "automations edit"):
            r_fail = run("use", "agy-week", custom_env=dict(env, FAIL_ORCA=fail_cmd))
            check("use returns 1 when orca %s fails" % fail_cmd,
                  r_fail.returncode == 1 and "Warning:" in r_fail.stderr,
                  "rc=%d stderr=%r" % (r_fail.returncode, r_fail.stderr))
        # 9. Corrupt state falls back cleanly
        state_path.write_text("{bad json")
        r_bad = run("flags", "worker")
        check("corrupt state falls back without traceback",
              r_bad.returncode == 0 and "Traceback" not in r_bad.stderr
              and r_bad.stdout.splitlines() == ["--agent", "claude", "--model", "sonnet", "--surface", "terminal"],
              r_bad.stderr)

        # 10. Interactive CLI JSON syncing, billing key preservation, backups, idempotency, dry-run
        state_path.unlink()
        today_str = datetime.date.today().isoformat()
        claude_cfg = Path(tmp, ".claude", "settings.json")
        agy_cfg = Path(tmp, ".gemini", "antigravity-cli", "settings.json")
        claude_bak = claude_cfg.with_name("settings.json.bak-" + today_str)
        agy_bak = agy_cfg.with_name("settings.json.bak-" + today_str)
        for p in (claude_cfg, agy_cfg, claude_bak, agy_bak):
            if p.exists():
                p.unlink()

        agy_cfg.parent.mkdir(parents=True, exist_ok=True)
        orig_agy = {"model": "Old Model", "useG1Credits": True, "colorScheme": "dark"}
        agy_cfg.write_text(json.dumps(orig_agy, indent=2) + "\n", encoding="utf-8")

        # dry-run use touches nothing on disk and makes no automation edits
        if log.exists():
            log.unlink()
        r_dry_use = run("use", "agy-week", "--dry-run")
        check("use --dry-run exits 0", r_dry_use.returncode == 0, r_dry_use.stderr)
        check("use --dry-run prints dry-run markers",
              "[dry-run]" in r_dry_use.stdout and "Gemini 4 Neon (High)" in r_dry_use.stdout, r_dry_use.stdout)
        check("use --dry-run does not save state", not state_path.exists())
        check("use --dry-run does not edit agy settings", json.loads(agy_cfg.read_text()) == orig_agy)
        check("use --dry-run creates no backup", not agy_bak.exists())
        check("use --dry-run runs no automation edits", not log.exists())

        # real use agy-week syncs agy settings, preserves useG1Credits, creates one dated backup
        r_sync_agy = run("use", "agy-week", "--no-automations")
        check("use agy-week syncs cli exits 0", r_sync_agy.returncode == 0, r_sync_agy.stderr)
        got_agy = json.loads(agy_cfg.read_text())
        check("agy settings model updated to display name",
              got_agy.get("model") == "Gemini 4 Neon (High)", got_agy)
        check("agy settings preserves useG1Credits and unrelated keys",
              got_agy.get("useG1Credits") is True and got_agy.get("colorScheme") == "dark", got_agy)
        check("agy backup created with original content",
              agy_bak.exists() and json.loads(agy_bak.read_text()) == orig_agy)
        check("flags orchestrator in agy-week",
              run("flags", "orchestrator").stdout.splitlines() == [
                  "--agent", "antigravity", "--model", "gemini-4-neon", "--effort", "high", "--surface", "terminal"])

        # idempotent repeat skips write
        r_idem = run("use", "agy-week", "--no-automations")
        check("repeat use agy-week reports CLI settings unchanged",
              r_idem.returncode == 0 and "CLI settings unchanged" in r_idem.stdout, r_idem.stdout)

        # tier cli medium updates display string and does NOT overwrite today's first backup
        r_tier_dry = run("tier", "cli", "medium", "--dry-run")
        check("tier --dry-run exits 0 and does not mutate",
              r_tier_dry.returncode == 0 and json.loads(agy_cfg.read_text()).get("model") == "Gemini 4 Neon (High)",
              r_tier_dry.stdout + r_tier_dry.stderr)
        r_tier_cli = run("tier", "cli", "medium")
        check("tier cli medium exits 0", r_tier_cli.returncode == 0, r_tier_cli.stderr)
        check("tier cli medium updates agy settings",
              json.loads(agy_cfg.read_text()).get("model") == "Gemini 4 Neon (Medium)")
        check("same-day backup is preserved (at most one per day)",
              json.loads(agy_bak.read_text()) == orig_agy)

        # tier validation and other roles + reset
        check("tier invalid effort fails", run("tier", "worker", "ultra").returncode != 0)
        check("tier unknown role fails", run("tier", "nope", "high").returncode != 0)
        r_tier_orch = run("tier", "orchestrator", "xhigh")
        check("tier orchestrator xhigh exits 0", r_tier_orch.returncode == 0, r_tier_orch.stderr)
        check("flags orchestrator reflects xhigh",
              run("flags", "orchestrator").stdout.splitlines() == [
                  "--agent", "antigravity", "--model", "gemini-4-neon", "--effort", "xhigh", "--surface", "terminal"])
        r_tier_clear = run("tier", "worker", "-")
        check("tier worker - clears effort",
              r_tier_clear.returncode == 0 and run("flags", "worker").stdout.splitlines() == [
                  "--agent", "antigravity", "--model", "gemini-4-hydrogen", "--surface", "terminal"])

        # set cli --dry-run does not mutate state, ~/.claude/settings.json, or agy settings
        claude_cfg.parent.mkdir(parents=True, exist_ok=True)
        pre_claude = {"model": "opus", "theme": "light"}
        claude_cfg.write_text(json.dumps(pre_claude, indent=2) + "\n", encoding="utf-8")
        if claude_bak.exists():
            claude_bak.unlink()
        before_state = state_path.read_text()
        before_agy_text = agy_cfg.read_text()
        before_claude_text = claude_cfg.read_text()
        r_set_dry = run("set", "cli", "claude", "sonnet", "low", "--dry-run")
        check("set cli --dry-run exits 0 and leaves state and CLI settings intact",
              r_set_dry.returncode == 0
              and state_path.read_text() == before_state
              and claude_cfg.read_text() == before_claude_text
              and agy_cfg.read_text() == before_agy_text
              and not claude_bak.exists(),
              r_set_dry.stdout + r_set_dry.stderr)

        # set cli (non-dry-run) updates ~/.claude/settings.json and creates a dated backup
        r_set_cli_claude = run("set", "cli", "claude", "sonnet", "low")
        got_set_claude = json.loads(claude_cfg.read_text())
        check("set cli updates ~/.claude/settings.json and creates dated backup",
              r_set_cli_claude.returncode == 0
              and got_set_claude.get("model") == "sonnet"
              and got_set_claude.get("effortLevel") == "low"
              and got_set_claude.get("theme") == "light"
              and claude_bak.exists()
              and json.loads(claude_bak.read_text()) == pre_claude,
              r_set_cli_claude.stdout + r_set_cli_claude.stderr)

        # set cli (non-dry-run) maps display_models and preserves daily backup
        r_set_cli_hydro = run("set", "cli", "antigravity", "gemini-4-hydrogen", "medium")
        check("set cli maps gemini-4-hydrogen display name",
              r_set_cli_hydro.returncode == 0
              and json.loads(agy_cfg.read_text()).get("model") == "Gemini 4 Hydrogen (Medium)",
              r_set_cli_hydro.stdout + r_set_cli_hydro.stderr)
        r_set_cli_orch = run("set", "cli", "antigravity", "gemini-pro-orchestrator-neon", "-")
        check("set cli maps gemini-pro-orchestrator-neon display name",
              r_set_cli_orch.returncode == 0
              and json.loads(agy_cfg.read_text()).get("model") == "Gemini Pro Orchestrator Neon",
              r_set_cli_orch.stdout + r_set_cli_orch.stderr)
        r_set_cli_agy = run("set", "cli", "antigravity", "gemini-4-neon", "medium")
        check("set cli updates agy settings and keeps daily backup",
              r_set_cli_agy.returncode == 0
              and json.loads(agy_cfg.read_text()).get("model") == "Gemini 4 Neon (Medium)"
              and json.loads(agy_bak.read_text()) == orig_agy,
              r_set_cli_agy.stdout + r_set_cli_agy.stderr)

        # reset --dry-run (single role and all roles) leaves state, CLI settings, and automations untouched
        before_state = state_path.read_text()
        before_agy_text = agy_cfg.read_text()
        before_claude_text = claude_cfg.read_text()
        r_reset_dry = run("reset", "cli", "--dry-run")
        check("reset cli --dry-run leaves state and agy settings intact",
              r_reset_dry.returncode == 0 and state_path.read_text() == before_state
              and json.loads(agy_cfg.read_text()).get("model") == "Gemini 4 Neon (Medium)", r_reset_dry.stderr)
        if log.exists():
            log.unlink()
        r_reset_all_dry = run("reset", "--dry-run")
        check("reset --dry-run (all roles) leaves state, CLI settings, and automations intact",
              r_reset_all_dry.returncode == 0
              and "[dry-run]" in r_reset_all_dry.stdout
              and state_path.read_text() == before_state
              and agy_cfg.read_text() == before_agy_text
              and claude_cfg.read_text() == before_claude_text
              and not log.exists(),
              r_reset_all_dry.stdout + r_reset_all_dry.stderr)

        # reset single role reverts only that role and re-syncs cli
        r_reset_cli = run("reset", "cli")
        check("reset cli reverts cli to preset default and re-syncs agy settings",
              r_reset_cli.returncode == 0
              and json.loads(agy_cfg.read_text()).get("model") == "Gemini 4 Neon (High)"
              and "--effort" in run("flags", "orchestrator").stdout and "xhigh" in run("flags", "orchestrator").stdout,
              r_reset_cli.stdout + r_reset_cli.stderr)

        # reset all reverts remaining overrides (orchestrator and worker)
        r_reset_all = run("reset", "--no-automations")
        check("reset all reverts all overrides",
              r_reset_all.returncode == 0
              and json.loads(run("show", "--json").stdout).get("overrides") == []
              and run("flags", "orchestrator").stdout.splitlines() == [
                  "--agent", "antigravity", "--model", "gemini-4-neon", "--effort", "high", "--surface", "terminal"],
              r_reset_all.stdout + r_reset_all.stderr)
        check("reset unknown role fails", run("reset", "nope").returncode != 0)

        # use <preset> preserves existing per-role overrides
        run("set", "worker", "antigravity", "gemini-4-hydrogen", "high", "--no-automations")
        run("set", "reviewer", "claude", "sonnet", "high", "--no-automations")
        r_use_keep = run("use", "hybrid", "--no-automations")
        saved_keep = json.loads(state_path.read_text())
        check("use hybrid preserves worker and reviewer overrides",
              r_use_keep.returncode == 0
              and saved_keep.get("preset") == "hybrid"
              and saved_keep.get("overrides", {}).get("worker") == {
                  "agent": "antigravity", "model": "gemini-4-hydrogen", "effort": "high", "surface": "terminal"}
              and saved_keep.get("overrides", {}).get("reviewer") == {
                  "agent": "claude", "model": "sonnet", "effort": "high", "surface": "terminal"},
              saved_keep)
        run("reset", "--no-automations")

        # Claude CLI settings sync: model + effortLevel + unrelated key preservation
        claude_cfg.parent.mkdir(parents=True, exist_ok=True)
        if claude_bak.exists():
            claude_bak.unlink()
        orig_claude = {"model": "sonnet", "theme": "dark", "useG1Credits": True}
        claude_cfg.write_text(json.dumps(orig_claude, indent=2) + "\n", encoding="utf-8")
        r_use_claude = run("use", "claude", "--no-automations")
        got_claude = json.loads(claude_cfg.read_text())
        check("use claude updates ~/.claude/settings.json model and preserves keys",
              r_use_claude.returncode == 0 and got_claude.get("model") == "opus"
              and got_claude.get("theme") == "dark" and got_claude.get("useG1Credits") is True
              and "effortLevel" not in got_claude, got_claude)
        check("claude backup created with original content",
              claude_bak.exists() and json.loads(claude_bak.read_text()) == orig_claude)
        r_tier_c = run("tier", "cli", "low")
        got_claude_low = json.loads(claude_cfg.read_text())
        check("tier cli low writes effortLevel in ~/.claude/settings.json",
              r_tier_c.returncode == 0 and got_claude_low.get("effortLevel") == "low"
              and got_claude_low.get("model") == "opus", got_claude_low)
        r_reset_c = run("reset", "cli")
        got_claude_reset = json.loads(claude_cfg.read_text())
        check("reset cli clears effortLevel in ~/.claude/settings.json",
              r_reset_c.returncode == 0 and "effortLevel" not in got_claude_reset
              and got_claude_reset.get("model") == "opus", got_claude_reset)

        # Malformed target JSON safety: refuses to overwrite, creates no backup, returns non-zero
        bad_raw = "{not valid json"
        agy_cfg.write_text(bad_raw, encoding="utf-8")
        if agy_bak.exists():
            agy_bak.unlink()
        r_mal = run("use", "agy-week", "--no-automations")
        check("malformed agy JSON returns non-zero and leaves file untouched",
              r_mal.returncode != 0 and agy_cfg.read_text(encoding="utf-8") == bad_raw
              and not agy_bak.exists() and "malformed JSON" in r_mal.stderr,
              r_mal.stderr)
        non_obj_raw = "[1, 2, 3]\n"
        claude_cfg.write_text(non_obj_raw, encoding="utf-8")
        if claude_bak.exists():
            claude_bak.unlink()
        r_nonobj = run("use", "claude", "--no-automations")
        check("non-object claude JSON returns non-zero and leaves file untouched",
              r_nonobj.returncode != 0 and claude_cfg.read_text(encoding="utf-8") == non_obj_raw
              and not claude_bak.exists(),
              r_nonobj.stderr)

    # 11. No model id or display name in code (tools/yw_models*.py, hooks/model-rule.py, orca/loop/start*.sh)
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    model_ids = set()
    for p in catalog["presets"].values():
        for bucket in (p.get("roles", {}), p.get("subagent_types", {}), p.get("bots", {})):
            for spec in bucket.values():
                if spec.get("model"):
                    model_ids.add(spec["model"])
        for pool in (p.get("role_pools") or {}).values():
            for spec in pool:
                if isinstance(spec, dict) and spec.get("model"):
                    model_ids.add(spec["model"])
    for target in (catalog.get("cli_targets") or {}).values():
        for entry in (target.get("display_models") or {}).values():
            if isinstance(entry, str) and entry:
                model_ids.add(entry)
            elif isinstance(entry, dict):
                for val in entry.values():
                    if val:
                        model_ids.add(val)
    code_files = sorted((ROOT / "tools").glob("yw_models*.py")) + [
        ROOT / "hooks" / "model-rule.py",
        ROOT / "orca" / "loop" / "start.sh",
        ROOT / "orca" / "loop" / "start-grill.sh",
    ]
    for path in code_files:
        # Strip comments so explanatory comments never false-positive, while all code lines are checked.
        code = "\n".join(line for line in path.read_text(encoding="utf-8").splitlines()
                         if not line.lstrip().startswith("#"))
        hits = [m for m in sorted(model_ids) if re.search(r"\b%s\b" % re.escape(m), code, re.IGNORECASE)]
        check("no model id in %s" % path.relative_to(ROOT), not hits, hits)

    for line in failures:
        print("FAIL " + line)
    print("%d of %d cases pass" % (passed, passed + len(failures)))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
