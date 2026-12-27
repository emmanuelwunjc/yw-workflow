#!/usr/bin/env python3
"""Intake, config, and --json CLI cases invoked by project-sync-selftest.py."""
import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import project_sync  # noqa: E402

STATUS_NAMES = {
    "done": "Done",
    "in_review": "In Review",
    "blocked": "Blocked",
    "in_progress": "In Progress",
    "todo": "Todo",
}
BLOCKING_LABELS = ["blocked", "needs-owner", "on-hold"]
STATUS_OPTS = {
    "Done": "opt_done",
    "In Review": "opt_review",
    "Blocked": "opt_blocked",
    "In Progress": "opt_prog",
    "Todo": "opt_todo",
}
TRACK_OPTS = {"Core": "opt_core", "Docs": "opt_docs"}
PHASE_OPTS = {"Plan": "opt_plan", "Build": "opt_build"}


def make_board_issue(
    item_id,
    num,
    state="OPEN",
    repo="org/app",
    cur_status="Todo",
    track=None,
    phase=None,
):
    return {
        "id": item_id,
        "type": "ISSUE",
        "fieldValueByName": {"name": cur_status, "optionId": STATUS_OPTS[cur_status]},
        "trackValue": {"name": track, "optionId": TRACK_OPTS.get(track)} if track else None,
        "phaseValue": {"name": phase, "optionId": PHASE_OPTS.get(phase)} if phase else None,
        "content": {
            "__typename": "Issue",
            "number": num,
            "state": state,
            "repository": {"nameWithOwner": repo},
            "labels": {"nodes": []},
            "blockedBy": {"nodes": []},
            "linkedBranches": {"nodes": []},
            "closedByPullRequestsReferences": {"nodes": []},
        },
    }


def default_fields(track_name="Track", phase_name="Phase", include_track=True, include_phase=True):
    nodes = [
        {
            "id": "fld_status",
            "name": "Status",
            "options": [{"id": oid, "name": n} for n, oid in STATUS_OPTS.items()],
        }
    ]
    if include_track:
        nodes.append(
            {
                "id": "fld_track",
                "name": track_name,
                "options": [{"id": oid, "name": n} for n, oid in TRACK_OPTS.items()],
            }
        )
    if include_phase:
        nodes.append(
            {
                "id": "fld_phase",
                "name": phase_name,
                "options": [{"id": oid, "name": n} for n, oid in PHASE_OPTS.items()],
            }
        )
    return nodes


class IntakeFakeGraphQL:
    def __init__(self, pages, fields=None):
        self.pages = pages
        self.fields = fields if fields is not None else default_fields()
        self.mutations = []
        self.queries = []

    def __call__(self, query, variables=None):
        variables = variables or {}
        self.queries.append(query)
        if "projectV2(number:" in query:
            return {
                "organization": {
                    "projectV2": {"id": "proj_1", "fields": {"nodes": self.fields}}
                }
            }
        if "items(first:" in query:
            cursor = variables.get("cursor")
            idx = 0 if cursor is None else int(cursor.split("_")[1])
            nodes = self.pages[idx]
            has_next = idx + 1 < len(self.pages)
            return {
                "node": {
                    "items": {
                        "pageInfo": {
                            "hasNextPage": has_next,
                            "endCursor": f"page_{idx + 1}" if has_next else None,
                        },
                        "nodes": nodes,
                    }
                }
            }
        if "deleteProjectV2Item" in query:
            self.mutations.append(("delete", variables["itemId"]))
            return {"deleteProjectV2Item": {"deletedItemId": variables["itemId"]}}
        if "updateProjectV2ItemFieldValue" in query:
            self.mutations.append(
                ("update", variables["itemId"], variables["fieldId"], variables["optionId"])
            )
            return {"updateProjectV2ItemFieldValue": {"projectV2Item": {"id": variables["itemId"]}}}
        raise AssertionError(f"Unexpected query: {query[:80]}")


def base_config(**overrides):
    cfg = {
        "org": "org",
        "project_number": 1,
        "repo": "org/app",
        "status_field": "Status",
        "status_names": STATUS_NAMES,
        "blocking_labels": BLOCKING_LABELS,
        "max_unassigned": 3,
        "track_field": "Track",
        "phase_field": "Phase",
    }
    cfg.update(overrides)
    return cfg


def run_cli(argv, gql):
    out = io.StringIO()
    err = io.StringIO()
    orig = project_sync.gh_graphql
    project_sync.gh_graphql = gql
    code = 0
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            project_sync.main(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    finally:
        project_sync.gh_graphql = orig
    return code, out.getvalue(), err.getvalue()


def test_intake_threshold_and_filters(check):
    i_no_track = make_board_issue("i1", 20, track=None, phase="Plan")
    i_no_phase = make_board_issue("i2", 5, track="Core", phase=None)
    i_both = make_board_issue("i3", 7, track="Core", phase="Build")
    i_closed = make_board_issue("i4", 8, state="CLOSED", cur_status="Done", track=None, phase=None)
    i_other = make_board_issue("i5", 9, repo="org/other", track=None, phase=None)
    pr_item = {
        "id": "pr_1",
        "type": "PULL_REQUEST",
        "content": {"__typename": "PullRequest", "number": 99, "repository": {"nameWithOwner": "org/app"}},
    }
    draft_item = {"id": "d_1", "type": "DRAFT_ISSUE", "content": {"__typename": "DraftIssue"}}

    gql2 = IntakeFakeGraphQL(pages=[[i_no_track, i_no_phase, i_both, i_closed, i_other, pr_item, draft_item]])
    res2 = project_sync.sync_project(base_config(max_unassigned=3), graphql_fn=gql2)
    intake2 = res2.get("intake")
    check("intake_present_2", isinstance(intake2, dict), res2)
    if isinstance(intake2, dict):
        check("intake_count_2", intake2.get("unassigned_count") == 2, intake2)
        check("intake_limit_3", intake2.get("max_unassigned") == 3, intake2)
        check("intake_under_limit", intake2.get("over_limit") is False, intake2)
        check("intake_issues_exact_sorted", intake2.get("unassigned_issues") == [5, 20], intake2)

    i_third = make_board_issue("i6", 12, track=None, phase=None)
    gql3 = IntakeFakeGraphQL(pages=[[i_no_track, i_no_phase], [i_third]])
    res3 = project_sync.sync_project(base_config(max_unassigned=3), graphql_fn=gql3)
    intake3 = res3.get("intake")
    check(
        "intake_at_limit_true",
        isinstance(intake3, dict)
        and intake3.get("unassigned_count") == 3
        and intake3.get("over_limit") is True
        and intake3.get("unassigned_issues") == [5, 12, 20],
        intake3,
    )


def test_intake_no_repo_and_missing_fields(check):
    i1 = make_board_issue("i1", 10, track=None, phase=None)
    res = project_sync.sync_project(base_config(repo=None), graphql_fn=IntakeFakeGraphQL(pages=[[i1]]))
    check("no_repo_omits_intake", "intake" not in res, res)

    err2 = io.StringIO()
    with contextlib.redirect_stderr(err2):
        res2 = project_sync.sync_project(
            base_config(),
            graphql_fn=IntakeFakeGraphQL(pages=[[i1]], fields=default_fields(include_phase=False)),
        )
    check("missing_phase_omits_intake", "intake" not in res2, res2)
    lines2 = [ln for ln in err2.getvalue().splitlines() if ln.strip()]
    check("missing_phase_stderr_one_line", len(lines2) == 1 and "Phase" in lines2[0], err2.getvalue())

    err3 = io.StringIO()
    with contextlib.redirect_stderr(err3):
        res3 = project_sync.sync_project(
            base_config(),
            graphql_fn=IntakeFakeGraphQL(pages=[[i1]], fields=default_fields(include_track=False)),
        )
    check("missing_track_omits_intake", "intake" not in res3, res3)
    lines3 = [ln for ln in err3.getvalue().splitlines() if ln.strip()]
    check("missing_track_stderr_one_line", len(lines3) == 1 and "Track" in lines3[0], err3.getvalue())

    res_custom = project_sync.sync_project(
        base_config(track_field="Stream", phase_field="Stage"),
        graphql_fn=IntakeFakeGraphQL(pages=[[i1]], fields=default_fields(track_name="Stream", phase_name="Stage")),
    )
    check(
        "custom_field_names_intake",
        isinstance(res_custom.get("intake"), dict) and res_custom["intake"].get("unassigned_issues") == [10],
        res_custom,
    )


def test_config_validation(check):
    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = Path(tmp) / "defaults.json"
        cfg_path.write_text(json.dumps({"org": "org", "project_number": 1}), encoding="utf-8")
        loaded = project_sync.load_config(str(cfg_path))
        check(
            "config_intake_defaults",
            loaded.get("max_unassigned") == 5
            and loaded.get("track_field") == "Track"
            and loaded.get("phase_field") == "Phase",
            loaded,
        )

        bad_cases = [("zero", 0), ("neg", -1), ("str", "3"), ("bool_t", True), ("bool_f", False), ("none", None), ("flt", 2.5)]
        for label, bad_val in bad_cases:
            bad_path = Path(tmp) / f"bad_{label}.json"
            bad_path.write_text(
                json.dumps({"org": "org", "project_number": 1, "max_unassigned": bad_val}),
                encoding="utf-8",
            )
            err = io.StringIO()
            try:
                with contextlib.redirect_stderr(err):
                    project_sync.load_config(str(bad_path))
                check(f"bad_max_unassigned_{label}", False, "expected SystemExit(2)")
            except SystemExit as exc:
                check(f"bad_max_unassigned_{label}", exc.code == 2 and bool(err.getvalue().strip()), exc.code)


def test_cli_json_dry_run_and_single_issue(check):
    i1 = make_board_issue("i1", 10, state="CLOSED", cur_status="Todo", track=None, phase=None)
    i2 = make_board_issue("i2", 11, state="OPEN", cur_status="Todo", track=None, phase="Plan")
    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = Path(tmp) / "cfg.json"
        cfg_path.write_text(
            json.dumps({"org": "org", "project_number": 1, "repo": "org/app", "max_unassigned": 1}),
            encoding="utf-8",
        )

        code, out, err = run_cli(["--config", str(cfg_path), "--json"], IntakeFakeGraphQL(pages=[[i1, i2]]))
        parsed = _try_json(out)
        check(
            "cli_json_has_intake",
            code == 0
            and isinstance(parsed, dict)
            and isinstance(parsed.get("intake"), dict)
            and parsed["intake"].get("unassigned_issues") == [11]
            and parsed["intake"].get("over_limit") is True,
            (code, out, err),
        )

        gql_dry = IntakeFakeGraphQL(pages=[[i1, i2]])
        code_d, out_d, err_d = run_cli(["--config", str(cfg_path), "--json", "--dry-run"], gql_dry)
        parsed_d = _try_json(out_d)
        check(
            "cli_json_dry_run_clean_stdout",
            code_d == 0
            and gql_dry.mutations == []
            and isinstance(parsed_d, dict)
            and isinstance(parsed_d.get("intake"), dict)
            and "[dry-run]" in err_d,
            (code_d, out_d, err_d),
        )

        code_t, out_t, _ = run_cli(["--config", str(cfg_path)], IntakeFakeGraphQL(pages=[[i1, i2]]))
        check("cli_text_unchanged", code_t == 0 and out_t.strip() == "project_sync: deleted=0 updated=1 skipped=0", out_t)

        code_i, out_i, _ = run_cli(["--config", str(cfg_path), "--json", "--issue", "10"], IntakeFakeGraphQL(pages=[[i1, i2]]))
        parsed_i = _try_json(out_i)
        check(
            "cli_json_issue_omits_intake",
            code_i == 0 and isinstance(parsed_i, dict) and "intake" not in parsed_i and len(parsed_i.get("updated", [])) == 1,
            out_i,
        )

        code_top, out_top, _ = run_cli(["--config", str(cfg_path), "--issue", "10"], IntakeFakeGraphQL(pages=[[i1, i2]]))
        check("cli_top_level_issue_works", code_top == 0 and out_top.strip() == "project_sync: deleted=0 updated=1 skipped=1", out_top)


def _try_json(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def run_all(check):
    test_intake_threshold_and_filters(check)
    test_intake_no_repo_and_missing_fields(check)
    test_config_validation(check)
    test_cli_json_dry_run_and_single_issue(check)
