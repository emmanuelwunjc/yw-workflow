#!/usr/bin/env python3
"""Inspect and tune worker, PR, agent, and terminal caps across projects.json files."""
import argparse, copy, glob, json, os, re, stat, subprocess, sys, tempfile
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
PRESETS_FILE = os.path.join(HERE, "cap_presets.json")
CAP_KEYS = ("worker_cap", "pr_cap", "live_agent_cap", "live_terminal_max")
GLOBAL_CAPS = (("live_agent_cap", "live_agent_cap"), ("live_terminal_max", "live_terminal_max"))
SKIP_DIRS = {".git", ".worktrees", "node_modules", ".venv"}
CAP_KEY_RE = re.compile(
    r"(?:\b(?:worker_cap|pr_cap|live_agent_cap|live_terminal_max)\b[`'\"]?(?:\s*[:=(]\s*|\s+(?:is|at|to|of)\s+|\s+)[`'\"]?\d+\b(?!\.\.)"
    r"|\b\d+\b(?:\s*[:=]\s*|\s+)[`'\"]?(?:worker_cap|pr_cap|live_agent_cap|live_terminal_max)\b"
    r"|--(?:worker|pr)-cap\s+\d+\b)",
    re.I,
)
CAP_PHRASE_RE = re.compile(
    r"(?:\b(?:worker|workers|pr|prs|pull\s+requests?|agents?|terminals?)\s+(?:cap|limit|max|maximum)\b[^0-9\n]{0,15}\b\d+\b"
    r"|\b(?:cap(?:ped)?|limit(?:ed)?|max(?:imum)?|at\s+most|up\s+to)\s+(?:(?:of|at|to)\s+)?\d+\s+(?:concurrent\s+|active\s+|open\s+|live\s+)?(?:workers?|prs?|pull\s+requests?|agents?|terminals?)\b"
    r"|\bcap\s+(?:workers?|open\s+prs?|prs?|agents?|terminals?)\s+(?:at|to|of)\s+\d+\b"
    r"|\b\d+\s+(?:concurrent\s+|active\s+|open\s+|live\s+)?(?:workers?|prs?|pull\s+requests?|agents?|terminals?)\s+(?:cap|limit|max|maximum)\b)",
    re.I,
)


class CapsError(Exception):
    """Validation or I/O error that exits 2 with zero disk writes."""


def _is_int(val):
    return isinstance(val, int) and not isinstance(val, bool)


def _read_json_dict(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise CapsError(f"cannot read {path}: {exc}")
    if not isinstance(data, dict):
        raise CapsError(f"{path}: root must be a JSON object")
    return data


def load_catalog():
    data = _read_json_dict(PRESETS_FILE)
    if not isinstance(data.get("presets"), dict) or not isinstance(data.get("ceilings"), dict):
        raise CapsError(f"malformed preset catalog: {PRESETS_FILE}")
    for key in CAP_KEYS:
        b = data["ceilings"].get(key)
        if not isinstance(b, dict) or not _is_int(b.get("min")) or not _is_int(b.get("max")):
            raise CapsError(f"missing ceiling bounds for {key} in {PRESETS_FILE}")
    return data


def resolve_bots_dir(bots_dir_arg):
    raw = bots_dir_arg if bots_dir_arg is not None else os.environ.get("ORCA_BOTS_DIR", "")
    return os.path.expanduser(raw if raw else "~/.orca/bots")


def read_raw_json(path):
    data = _read_json_dict(path)
    if data.get("projects") is not None and not isinstance(data["projects"], dict):
        raise CapsError(f"{path}: 'projects' must be a JSON object")
    return data


def discover_files(file_arg, bots_dir_arg):
    if file_arg is not None:
        target = os.path.expanduser(file_arg)
        if not os.path.isfile(target):
            raise CapsError(f"file not found: {target}")
        return [target]
    env_pj = os.path.expanduser(os.environ.get("PROJECTS_JSON", ""))
    candidates = [env_pj] if env_pj and os.path.isfile(env_pj) else []
    bots_dir = resolve_bots_dir(bots_dir_arg)
    if os.path.isdir(bots_dir):
        bot_files = glob.glob(os.path.join(bots_dir, "*", "projects.json"))
        bot_files.sort(key=lambda p: (os.path.islink(os.path.dirname(p)) or os.path.islink(p), p))
        candidates.extend(bot_files)
    seen, out = set(), []
    for path in candidates:
        if os.path.realpath(path) not in seen:
            seen.add(os.path.realpath(path))
            out.append(path)
    return out


def parse_cap_int(raw, key, ceilings):
    if isinstance(raw, bool) or not re.fullmatch(r"[0-9]+", str(raw)):
        raise CapsError(f"{key} must be a positive integer, got {raw!r}")
    val, bounds = int(str(raw)), ceilings[key]
    if val < bounds["min"] or val > bounds["max"]:
        raise CapsError(f"{key} must be between {bounds['min']} and {bounds['max']}, got {val}")
    return val


def is_stale_cap_line(line):
    return bool(CAP_KEY_RE.search(line) or CAP_PHRASE_RE.search(line))


def _collect_prompt_files(scan_root, bots_dir_arg):
    files = []
    if scan_root is not None:
        root = Path(os.path.expanduser(scan_root))
        if root.is_dir():
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not (Path(dirpath) / d).is_symlink())
                files.extend(Path(dirpath) / n for n in sorted(filenames) if n.endswith((".md", ".txt")))
    else:
        bots_path = Path(resolve_bots_dir(bots_dir_arg))
        if bots_path.is_dir():
            for bot_dir in sorted(p for p in bots_path.iterdir() if p.is_dir() and not p.is_symlink()):
                files.extend(bot_dir / f for f in ("SOUL.md", "MEMORY.md"))
                if (bot_dir / "skills").is_dir() and not (bot_dir / "skills").is_symlink():
                    files.extend(sorted((bot_dir / "skills").rglob("*.md")))
        files.extend([Path(HERE) / "SKILL.md", *sorted(Path(HERE).glob("*.txt"))])
    seen, unique = set(), []
    for path in files:
        if not path.is_symlink() and path.is_file() and os.path.realpath(str(path)) not in seen:
            seen.add(os.path.realpath(str(path)))
            unique.append(path)
    return unique


def scan_stale_prompts(scan_root, bots_dir_arg, check_automations):
    hits = []
    for path in _collect_prompt_files(scan_root, bots_dir_arg):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        hits.extend(f"{path}:{i}: {ln.strip()[:120]}" for i, ln in enumerate(lines, 1) if is_stale_cap_line(ln))
    if not check_automations:
        return hits
    try:
        proc = subprocess.run(["orca", "automations", "list", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        parsed = json.loads(proc.stdout) if proc.returncode == 0 else None
    except Exception:
        parsed = None
    if isinstance(parsed, dict) and parsed.get("ok") is not False:
        res = parsed.get("result")
        autos = res.get("automations") if isinstance(res, dict) else parsed.get("automations")
        for item in (a for a in (autos or []) if isinstance(a, dict)):
            label = item.get("name") or item.get("id") or "automation"
            for field in ("prompt", "precheck", "description"):
                if isinstance(item.get(field), str):
                    hits.extend(f"automation:{label} ({field}): {ln.strip()[:120]}"
                                for ln in item[field].splitlines() if is_stale_cap_line(ln))
    return hits


def atomic_write_json(target, data):
    """Write JSON atomically in target's directory, preserving file mode."""
    abs_target = os.path.abspath(target)
    mode = stat.S_IMODE(os.stat(abs_target).st_mode)
    fd, tmp_path = tempfile.mkstemp(prefix=".projects.", suffix=".tmp", dir=os.path.dirname(abs_target))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, abs_target)
    except Exception:
        os.path.exists(tmp_path) and os.unlink(tmp_path)
        raise


def cmd_show(args):
    if args.project and args.all:
        raise CapsError("--project and --all cannot be used together")
    records = []
    for fpath in discover_files(args.file, args.bots_dir):
        data = read_raw_json(fpath)
        projs = data.get("projects") or {}
        if args.project and args.project not in projs:
            continue
        selected = [args.project] if args.project else sorted(projs)
        records.append({
            "path": fpath,
            "live_agent_cap": data.get("live_agent_cap"),
            "live_terminal_max": data.get("live_terminal_max"),
            "projects": {n: {"worker_cap": (projs[n] or {}).get("worker_cap"), "pr_cap": (projs[n] or {}).get("pr_cap")} for n in selected},
        })
    if args.project and not records:
        raise CapsError(f"project {args.project!r} not found in scanned files")
    if args.json:
        print(json.dumps({"files": records}, indent=2))
        return 0
    for rec in records:
        la = "-" if rec["live_agent_cap"] is None else rec["live_agent_cap"]
        lt = "-" if rec["live_terminal_max"] is None else rec["live_terminal_max"]
        print(f"File: {rec['path']}\n  global: live_agent_cap={la} live_terminal_max={lt}")
        if not rec["projects"]:
            print("  (no projects)")
        for name, c in rec["projects"].items():
            wc = "-" if c["worker_cap"] is None else c["worker_cap"]
            pc = "-" if c["pr_cap"] is None else c["pr_cap"]
            print(f"  {name}: worker_cap={wc} pr_cap={pc}")
    return 0


def _resolve_set_target(args):
    if args.file is not None:
        target = os.path.expanduser(args.file)
        data = read_raw_json(target)
        if args.project and args.project not in (data.get("projects") or {}):
            raise CapsError(f"project {args.project!r} not found in {target}")
        return target, data
    if args.project:
        matches = [(f, d) for f in discover_files(None, args.bots_dir)
                   for d in (read_raw_json(f),) if args.project in (d.get("projects") or {})]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise CapsError(f"project {args.project!r} not found in scanned files")
        raise CapsError(f"project {args.project!r} found in multiple files ({', '.join(m[0] for m in matches)}); pass --file <path>")
    import projects  # which file the loop scripts read; exits 2 when there is none
    target = os.path.expanduser(projects.path())
    return target, read_raw_json(target)


def cmd_set(args):
    catalog = load_catalog()
    presets, ceilings = catalog["presets"], catalog["ceilings"]
    if all(x is None for x in (args.preset, args.workers, args.prs, args.live_agent_cap, args.live_terminal_max)):
        raise CapsError("specify at least one of --preset, --workers, --prs, --live-agent-cap, or --live-terminal-max")
    if args.preset is not None and args.preset not in presets:
        raise CapsError(f"unknown preset {args.preset!r} (expected: {', '.join(sorted(presets))})")
    workers = parse_cap_int(args.workers, "worker_cap", ceilings) if args.workers is not None else None
    prs = parse_cap_int(args.prs, "pr_cap", ceilings) if args.prs is not None else None
    glob_updates = {k: parse_cap_int(getattr(args, attr), k, ceilings) for attr, k in GLOBAL_CAPS if getattr(args, attr) is not None}
    proj_updates = dict(presets[args.preset]) if args.preset is not None else {}
    if workers is not None:
        proj_updates["worker_cap"] = workers
    if prs is not None:
        proj_updates["pr_cap"] = prs
    if proj_updates and not args.project:
        raise CapsError("--preset, --workers, and --prs require --project <name>")

    target, data = _resolve_set_target(args)
    updated, changes = copy.deepcopy(data), []
    for k, val in glob_updates.items():
        changes.append(f"{k}: {data.get(k)} -> {val}")
        updated[k] = val
    if proj_updates:
        proj_obj = updated["projects"][args.project]
        if not isinstance(proj_obj, dict):
            raise CapsError(f"project {args.project!r} in {target} is not a JSON object")
        for key in ("worker_cap", "pr_cap"):
            if key in proj_updates:
                changes.append(f"projects.{args.project}.{key}: {proj_obj.get(key)} -> {proj_updates[key]}")
                proj_obj[key] = proj_updates[key]
        res_w, res_p = proj_obj.get("worker_cap"), proj_obj.get("pr_cap")
        if _is_int(res_w) and _is_int(res_p) and res_p > res_w:
            print(f"Warning: pr_cap ({res_p}) exceeds worker_cap ({res_w}) for project {args.project}", file=sys.stderr)

    if not args.dry_run:
        atomic_write_json(target, updated)
    print(f"{'[dry-run] Would update' if args.dry_run else 'Updated'} {target}:", *("  " + ln for ln in changes), sep="\n")
    hits = scan_stale_prompts(args.scan_root, args.bots_dir, not args.no_automations)
    print("Stale cap references to review:" if hits else "Stale cap references to review: none", *("  " + h for h in hits), sep="\n")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="caps", description="Inspect and tune worker, PR, agent, and terminal caps.")
    sub = parser.add_subparsers(dest="cmd")
    p_show = sub.add_parser("show", help="Show configured caps across projects.json files.")
    for opt in ("--project", "--file", "--bots-dir"):
        p_show.add_argument(opt, default=None)
    p_show.add_argument("--all", action="store_true")
    p_show.add_argument("--json", action="store_true")
    p_set = sub.add_parser("set", help="Set project or global caps safely.")
    for opt in ("--project", "--workers", "--prs", "--preset", "--live-agent-cap", "--live-terminal-max",
                "--file", "--bots-dir", "--scan-root"):
        p_set.add_argument(opt, default=None)
    p_set.add_argument("--no-automations", action="store_true")
    p_set.add_argument("--dry-run", action="store_true")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(sys.argv[1:] if argv is None else argv) if (argv or (argv is None and sys.argv[1:])) else None
    if not args or args.cmd not in ("show", "set"):
        parser.print_help(sys.stderr)
        return 2
    try:
        return cmd_show(args) if args.cmd == "show" else cmd_set(args)
    except CapsError as exc:
        print(f"caps: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    sys.exit(main())
