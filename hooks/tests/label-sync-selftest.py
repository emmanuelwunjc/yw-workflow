#!/usr/bin/env python3
"""Offline self-test for tools/label_sync.py and tools/label_taxonomy.json."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SYNC = str(ROOT / "tools" / "label_sync.py")
TAXONOMY = json.loads((ROOT / "tools" / "label_taxonomy.json").read_text(encoding="utf-8"))

FAKE_GH = """#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

state_path = Path(os.environ["GH_STATE_FILE"])
log_path = Path(os.environ["GH_LOG_FILE"])
with log_path.open("a", encoding="utf-8") as fh:
    fh.write(" ".join(sys.argv[1:]) + "\\n")

if os.environ.get("GH_FAIL"):
    sys.stderr.write("gh: simulated failure\\n")
    sys.exit(1)

state = json.loads(state_path.read_text(encoding="utf-8"))
args = sys.argv[1:]
if len(args) >= 2 and args[0] == "label" and args[1] == "list":
    print(json.dumps(state["labels"]))
elif len(args) >= 2 and args[0] == "label" and args[1] == "create":
    name = args[2]
    color = args[args.index("--color") + 1]
    desc = args[args.index("--description") + 1]
    state["labels"].append({"name": name, "color": color, "description": desc})
    state_path.write_text(json.dumps(state), encoding="utf-8")
elif len(args) >= 2 and args[0] == "label" and args[1] == "edit":
    old_name = args[2]
    new_name = args[args.index("--name") + 1]
    color = args[args.index("--color") + 1]
    desc = args[args.index("--description") + 1]
    for lbl in state["labels"]:
        if lbl["name"].lower() == old_name.lower():
            lbl["name"], lbl["color"], lbl["description"] = new_name, color, desc
    state_path.write_text(json.dumps(state), encoding="utf-8")
elif len(args) >= 2 and args[0] == "label" and args[1] == "delete":
    target = args[2]
    state["labels"] = [lbl for lbl in state["labels"] if lbl["name"].lower() != target.lower()]
    state_path.write_text(json.dumps(state), encoding="utf-8")
elif len(args) >= 2 and args[0] == "api" and args[1] == "graphql":
    print(json.dumps(state["gql_pages"]))
else:
    sys.stderr.write(f"fake gh: unexpected args {args!r}\\n")
    sys.exit(1)
"""


def run_sync(env, *args):
    return subprocess.run(
        [sys.executable, SYNC, *args],
        env=env,
        capture_output=True,
        text=True,
    )


def issue_node(num, *labels):
    return {
        "number": num,
        "title": f"Issue {num}",
        "labels": {"nodes": [{"name": lbl} for lbl in labels]},
    }


def main():
    failures = []
    passed = 0

    def check(name, cond, detail=""):
        nonlocal passed
        if cond:
            passed += 1
        else:
            failures.append(f"{name}: {detail}" if detail else name)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        bindir = tmp / "bin"
        bindir.mkdir()
        gh_path = bindir / "gh"
        gh_path.write_text(FAKE_GH, encoding="utf-8")
        gh_path.chmod(0o755)

        state_file = tmp / "state.json"
        log_file = tmp / "gh.log"
        base_labels = [
            {"name": "P0", "color": "b60205", "description": TAXONOMY["priority"]["P0"]["description"]},
            {"name": "P1", "color": "000000", "description": "stale desc"},
            {"name": "good first issue", "color": "7057ff", "description": "retired"},
            {"name": "lane", "color": "cccccc", "description": "retired"},
            {"name": "bug", "color": "d73a4a", "description": "legacy"},
            {"name": "housekeeping", "color": "abcdef", "description": "legacy"},
        ]
        state_file.write_text(json.dumps({"labels": base_labels, "gql_pages": []}), encoding="utf-8")
        log_file.write_text("", encoding="utf-8")

        env = dict(
            os.environ,
            PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""),
            GH_STATE_FILE=str(state_file),
            GH_LOG_FILE=str(log_file),
        )
        env.pop("GH_FAIL", None)

        areas_file = tmp / "areas.json"
        areas_file.write_text(json.dumps({"areas": ["area:cli", "docs"]}), encoding="utf-8")

        # 1. Dry-run default: CREATE/UPDATE/KEEP/DELETE printed, zero mutations.
        r = run_sync(env, "--repo", "o/r", "--areas", "core,area:cli", "--areas-file", str(areas_file),
                     "--prune-retired", "--retire-legacy")
        check("dry-run exits 0", r.returncode == 0, r.stderr)
        check("dry-run keeps matching P0", "KEEP P0\n" in r.stdout, r.stdout)
        check("dry-run updates drifted P1", "UPDATE P1 " in r.stdout, r.stdout)
        check("dry-run creates missing P2", "CREATE P2 " in r.stdout, r.stdout)
        check("dry-run normalizes areas", "CREATE area:core " in r.stdout and "CREATE area:cli " in r.stdout and "CREATE area:docs " in r.stdout, r.stdout)
        check("dry-run plans retired + legacy deletes",
              "DELETE good first issue\n" in r.stdout and "DELETE lane\n" in r.stdout and "DELETE bug\n" in r.stdout and "DELETE housekeeping\n" in r.stdout,
              r.stdout)
        check("dry-run makes zero mutating gh calls",
              log_file.read_text(encoding="utf-8").splitlines() == ["label list -R o/r --limit 1000 --json name,color,description"],
              log_file.read_text(encoding="utf-8"))
        check("dry-run leaves state intact", len(json.loads(state_file.read_text())["labels"]) == len(base_labels))

        # 2. --apply mutates, then second --apply is idempotent.
        log_file.write_text("", encoding="utf-8")
        r = run_sync(env, "--repo", "o/r", "--areas", "core", "--areas-file", str(areas_file),
                     "--prune-retired", "--retire-legacy", "--apply")
        check("apply exits 0", r.returncode == 0, r.stderr)
        after = {lbl["name"]: lbl for lbl in json.loads(state_file.read_text())["labels"]}
        check("apply keeps 17 labels (4 prio + 5 type + 5 status + 3 areas)", len(after) == 17, sorted(after))
        check("apply includes needs-plan-review status label",
              "needs-plan-review" in after and after["needs-plan-review"]["color"] == TAXONOMY["status"]["needs-plan-review"]["color"],
              after.get("needs-plan-review"))
        check("apply updates P1 color and desc", after["P1"]["color"] == "D93F0B" and after["P1"]["description"] == TAXONOMY["priority"]["P1"]["description"], after["P1"])
        check("apply pruned retired and legacy", not ({"good first issue", "lane", "bug", "housekeeping"} & set(after)), sorted(after))

        log_file.write_text("", encoding="utf-8")
        r2 = run_sync(env, "--repo", "o/r", "--areas", "core", "--areas-file", str(areas_file),
                      "--prune-retired", "--retire-legacy", "--apply")
        check("second apply exits 0", r2.returncode == 0, r2.stderr)
        check("second apply prints only KEEP", all(ln.startswith("KEEP ") for ln in r2.stdout.splitlines()), r2.stdout)
        check("second apply makes zero mutating gh calls",
              log_file.read_text(encoding="utf-8").splitlines() == ["label list -R o/r --limit 1000 --json name,color,description"],
              log_file.read_text(encoding="utf-8"))

        # 3. --project lookup via PROJECTS_JSON.
        proj_json = tmp / "projects.json"
        proj_json.write_text(json.dumps({
            "projects": {
                "alpha": {"repo": "o/alpha", "labels": {"areas": ["backend", "area:ui"]}},
            }
        }), encoding="utf-8")
        env_proj = dict(env, PROJECTS_JSON=str(proj_json))
        log_file.write_text("", encoding="utf-8")
        rp = run_sync(env_proj, "--project", "alpha", "--dry-run")
        check("--project resolves repo and areas",
              rp.returncode == 0 and "CREATE area:backend " in rp.stdout and "CREATE area:ui " in rp.stdout,
              rp.stdout + rp.stderr)
        check("--project queries o/alpha", "label list -R o/alpha " in log_file.read_text(encoding="utf-8"))

        # 3b. --project with no settings file: exit 2, the two names on stderr, no gh call.
        env_none = dict(env, BOT_HOME=str(tmp / "nohome"))
        env_none.pop("PROJECTS_JSON", None)
        log_file.write_text("", encoding="utf-8")
        rn = run_sync(env_none, "--project", "x", "--dry-run")
        check("no settings file exits 2 and names both variables",
              rn.returncode == 2 and "PROJECTS_JSON" in rn.stderr and "BOT_HOME" in rn.stderr, rn.stderr)
        check("no settings file makes no gh call", not log_file.read_text(encoding="utf-8"))

        # 4. --audit clean vs violations and --strict.
        clean_pages = [
            {"data": {"repository": {"issues": {"nodes": [issue_node(1, "P0", "type:bug", "area:core")]}}}},
            {"data": {"repository": {"issues": {"nodes": [issue_node(2, "P2", "type:docs", "area:docs")]}}}},
        ]
        state_file.write_text(json.dumps({"labels": json.loads(state_file.read_text())["labels"], "gql_pages": clean_pages}), encoding="utf-8")
        ra_clean = run_sync(env, "--repo", "o/r", "--audit", "--strict")
        check("audit clean with --strict exits 0", ra_clean.returncode == 0 and "AUDIT: 2 open issues, 0 violations" in ra_clean.stdout, ra_clean.stdout + ra_clean.stderr)

        bad_pages = [
            {"data": {"repository": {"issues": {"nodes": [
                issue_node(10, "P0", "type:bug", "area:core"),
                issue_node(11, "type:feature", "area:core"),
                issue_node(12, "P1", "area:core"),
                issue_node(13, "P1", "type:nit"),
            ]}}}},
            {"data": {"repository": {"issues": {"nodes": [
                issue_node(14, "P0", "P1", "type:bug", "type:docs", "area:core", "area:docs"),
            ]}}}},
        ]
        state_file.write_text(json.dumps({"labels": json.loads(state_file.read_text())["labels"], "gql_pages": bad_pages}), encoding="utf-8")
        ra_warn = run_sync(env, "--repo", "o/r", "--audit")
        check("audit without --strict exits 0 on violations", ra_warn.returncode == 0, ra_warn.stderr)
        check("audit flags missing priority, type, area, and duplicates",
              "VIOLATION #11: missing priority" in ra_warn.stdout
              and "VIOLATION #12: missing type" in ra_warn.stdout
              and "VIOLATION #13: missing area" in ra_warn.stdout
              and "VIOLATION #14: duplicate priority (P0, P1); duplicate type (type:bug, type:docs); duplicate area (area:core, area:docs)" in ra_warn.stdout
              and "AUDIT: 5 open issues, 4 violations" in ra_warn.stdout,
              ra_warn.stdout)
        ra_strict = run_sync(env, "--repo", "o/r", "--audit", "--strict")
        check("audit --strict exits 1 on violations", ra_strict.returncode == 1, ra_strict.stdout)

        # 5. Error handling: gh failure and invalid args exit non-zero.
        env_fail = dict(env, GH_FAIL="1")
        rf = run_sync(env_fail, "--repo", "o/r")
        check("gh failure exits non-zero with stderr", rf.returncode != 0 and "simulated failure" in rf.stderr, rf.stderr)
        ri = run_sync(env, "--repo", "badrepo")
        check("invalid --repo exits non-zero", ri.returncode != 0 and "invalid repo" in ri.stderr, ri.stderr)

    if failures:
        print(f"FAIL ({len(failures)}/{passed + len(failures)}):", file=sys.stderr)
        for item in failures:
            print(f"  - {item}", file=sys.stderr)
        sys.exit(1)
    print(f"label-sync-selftest ok ({passed} checks)")


if __name__ == "__main__":
    main()
