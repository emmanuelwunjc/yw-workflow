#!/usr/bin/env python3
"""Unified bidirectional Claude Code <-> Antigravity CLI (agy) sync CLI.

Usage:
  python3 agy/sync.py [--check | --dry-run | --apply] \
    [--profile core-bot|dev-loop] [--preset NAME] [--skills CSV] \
    [--bot NAME] [--bot-home PATH] \
    [--scope global|bots|agents|repos|all] \
    [--resolve abort|prefer-cc|prefer-agy] \
    [--fast-forward-only] [--config PATH] [--json]

Exit codes:
  0  In sync (or all changes applied cleanly)
  1  Drift detected (--check or --dry-run)
  2  Conflict detected (refuses silent overwrite when --resolve abort)
  3  Validation error (malformed JSON, missing configured path, or --apply from a
     plugin cache copy or a linked worktree; zero writes)
  4  Applied, but the self-check failed (--apply of the global scope runs agy/probe.py
     after its writes; the written files stay). Conflicts give exit 2, also when the
     self-check does not pass
"""
import argparse
import json
import shlex
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from installed import clone_command, disposable_copy  # noqa: E402
import probe  # noqa: E402
from sync_global import (  # noqa: E402
    DEFAULT_CORE_BOT_SKILLS,
    PROFILES,
    _load_tools_models,
    apply_global_plan,
    plan_global,
)
from sync_optional import apply_local_config  # noqa: E402
from sync_scopes import apply_bots_plan, plan_agents, plan_bots, plan_repos  # noqa: E402
from sync_state import (  # noqa: E402
    REPO_ROOT,
    ValidationError,
    expand_path,
    load_json_strict,
    load_state,
    make_unit,
    save_state,
    validate_safe_name,
)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Bidirectional Claude Code <-> Antigravity CLI (agy) sync.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Read-only drift and conflict check (default).")
    mode.add_argument("--dry-run", action="store_true", help="Show planned changes without writing.")
    mode.add_argument("--apply", action="store_true", help="Apply safe changes and update sync-state.json.")
    parser.add_argument(
        "--profile",
        choices=PROFILES,
        default="dev-loop",
        help="Sync profile: core-bot or dev-loop (default: dev-loop).",
    )
    parser.add_argument(
        "--preset",
        default=None,
        help="Model preset name from tools/models.json (defaults to agy-3tier under core-bot).",
    )
    parser.add_argument(
        "--skills",
        default=None,
        help="Comma-separated starter skill names to link/register.",
    )
    parser.add_argument(
        "--bot",
        default=None,
        help="Target a specific Orca bot by name or id.",
    )
    parser.add_argument(
        "--bot-home",
        type=Path,
        default=None,
        help="Target a specific bot home directory non-destructively.",
    )
    parser.add_argument(
        "--scope",
        choices=("global", "bots", "agents", "repos", "all"),
        default="all",
        help="Scope to sync or audit (default: all).",
    )
    parser.add_argument(
        "--resolve",
        choices=("abort", "prefer-cc", "prefer-agy"),
        default="abort",
        help="Conflict resolution strategy (default: abort).",
    )
    parser.add_argument(
        "--fast-forward-only",
        action="store_true",
        help="With --apply, apply only safe 1-sided fast-forwards and skip conflicts (exit 2).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=HERE / "harness.json",
        help="Path to harness.json config.",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON summary.")
    return parser.parse_args(argv)


def _selected_scopes(scope):
    return ("global", "bots", "agents", "repos") if scope == "all" else (scope,)


def _format_human(report):
    lines = [
        f"mode={report['mode']} profile={report.get('profile', 'dev-loop')} "
        f"scope={report['scope']} exit={report['exit_code']}"
    ]
    for u in report["units"]:
        tag = u["status"].upper().ljust(8)
        direction = f" [{u['direction']}]" if u.get("direction") else ""
        lines.append(f"  {tag} {u['scope']}:{u['unit']}{direction} - {u['detail']}")
    if report["applied"]:
        lines.append("applied:")
        for item in report["applied"]:
            lines.append(f"  + {item}")
    if report.get("bot_steps"):
        lines.extend(["", *report["bot_steps"]])
    return "\n".join(lines)


def _parse_skills_csv(raw_csv, profile):
    if raw_csv is not None:
        return [validate_safe_name(s.strip(), kind="skill") for s in raw_csv.split(",")]
    if profile == "core-bot":
        return list(DEFAULT_CORE_BOT_SKILLS)
    return None


def run(argv=None):
    for stream in (sys.stdout, sys.stderr):  # the report holds names that this program read
        getattr(stream, "reconfigure", lambda **_: None)(encoding="utf-8", errors="backslashreplace")
    args = parse_args(argv)
    mode = "apply" if args.apply else ("dry-run" if args.dry_run else "check")
    resolve = "abort" if args.fast_forward_only else args.resolve

    try:
        selected_skills = _parse_skills_csv(args.skills, args.profile)
        config_path = args.config.expanduser()
        if not config_path.is_file():
            raise ValidationError(f"config file does not exist: {config_path}")
        conf = load_json_strict(config_path)
        copy_kind = disposable_copy(REPO_ROOT) if mode == "apply" else None
        if copy_kind:
            given = list(sys.argv[1:] if argv is None else argv)
            kept = [a for i, a in enumerate(given)
                    if not (a.startswith("--c") or (i and given[i - 1].startswith("--c") and "=" not in given[i - 1]))]
            config = config_path.resolve()  # printed resolved, so the command runs from any folder
            if kept != given and not config.is_relative_to(REPO_ROOT):  # never this copy's config
                kept += ["--config", str(config)]
            command = clone_command(expand_path(conf["plugin_dir"]), shlex.join(kept))
            raise ValidationError(
                f"--apply refused: this folder is {copy_kind}. "
                + (f"Run {command}." if command else "Instead, run it from your primary clone.")
            )
        local_config = None
        if config_path.resolve() == (HERE / "harness.json").resolve():  # a custom --config is used as it is
            conf, local_config = apply_local_config(conf)
        if args.preset is not None:
            ym_mod, _, _ = _load_tools_models()
            if ym_mod is None:
                raise ValidationError("tools/models.json unavailable for --preset")
            cat = ym_mod.load_catalog()
            if args.preset not in cat["presets"]:
                raise ValidationError(
                    f"unknown preset: {args.preset} (available: {', '.join(sorted(cat['presets']))})"
                )
        state_dir = expand_path((conf.get("paths") or {}).get("state") or "~/.gemini/yw-harness-state")
        state_path = state_dir / "sync-state.json"
        state = load_state(state_path)

        scopes = _selected_scopes(args.scope)
        plans = {}
        # Phase 1: validate and plan ALL requested scopes before writing a single byte.
        if "global" in scopes:
            plans["global"] = plan_global(
                conf,
                state,
                resolve=resolve,
                config_path=config_path,
                profile=args.profile,
                preset_name=args.preset,
                selected_skills=selected_skills,
            )
            if local_config:
                plans["global"]["units"].append(
                    make_unit("global", "local_config", "in_sync", f"rules.drop from {local_config}"))
        if "bots" in scopes:
            plans["bots"] = plan_bots(
                conf,
                state,
                resolve=resolve,
                global_plan=plans.get("global"),
                profile=args.profile,
                selected_skills=selected_skills,
                bot_name=args.bot,
                bot_home=args.bot_home,
            )
        if "agents" in scopes:
            bots_list = plans["bots"]["discovered"] if "bots" in plans else None
            effective_preset = args.preset if args.preset is not None else (
                "agy-3tier" if args.profile == "core-bot" else None
            )
            plans["agents"] = plan_agents(
                conf,
                state,
                bots_list=bots_list,
                profile=args.profile,
                preset_name=effective_preset,
            )
        if "repos" in scopes:
            if args.profile == "core-bot" and args.scope == "all":
                plans["repos"] = {
                    "scope": "repos",
                    "units": [make_unit("repos", "profile", "skipped", "repo bridging skipped under core-bot profile")],
                    "ops": [],
                    "state_updates": {},
                }
            else:
                plans["repos"] = plan_repos(conf, state, global_plan=plans.get("global"))
    except ValidationError as err:
        report = {
            "mode": mode,
            "profile": args.profile,
            "scope": args.scope,
            "exit_code": 3,
            "error": str(err),
            "units": [],
            "applied": [],
        }
        if args.as_json:
            print(json.dumps(report, indent=2))
        else:
            print(f"ERROR (validation): {err}", file=sys.stderr)
        return 3

    all_units = []
    for s in scopes:
        all_units.extend(plans[s]["units"])

    has_conflict = any(u["status"] == "conflict" for u in all_units)
    has_drift = any(u["status"] == "drift" for u in all_units)
    applied = []
    check_failed = None

    # Phase 2: apply validated operations.
    # Under --resolve abort (without --fast-forward-only), any conflict aborts
    # before writing any file or updating sync-state.json.
    if mode == "apply" and (not has_conflict or args.fast_forward_only):
        if "global" in plans:
            applied.extend(apply_global_plan(plans["global"], state, conf))
        if "bots" in plans:
            applied.extend(apply_bots_plan(plans["bots"], state))
        for s in ("agents", "repos"):
            if s in plans:
                for ukey, val in plans[s]["state_updates"].items():
                    state.setdefault("units", {})[ukey] = val
        save_state(state_path, state)
        # Mark applied drift units cleanly for reporting.
        for u in all_units:
            if u["status"] == "drift" and u["scope"] in ("global", "bots"):
                u["status"] = "applied"
        if "global" in plans:  # last, so that a stop here loses nothing
            check_failed = probe.failure(expand_path(conf["plugin_dir"]))

    if check_failed:
        print(f"applied, but the self-check failed: {check_failed}", file=sys.stderr)
    if has_conflict:
        exit_code = 2
    elif check_failed:
        exit_code = 4
    elif mode != "apply" and has_drift:
        exit_code = 1
    else:
        exit_code = 0

    bot_steps = (plans.get("global") or {}).get("bot_steps") or []
    report = {
        "mode": mode,
        "profile": args.profile,
        "scope": args.scope,
        "resolve": resolve,
        "exit_code": exit_code,
        "units": all_units,
        "applied": applied,
    }
    if check_failed:
        report["self_check"] = check_failed
    if bot_steps:
        report["bot_steps"] = bot_steps
    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        print(_format_human(report))
    return exit_code


if __name__ == "__main__":
    sys.exit(run())
