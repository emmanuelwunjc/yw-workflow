#!/usr/bin/env python3
"""set-fields subcommand test cases invoked by project-sync-selftest.py."""
import json
import tempfile
from pathlib import Path

from project_sync_intake_cases import (
    IntakeFakeGraphQL,
    default_fields,
    make_board_issue,
    run_cli,
)


def test_set_fields_success_and_errors(check):
    i_other = make_board_issue("i_other_10", 10, repo="org/other")
    i_target = make_board_issue("i_app_10", 10, repo="org/app")
    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = Path(tmp) / "cfg.json"
        cfg_path.write_text(
            json.dumps({"org": "org", "project_number": 1, "repo": "org/app"}),
            encoding="utf-8",
        )
        no_repo_path = Path(tmp) / "no_repo.json"
        no_repo_path.write_text(json.dumps({"org": "org", "project_number": 1}), encoding="utf-8")

        # Valid set-fields picks config repo across pages and never calls updateProjectV2Field
        gql_ok = IntakeFakeGraphQL(pages=[[i_other], [i_target]])
        code, _, err = run_cli(
            ["--config", str(cfg_path), "set-fields", "--issue", "10", "--track", "Core", "--phase", "Build"],
            gql_ok,
        )
        check("set_fields_exit0", code == 0, (code, err))
        check(
            "set_fields_updates_both_fields_of_repo",
            gql_ok.mutations == [
                ("update", "i_app_10", "fld_track", "opt_core"),
                ("update", "i_app_10", "fld_phase", "opt_build"),
            ],
            gql_ok.mutations,
        )
        check(
            "set_fields_never_calls_updateProjectV2Field",
            not any("updateProjectV2Field" in q for q in gql_ok.queries),
            gql_ok.queries,
        )

        # Valid track + unknown phase exits 1, prints exact stderr, sends ZERO mutations
        gql_bad_opt = IntakeFakeGraphQL(pages=[[i_target]])
        code_b, _, err_b = run_cli(
            ["--config", str(cfg_path), "set-fields", "--issue", "10", "--track", "Core", "--phase", "Bogus"],
            gql_bad_opt,
        )
        check("set_fields_bad_phase_exit1", code_b == 1, code_b)
        check(
            "set_fields_bad_phase_stderr",
            "project_sync: unknown Phase option: Bogus" in err_b,
            err_b,
        )
        check("set_fields_bad_phase_zero_mutations", gql_bad_opt.mutations == [], gql_bad_opt.mutations)

        # Unknown track + valid phase exits 1, prints exact stderr, sends ZERO mutations
        gql_bad_trk = IntakeFakeGraphQL(pages=[[i_target]])
        code_t, _, err_t = run_cli(
            ["--config", str(cfg_path), "set-fields", "--issue", "10", "--track", "Nope", "--phase", "Build"],
            gql_bad_trk,
        )
        check("set_fields_bad_track_exit1", code_t == 1, code_t)
        check(
            "set_fields_bad_track_stderr",
            "project_sync: unknown Track option: Nope" in err_t,
            err_t,
        )
        check("set_fields_bad_track_zero_mutations", gql_bad_trk.mutations == [], gql_bad_trk.mutations)

        # Missing field on board exits 1, prints exact stderr, sends ZERO mutations
        gql_no_fld = IntakeFakeGraphQL(pages=[[i_target]], fields=default_fields(include_track=False))
        code_f, _, err_f = run_cli(
            ["--config", str(cfg_path), "set-fields", "--issue", "10", "--track", "Core", "--phase", "Build"],
            gql_no_fld,
        )
        check("set_fields_missing_field_exit1", code_f == 1, code_f)
        check("set_fields_missing_field_stderr", "project_sync: unknown Track option: Core" in err_f, err_f)
        check("set_fields_missing_field_zero_mutations", gql_no_fld.mutations == [], gql_no_fld.mutations)

        # Issue not on board for config repo exits 1 and sends ZERO mutations
        gql_miss = IntakeFakeGraphQL(pages=[[i_other]])
        code_m, _, _ = run_cli(
            ["--config", str(cfg_path), "set-fields", "--issue", "10", "--track", "Core", "--phase", "Build"],
            gql_miss,
        )
        check("set_fields_missing_issue_exit1", code_m == 1 and gql_miss.mutations == [], (code_m, gql_miss.mutations))

        # No repo in config exits 2 with repo message and sends ZERO mutations
        gql_nr = IntakeFakeGraphQL(pages=[[i_target]])
        code_nr, _, err_nr = run_cli(
            ["--config", str(no_repo_path), "set-fields", "--issue", "10", "--track", "Core", "--phase", "Build"],
            gql_nr,
        )
        check(
            "set_fields_no_repo_exit2",
            code_nr == 2 and "repo" in err_nr.lower() and gql_nr.mutations == [],
            (code_nr, err_nr, gql_nr.mutations),
        )


def run_all(check):
    test_set_fields_success_and_errors(check)
