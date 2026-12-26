#!/usr/bin/env python3
"""Config-driven GitHub Projects v2 sync: issue-only membership and 5-row Status table."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
import project_sync_intake  # noqa: E402

DEFAULT_STATUS_NAMES = {"done": "Done", "in_review": "In Review", "blocked": "Blocked", "in_progress": "In Progress", "todo": "Todo"}
DEFAULT_BLOCKING_LABELS = ["blocked", "needs-owner", "on-hold"]

PROJECT_META_GQL = """query($org: String!, $number: Int!) {
  organization(login: $org) {
    projectV2(number: $number) {
      id
      fields(first: 50) {
        nodes {
          ... on ProjectV2SingleSelectField {
            id
            name
            options { id name }
          }
        }
      }
    }
  }
}"""

PROJECT_ITEMS_GQL = """query($projectId: ID!, $statusField: String!, $trackField: String!, $phaseField: String!, $cursor: String) {
  node(id: $projectId) {
    ... on ProjectV2 {
      items(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          type
          fieldValueByName(name: $statusField) {
            ... on ProjectV2ItemFieldSingleSelectValue { name optionId }
          }
          trackValue: fieldValueByName(name: $trackField) {
            ... on ProjectV2ItemFieldSingleSelectValue { name optionId }
          }
          phaseValue: fieldValueByName(name: $phaseField) {
            ... on ProjectV2ItemFieldSingleSelectValue { name optionId }
          }
          content {
            __typename
            ... on Issue {
              number
              state
              repository { nameWithOwner }
              labels(first: 50) { nodes { name } }
              blockedBy(first: 50) { nodes { state } }
              linkedBranches(first: 20) { nodes { id } }
              closedByPullRequestsReferences(first: 20) {
                nodes { state isDraft }
              }
            }
            ... on PullRequest {
              number
              repository { nameWithOwner }
            }
          }
        }
      }
    }
  }
}"""

DELETE_ITEM_GQL = """mutation($projectId: ID!, $itemId: ID!) {
  deleteProjectV2Item(input: {projectId: $projectId, itemId: $itemId}) {
    deletedItemId
  }
}"""

UPDATE_STATUS_GQL = """mutation($projectId: ID!, $itemId: ID!, $fieldId: ID!, $optionId: String!) {
  updateProjectV2ItemFieldValue(
    input: {projectId: $projectId, itemId: $itemId, fieldId: $fieldId, value: {singleSelectOptionId: $optionId}}
  ) {
    projectV2Item { id }
  }
}"""


def fail(msg, code=2):
    print(f"project_sync: {msg}", file=sys.stderr)
    sys.exit(code)


def gh_graphql(query, variables=None):
    payload = json.dumps({"query": query, "variables": variables or {}})
    proc = subprocess.run(
        ["gh", "api", "graphql", "--input", "-"],
        input=payload,
        capture_output=True,
        text=True,
        encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip()
        fail(f"gh api graphql failed: {detail}", code=1)
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        fail(f"invalid JSON from gh api graphql: {exc}", code=1)
    if data.get("errors"):
        fail(f"GraphQL errors: {data['errors']}", code=1)
    return data.get("data") or {}


def load_config(path_str):
    try:
        raw = json.loads(Path(path_str).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        fail(f"cannot read config {path_str}: {exc}")
    if not isinstance(raw, dict):
        fail("config must be a JSON object")
    org = (raw.get("org") or "").strip() if isinstance(raw.get("org"), str) else ""
    number = raw.get("project_number")
    if not org or isinstance(number, bool) or not isinstance(number, int) or number <= 0:
        fail("config requires non-empty 'org' and positive integer 'project_number'")
    repo = raw.get("repo")
    repo = repo.strip() if isinstance(repo, str) and repo.strip() else None
    status_field = raw.get("status_field") or "Status"
    status_names = dict(DEFAULT_STATUS_NAMES)
    if isinstance(raw.get("status_names"), dict):
        for k, v in raw["status_names"].items():
            if k in status_names and isinstance(v, str) and v.strip():
                status_names[k] = v.strip()
    labels = raw.get("blocking_labels")
    if labels is None:
        labels = list(DEFAULT_BLOCKING_LABELS)
    intake_cfg = project_sync_intake.parse_intake_config(raw, fail)
    return {
        "org": org,
        "project_number": number,
        "repo": repo,
        "status_field": status_field,
        "status_names": status_names,
        "blocking_labels": list(labels),
        "max_unassigned": intake_cfg["max_unassigned"],
        "track_field": intake_cfg["track_field"],
        "phase_field": intake_cfg["phase_field"],
    }


def fetch_project_meta(graphql_fn, org, number):
    data = graphql_fn(PROJECT_META_GQL, {"org": org, "number": number})
    project = ((data.get("organization") or {}).get("projectV2")) or None
    if not project:
        fail(f"project {org}#{number} not found", code=1)
    fields = (project.get("fields") or {}).get("nodes") or []
    return project["id"], fields


def _resolve_status_field(fields, org, number, status_field, status_names):
    field = project_sync_intake.find_single_select_field(fields, status_field)
    if not field:
        fail(f"single-select field {status_field!r} not found in project {org}#{number}", code=1)
    option_ids = {opt["name"]: opt["id"] for opt in (field.get("options") or [])}
    missing = [name for name in status_names.values() if name not in option_ids]
    if missing:
        fail(f"missing Status option(s) in {status_field!r}: {', '.join(missing)}", code=1)
    return field["id"], option_ids


def resolve_project_meta(graphql_fn, org, number, status_field, status_names):
    project_id, fields = fetch_project_meta(graphql_fn, org, number)
    field_id, option_ids = _resolve_status_field(fields, org, number, status_field, status_names)
    return project_id, field_id, option_ids


def fetch_project_items(
    graphql_fn,
    project_id,
    status_field,
    track_field=project_sync_intake.DEFAULT_TRACK_FIELD,
    phase_field=project_sync_intake.DEFAULT_PHASE_FIELD,
):
    items = []
    cursor = None
    while True:
        data = graphql_fn(
            PROJECT_ITEMS_GQL,
            {
                "projectId": project_id,
                "statusField": status_field,
                "trackField": track_field,
                "phaseField": phase_field,
                "cursor": cursor,
            },
        )
        conn = ((data.get("node") or {}).get("items")) or {}
        items.extend(conn.get("nodes") or [])
        page_info = conn.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")
        if not cursor:
            break
    return items


def compute_status(issue, status_names, blocking_labels):
    """First-match-wins 5-row Status table for an ISSUE item."""
    if issue.get("state") == "CLOSED":
        return status_names["done"]
    prs = (issue.get("closedByPullRequestsReferences") or {}).get("nodes") or []
    open_prs = [p for p in prs if p.get("state") == "OPEN"]
    if any(not p.get("isDraft") for p in open_prs):
        return status_names["in_review"]
    blockers = (issue.get("blockedBy") or {}).get("nodes") or []
    labels = {n.get("name") for n in ((issue.get("labels") or {}).get("nodes") or []) if n.get("name")}
    if any(b.get("state") == "OPEN" for b in blockers) or any(lbl in labels for lbl in blocking_labels):
        return status_names["blocked"]
    branches = (issue.get("linkedBranches") or {}).get("nodes") or []
    if any(p.get("isDraft") for p in open_prs) or len(branches) > 0:
        return status_names["in_progress"]
    return status_names["todo"]


def sync_project(config, issue_number=None, dry_run=False, graphql_fn=None, log_stream=None):
    graphql_fn = graphql_fn or gh_graphql
    out = log_stream if log_stream is not None else sys.stdout
    repo = config.get("repo")
    if issue_number is not None and not repo:
        fail("--issue requires 'repo' to be set in config", code=2)

    project_id, fields = fetch_project_meta(graphql_fn, config["org"], config["project_number"])
    field_id, option_ids = _resolve_status_field(
        fields,
        config["org"],
        config["project_number"],
        config["status_field"],
        config["status_names"],
    )
    track_field = config.get("track_field") or project_sync_intake.DEFAULT_TRACK_FIELD
    phase_field = config.get("phase_field") or project_sync_intake.DEFAULT_PHASE_FIELD
    items = fetch_project_items(
        graphql_fn,
        project_id,
        config["status_field"],
        track_field=track_field,
        phase_field=phase_field,
    )
    deleted, updated, skipped = [], [], 0

    for item in items:
        item_type = item.get("type")
        content = item.get("content") or {}
        item_repo = (content.get("repository") or {}).get("nameWithOwner")

        if item_type == "PULL_REQUEST":
            if issue_number is not None or (repo and item_repo != repo):
                skipped += 1
                continue
            action = {"item_id": item["id"], "repo": item_repo, "number": content.get("number")}
            deleted.append(action)
            if dry_run:
                print(f"[dry-run] delete PULL_REQUEST {item_repo}#{content.get('number')} ({item['id']})", file=out)
            else:
                graphql_fn(DELETE_ITEM_GQL, {"projectId": project_id, "itemId": item["id"]})
        elif item_type == "ISSUE":
            if repo and item_repo != repo:
                skipped += 1
                continue
            if issue_number is not None and content.get("number") != issue_number:
                skipped += 1
                continue
            target_status = compute_status(content, config["status_names"], config["blocking_labels"])
            target_opt_id = option_ids[target_status]
            current_opt_id = (item.get("fieldValueByName") or {}).get("optionId")
            if current_opt_id == target_opt_id:
                continue
            action = {
                "item_id": item["id"],
                "repo": item_repo,
                "number": content.get("number"),
                "status": target_status,
            }
            updated.append(action)
            if dry_run:
                print(f"[dry-run] update {item_repo}#{content.get('number')} -> {target_status}", file=out)
            else:
                graphql_fn(
                    UPDATE_STATUS_GQL,
                    {"projectId": project_id, "itemId": item["id"], "fieldId": field_id, "optionId": target_opt_id},
                )
        else:
            # Leave DRAFT_ISSUE, REDACTED, and unknown item types untouched.
            skipped += 1

    result = {"deleted": deleted, "updated": updated, "skipped": skipped}
    if issue_number is None:
        intake = project_sync_intake.compute_intake(items, fields, config, fail)
        if intake is not None:
            result["intake"] = intake
    return result


def build_parser():
    parser = argparse.ArgumentParser(description="Sync GitHub Projects v2 board state.")
    parser.add_argument("--config", required=True, help="Path to project sync JSON config")
    parser.add_argument("--issue", type=int, default=None, help="Reconcile only one issue number")
    parser.add_argument("--dry-run", action="store_true", help="Print planned changes without mutating")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print result as one JSON object")
    project_sync_intake.add_set_fields_subparser(parser.add_subparsers(dest="command"))
    return parser


def main(argv=None, graphql_fn=None):
    args = build_parser().parse_args(argv)
    config = load_config(args.config)
    if args.command == "set-fields":
        project_sync_intake.run_set_fields_cli(
            config,
            args,
            graphql_fn=graphql_fn or gh_graphql,
            fetch_meta_fn=fetch_project_meta,
            update_gql=UPDATE_STATUS_GQL,
            fail_fn=fail,
        )
        return
    log_stream = sys.stderr if args.as_json else sys.stdout
    result = sync_project(
        config,
        issue_number=args.issue,
        dry_run=args.dry_run,
        graphql_fn=graphql_fn,
        log_stream=log_stream,
    )
    if args.as_json:
        print(json.dumps(result))
    else:
        print(
            f"project_sync: deleted={len(result['deleted'])} "
            f"updated={len(result['updated'])} skipped={result['skipped']}"
        )


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text that was read is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    main()
