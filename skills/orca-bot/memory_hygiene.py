#!/usr/bin/env python3
"""CLI for auditing and safely cleaning Orca bot memory homes.

Default mode is --dry-run (read-only audit). Mutations require --apply plus
--bot <name> or --all-bots, and remove MEMORY.md lines strictly through
`orca bot memory forget --bot <name> --fact "<exact text>" --json`.

--precheck is the read-only weekly trigger:
  exit 0  every bot is healthy (no output, or JSON with --json)
  exit 1  something needs cleanup or graduation (one line per bot)
  exit 2  bad flags, unreadable home or symlink
"""
import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from memory_hygiene_apply import apply_bot, plan_removals  # noqa: E402
from memory_hygiene_checks import findings  # noqa: E402
from memory_hygiene_lib import (  # noqa: E402
    CLIFF_LINES,
    HygieneError,
    URGENT_LINES,
    WARN_LINES,
    audit_bot,
    normalize_fact,
    resolve_bot_name,
    verify_bot_paths,
)

DEFAULT_BOTS_ROOT = Path.home() / ".orca" / "bots"
RECEIPT_ARGS = ("graduated_to", "superseded_by", "owner_approved", "repo_root")
APPLY_ONLY_ARGS = ("forget_fact", "promote_latest") + RECEIPT_ARGS


def parse_args(argv):
    """Parse CLI arguments and validate mode and target combinations."""
    parser = argparse.ArgumentParser(
        description="Audit and safely clean Orca bot MEMORY.md and handoff files.",
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="Read-only audit (default)")
    parser.add_argument("--apply", action="store_true",
                        help="Apply cleanup via orca bot memory forget and archiving")
    parser.add_argument("--bot", help="Target one bot by bot.json name or folder name")
    parser.add_argument("--all-bots", action="store_true",
                        help="Target all bot homes under --bots-root")
    parser.add_argument("--bot-home", help="Path to a single bot home directory")
    parser.add_argument("--bots-root", default=None,
                        help="Directory containing bot homes (default ~/.orca/bots)")
    parser.add_argument("--orca-cmd", default=None,
                        help="Orca CLI executable (default ORCA_CLI_COMMAND or 'orca')")
    parser.add_argument("--json", action="store_true",
                        help="Print structured JSON output")
    parser.add_argument("--forget-fact", action="append", default=[],
                        help="Additional fact text to forget in --apply mode (repeatable)")
    parser.add_argument("--promote-latest", action="store_true",
                        help="Copy newest memory/handoff-*.md to memory/HANDOFF.md if missing")
    parser.add_argument("--precheck", action="store_true",
                        help="Read-only health check: exit 0 healthy, 1 findings, 2 error")
    parser.add_argument("--graduated-to",
                        help="--apply receipt: PR reference or file that holds the rule")
    parser.add_argument("--superseded-by",
                        help="--apply receipt: line that stays in MEMORY.md")
    parser.add_argument("--owner-approved",
                        help="--apply receipt: item id of the owner's approval")
    parser.add_argument("--repo-root",
                        help="Base for a relative --graduated-to path")
    args = parser.parse_args(argv)

    for flag, val in (
        ("--bot", args.bot),
        ("--bot-home", args.bot_home),
        ("--bots-root", args.bots_root),
        ("--orca-cmd", args.orca_cmd),
        ("--graduated-to", args.graduated_to),
        ("--superseded-by", args.superseded_by),
        ("--owner-approved", args.owner_approved),
        ("--repo-root", args.repo_root),
    ):
        if val is not None and not val.strip():
            raise HygieneError("%s cannot be empty" % flag)
    for raw in args.forget_fact:
        if not raw.strip() or not normalize_fact(raw):
            raise HygieneError("--forget-fact normalized to empty string: %r" % raw)

    if args.precheck and (args.dry_run or args.apply or any(
            getattr(args, name) not in (None, False, []) for name in APPLY_ONLY_ARGS)):
        raise HygieneError("--precheck takes no --dry-run, --apply or apply-only flag")
    if args.dry_run and args.apply:
        raise HygieneError("cannot combine --dry-run and --apply")
    if args.bot is not None and args.all_bots:
        raise HygieneError("cannot combine --bot and --all-bots")
    if args.bot_home is not None and args.all_bots:
        raise HygieneError("cannot combine --bot-home and --all-bots")
    if args.apply and args.bot is None and not args.all_bots:
        raise HygieneError("--apply requires --bot <name> or --all-bots")
    return args


def _discover_entries(bots_root):
    if not os.path.lexists(bots_root) or not bots_root.is_dir():
        raise HygieneError("bots root directory does not exist: %s" % bots_root)
    entries = []
    for entry in sorted(bots_root.iterdir(), key=lambda p: p.name):
        if entry.name.startswith("."):
            continue
        if entry.is_symlink() or entry.is_dir():
            entries.append(entry)
    return entries


def resolve_targets(args):
    """Resolve target bot home Path objects from CLI arguments."""
    if args.bot is not None and not args.bot.strip():
        raise HygieneError("--bot cannot be empty")
    if args.bot_home is not None:
        if not args.bot_home.strip():
            raise HygieneError("--bot-home cannot be empty")
        home = Path(args.bot_home).expanduser()
        verify_bot_paths(home)
        resolved = resolve_bot_name(home)
        if args.bot is not None and args.bot not in (resolved, home.name):
            raise HygieneError(
                "--bot %r does not match %s (resolved name %r)"
                % (args.bot, home, resolved)
            )
        return [home]

    if args.bots_root is None:
        bots_root = DEFAULT_BOTS_ROOT
    else:
        if not args.bots_root.strip():
            raise HygieneError("--bots-root cannot be empty")
        bots_root = Path(args.bots_root).expanduser()
    entries = _discover_entries(bots_root)
    if args.bot is None:
        return entries

    matches = []
    for entry in entries:
        if entry.name == args.bot:
            matches.append(entry)
            continue
        if not entry.is_symlink() and entry.is_dir():
            try:
                name = resolve_bot_name(entry)
            except HygieneError:
                continue
            if name == args.bot:
                matches.append(entry)
    if not matches:
        raise HygieneError("bot not found under %s: %s" % (bots_root, args.bot))
    if len(matches) > 1:
        raise HygieneError(
            "ambiguous bot %r matched %d directories" % (args.bot, len(matches))
        )
    return matches


def _build_summary(audits):
    return {
        "bots_scanned": len(audits),
        "warn_count": sum(1 for a in audits if a["threshold_status"] == "warn"),
        "urgent_count": sum(1 for a in audits if a["threshold_status"] == "urgent"),
        "over_cliff_count": sum(1 for a in audits if a["at_or_over_cliff"]),
        "dated_pointers": sum(len(a["dated_handover_pointers"]) for a in audits),
        "unarchived_files": sum(len(a["unarchived_handoff_files"]) for a in audits),
        "work_state_candidates": sum(len(a["work_state_candidates"]) for a in audits),
    }


def _format_text(report):
    lines = ["Mode: %s" % report["mode"]]
    for bot in report["bots"]:
        lines.append("")
        lines.append(
            "Bot: %s (dir: %s, home: %s)"
            % (bot["bot_name"], bot["dir_name"], bot["bot_home"])
        )
        cliff = " [AT/OVER %d-LINE CLIFF]" % CLIFF_LINES if bot["at_or_over_cliff"] else ""
        lines.append(
            "  MEMORY.md: %d lines (%s; warn >%d, urgent >%d, cliff %d)%s"
            % (bot["line_count"], bot["threshold_status"], WARN_LINES, URGENT_LINES, CLIFF_LINES, cliff)
        )
        lines.append("  memory/HANDOFF.md present: %s" % ("yes" if bot["handoff_md_exists"] else "no"))
        ptrs = bot["dated_handover_pointers"]
        lines.append("  Dated handover pointers (%d):" % len(ptrs))
        for item in ptrs:
            lines.append("    L%d: %s" % (item["line"], item["fact"]))
        files = bot["unarchived_handoff_files"]
        lines.append("  Unarchived memory/handoff-*.md files (%d):" % len(files))
        for item in files:
            lines.append("    %s" % item["name"])
        cands = bot["work_state_candidates"]
        lines.append("  Work-state review candidates (%d, never auto-forgotten):" % len(cands))
        for item in cands:
            lines.append("    L%d [%s]: %s" % (item["line"], ",".join(item["reasons"]), item["fact"]))
        if "apply" in bot:
            applied = bot["apply"]
            lines.append(
                "  Applied: forgot %d fact(s), archived %d file(s)"
                % (len(applied["forgotten"]), len(applied["archived"]))
            )
            if applied["promoted"]:
                lines.append("  Promoted: %s -> %s" % (applied["promoted"]["source"], applied["promoted"]["dest"]))
            elif applied["promote_skipped"]:
                lines.append("  Promote skipped: %s" % applied["promote_skipped"])
    s = report["summary"]
    lines.append("")
    lines.append(
        "Summary: %d bot(s), %d warn, %d urgent, %d dated pointer(s), %d unarchived file(s), %d work-state candidate(s)"
        % (s["bots_scanned"], s["warn_count"], s["urgent_count"],
           s["dated_pointers"], s["unarchived_files"], s["work_state_candidates"])
    )
    return "\n".join(lines)


def _finish_precheck(report, use_json):
    """Print the precheck result and return 1 when any bot has findings."""
    for bot in report["bots"]:
        bot["findings"] = findings(bot)
    report["has_findings"] = any(bot["findings"] for bot in report["bots"])
    if use_json:
        print(json.dumps(report, indent=2))
    else:
        for bot in report["bots"]:
            if bot["findings"]:
                print("%s: %s" % (bot["bot_name"], "; ".join(bot["findings"])))
    return 1 if report["has_findings"] else 0


def run_cli(argv):
    """Run the memory hygiene CLI and return process exit code."""
    use_json = "--json" in argv
    # "--pre" also catches argparse's short form of --precheck.
    precheck = any(arg.startswith("--pre") for arg in argv)
    mode = "precheck" if precheck else "apply" if "--apply" in argv else "dry-run"
    try:
        args = parse_args(argv)
        use_json = args.json
        mode = "precheck" if args.precheck else "apply" if args.apply else "dry-run"
        raw_orca = args.orca_cmd if args.orca_cmd is not None else os.environ.get("ORCA_CLI_COMMAND", "")
        orca_cmd = raw_orca.strip() or "orca"

        targets = resolve_targets(args)
        audits = [audit_bot(target) for target in targets]
        if args.apply:
            receipts = {name: getattr(args, name) for name in RECEIPT_ARGS}
            # Every bot passes the gate before any bot changes.
            plans = [plan_removals(a, args.forget_fact, receipts) for a in audits]
            for audit, plan in zip(audits, plans):
                audit["apply"] = apply_bot(audit, orca_cmd, plan, args.promote_latest)

        report = {
            "ok": True,
            "mode": mode,
            "bots": audits,
            "summary": _build_summary(audits),
        }
        if args.precheck:
            return _finish_precheck(report, use_json)
        if use_json:
            print(json.dumps(report, indent=2))
        else:
            print(_format_text(report))
        return 0
    except (HygieneError, OSError) as exc:
        if use_json:
            print(json.dumps({"ok": False, "mode": mode, "error": str(exc)}, indent=2))
        print("orca-bot memory-hygiene: %s" % exc, file=sys.stderr)
        return 2 if precheck else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    sys.exit(run_cli(sys.argv[1:]))
