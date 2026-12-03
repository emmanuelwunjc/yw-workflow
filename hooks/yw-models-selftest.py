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

ROOT = Path(__file__).resolve().parent.parent
CLI = str(ROOT / "tools" / "yw-models")
CATALOG = ROOT / "tools" / "models.json"

sys.path.insert(0, str(ROOT / "tools"))
import yw_models

BOTS = {"ok": True, "result": {"bots": [
    {"id": "b-matteo", "name": "Matteo Wu", "agent": "claude"},
    {"id": "b-twenty", "name": "Twenty", "agent": "claude"},
    {"id": "b-yw", "name": "yw-workflow", "agent": "claude"},
]}}
AUTOMATIONS = {"ok": True, "result": {"automations": [
    {"id": "a-matteo-new", "name": "Space cleanup", "bot": {"botId": "b-matteo", "runsIn": "new"}},
    {"id": "a-matteo-chat", "name": "Reminder", "bot": {"botId": "b-matteo", "runsIn": "chat"}},
    {"id": "a-twenty-new", "name": "Gap check", "bot": {"botId": "b-twenty", "runsIn": "new"}},
    {"id": "a-twenty-chat", "name": "Recheck", "bot": {"botId": "b-twenty", "runsIn": "chat"}},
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
            "  'automations edit') echo \"$*\" >> '%s' ;;\n"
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
        for role in ("bot", "plan", "grill", "worker", "reviewer", "subagent", "automation"):
            check("show lists role " + role, re.search(r"^%s\b" % role, r.stdout, re.M) is not None, r.stdout)

        rj = run("show", "--json")
        data = json.loads(rj.stdout) if rj.returncode == 0 else {}
        check("show --json default is claude", data.get("preset") == "claude", rj.stdout)

        # 2. flags subcommand
        rf = run("flags", "worker")
        check("flags worker in claude",
              rf.returncode == 0 and rf.stdout.splitlines() == ["--agent", "claude", "--model", "sonnet", "--surface", "terminal"],
              rf.stdout)
        rf_g = run("flags", "grill")
        check("flags grill in claude",
              rf_g.returncode == 0 and rf_g.stdout.splitlines() == ["--agent", "claude", "--model", "opus", "--surface", "terminal"],
              rf_g.stdout)
        check("flags unknown role fails", run("flags", "nope").returncode != 0)

        # 3. use agy-week --until 2099-01-01
        ru = run("use", "agy-week", "--until", "2099-01-01")
        check("use agy-week exits 0", ru.returncode == 0, ru.stderr)
        edits = log.read_text().splitlines() if log.exists() else []
        check("agy-week edits exactly the two runsIn=new bot automations", len(edits) == 2, edits)
        check("agy-week keeps Matteo Wu automation on --agent bot",
              "automations edit a-matteo-new --agent bot" in edits, edits)
        check("agy-week switches Twenty automation to antigravity gemini-4-neon high",
              "automations edit a-twenty-new --agent antigravity --model gemini-4-neon --effort high" in edits, edits)
        check("agy-week skips chat automations and project automations",
              all("chat" not in e and "a-proj" not in e for e in edits), edits)
        check("use prints manual bot settings for Matteo Wu and Twenty",
              "Matteo Wu: claude / opus" in ru.stdout and "Twenty: antigravity / gemini-4-neon / effort high" in ru.stdout,
              ru.stdout)
        check("use prints until reminder", "2099-01-01" in ru.stdout, ru.stdout)

        rf_agy = run("flags", "worker")
        check("flags worker in agy-week",
              rf_agy.stdout.splitlines() == ["--agent", "antigravity", "--model", "gemini-4-neon", "--effort", "high", "--surface", "terminal"],
              rf_agy.stdout)
        show_agy = json.loads(run("show", "--json").stdout)
        check("agy-week keeps subagent on claude sonnet",
              show_agy["roles"]["subagent"]["agent"] == "claude" and show_agy["roles"]["subagent"]["model"] == "sonnet",
              show_agy["roles"]["subagent"])
        check("agy-week keeps Plan subagent on claude opus",
              yw_models.subagent_spec(show_agy, "Plan")["model"] == "opus",
              show_agy["subagent_types"])

        # 3b. Repeat use of the same preset preserves previous_preset
        ru_repeat = run("use", "agy-week", "--until", "2099-02-01", "--no-automations")
        saved_repeat = json.loads(Path(tmp, ".yw-models.json").read_text())
        check("repeat use agy-week preserves previous_preset claude",
              ru_repeat.returncode == 0
              and saved_repeat.get("previous_preset") == "claude"
              and saved_repeat.get("until") == "2099-02-01",
              saved_repeat)

        # 4. use claude restores all runsIn=new bot automations with --agent bot
        log.unlink()
        rc = run("use", "claude")
        check("use claude exits 0", rc.returncode == 0, rc.stderr)
        edits_c = log.read_text().splitlines() if log.exists() else []
        check("claude restores both runsIn=new bot automations",
              set(edits_c) == {
                  "automations edit a-matteo-new --agent bot",
                  "automations edit a-twenty-new --agent bot",
              }, edits_c)
        check("use claude prints bot settings for claude opus",
              "Twenty: claude / opus" in rc.stdout, rc.stdout)

        # 5. Expiration fallback on or after until date
        state_path = Path(tmp, ".yw-models.json")
        today = datetime.date.today().isoformat()
        state_path.write_text(json.dumps({
            "preset": "agy-week", "previous_preset": "claude", "until": today,
            "overrides": {"worker": {"agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "terminal"}},
        }))
        rs = run("show")
        check("expired on until date falls back to claude", "Active preset: claude" in rs.stdout, rs.stdout)
        check("expired show reminds to rerun use", "yw-models use claude" in rs.stdout, rs.stdout)
        check("expired flags use fallback preset",
              run("flags", "worker").stdout.splitlines() == ["--agent", "claude", "--model", "sonnet", "--surface", "terminal"])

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
        check("set automation applies to runsIn=new automations",
              ra.returncode == 0 and len(log.read_text().splitlines()) == 2, ra.stderr)
        check("set unknown role fails", run("set", "nope", "claude", "sonnet").returncode != 0)
        check("set bad surface fails", run("set", "worker", "claude", "sonnet", "-", "web").returncode != 0)
        check("set unknown short flag fails", run("set", "worker", "claude", "sonnet", "-x").returncode != 0)

        # 7b. set bot overrides preset bot exceptions and prints manual bot settings
        run("use", "agy-week", "--no-automations")
        rb = run("set", "bot", "antigravity", "gemini-4-neon", "high")
        eff_bot = yw_models.load_effective(tmp)
        check("set bot exits 0 and prints manual bot settings",
              rb.returncode == 0
              and "Orca bot settings (manual step, no CLI):" in rb.stdout
              and "Matteo Wu: antigravity / gemini-4-neon / effort high" in rb.stdout,
              rb.stdout + rb.stderr)
        check("bot_spec follows bot override instead of preset exception",
              yw_models.bot_spec(eff_bot, "Matteo Wu") == {
                  "agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "chat"
              },
              yw_models.bot_spec(eff_bot, "Matteo Wu"))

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

    # 10. No model id in code (tools/yw_models.py, hooks/model-rule.py, orca/loop/start*.sh)
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    model_ids = set()
    for p in catalog["presets"].values():
        for bucket in (p.get("roles", {}), p.get("subagent_types", {}), p.get("bots", {})):
            for spec in bucket.values():
                if spec.get("model"):
                    model_ids.add(spec["model"])
    code_files = [
        ROOT / "tools" / "yw_models.py",
        ROOT / "tools" / "yw_models_cli.py",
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
