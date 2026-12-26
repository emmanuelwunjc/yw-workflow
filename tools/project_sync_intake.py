#!/usr/bin/env python3
"""Unassigned intake counting and safe Track/Phase updates for tools/project_sync.py."""
import argparse
import json
import sys

DEFAULT_MAX_UNASSIGNED = 5
DEFAULT_TRACK_FIELD = "Track"
DEFAULT_PHASE_FIELD = "Phase"

ITEM_LOOKUP_GQL = """query($projectId: ID!, $cursor: String) {
  node(id: $projectId) {
    ... on ProjectV2 {
      items(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          type
          content {
            __typename
            ... on Issue {
              number
              repository { nameWithOwner }
            }
          }
        }
      }
    }
  }
}"""


def validate_max_unassigned(value, fail_fn):
    """Validate that max_unassigned is a positive int (rejecting bool)."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        fail_fn("'max_unassigned' must be a positive integer", code=2)
    return value


def _parse_field_name(raw, key, default, fail_fn):
    if key not in raw or raw[key] is None:
        return default
    val = raw[key]
    if not isinstance(val, str) or not val.strip():
        fail_fn(f"'{key}' must be a non-empty string", code=2)
    return val.strip()


def parse_intake_config(raw, fail_fn):
    """Parse optional intake keys from raw config JSON."""
    if "max_unassigned" not in raw:
        max_unassigned = DEFAULT_MAX_UNASSIGNED
    else:
        max_unassigned = validate_max_unassigned(raw["max_unassigned"], fail_fn)
    track_field = _parse_field_name(raw, "track_field", DEFAULT_TRACK_FIELD, fail_fn)
    phase_field = _parse_field_name(raw, "phase_field", DEFAULT_PHASE_FIELD, fail_fn)
    return {
        "max_unassigned": max_unassigned,
        "track_field": track_field,
        "phase_field": phase_field,
    }


def find_single_select_field(fields, field_name):
    """Return the single-select field dict matching field_name, or None."""
    return next(
        (f for f in fields if isinstance(f, dict) and f.get("name") == field_name and "options" in f),
        None,
    )


def _has_field_value(raw):
    if not isinstance(raw, dict):
        return False
    name = raw.get("name")
    opt_id = raw.get("optionId")
    return bool(
        (isinstance(name, str) and name.strip())
        or (isinstance(opt_id, str) and opt_id.strip())
    )


def compute_intake(items, fields, config, fail_fn, stderr_stream=None):
    """Compute unassigned intake counts for open issues of config['repo'].

    Returns None when config has no repo or the board lacks Track or Phase.
    """
    repo = config.get("repo")
    if not repo:
        return None
    max_unassigned = validate_max_unassigned(
        config.get("max_unassigned", DEFAULT_MAX_UNASSIGNED),
        fail_fn,
    )
    track_field = config.get("track_field") or DEFAULT_TRACK_FIELD
    phase_field = config.get("phase_field") or DEFAULT_PHASE_FIELD

    missing = []
    if not find_single_select_field(fields, track_field):
        missing.append(track_field)
    if not find_single_select_field(fields, phase_field):
        missing.append(phase_field)
    if missing:
        err = stderr_stream if stderr_stream is not None else sys.stderr
        joined = ", ".join(missing)
        print(f"project_sync: skipping intake: missing project field(s): {joined}", file=err)
        return None

    unassigned = set()
    for item in items:
        if item.get("type") != "ISSUE":
            continue
        content = item.get("content") or {}
        item_repo = (content.get("repository") or {}).get("nameWithOwner")
        if item_repo != repo or content.get("state") != "OPEN":
            continue
        if not _has_field_value(item.get("trackValue")) or not _has_field_value(item.get("phaseValue")):
            num = content.get("number")
            if isinstance(num, int) and not isinstance(num, bool):
                unassigned.add(num)

    ordered = sorted(unassigned)
    return {
        "unassigned_count": len(ordered),
        "max_unassigned": max_unassigned,
        "over_limit": len(ordered) >= max_unassigned,
        "unassigned_issues": ordered,
    }


def resolve_field_and_option(fields, field_name, option_name, fail_fn):
    """Resolve (field_id, option_id) by exact name or exit 1 with zero mutations."""
    field = find_single_select_field(fields, field_name)
    if not field:
        fail_fn(f"unknown {field_name} option: {option_name}", code=1)
    option_ids = {opt["name"]: opt["id"] for opt in (field.get("options") or [])}
    option_id = option_ids.get(option_name)
    if not option_id:
        fail_fn(f"unknown {field_name} option: {option_name}", code=1)
    return field["id"], option_id


def find_issue_item(graphql_fn, project_id, repo, issue_number):
    """Find the project board item ID for repo#issue_number across pages."""
    cursor = None
    while True:
        data = graphql_fn(ITEM_LOOKUP_GQL, {"projectId": project_id, "cursor": cursor})
        conn = ((data.get("node") or {}).get("items")) or {}
        for item in conn.get("nodes") or []:
            if item.get("type") != "ISSUE":
                continue
            content = item.get("content") or {}
            item_repo = (content.get("repository") or {}).get("nameWithOwner")
            if item_repo == repo and content.get("number") == issue_number:
                return item["id"]
        page_info = conn.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")
        if not cursor:
            break
    return None


def set_issue_fields(
    config,
    issue_number,
    track_name,
    phase_name,
    graphql_fn,
    fetch_meta_fn,
    update_gql,
    fail_fn,
    dry_run=False,
    log_stream=None,
):
    """Validate both fields and options first, then write Track and Phase on one issue item."""
    repo = config.get("repo")
    if not repo:
        fail_fn("set-fields requires 'repo' to be set in config", code=2)

    project_id, fields = fetch_meta_fn(graphql_fn, config["org"], config["project_number"])
    track_field = config.get("track_field") or DEFAULT_TRACK_FIELD
    phase_field = config.get("phase_field") or DEFAULT_PHASE_FIELD

    # Resolve both fields and both options before sending any mutation.
    track_field_id, track_opt_id = resolve_field_and_option(fields, track_field, track_name, fail_fn)
    phase_field_id, phase_opt_id = resolve_field_and_option(fields, phase_field, phase_name, fail_fn)

    item_id = find_issue_item(graphql_fn, project_id, repo, issue_number)
    if not item_id:
        fail_fn(f"issue {repo}#{issue_number} not found on project board", code=1)

    if dry_run:
        out = log_stream if log_stream is not None else sys.stdout
        print(
            f"[dry-run] update {repo}#{issue_number} {track_field}={track_name} {phase_field}={phase_name}",
            file=out,
        )
    else:
        graphql_fn(
            update_gql,
            {"projectId": project_id, "itemId": item_id, "fieldId": track_field_id, "optionId": track_opt_id},
        )
        graphql_fn(
            update_gql,
            {"projectId": project_id, "itemId": item_id, "fieldId": phase_field_id, "optionId": phase_opt_id},
        )
    return {
        "item_id": item_id,
        "repo": repo,
        "number": issue_number,
        "track": track_name,
        "phase": phase_name,
    }


def add_set_fields_subparser(subparsers):
    """Register the set-fields subcommand on the CLI parser."""
    sf = subparsers.add_parser("set-fields", help="Set Track and Phase on one issue item")
    sf.add_argument("--issue", type=int, required=True, dest="set_issue", help="Issue number to update")
    sf.add_argument("--track", required=True, help="Exact Track option name")
    sf.add_argument("--phase", required=True, help="Exact Phase option name")
    sf.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS)
    sf.add_argument("--json", action="store_true", dest="as_json", default=argparse.SUPPRESS)
    return sf


def run_set_fields_cli(config, args, graphql_fn, fetch_meta_fn, update_gql, fail_fn):
    """Execute set-fields from CLI arguments and print text or JSON output."""
    log_stream = sys.stderr if args.as_json else sys.stdout
    result = set_issue_fields(
        config,
        args.set_issue,
        args.track,
        args.phase,
        graphql_fn=graphql_fn,
        fetch_meta_fn=fetch_meta_fn,
        update_gql=update_gql,
        fail_fn=fail_fn,
        dry_run=args.dry_run,
        log_stream=log_stream,
    )
    if args.as_json:
        print(json.dumps(result))
    elif not args.dry_run:
        print(
            f"project_sync: updated {result['repo']}#{result['number']} "
            f"{config['track_field']}={result['track']} {config['phase_field']}={result['phase']}"
        )
    return result
