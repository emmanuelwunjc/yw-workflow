#!/usr/bin/env python3
"""CLI for yw-models: show, use, set, tier, reset, flags, and failover.

Usage:
  yw-models show [--json]
  yw-models use <preset> [--until YYYY-MM-DD] [--no-automations] [--dry-run]
  yw-models set <role> <agent> <model> [effort] [surface] [--surface <chat|terminal>] [--no-automations] [--dry-run]
  yw-models tier <role> <effort|-> [--no-automations] [--dry-run]
  yw-models reset [role] [--no-automations] [--dry-run]
  yw-models flags <role> [--project <name>] [--seed <str>] [--pick <agent>] [--pr <n>] [--ticket <n>] [--repo <owner/repo>] [--no-proof] [--json]
  yw-models failover <role|all> [--quota anthropic|third-party] [--no-automations] [--dry-run]
  yw-models trial start <name> [--project <name>] [--count <n>] [--role <role>] [--after <agent> <model> [effort] [surface]] [--dry-run]
  yw-models trial set-after <agent> <model> [effort] [surface] [--dry-run]
  yw-models trial stop [--dry-run]
  yw-models trial status [--json]
"""
import datetime
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_rounds
import yw_models
import yw_models_sync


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


def apply_automations(effective, dry_run=False):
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
        pinned = yw_models.pinned_automation_spec(effective, item.get("name") or "")
        if pinned is not None:
            skipped.append("%s (%s): pinned to %s"
                           % (name, bot_name or "bot", yw_models.format_short(pinned)))
            continue
        runs_in = bot.get("runsIn") or ""
        if runs_in != "new":
            skipped.append("%s (%s, runsIn=%s): follows bot chat settings"
                           % (name, bot_name or "bot", runs_in or "chat"))
            continue
        if yw_models.automation_uses_bot_default(effective, bot_name):
            # Orca refuses `--agent bot` with "The bot this automation runs as is gone." when agentSetup is already absent.
            if not bot.get("agentSetup"):
                skipped.append("%s (%s): already follows bot default"
                               % (name, bot_name or "bot"))
                continue
            cmd = ["orca", "automations", "edit", ident, "--agent", "bot"]
            label = "bot default"
        else:
            spec = yw_models.automation_spec(effective, bot_name)
            cmd = ["orca", "automations", "edit", ident,
                   "--agent", spec["agent"], "--model", spec["model"]]
            if spec["effort"]:
                cmd += ["--effort", spec["effort"]]
            label = yw_models.format_short(spec)
        if dry_run:
            updated.append("%s (%s) -> %s" % (name, bot_name or "bot", label))
            continue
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


def _report_automations(effective, show_skipped=True, dry_run=False):
    updated, skipped, errors, bots = apply_automations(effective, dry_run=dry_run)
    prefix = "[dry-run] Automations that would update: %d" if dry_run else "Automations updated: %d"
    print(prefix % len(updated))
    for line in updated:
        print("  + " + line)
    if skipped:
        print("Automations unchanged: %d" % len(skipped))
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


def _report_cli_sync(effective, dry_run=False):
    res = yw_models_sync.sync_cli_settings(effective, dry_run=dry_run)
    msg, is_error = yw_models_sync.format_sync_result(res)
    if is_error:
        print("Warning: " + msg, file=sys.stderr)
        return 1
    print(msg)
    return 0


def bot_settings_steps(effective, bots=None):
    lines = [
        "Orca bot settings (manual UI step; `orca bot` has no edit CLI):",
        "  Open Orca -> Bots -> <bot> -> Settings -> Agent / Model / Effort:",
    ]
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


def _print_bot_steps(effective, bots=None):
    if bots is None:
        try:
            bots = _orca_json("bot", "list").get("bots") or []
        except Exception:
            pass
    print()
    for line in bot_settings_steps(effective, bots):
        print(line)


def _load_mutable_state(catalog, effective):
    try:
        state = yw_models.load_state()
        if effective["expired"]:
            state = {"preset": effective["preset"], "previous_preset": catalog["default_preset"]}
    except Exception:
        state = {"preset": effective["preset"], "previous_preset": catalog["default_preset"]}
    state.setdefault("preset", effective["preset"])
    return state


def _print_table(effective):
    header = "Active preset: %s" % effective["preset"]
    if effective["expired"]:
        header += (" (preset %s ended on %s; run `yw-models use %s` to update CLI defaults, automations and bot settings)"
                   % (effective["configured_preset"], effective["until"], effective["preset"]))
    elif effective["until"]:
        header += " (until %s, then %s)" % (effective["until"], effective["previous_preset"])
    print(header)
    print()
    headers = ("ROLE", "AGENT", "MODEL", "EFFORT", "SURFACE", "QUOTA")
    rows = [
        (
            name,
            role["agent"],
            role["model"],
            role["effort"] or "-",
            role["surface"],
            yw_models.role_quota(role, effective),
        )
        for name in effective["role_order"]
        for role in (effective["roles"][name],)
    ]
    widths = [max(len(headers[i]), *(len(r[i]) for r in rows)) + 2 for i in range(5)]
    fmt = " ".join("%%-%ds" % (w - 1) for w in widths) + " %s%s"
    print(fmt % (*headers, ""))
    for row in rows:
        mark = " *" if row[0] in effective["overrides"] else ""
        print(fmt % (*row, mark))
    if effective["bots"] and "bot" not in effective["overrides"]:
        print("\nBot exceptions:")
        for name, spec in effective["bots"].items():
            print("  %s: %s (%s)" % (name, yw_models.format_short(spec), spec["surface"]))
    active_pools = {
        name: entries
        for name, entries in (effective.get("role_pools") or {}).items()
        if name not in effective["overrides"]
    }
    if active_pools:
        print("\nRole pools:")
        for name, entries in active_pools.items():
            for entry in entries:
                print("  %s: %s (%s, weight %d, quota %s)" % (
                    name,
                    yw_models.format_short(entry),
                    entry["surface"],
                    entry["weight"],
                    yw_models.role_quota(entry, effective),
                ))
    if effective.get("trial"):
        tr = effective["trial"]
        tr_name = tr.get("name") or "custom"
        tr_state = "complete" if tr["position"] >= tr["count"] else (
            "paused (override)" if tr["role"] in effective["overrides"] else "active"
        )
        print("\nTrial: %s (project %s, role %s, %d/%d, %s)" % (
            tr_name, tr["project"], tr["role"], tr["position"], tr["count"], tr_state))
        for idx, slot in enumerate(tr["roles"], 1):
            print("  slot %d: %s (%s, quota %s)" % (
                idx, yw_models.format_short(slot), slot["surface"], yw_models.role_quota(slot, effective)))
        if tr.get("after"):
            after = tr["after"]
            print("  after: %s (%s, quota %s)" % (
                yw_models.format_short(after), after["surface"], yw_models.role_quota(after, effective)))
    if effective["subagent_types"]:
        print("\nSubagent type overrides:")
        for name in effective["subagent_types"]:
            print("  %s: %s" % (name, yw_models.format_short(yw_models.subagent_spec(effective, name))))
    print("\nPresets:")
    preset_w = max(10, *(len(n) for n in effective["presets"]))
    for name, desc in effective["presets"].items():
        marker = "*" if name == effective["preset"] else " "
        print("  %s %-*s %s" % (marker, preset_w, name, desc))


def cmd_show(args):
    if args not in ([], ["--json"]):
        sys.exit("usage: yw-models show [--json]")
    effective = yw_models.load_effective()
    if args == ["--json"]:
        payload = dict(effective)
        payload["roles"] = {
            name: dict(spec, quota=yw_models.role_quota(spec, effective))
            for name, spec in effective["roles"].items()
        }
        payload["role_pools"] = {
            name: [dict(entry, quota=yw_models.role_quota(entry, effective)) for entry in entries]
            for name, entries in (effective.get("role_pools") or {}).items()
        }
        print(json.dumps(payload, indent=2))
    else:
        _print_table(effective)
    return 0


def _parse_pos_int(raw, flag_name):
    try:
        val = int(raw)
    except ValueError:
        sys.exit("yw-models flags: %s needs a positive integer, got %r" % (flag_name, raw))
    if val <= 0:
        sys.exit("yw-models flags: %s needs a positive integer, got %r" % (flag_name, raw))
    return val


def _infer_github_repo():
    try:
        out = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=5,
        )
    except Exception:
        return None
    if out.returncode != 0:
        return None
    m = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?/?$", out.stdout.strip())
    return m.group(1) if m else None


def cmd_flags(args):
    project, seed, pick, pr, ticket, repo = None, None, None, None, None, None
    record_proof, as_json, pos, i = True, False, [], 0
    while i < len(args):
        arg = args[i]
        if arg in ("--project", "--seed", "--pick", "--pr", "--ticket", "--repo"):
            if i + 1 >= len(args):
                sys.exit("yw-models flags: %s needs a value" % arg)
            val = args[i + 1]
            if arg == "--project":
                project = val
            elif arg == "--seed":
                seed = val
            elif arg == "--pick":
                pick = val
            elif arg == "--pr":
                pr = _parse_pos_int(val, "--pr")
            elif arg == "--ticket":
                ticket = _parse_pos_int(val, "--ticket")
            else:
                repo = val
            i += 2
        elif arg.startswith(("--project=", "--seed=", "--pick=", "--pr=", "--ticket=", "--repo=")):
            key, val = arg.split("=", 1)
            if key == "--project":
                project = val
            elif key == "--seed":
                seed = val
            elif key == "--pick":
                pick = val
            elif key == "--pr":
                pr = _parse_pos_int(val, "--pr")
            elif key == "--ticket":
                ticket = _parse_pos_int(val, "--ticket")
            else:
                repo = val
            i += 1
        elif arg == "--no-proof":
            record_proof, i = False, i + 1
        elif arg == "--json":
            as_json, i = True, i + 1
        elif arg.startswith("-"):
            sys.exit("unknown flag: %s" % arg)
        else:
            pos.append(arg)
            i += 1
    if len(pos) != 1:
        sys.exit("usage: yw-models flags <role> [--project <name>] [--seed <str>] [--pick <agent>] [--pr <n>] [--ticket <n>] [--repo <owner/repo>] [--no-proof] [--json]")
    role = pos[0]
    rounds = None
    resolved_pr = pr
    if role == "worker" and (pr is not None or ticket is not None):
        target_repo = repo or _infer_github_repo()
        if not target_repo or "/" not in target_repo:
            sys.exit("yw-models flags: --pr/--ticket requires --repo <owner/repo>")
        try:
            info = review_rounds.resolve_round_count(target_repo, pr=pr, ticket=ticket)
        except review_rounds.RoundLookupError as exc:
            sys.exit(str(exc))
        rounds = info["rounds"]
        resolved_pr = info["pr"]
        repo = target_repo
    try:
        picked = yw_models.pick_flags_spec(
            role,
            project=project,
            seed=seed,
            agent=pick,
            rounds=rounds,
            repo=repo,
            pr=resolved_pr,
            ticket=ticket,
            record_proof=record_proof,
        )
    except ValueError as exc:
        sys.exit(str(exc))
    flags = yw_models.role_flags(picked["spec"])
    if as_json:
        print(json.dumps({"flags": flags, **picked}))
    else:
        for token in flags:
            print(token)
    return 0


def cmd_clear_proof(args):
    if len(args) != 1 or not args[0]:
        sys.exit("usage: yw-models clear-proof <proof-id>")
    yw_models.remove_escalation_proof(args[0])
    return 0


def cmd_use(args):
    preset, until, apply_auto, dry_run, i = None, None, True, False, 0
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
        elif arg == "--dry-run":
            dry_run, i = True, i + 1
        elif arg.startswith("-"):
            sys.exit("unknown flag: %s" % arg)
        elif preset is None:
            preset, i = arg, i + 1
        else:
            sys.exit("usage: yw-models use <preset> [--until YYYY-MM-DD] [--no-automations] [--dry-run]")
    if not preset:
        sys.exit("usage: yw-models use <preset> [--until YYYY-MM-DD] [--no-automations] [--dry-run]")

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

    with yw_models.state_lock():
        old_eff = yw_models.load_effective()
        previous = old_eff["preset"]
        try:
            saved_state = yw_models.load_state()
        except Exception:
            saved_state = {}
        if previous == preset:
            saved = saved_state.get("previous_preset") if isinstance(saved_state, dict) else None
            previous = saved if saved in catalog["presets"] and saved != preset else catalog["default_preset"]

        new_state = {"preset": preset, "previous_preset": previous}
        if until is not None:
            new_state["until"] = until
        if old_eff["overrides"] and isinstance(saved_state, dict) and isinstance(saved_state.get("overrides"), dict):
            new_state["overrides"] = dict(saved_state["overrides"])
        if isinstance(saved_state, dict) and isinstance(saved_state.get("trial"), dict):
            new_state["trial"] = dict(saved_state["trial"])
        effective = yw_models.resolve(catalog, new_state)
        suffix = " (until %s, fallback %s)" % (until, previous) if until else ""
        if dry_run:
            print("[dry-run] Would switch to preset %s%s." % (preset, suffix))
        else:
            yw_models.save_state(new_state)
            print("Switched to preset %s%s." % (preset, suffix))
    if not dry_run:
        yw_models.clear_escalation_proofs()

    cli_rc = _report_cli_sync(effective, dry_run=dry_run)
    auto_rc, bots = _report_automations(effective, dry_run=dry_run) if apply_auto else (0, None)
    print()
    for line in bot_settings_steps(effective, bots):
        print(line)
    if until:
        print("\nNote: on %s, scripts and the hook fall back to %s. Run `yw-models use %s` then to update CLI defaults, automations and bot settings."
              % (until, previous, previous))
    return 1 if (cli_rc or auto_rc) else 0


def _apply_role_side_effects(role, effective, apply_auto=True, dry_run=False):
    rc = 0
    if role == "cli":
        rc = max(rc, _report_cli_sync(effective, dry_run=dry_run))
    if role == "automation" and apply_auto:
        rc = max(rc, _report_automations(effective, show_skipped=False, dry_run=dry_run)[0])
    if role == "bot":
        _print_bot_steps(effective)
    return rc


def _build_role_spec(spec_args, role, default_surface, allowed_efforts, surface_flag=None):
    """Build and validate a 4-field role spec from [agent, model, effort?, surface?]."""
    agent, model = spec_args[0], spec_args[1]
    effort = "" if len(spec_args) < 3 or spec_args[2] == "-" else spec_args[2]
    surface = surface_flag or (spec_args[3] if len(spec_args) == 4 else default_surface)
    if surface not in yw_models.SURFACES:
        sys.exit("invalid surface: %s (expected one of: %s)" % (surface, ", ".join(yw_models.SURFACES)))
    try:
        return yw_models.validate_role(
            {"agent": agent, "model": model, "effort": effort, "surface": surface},
            role,
            allowed_efforts=allowed_efforts,
        )
    except ValueError as exc:
        sys.exit(str(exc))


def cmd_set(args):
    surface_flag, apply_auto, dry_run, pos, i = None, True, False, [], 0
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
        elif arg == "--dry-run":
            dry_run, i = True, i + 1
        elif arg != "-" and arg.startswith("-"):
            sys.exit("unknown flag: %s" % arg)
        else:
            pos.append(arg)
            i += 1
    if len(pos) < 3 or len(pos) > 5:
        sys.exit("usage: yw-models set <role> <agent> <model> [effort] [surface] [--surface <chat|terminal>] [--no-automations] [--dry-run]")

    role = pos[0]
    catalog = yw_models.load_catalog()
    if role not in catalog["roles"]:
        sys.exit("unknown role: %s (expected one of: %s)" % (role, ", ".join(catalog["roles"])))
    with yw_models.state_lock():
        effective = yw_models.load_effective()
        allowed_efforts = catalog.get("efforts") or None
        state = _load_mutable_state(catalog, effective)
        overrides = dict(state.get("overrides") or {})
        overrides[role] = _build_role_spec(
            pos[1:], role, effective["roles"][role]["surface"], allowed_efforts, surface_flag=surface_flag
        )
        state["overrides"] = overrides
        yw_models.clear_pool_override(state, role)
        updated_eff = yw_models.resolve(catalog, state)
        surface = overrides[role]["surface"]
        if dry_run:
            print("[dry-run] Would set %s -> %s (%s)." % (role, yw_models.format_short(overrides[role]), surface))
        else:
            yw_models.save_state(state)
            print("Set %s -> %s (%s)." % (role, yw_models.format_short(overrides[role]), surface))
    if not dry_run:
        yw_models.clear_escalation_proofs()
    return _apply_role_side_effects(role, updated_eff, apply_auto=apply_auto, dry_run=dry_run)


def cmd_failover(args):
    quota, apply_auto, dry_run, pos, i = None, True, False, [], 0
    while i < len(args):
        arg = args[i]
        if arg == "--quota":
            if i + 1 >= len(args):
                sys.exit("yw-models failover: --quota needs anthropic or third-party")
            quota, i = args[i + 1], i + 2
        elif arg.startswith("--quota="):
            quota, i = arg.split("=", 1)[1], i + 1
        elif arg == "--no-automations":
            apply_auto, i = False, i + 1
        elif arg == "--dry-run":
            dry_run, i = True, i + 1
        elif arg.startswith("-"):
            sys.exit("unknown flag: %s" % arg)
        else:
            pos.append(arg)
            i += 1
    if len(pos) != 1:
        sys.exit("usage: yw-models failover <role|all> [--quota anthropic|third-party] [--no-automations] [--dry-run]")
    if quota not in (None, "anthropic", "third-party"):
        sys.exit("invalid --quota: %s (expected anthropic or third-party)" % quota)
    with yw_models.state_lock():
        effective = yw_models.load_effective()
        role, catalog = pos[0], yw_models.load_catalog()
        if role != "all" and role not in catalog["roles"]:
            sys.exit("unknown role: %s (expected one of: %s)" % (role, ", ".join(catalog["roles"])))
        state = _load_mutable_state(catalog, effective)
        if role == "all":
            changed = yw_models.apply_failover_all(catalog, state, quota=quota)
            if not changed:
                print("Failover all: nothing to change.")
                return 0
            if not dry_run:
                yw_models.save_state(state)
            prefix = "[dry-run] Would run " if dry_run else ""
            for rname, spec in changed.items():
                print("%sFailover %s -> %s." % (prefix, rname, yw_models.format_short(spec)))
            updated_eff = yw_models.resolve(catalog, state)
        else:
            spec = yw_models.apply_failover(catalog, state, role, quota=quota)
            if spec is None:
                if yw_models.clear_pool_override(state, role) and not dry_run:
                    yw_models.save_state(state)
                print("Failover %s: already on %s, nothing to change." % (role, effective["roles"][role]["agent"]))
                return 0
            if not dry_run:
                yw_models.save_state(state)
            print("%sFailover %s -> %s." % ("[dry-run] Would run " if dry_run else "", role, yw_models.format_short(spec)))
            updated_eff = yw_models.resolve(catalog, state)
    if not dry_run:
        yw_models.clear_escalation_proofs()
    if role == "all":
        cli_rc = _report_cli_sync(updated_eff, dry_run=dry_run)
        auto_rc, bots = _report_automations(updated_eff, dry_run=dry_run) if apply_auto else (0, None)
        _print_bot_steps(updated_eff, bots if apply_auto else [])
        return 1 if (cli_rc or auto_rc) else 0
    return _apply_role_side_effects(role, updated_eff, apply_auto=apply_auto, dry_run=dry_run)


def cmd_tier(args):
    apply_auto, dry_run, pos, i = True, False, [], 0
    while i < len(args):
        arg = args[i]
        if arg == "--no-automations":
            apply_auto, i = False, i + 1
        elif arg == "--dry-run":
            dry_run, i = True, i + 1
        elif arg != "-" and arg.startswith("-"):
            sys.exit("unknown flag: %s" % arg)
        else:
            pos.append(arg)
            i += 1
    if len(pos) != 2:
        sys.exit("usage: yw-models tier <role> <effort|-> [--no-automations] [--dry-run]")

    role, raw_effort = pos[0], pos[1]
    effort = "" if raw_effort == "-" else raw_effort
    catalog = yw_models.load_catalog()
    if role not in catalog["roles"]:
        sys.exit("unknown role: %s (expected one of: %s)" % (role, ", ".join(catalog["roles"])))
    allowed_efforts = catalog.get("efforts") or None
    try:
        yw_models.validate_effort(effort, allowed_efforts)
    except ValueError as exc:
        sys.exit(str(exc))

    with yw_models.state_lock():
        effective = yw_models.load_effective()
        state = _load_mutable_state(catalog, effective)
        overrides = dict(state.get("overrides") or {})
        spec = dict(effective["roles"][role])
        spec["effort"] = effort
        overrides[role] = yw_models.validate_role(spec, role, allowed_efforts=allowed_efforts)
        state["overrides"] = overrides
        yw_models.clear_pool_override(state, role)
        updated_eff = yw_models.resolve(catalog, state)
        label = effort or "default"
        if dry_run:
            print("[dry-run] Would set %s effort -> %s (%s, %s)." % (
                role, label, yw_models.format_short(overrides[role]), spec["surface"]))
        else:
            yw_models.save_state(state)
            print("Set %s effort -> %s (%s, %s)." % (
                role, label, yw_models.format_short(overrides[role]), spec["surface"]))
    if not dry_run:
        yw_models.clear_escalation_proofs()
    return _apply_role_side_effects(role, updated_eff, apply_auto=apply_auto, dry_run=dry_run)


def cmd_reset(args):
    apply_auto, dry_run, pos, i = True, False, [], 0
    while i < len(args):
        arg = args[i]
        if arg == "--no-automations":
            apply_auto, i = False, i + 1
        elif arg == "--dry-run":
            dry_run, i = True, i + 1
        elif arg.startswith("-"):
            sys.exit("unknown flag: %s" % arg)
        else:
            pos.append(arg)
            i += 1
    if len(pos) > 1:
        sys.exit("usage: yw-models reset [role] [--no-automations] [--dry-run]")

    catalog = yw_models.load_catalog()
    role = pos[0] if pos else None
    if role is not None and role not in catalog["roles"]:
        sys.exit("unknown role: %s (expected one of: %s)" % (role, ", ".join(catalog["roles"])))

    with yw_models.state_lock():
        effective = yw_models.load_effective()
        state = _load_mutable_state(catalog, effective)
        overrides = dict(state.get("overrides") or {})

        if role is not None:
            had_override = role in overrides
            had_pool = yw_models.clear_pool_override(state, role)
            had_change = had_override or had_pool
            overrides.pop(role, None)
            if overrides:
                state["overrides"] = overrides
            else:
                state.pop("overrides", None)
            updated_eff = yw_models.resolve(catalog, state)
            spec = updated_eff["roles"][role]
            if dry_run:
                if had_change:
                    print("[dry-run] Would reset %s -> %s (%s) from preset %s." % (
                        role, yw_models.format_short(spec), spec["surface"], updated_eff["preset"]))
                else:
                    print("[dry-run] Role %s already matches preset %s." % (role, updated_eff["preset"]))
            else:
                if had_change or effective["expired"]:
                    yw_models.save_state(state)
                if had_change:
                    print("Reset %s -> %s (%s) from preset %s." % (
                        role, yw_models.format_short(spec), spec["surface"], updated_eff["preset"]))
                else:
                    print("Role %s already matches preset %s." % (role, updated_eff["preset"]))
        else:
            cleared = sorted(overrides)
            had_pools = yw_models.clear_pool_override(state)
            state.pop("overrides", None)
            updated_eff = yw_models.resolve(catalog, state)
            if dry_run:
                if cleared:
                    print("[dry-run] Would reset overrides (%s) to preset %s." % (
                        ", ".join(cleared), updated_eff["preset"]))
                elif had_pools:
                    print("[dry-run] Would reset role_pools to preset %s." % updated_eff["preset"])
                else:
                    print("[dry-run] No overrides to reset (active preset: %s)." % updated_eff["preset"])
            else:
                if cleared or had_pools or effective["expired"]:
                    yw_models.save_state(state)
                if cleared:
                    print("Reset overrides (%s) to preset %s." % (", ".join(cleared), updated_eff["preset"]))
                elif had_pools:
                    print("Reset role_pools to preset %s." % updated_eff["preset"])
                else:
                    print("No overrides to reset (active preset: %s)." % updated_eff["preset"])
    if not dry_run:
        yw_models.clear_escalation_proofs()
    if role is not None:
        return _apply_role_side_effects(role, updated_eff, apply_auto=apply_auto, dry_run=dry_run)

    cli_rc = _report_cli_sync(updated_eff, dry_run=dry_run)
    auto_rc, bots = _report_automations(updated_eff, dry_run=dry_run) if apply_auto else (0, None)
    if "bot" in cleared:
        _print_bot_steps(updated_eff, bots)
    return 1 if (cli_rc or auto_rc) else 0


def _trial_start(args):
    project, count, role, after_args, dry_run, pos, i = None, None, None, None, False, [], 0
    while i < len(args):
        arg = args[i]
        if arg in ("--project", "--count", "--role"):
            if i + 1 >= len(args):
                sys.exit("yw-models trial start: %s needs a value" % arg)
            val = args[i + 1]
            if arg == "--project":
                project = val
            elif arg == "--count":
                count = val
            else:
                role = val
            i += 2
        elif arg.startswith(("--project=", "--count=", "--role=")):
            key, val = arg.split("=", 1)
            if key == "--project":
                project = val
            elif key == "--count":
                count = val
            else:
                role = val
            i += 1
        elif arg == "--after":
            if after_args is not None:
                sys.exit("yw-models trial start: --after given more than once")
            after_args = []
            i += 1
            while i < len(args) and len(after_args) < 4:
                nxt = args[i]
                if nxt != "-" and nxt.startswith("-"):
                    break
                after_args.append(nxt)
                i += 1
            if len(after_args) < 2:
                sys.exit("yw-models trial start: --after needs <agent> <model> [effort] [surface]")
        elif arg == "--dry-run":
            dry_run, i = True, i + 1
        elif arg.startswith("-"):
            sys.exit("unknown flag: %s" % arg)
        else:
            pos.append(arg)
            i += 1
    if len(pos) != 1:
        sys.exit("usage: yw-models trial start <name> [--project <name>] [--count <n>] [--role <role>] [--after <agent> <model> [effort] [surface]] [--dry-run]")
    name = pos[0]
    catalog = yw_models.load_catalog()
    trials = catalog.get("trials") or {}
    if name not in trials:
        avail = ", ".join(sorted(trials)) or "(none)"
        sys.exit("unknown trial: %s (available: %s)" % (name, avail))
    entry = dict(trials[name], name=name, position=0)
    if project is not None:
        entry["project"] = project
    if role is not None:
        entry["role"] = role
    if count is not None:
        try:
            entry["count"] = int(count)
        except ValueError:
            sys.exit("invalid --count: %r" % (count,))
    allowed_efforts = catalog.get("efforts") or None
    try:
        validated = yw_models.yw_models_pool.validate_trial(
            entry, set(catalog["roles"]), yw_models.validate_role, allowed_efforts
        )
    except ValueError as exc:
        sys.exit(str(exc))
    kept_failover = False
    removed_override = None
    with yw_models.state_lock():
        effective = yw_models.load_effective()
        state = _load_mutable_state(catalog, effective)
        role_key = validated["role"]
        if after_args is not None:
            default_surface = catalog["presets"][effective["preset"]]["roles"][role_key]["surface"]
            after_spec = _build_role_spec(after_args, role_key, default_surface, allowed_efforts)
            validated = dict(validated, after=after_spec)
        overrides = dict(state.get("overrides") or {})
        if role_key in overrides:
            if yw_models.yw_models_pool.is_failover_override(catalog, effective, role_key):
                kept_failover = True
            else:
                removed_override = overrides.pop(role_key)
                if overrides:
                    state["overrides"] = overrides
                else:
                    state.pop("overrides", None)
        yw_models.clear_pool_override(state, role_key)
        state["trial"] = validated
        if not dry_run:
            yw_models.save_state(state)
    slots_txt = " -> ".join(yw_models.format_short(s) for s in validated["roles"])
    prefix = "[dry-run] Would start" if dry_run else "Started"
    after_txt = (
        "; after -> %s (%s)" % (yw_models.format_short(validated["after"]), validated["after"]["surface"])
        if validated.get("after") else ""
    )
    print("%s trial %s for %s (%s, 0/%d): %s%s." % (
        prefix, name, validated["project"], validated["role"], validated["count"], slots_txt, after_txt))
    if kept_failover:
        print("Note: active failover override on %s remains in place; trial waits until `yw-models reset %s`." % (
            validated["role"], validated["role"]))
    elif removed_override is not None:
        print("Note: cleared prior %s override (%s)." % (
            validated["role"], yw_models.format_short(effective["roles"][validated["role"]])))
    return 0


def _trial_set_after(args):
    surface_flag, dry_run, pos, i = None, False, [], 0
    while i < len(args):
        arg = args[i]
        if arg == "--surface":
            if i + 1 >= len(args):
                sys.exit("yw-models trial set-after: --surface needs chat or terminal")
            surface_flag, i = args[i + 1], i + 2
        elif arg.startswith("--surface="):
            surface_flag, i = arg.split("=", 1)[1], i + 1
        elif arg == "--dry-run":
            dry_run, i = True, i + 1
        elif arg != "-" and arg.startswith("-"):
            sys.exit("unknown flag: %s" % arg)
        else:
            pos.append(arg)
            i += 1
    if len(pos) < 2 or len(pos) > 4:
        sys.exit("usage: yw-models trial set-after <agent> <model> [effort] [surface] [--dry-run]")
    catalog = yw_models.load_catalog()
    allowed_efforts = catalog.get("efforts") or None
    with yw_models.state_lock():
        effective = yw_models.load_effective()
        state = _load_mutable_state(catalog, effective)
        raw_trial = state.get("trial")
        if not isinstance(raw_trial, dict):
            sys.exit("No active trial.")
        try:
            validated_trial = yw_models.yw_models_pool.validate_trial(
                raw_trial, set(catalog["roles"]), yw_models.validate_role, allowed_efforts
            )
        except ValueError as exc:
            sys.exit(str(exc))
        if validated_trial["position"] >= validated_trial["count"]:
            tr_name = validated_trial.get("name") or "custom"
            sys.exit("Trial %s is already complete (%d/%d)." % (
                tr_name, validated_trial["position"], validated_trial["count"]))
        role_key = validated_trial["role"]
        default_surface = catalog["presets"][effective["preset"]]["roles"][role_key]["surface"]
        after_spec = _build_role_spec(pos, role_key, default_surface, allowed_efforts, surface_flag=surface_flag)
        state["trial"] = dict(validated_trial, after=after_spec)
        if not dry_run:
            yw_models.save_state(state)
    tr_name = validated_trial.get("name") or "custom"
    prefix = "[dry-run] Would set after for" if dry_run else "Set after for"
    print("%s trial %s (%s, %d/%d) -> %s (%s)." % (
        prefix, tr_name, role_key, validated_trial["position"], validated_trial["count"],
        yw_models.format_short(after_spec), after_spec["surface"]))
    return 0


def _trial_stop(args):
    dry_run = False
    for arg in args:
        if arg == "--dry-run":
            dry_run = True
        else:
            sys.exit("usage: yw-models trial stop [--dry-run]")
    with yw_models.state_lock():
        catalog = yw_models.load_catalog()
        effective = yw_models.load_effective()
        state = _load_mutable_state(catalog, effective)
        if "trial" not in state:
            print("No active trial.")
            return 0
        stopped = state.pop("trial")
        if not dry_run:
            yw_models.save_state(state)
    name = stopped.get("name") or "custom"
    pos = stopped.get("position", 0)
    cnt = stopped.get("count", 0)
    proj = stopped.get("project", "-")
    prefix = "[dry-run] Would stop" if dry_run else "Stopped"
    print("%s trial %s (%d/%d on %s)." % (prefix, name, pos, cnt, proj))
    return 0


def _trial_status(args):
    if args not in ([], ["--json"]):
        sys.exit("usage: yw-models trial status [--json]")
    effective = yw_models.load_effective()
    trial = effective.get("trial")
    if args == ["--json"]:
        print(json.dumps(trial, indent=2))
        return 0
    if not trial:
        print("No active trial.")
        return 0
    name = trial.get("name") or "custom"
    status = "complete" if trial["position"] >= trial["count"] else (
        "paused (override)" if trial["role"] in effective["overrides"] else "active"
    )
    print("Trial %s: project=%s role=%s progress=%d/%d status=%s" % (
        name, trial["project"], trial["role"], trial["position"], trial["count"], status))
    for idx, slot in enumerate(trial["roles"], 1):
        print("  slot %d: %s (%s)" % (idx, yw_models.format_short(slot), slot["surface"]))
    if trial.get("after"):
        after = trial["after"]
        print("  after: %s (%s)" % (yw_models.format_short(after), after["surface"]))
    return 0


def cmd_trial(args):
    if not args:
        sys.exit("usage: yw-models trial <start|set-after|stop|status> ...")
    sub = args[0]
    if sub == "start":
        return _trial_start(args[1:])
    if sub == "set-after":
        return _trial_set_after(args[1:])
    if sub == "stop":
        return _trial_stop(args[1:])
    if sub == "status":
        return _trial_status(args[1:])
    sys.exit("usage: yw-models trial <start|set-after|stop|status> ...")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    handlers = {
        "show": cmd_show,
        "use": cmd_use,
        "set": cmd_set,
        "tier": cmd_tier,
        "reset": cmd_reset,
        "flags": cmd_flags,
        "clear-proof": cmd_clear_proof,
        "failover": cmd_failover,
        "trial": cmd_trial,
    }
    if argv[0] not in handlers:
        sys.exit("unknown command: %s\n%s" % (argv[0], __doc__.strip()))
    return handlers[argv[0]](argv[1:])


if __name__ == "__main__":
    sys.exit(main())
