#!/usr/bin/env python3
"""CLI for yw-models: show, use, set, and flags.

Usage:
  yw-models show [--json]
  yw-models use <preset> [--until YYYY-MM-DD] [--no-automations]
  yw-models set <role> <agent> <model> [effort] [surface] [--surface <chat|terminal>] [--no-automations]
  yw-models flags <role>
"""
import datetime
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import yw_models


def _orca_json(*args):
    done = subprocess.run(["orca", *args, "--json"], capture_output=True, text=True, timeout=30)
    try:
        parsed = json.loads(done.stdout)
    except ValueError:
        parsed = None
    if done.returncode != 0 or not isinstance(parsed, dict) or parsed.get("ok") is False:
        detail = (done.stderr or done.stdout or "exit %d" % done.returncode).strip()
        raise RuntimeError(detail.splitlines()[-1][:200])
    return parsed.get("result") or {}


def apply_automations(effective):
    """Apply preset or override to Orca bot automations with runsIn == new."""
    updated, skipped, errors = [], [], []
    bots = None
    try:
        bots = _orca_json("bot", "list").get("bots") or []
        automations = _orca_json("automations", "list").get("automations") or []
    except FileNotFoundError:
        return updated, skipped, ["orca not found on PATH: skipped automations"], None
    except Exception as exc:
        return updated, skipped, ["could not read Orca automations: %s" % exc], bots

    bot_names = {b.get("id", ""): b.get("name", "") for b in bots}
    for item in automations:
        bot = item.get("bot")
        if not bot:
            continue
        ident = item.get("id", "")
        name = item.get("name") or ident
        bot_name = bot_names.get(bot.get("botId", ""), "")
        runs_in = bot.get("runsIn") or ""
        if runs_in != "new":
            skipped.append("%s (%s, runsIn=%s): follows bot chat settings"
                           % (name, bot_name or "bot", runs_in or "chat"))
            continue
        if yw_models.automation_uses_bot_default(effective, bot_name):
            cmd = ["orca", "automations", "edit", ident, "--agent", "bot"]
            label = "bot default"
        else:
            spec = yw_models.automation_spec(effective, bot_name)
            cmd = ["orca", "automations", "edit", ident,
                   "--agent", spec["agent"], "--model", spec["model"]]
            if spec["effort"]:
                cmd += ["--effort", spec["effort"]]
            label = yw_models.format_short(spec)
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if done.returncode == 0:
                updated.append("%s (%s) -> %s" % (name, bot_name or "bot", label))
            else:
                detail = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["exit %d" % done.returncode]
                errors.append("%s (%s): %s" % (name, bot_name or "bot", detail[0][:160]))
        except Exception as exc:
            errors.append("%s (%s): %s" % (name, bot_name or "bot", exc))
    return updated, skipped, errors, bots


def _report_automations(effective, show_skipped=True):
    updated, skipped, errors, bots = apply_automations(effective)
    print("Automations updated: %d" % len(updated))
    for line in updated:
        print("  + " + line)
    if skipped:
        print("Automations unchanged (chat-bound): %d" % len(skipped))
        if show_skipped:
            for line in skipped:
                print("  - " + line)
    exit_code = 0
    if errors:
        for line in errors:
            print("Warning: " + line, file=sys.stderr)
        if not any("orca not found on PATH" in e for e in errors):
            exit_code = 1
    return exit_code, bots


def bot_settings_steps(effective, bots=None):
    lines = ["Orca bot settings (manual step, no CLI):"]
    if bots:
        for bot in bots:
            name = bot.get("name") or bot.get("id") or "bot"
            spec = yw_models.bot_spec(effective, name)
            current = bot.get("agent")
            note = " (current agent: %s)" % current if current else ""
            lines.append("  - %s: %s%s" % (name, yw_models.format_short(spec), note))
    else:
        lines.append("  - All bots (default): %s" % yw_models.format_short(effective["roles"]["bot"]))
        for name, spec in effective["bots"].items():
            lines.append("  - %s (exception): %s" % (name, yw_models.format_short(spec)))
    return lines


def _print_table(effective):
    header = "Active preset: %s" % effective["preset"]
    if effective["expired"]:
        header += (" (preset %s ended on %s; run `yw-models use %s` to update automations and bot settings)"
                   % (effective["configured_preset"], effective["until"], effective["preset"]))
    elif effective["until"]:
        header += " (until %s, then %s)" % (effective["until"], effective["previous_preset"])
    print(header)
    print()
    print("%-12s %-13s %-16s %-8s %-10s" % ("ROLE", "AGENT", "MODEL", "EFFORT", "SURFACE"))
    for name in effective["role_order"]:
        role = effective["roles"][name]
        mark = " *" if name in effective["overrides"] else ""
        print("%-12s %-13s %-16s %-8s %-10s%s" % (
            name, role["agent"], role["model"], role["effort"] or "-", role["surface"], mark))
    if effective["bots"] and "bot" not in effective["overrides"]:
        print("\nBot exceptions:")
        for name, spec in effective["bots"].items():
            print("  %s: %s (%s)" % (name, yw_models.format_short(spec), spec["surface"]))
    if effective["subagent_types"]:
        print("\nSubagent type overrides:")
        for name in effective["subagent_types"]:
            print("  %s: %s" % (name, yw_models.format_short(yw_models.subagent_spec(effective, name))))
    print("\nPresets:")
    for name, desc in effective["presets"].items():
        marker = "*" if name == effective["preset"] else " "
        print("  %s %-10s %s" % (marker, name, desc))


def cmd_show(args):
    if args not in ([], ["--json"]):
        sys.exit("usage: yw-models show [--json]")
    effective = yw_models.load_effective()
    if args == ["--json"]:
        print(json.dumps(effective, indent=2))
    else:
        _print_table(effective)
    return 0


def cmd_flags(args):
    if len(args) != 1:
        sys.exit("usage: yw-models flags <role>")
    effective = yw_models.load_effective()
    role = args[0]
    if role not in effective["roles"]:
        sys.exit("unknown role: %s (expected one of: %s)" % (role, ", ".join(effective["role_order"])))
    for token in yw_models.role_flags(effective["roles"][role]):
        print(token)
    return 0


def cmd_use(args):
    preset, until, apply_auto, i = None, None, True, 0
    while i < len(args):
        arg = args[i]
        if arg == "--until":
            if i + 1 >= len(args):
                sys.exit("yw-models use: --until needs YYYY-MM-DD")
            until, i = args[i + 1], i + 2
        elif arg.startswith("--until="):
            until, i = arg.split("=", 1)[1], i + 1
        elif arg == "--no-automations":
            apply_auto, i = False, i + 1
        elif arg.startswith("-"):
            sys.exit("unknown flag: %s" % arg)
        elif preset is None:
            preset, i = arg, i + 1
        else:
            sys.exit("usage: yw-models use <preset> [--until YYYY-MM-DD] [--no-automations]")
    if not preset:
        sys.exit("usage: yw-models use <preset> [--until YYYY-MM-DD] [--no-automations]")

    catalog = yw_models.load_catalog()
    if preset not in catalog["presets"]:
        sys.exit("unknown preset: %s (available: %s)" % (preset, ", ".join(catalog["presets"])))
    if until is not None:
        try:
            end_date = yw_models.parse_date(until)
        except ValueError as exc:
            sys.exit("invalid --until date %r: %s" % (until, exc))
        if end_date <= datetime.date.today():
            sys.exit("invalid --until date %r: must be after today" % until)

    previous = yw_models.load_effective()["preset"]
    if previous == preset:
        try:
            saved = yw_models.load_state().get("previous_preset")
            previous = saved if saved in catalog["presets"] and saved != preset else catalog["default_preset"]
        except Exception:
            previous = catalog["default_preset"]

    new_state = {"preset": preset, "previous_preset": previous}
    if until is not None:
        new_state["until"] = until
    yw_models.save_state(new_state)

    effective = yw_models.resolve(catalog, new_state)
    print("Switched to preset %s%s." % (
        preset, " (until %s, fallback %s)" % (until, previous) if until else ""))
    exit_code, bots = _report_automations(effective) if apply_auto else (0, None)
    print()
    for line in bot_settings_steps(effective, bots):
        print(line)
    if until:
        print("\nNote: on %s, scripts and the hook fall back to %s. Run `yw-models use %s` then to update automations and bot settings."
              % (until, previous, previous))
    return exit_code


def cmd_set(args):
    surface_flag, apply_auto, pos, i = None, True, [], 0
    while i < len(args):
        arg = args[i]
        if arg == "--surface":
            if i + 1 >= len(args):
                sys.exit("yw-models set: --surface needs chat or terminal")
            surface_flag, i = args[i + 1], i + 2
        elif arg.startswith("--surface="):
            surface_flag, i = arg.split("=", 1)[1], i + 1
        elif arg == "--no-automations":
            apply_auto, i = False, i + 1
        elif arg.startswith("-") and arg != "-":
            sys.exit("unknown flag: %s" % arg)
        else:
            pos.append(arg)
            i += 1
    if len(pos) < 3 or len(pos) > 5:
        sys.exit("usage: yw-models set <role> <agent> <model> [effort] [surface] [--surface <chat|terminal>]")

    role, agent, model = pos[0], pos[1], pos[2]
    effort = "" if len(pos) < 4 or pos[3] == "-" else pos[3]
    catalog = yw_models.load_catalog()
    if role not in catalog["roles"]:
        sys.exit("unknown role: %s (expected one of: %s)" % (role, ", ".join(catalog["roles"])))
    effective = yw_models.load_effective()
    surface = surface_flag or (pos[4] if len(pos) == 5 else effective["roles"][role]["surface"])
    if surface not in yw_models.SURFACES:
        sys.exit("invalid surface: %s (expected one of: %s)" % (surface, ", ".join(yw_models.SURFACES)))

    try:
        state = yw_models.load_state()
        if effective["expired"]:
            state = {"preset": effective["preset"], "previous_preset": catalog["default_preset"]}
    except Exception:
        state = {"preset": effective["preset"], "previous_preset": catalog["default_preset"]}
    state.setdefault("preset", effective["preset"])
    overrides = dict(state.get("overrides") or {})
    try:
        overrides[role] = yw_models.validate_role(
            {"agent": agent, "model": model, "effort": effort, "surface": surface}, role)
    except ValueError as exc:
        sys.exit(str(exc))
    state["overrides"] = overrides
    yw_models.save_state(state)

    updated_eff = yw_models.resolve(catalog, state)
    print("Set %s -> %s (%s)." % (role, yw_models.format_short(overrides[role]), surface))
    if role == "automation" and apply_auto:
        return _report_automations(updated_eff, show_skipped=False)[0]
    if role == "bot":
        bots = None
        try:
            bots = _orca_json("bot", "list").get("bots") or []
        except Exception:
            pass
        print()
        for line in bot_settings_steps(updated_eff, bots):
            print(line)
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    handlers = {"show": cmd_show, "use": cmd_use, "set": cmd_set, "flags": cmd_flags}
    if argv[0] not in handlers:
        sys.exit("unknown command: %s\n%s" % (argv[0], __doc__.strip()))
    return handlers[argv[0]](argv[1:])


if __name__ == "__main__":
    sys.exit(main())
