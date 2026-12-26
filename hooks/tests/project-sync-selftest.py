#!/usr/bin/env python3
"""In-process selftest for tools/project_sync.py (no network, < 1s)."""
import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import project_sync  # noqa: E402
import project_sync_intake_cases  # noqa: E402
import project_sync_set_fields_cases  # noqa: E402

STATUS_NAMES = {
    "done": "Done",
    "in_review": "In Review",
    "blocked": "Blocked",
    "in_progress": "In Progress",
    "todo": "Todo",
}
BLOCKING_LABELS = ["blocked", "needs-owner", "on-hold"]
OPT_IDS = {
    "Done": "opt_done",
    "In Review": "opt_review",
    "Blocked": "opt_blocked",
    "In Progress": "opt_prog",
    "Todo": "opt_todo",
}
FAILS = []


def check(name, cond, detail=""):
    if not cond:
        FAILS.append(f"{name}: {detail}" if detail else name)


def make_issue(
    item_id,
    num,
    state="OPEN",
    repo="org/app",
    cur_status="Todo",
    prs=None,
    blockers=None,
    labels=None,
    branches=None,
):
    return {
        "id": item_id,
        "type": "ISSUE",
        "fieldValueByName": {"name": cur_status, "optionId": OPT_IDS[cur_status]},
        "content": {
            "__typename": "Issue",
            "number": num,
            "state": state,
            "repository": {"nameWithOwner": repo},
            "labels": {"nodes": [{"name": lbl} for lbl in (labels or [])]},
            "blockedBy": {"nodes": [{"state": s} for s in (blockers or [])]},
            "linkedBranches": {"nodes": [{"id": b} for b in (branches or [])]},
            "closedByPullRequestsReferences": {"nodes": prs or []},
        },
    }


class FakeGraphQL:
    def __init__(self, pages, options=None):
        self.pages = pages
        self.options = OPT_IDS if options is None else options
        self.mutations = []
        self.cursors_seen = []

    def __call__(self, query, variables=None):
        variables = variables or {}
        if "projectV2(number:" in query:
            opts = [{"id": oid, "name": name} for name, oid in self.options.items()]
            return {
                "organization": {
                    "projectV2": {
                        "id": "proj_1",
                        "fields": {"nodes": [{"id": "fld_status", "name": "Status", "options": opts}]},
                    }
                }
            }
        if "items(first:" in query:
            cursor = variables.get("cursor")
            self.cursors_seen.append(cursor)
            idx = 0 if cursor is None else int(cursor.split("_")[1])
            nodes = self.pages[idx]
            has_next = idx + 1 < len(self.pages)
            return {
                "node": {
                    "items": {
                        "pageInfo": {"hasNextPage": has_next, "endCursor": f"page_{idx + 1}" if has_next else None},
                        "nodes": nodes,
                    }
                }
            }
        if "deleteProjectV2Item" in query:
            self.mutations.append(("delete", variables["itemId"]))
            return {"deleteProjectV2Item": {"deletedItemId": variables["itemId"]}}
        if "updateProjectV2ItemFieldValue" in query:
            self.mutations.append(("update", variables["itemId"], variables["optionId"]))
            return {"updateProjectV2ItemFieldValue": {"projectV2Item": {"id": variables["itemId"]}}}
        raise AssertionError(f"Unexpected query: {query[:60]}")


def test_status_table_and_reversals():
    # 5-row table
    i_closed = make_issue("i1", 1, state="CLOSED", cur_status="Todo", prs=[{"state": "OPEN", "isDraft": False}])
    i_review = make_issue("i2", 2, cur_status="Todo", prs=[{"state": "OPEN", "isDraft": False}])
    i_dep_blk = make_issue("i3", 3, cur_status="Todo", blockers=["OPEN"], branches=["b1"])
    i_lbl_blk = make_issue("i4", 4, cur_status="Todo", labels=["on-hold"], prs=[{"state": "OPEN", "isDraft": True}])
    i_draft = make_issue("i5", 5, cur_status="Todo", prs=[{"state": "OPEN", "isDraft": True}])
    i_branch = make_issue("i6", 6, cur_status="Todo", branches=["b1"])
    i_todo = make_issue("i7", 7, cur_status="In Progress")

    check("row1_closed", project_sync.compute_status(i_closed["content"], STATUS_NAMES, BLOCKING_LABELS) == "Done")
    check("row2_open_pr", project_sync.compute_status(i_review["content"], STATUS_NAMES, BLOCKING_LABELS) == "In Review")
    check("row3_open_dep", project_sync.compute_status(i_dep_blk["content"], STATUS_NAMES, BLOCKING_LABELS) == "Blocked")
    check("row3_label", project_sync.compute_status(i_lbl_blk["content"], STATUS_NAMES, BLOCKING_LABELS) == "Blocked")
    check("row4_draft_pr", project_sync.compute_status(i_draft["content"], STATUS_NAMES, BLOCKING_LABELS) == "In Progress")
    check("row4_branch", project_sync.compute_status(i_branch["content"], STATUS_NAMES, BLOCKING_LABELS) == "In Progress")
    check("row5_todo", project_sync.compute_status(i_todo["content"], STATUS_NAMES, BLOCKING_LABELS) == "Todo")

    # Reverse transitions
    rev_pr_closed = make_issue("r1", 11, cur_status="In Review", prs=[{"state": "CLOSED", "isDraft": False}])
    rev_pr_draft = make_issue("r2", 12, cur_status="In Review", prs=[{"state": "OPEN", "isDraft": True}])
    rev_reopened = make_issue("r3", 13, state="OPEN", cur_status="Done")
    rev_closed_dep_owner = make_issue(
        "r4", 14, cur_status="Blocked", blockers=["CLOSED"], labels=["needs-owner"]
    )
    check("rev_pr_closed", project_sync.compute_status(rev_pr_closed["content"], STATUS_NAMES, BLOCKING_LABELS) == "Todo")
    check("rev_pr_draft", project_sync.compute_status(rev_pr_draft["content"], STATUS_NAMES, BLOCKING_LABELS) == "In Progress")
    check("rev_reopened", project_sync.compute_status(rev_reopened["content"], STATUS_NAMES, BLOCKING_LABELS) == "Todo")
    check(
        "rev_closed_dep_needs_owner",
        project_sync.compute_status(rev_closed_dep_owner["content"], STATUS_NAMES, BLOCKING_LABELS) == "Blocked",
    )


def test_membership_pagination_and_scoping():
    pr_in_scope = {
        "id": "pr_1",
        "type": "PULL_REQUEST",
        "content": {"__typename": "PullRequest", "number": 99, "repository": {"nameWithOwner": "org/app"}},
    }
    pr_other_repo = {
        "id": "pr_2",
        "type": "PULL_REQUEST",
        "content": {"__typename": "PullRequest", "number": 100, "repository": {"nameWithOwner": "org/other"}},
    }
    draft_item = {"id": "d_1", "type": "DRAFT_ISSUE", "content": {"__typename": "DraftIssue"}}
    redacted_item = {"id": "x_1", "type": "REDACTED", "content": None}
    issue_other = make_issue("i_other", 50, repo="org/other", state="CLOSED", cur_status="Todo")
    issue_in = make_issue("i_in", 51, repo="org/app", state="CLOSED", cur_status="Todo")

    gql = FakeGraphQL(pages=[[pr_in_scope, draft_item, redacted_item], [pr_other_repo, issue_other, issue_in]])
    cfg = {
        "org": "org",
        "project_number": 1,
        "repo": "org/app",
        "status_field": "Status",
        "status_names": STATUS_NAMES,
        "blocking_labels": BLOCKING_LABELS,
    }
    res = project_sync.sync_project(cfg, graphql_fn=gql)
    check("pagination_2_pages", gql.cursors_seen == [None, "page_1"], gql.cursors_seen)
    check("delete_only_pr_in_repo", [d["item_id"] for d in res["deleted"]] == ["pr_1"], res["deleted"])
    check("update_only_issue_in_repo", [u["item_id"] for u in res["updated"]] == ["i_in"], res["updated"])
    check(
        "mutations_exact",
        gql.mutations == [("delete", "pr_1"), ("update", "i_in", OPT_IDS["Done"])],
        gql.mutations,
    )


def test_dry_run_and_single_issue():
    pr_row = {
        "id": "pr_1",
        "type": "PULL_REQUEST",
        "content": {"__typename": "PullRequest", "number": 9, "repository": {"nameWithOwner": "org/app"}},
    }
    i1 = make_issue("i1", 10, repo="org/app", state="CLOSED", cur_status="Todo")
    i2 = make_issue("i2", 20, repo="org/app", state="CLOSED", cur_status="Todo")
    cfg = {
        "org": "org",
        "project_number": 1,
        "repo": "org/app",
        "status_field": "Status",
        "status_names": STATUS_NAMES,
        "blocking_labels": BLOCKING_LABELS,
    }

    # --dry-run sends zero mutations
    gql_dry = FakeGraphQL(pages=[[pr_row, i1]])
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res_dry = project_sync.sync_project(cfg, dry_run=True, graphql_fn=gql_dry)
    check("dry_run_no_mutations", gql_dry.mutations == [], gql_dry.mutations)
    check("dry_run_plans_both", len(res_dry["deleted"]) == 1 and len(res_dry["updated"]) == 1, res_dry)

    # --issue <n> reconciles only issue 10, leaves PR and issue 20 untouched
    gql_one = FakeGraphQL(pages=[[pr_row, i1, i2]])
    res_one = project_sync.sync_project(cfg, issue_number=10, graphql_fn=gql_one)
    check("single_issue_no_deletes", res_one["deleted"] == [], res_one["deleted"])
    check("single_issue_only_10", gql_one.mutations == [("update", "i1", OPT_IDS["Done"])], gql_one.mutations)

    # --issue <n> without repo fails loudly with exit 2
    cfg_no_repo = dict(cfg, repo=None)
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            project_sync.sync_project(cfg_no_repo, issue_number=10, graphql_fn=gql_one)
        check("issue_requires_repo", False, "expected SystemExit(2)")
    except SystemExit as exc:
        check("issue_requires_repo_exit2", exc.code == 2, exc.code)


def test_missing_option_and_cli_config():
    bad_opts = {k: v for k, v in OPT_IDS.items() if k != "Blocked"}
    gql_bad = FakeGraphQL(pages=[[]], options=bad_opts)
    cfg = {
        "org": "org",
        "project_number": 1,
        "repo": "org/app",
        "status_field": "Status",
        "status_names": STATUS_NAMES,
        "blocking_labels": BLOCKING_LABELS,
    }
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            project_sync.sync_project(cfg, graphql_fn=gql_bad)
        check("missing_option_exits", False, "expected SystemExit")
    except SystemExit as exc:
        check("missing_option_nonzero", exc.code != 0 and "Blocked" in err.getvalue(), err.getvalue())

    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = Path(tmp) / "cfg.json"
        cfg_path.write_text(json.dumps({"org": "org", "project_number": 2}), encoding="utf-8")
        loaded = project_sync.load_config(str(cfg_path))
        check("load_config_defaults", loaded["status_field"] == "Status" and loaded["repo"] is None, loaded)


def test_set_fields_dry_run():
    i_target = project_sync_intake_cases.make_board_issue("i_app_10", 10, repo="org/app")
    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = Path(tmp) / "cfg.json"
        cfg_path.write_text(
            json.dumps({"org": "org", "project_number": 1, "repo": "org/app"}),
            encoding="utf-8",
        )

        gql_dry = project_sync_intake_cases.IntakeFakeGraphQL(pages=[[i_target]])
        code, out, err = project_sync_intake_cases.run_cli(
            ["--config", str(cfg_path), "--dry-run", "set-fields", "--issue", "10", "--track", "Core", "--phase", "Build"],
            gql_dry,
        )
        check("set_fields_dry_run_exit0", code == 0, (code, err))
        check("set_fields_dry_run_zero_mutations", gql_dry.mutations == [], gql_dry.mutations)
        check(
            "set_fields_dry_run_prints_plan",
            "[dry-run]" in out and "org/app#10" in out and "Track=Core" in out and "Phase=Build" in out,
            out,
        )

        gql_json = project_sync_intake_cases.IntakeFakeGraphQL(pages=[[i_target]])
        code_j, out_j, err_j = project_sync_intake_cases.run_cli(
            ["--config", str(cfg_path), "--dry-run", "--json", "set-fields", "--issue", "10", "--track", "Core", "--phase", "Build"],
            gql_json,
        )
        parsed_j = project_sync_intake_cases._try_json(out_j)
        check(
            "set_fields_dry_run_json_clean",
            code_j == 0
            and gql_json.mutations == []
            and isinstance(parsed_j, dict)
            and parsed_j.get("item_id") == "i_app_10"
            and "[dry-run]" in err_j,
            (code_j, out_j, err_j),
        )

        gql_bad = project_sync_intake_cases.IntakeFakeGraphQL(pages=[[i_target]])
        code_b, _, err_b = project_sync_intake_cases.run_cli(
            ["--config", str(cfg_path), "--dry-run", "set-fields", "--issue", "10", "--track", "Core", "--phase", "Bogus"],
            gql_bad,
        )
        check(
            "set_fields_dry_run_validates_options",
            code_b == 1 and "project_sync: unknown Phase option: Bogus" in err_b and gql_bad.mutations == [],
            (code_b, err_b, gql_bad.mutations),
        )


def main():
    test_status_table_and_reversals()
    test_membership_pagination_and_scoping()
    test_dry_run_and_single_issue()
    test_missing_option_and_cli_config()
    test_set_fields_dry_run()
    project_sync_intake_cases.run_all(check)
    project_sync_set_fields_cases.run_all(check)
    if FAILS:
        for msg in FAILS:
            print(f"FAIL: {msg}", file=sys.stderr)
        sys.exit(1)
    print("project-sync-selftest: all checks passed")


if __name__ == "__main__":
    main()
