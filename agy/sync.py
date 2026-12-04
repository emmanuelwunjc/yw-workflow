#!/usr/bin/env python3
"""Unified bidirectional Claude Code <-> Antigravity CLI (agy) sync CLI.

Usage:
  python3 agy/sync.py [--check | --dry-run | --apply] \
    [--scope global|bots|agents|repos|all] \
    [--resolve abort|prefer-cc|prefer-agy] \
    [--fast-forward-only] [--config PATH] [--json]

Exit codes:
  0  In sync (or all changes applied cleanly)
  1  Drift detected (--check or --dry-run)
  2  Conflict detected (refuses silent overwrite when --resolve abort)
  3  Validation error (malformed JSON or missing configured path; zero writes)
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from sync_global import apply_global_plan, plan_global  # noqa: E402
from sync_scopes import apply_bots_plan, plan_agents, plan_bots, plan_repos  # noqa: E402
from sync_state import (  # noqa: E402
    ValidationError,
    expand_path,
    load_json_strict,
    load_state,
    save_state,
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
    lines = [f"mode={report['mode']} scope={report['scope']} exit={report['exit_code']}"]
    for u in report["units"]:
        tag = u["status"].upper().ljust(8)
        direction = f" [{u['direction']}]" if u.get("direction") else ""
        lines.append(f"  {tag} {u['scope']}:{u['unit']}{direction} - {u['detail']}")
    if report["applied"]:
        lines.append("applied:")
        for item in report["applied"]:
            lines.append(f"  + {item}")
    return "\n".join(lines)


def run(argv=None):
    args = parse_args(argv)
    mode = "apply" if args.apply else ("dry-run" if args.dry_run else "check")
    resolve = "abort" if args.fast_forward_only else args.resolve

    try:
        config_path = args.config.expanduser()
        if not config_path.is_file():
            raise ValidationError(f"config file does not exist: {config_path}")
        conf = load_json_strict(config_path)
        state_dir = expand_path((conf.get("paths") or {}).get("state") or "~/.gemini/yw-harness-state")
        state_path = state_dir / "sync-state.json"
        state = load_state(state_path)

        scopes = _selected_scopes(args.scope)
        plans = {}
        # Phase 1: validate and plan ALL requested scopes before writing a single byte.
        if "global" in scopes:
            plans["global"] = plan_global(conf, state, resolve=resolve, config_path=config_path)
        if "bots" in scopes:
            plans["bots"] = plan_bots(conf, state, resolve=resolve, global_plan=plans.get("global"))
        if "agents" in scopes:
            bots_list = plans["bots"]["discovered"] if "bots" in plans else None
            plans["agents"] = plan_agents(conf, state, bots_list=bots_list)
        if "repos" in scopes:
            plans["repos"] = plan_repos(conf, state, global_plan=plans.get("global"))
    except ValidationError as err:
        report = {
            "mode": mode,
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

    if has_conflict:
        exit_code = 2
    elif mode != "apply" and has_drift:
        exit_code = 1
    else:
        exit_code = 0

    report = {
        "mode": mode,
        "scope": args.scope,
        "resolve": resolve,
        "exit_code": exit_code,
        "units": all_units,
        "applied": applied,
    }
    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        print(_format_human(report))
    return exit_code


if __name__ == "__main__":
    sys.exit(run())
