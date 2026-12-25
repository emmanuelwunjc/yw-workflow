#!/usr/bin/env python3
"""Sync and audit the 4-axis GitHub label taxonomy via the gh CLI.

Rule of the priority axis: a tracker never holds P3 work. No P3 issue is a
sub-issue or a body row anywhere in a tracker tree. skills/goal-tracker/
(tracker_p3.py) enforces it. This script does not check it.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TAXONOMY_PATH = Path(__file__).resolve().parent / "label_taxonomy.json"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
AREA_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")

ISSUES_GQL = """query($owner: String!, $name: String!, $endCursor: String) {
  repository(owner: $owner, name: $name) {
    issues(states: OPEN, first: 100, after: $endCursor) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number
        title
        labels(first: 50) { nodes { name } }
      }
    }
  }
}"""


def fail(msg, code=2):
    print(f"label_sync: {msg}", file=sys.stderr)
    sys.exit(code)


def load_taxonomy():
    try:
        return json.loads(TAXONOMY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        fail(f"cannot read taxonomy {TAXONOMY_PATH}: {exc}", code=1)


def normalize_area(raw):
    if not isinstance(raw, str):
        fail(f"invalid area entry: {raw!r}")
    text = raw.strip()
    short = text[len("area:"):].strip() if text.startswith("area:") else text
    if not short or not AREA_RE.fullmatch(short):
        fail(f"invalid area name: {raw!r}")
    return f"area:{short}"


def read_areas_file(path_str):
    try:
        data = json.loads(Path(path_str).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        fail(f"cannot read areas file {path_str}: {exc}")
    if isinstance(data, dict) and isinstance(data.get("areas"), list):
        return data["areas"]
    if isinstance(data, list):
        return data
    fail(f"areas file {path_str} must be a JSON list or {{\"areas\": [...]}}")


def collect_areas(areas_csv, areas_file, project_areas):
    raw = []
    if areas_csv:
        raw.extend(part for part in areas_csv.split(",") if part.strip())
    if areas_file:
        raw.extend(read_areas_file(areas_file))
    if not areas_csv and not areas_file and project_areas:
        raw.extend(project_areas)
    seen, ordered = set(), []
    for item in raw:
        norm = normalize_area(item)
        if norm not in seen:
            seen.add(norm)
            ordered.append(norm)
    return ordered


def resolve_target(args):
    proj_areas = []
    repo = (args.repo or "").strip()
    if args.project:
        loop_dir = str(ROOT / "orca" / "loop")
        if loop_dir not in sys.path:
            sys.path.insert(0, loop_dir)
        import projects  # noqa: E402
        proj = projects.project(args.project)
        if not repo:
            repo = (proj.get("repo") or "").strip()
        proj_areas = projects.label_areas(proj)
    if not repo:
        fail("specify --repo <owner/repo> or --project <name>")
    if not REPO_RE.fullmatch(repo):
        fail(f"invalid repo {repo!r}: expected <owner>/<name>")
    areas = collect_areas(args.areas, args.areas_file, proj_areas)
    return repo, areas


def run_gh(cmd_args):
    try:
        proc = subprocess.run(["gh", *cmd_args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    except FileNotFoundError as exc:
        fail(f"missing gh binary: {exc}", code=1)
    except OSError as exc:
        fail(f"failed to run gh {' '.join(cmd_args[:2])}: {exc}", code=1)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}"
        fail(f"gh {' '.join(cmd_args[:2])} failed: {detail[:500]}", code=1)
    return proc.stdout


def run_gh_json(cmd_args):
    out = run_gh(cmd_args)
    try:
        return json.loads(out)
    except ValueError as exc:
        fail(f"gh {' '.join(cmd_args[:2])} returned invalid JSON: {exc}", code=1)


def desired_labels(taxonomy, areas):
    items = []
    for axis in ("priority", "type", "status"):
        for name, spec in taxonomy[axis].items():
            items.append((name, spec["color"], spec["description"]))
    area_color = taxonomy["area_color"]
    for area in areas:
        short = area[len("area:"):]
        items.append((area, area_color, f"Area: {short}"))
    return items


def sync_labels(repo, taxonomy, areas, args):
    raw = run_gh_json(["label", "list", "-R", repo, "--limit", "1000", "--json", "name,color,description"])
    existing = {(item.get("name") or "").lower(): item for item in raw if item.get("name")}
    for name, color, desc in desired_labels(taxonomy, areas):
        cur = existing.get(name.lower())
        if cur is None:
            print(f"CREATE {name} color={color} description={desc}")
            if args.apply:
                run_gh(["label", "create", name, "-R", repo, "--color", color, "--description", desc])
            continue
        cur_name = cur.get("name") or ""
        cur_color = (cur.get("color") or "").lstrip("#").upper()
        cur_desc = cur.get("description") or ""
        if cur_name == name and cur_color == color.upper() and cur_desc == desc:
            print(f"KEEP {name}")
        else:
            print(f"UPDATE {name} color={color} description={desc}")
            if args.apply:
                run_gh(["label", "edit", cur_name, "-R", repo, "--name", name, "--color", color, "--description", desc])

    deletes = []
    if args.prune_retired:
        deletes.extend(taxonomy.get("retired") or [])
    if args.retire_legacy:
        deletes.extend(taxonomy.get("legacy_types") or [])
    seen_del = set()
    for target in deletes:
        key = target.lower()
        if key in seen_del:
            continue
        seen_del.add(key)
        cur = existing.get(key)
        if cur is not None:
            cur_name = cur["name"]
            print(f"DELETE {cur_name}")
            if args.apply:
                run_gh(["label", "delete", cur_name, "-R", repo, "--yes"])


def audit_issues(repo, taxonomy, areas):
    owner, name = repo.split("/", 1)
    repo_labels = run_gh_json(["label", "list", "-R", repo, "--limit", "1000", "--json", "name"])
    pages = run_gh_json([
        "api", "graphql", "--paginate", "--slurp",
        "-F", f"owner={owner}", "-F", f"name={name}", "-f", "query=" + ISSUES_GQL,
    ])
    if not isinstance(pages, list):
        pages = [pages]
    errors = [e for pg in pages for e in (pg.get("errors") or [])]
    if errors:
        fail(f"gh api graphql failed: {errors}", code=1)
    issues = [
        node for pg in pages
        for node in (((pg.get("data") or {}).get("repository") or {}).get("issues") or {}).get("nodes") or []
    ]
    require_area = (
        bool(areas)
        or any((lbl.get("name") or "").startswith("area:") for lbl in repo_labels)
        or any(
            (l.get("name") or "").startswith("area:")
            for iss in issues
            for l in ((iss.get("labels") or {}).get("nodes") or [])
        )
    )
    prio_names = set(taxonomy["priority"])
    type_names = set(taxonomy["type"])
    violations = 0
    for iss in sorted(issues, key=lambda x: x["number"]):
        names = sorted({l["name"] for l in ((iss.get("labels") or {}).get("nodes") or []) if l.get("name")})
        prios = [n for n in names if n in prio_names]
        types = [n for n in names if n in type_names]
        iss_areas = [n for n in names if n.startswith("area:")]
        problems = []
        if not prios:
            problems.append("missing priority")
        elif len(prios) > 1:
            problems.append(f"duplicate priority ({', '.join(prios)})")
        if not types:
            problems.append("missing type")
        elif len(types) > 1:
            problems.append(f"duplicate type ({', '.join(types)})")
        if require_area and not iss_areas:
            problems.append("missing area")
        elif len(iss_areas) > 1:
            problems.append(f"duplicate area ({', '.join(iss_areas)})")
        if problems:
            violations += 1
            print(f"VIOLATION #{iss['number']}: {'; '.join(problems)}")
    print(f"AUDIT: {len(issues)} open issues, {violations} violations")
    return violations


def parse_args(argv):
    p = argparse.ArgumentParser(description="Sync and audit the 4-axis GitHub label taxonomy.")
    p.add_argument("--repo", default="", help="GitHub repository in <owner>/<name> format.")
    p.add_argument("--project", default="", help="Project key in projects.json.")
    p.add_argument("--areas", default="", help="Comma-separated area names (bare or area:<name>).")
    p.add_argument("--areas-file", default="", help="JSON file with list or {\"areas\": [...]}.")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Print planned label changes without mutating (default).")
    mode.add_argument("--apply", action="store_true", help="Apply label creates, updates, and deletions via gh.")
    p.add_argument("--prune-retired", action="store_true", help="Delete retired labels when present.")
    p.add_argument("--retire-legacy", action="store_true", help="Delete legacy type labels when present.")
    p.add_argument("--audit", action="store_true", help="Audit open issues for 4-axis label compliance.")
    p.add_argument("--strict", action="store_true", help="Exit 1 when --audit finds violations.")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    taxonomy = load_taxonomy()
    repo, areas = resolve_target(args)
    if args.apply or args.dry_run or not args.audit:
        sync_labels(repo, taxonomy, areas, args)
    if args.audit:
        violations = audit_issues(repo, taxonomy, areas)
        if violations and args.strict:
            return 1
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text that was read is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
