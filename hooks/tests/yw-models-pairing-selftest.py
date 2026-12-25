#!/usr/bin/env python3
"""In-process self-test for opposite-family reviewer auto-pairing (#809)."""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import yw_models  # noqa: E402
import yw_models_cli  # noqa: E402
import yw_models_pairing  # noqa: E402
import yw_models_scopes  # noqa: E402

_MR_SPEC = importlib.util.spec_from_file_location("model_rule", ROOT / "hooks" / "model-rule.py")
model_rule = importlib.util.module_from_spec(_MR_SPEC)
_MR_SPEC.loader.exec_module(model_rule)


def _cli(home, *args):
    buf_out, buf_err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}), mock.patch.object(sys, "argv", ["yw-models", *args]):
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            try:
                rc = yw_models_cli.main()
            except SystemExit as exc:
                rc = exc.code if isinstance(exc.code, int) else 1
    return rc, buf_out.getvalue(), buf_err.getvalue()


def _hook(home, cmd, cwd=None):
    payload = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(cwd or home)}
    buf_out, buf_err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}), mock.patch.object(sys, "argv", ["model-rule.py"]):
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))):
            with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
                try:
                    rc = model_rule.main() or 0
                except SystemExit as exc:
                    rc = exc.code if isinstance(exc.code, int) else 1
    return rc, buf_out.getvalue(), buf_err.getvalue()


def main():
    failures = []

    def check(name, cond, detail=""):
        print("%s %s" % ("PASS" if cond else "FAIL", name))
        if not cond:
            failures.append("%s: %s" % (name, detail))

    cat = yw_models.load_catalog()
    pair_claude = cat["reviewer_pairing"]["claude_family"]
    pair_non_claude = cat["reviewer_pairing"]["non_claude_family"]
    sonnet = {"agent": "claude", "model": "sonnet", "effort": "medium", "surface": "terminal"}
    hydro = {"agent": "antigravity", "model": "gemini-4-hydrogen", "effort": "medium", "surface": "terminal"}
    tp_claude = {"agent": "antigravity", "model": "claude-sonnet-5-5-high", "effort": "", "surface": "terminal"}
    review_claude = "orca worktree create --name review-1 --agent claude --model sonnet --effort medium --surface terminal"
    review_hydro = "orca worktree create --name review-1 --agent antigravity --model gemini-4-hydrogen --effort medium --surface terminal"

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)

        # 1. Both directions: default claude worker -> antigravity reviewer; antigravity worker -> claude reviewer
        check("pinned_roles has worker only", set(cat["pinned_roles"]) == {"worker"}, cat["pinned_roles"])
        eff0 = yw_models.resolve(cat, {})
        check("default claude worker pairs reviewer to antigravity",
              eff0["roles"]["reviewer"] == pair_claude and yw_models.role_quota(eff0["roles"]["reviewer"], cat) == "agy",
              eff0["roles"]["reviewer"])
        rc_s0, out_s0, _ = _cli(home, "show")
        rc_f0, out_f0, _ = _cli(home, "flags", "reviewer", "--json")
        check("cli show + flags reviewer agree on default pair",
              rc_s0 == 0 and "reviewer      antigravity" in out_s0 and rc_f0 == 0 and json.loads(out_f0)["spec"] == pair_claude,
              out_s0 + out_f0)
        check("model-rule allows paired antigravity reviewer and blocks claude reviewer",
              _hook(home, review_hydro)[0] == 0 and _hook(home, review_claude)[0] == 2)

        _cli(home, "set", "worker", "antigravity", "gemini-4-hydrogen", "medium", "--surface", "terminal", "--no-automations")
        eff1 = yw_models.load_effective(home=home)
        check("antigravity worker pairs reviewer to claude",
              eff1["roles"]["reviewer"] == pair_non_claude and yw_models.role_quota(eff1["roles"]["reviewer"], cat) == "anthropic",
              eff1["roles"]["reviewer"])
        rc_f1, out_f1, _ = _cli(home, "flags", "reviewer", "--json")
        check("pick_flags_spec and cli flags agree on claude reviewer",
              yw_models.pick_flags_spec("reviewer", home=home)["spec"] == pair_non_claude
              and rc_f1 == 0 and json.loads(out_f1)["spec"] == pair_non_claude,
              out_f1)
        check("model-rule allows paired claude reviewer and blocks antigravity reviewer",
              _hook(home, review_claude)[0] == 0 and _hook(home, review_hydro)[0] == 2)

        # 2. Third-party Claude on Antigravity classifies as claude_family -> pairs to Gemini, never Claude
        check("is_claude_family true for third-party Claude on Antigravity",
              yw_models.is_claude_family(tp_claude, cat)
              and yw_models_pairing.pair_reviewer(tp_claude, cat) == pair_claude)
        eff_tp = yw_models.resolve(cat, {"overrides": {"worker": tp_claude}})
        check("third-party Claude worker resolves reviewer to Gemini",
              eff_tp["roles"]["reviewer"] == pair_claude, eff_tp["roles"]["reviewer"])

        # 3. Scoped overrides: single, multi-spec list (union + chosen), explicit scoped/global override wins
        repo_dir = home / "repo"
        repo_dir.mkdir()
        scope_ctx = {"repo": "example-org/sample-web", "cwd": str(repo_dir), "worktree": None, "project": "sample"}
        state_sc1 = {"scoped_overrides": [{"match": {"repo": "example-org/sample-web"}, "roles": {"worker": hydro}}]}
        Path(home, ".yw-models.json").write_text(json.dumps(state_sc1), encoding="utf-8")
        eff_sc1 = yw_models.load_effective(home=home)
        check("scoped single worker pairs reviewer in allowed_role_specs_for_scope and pick_flags_spec",
              yw_models_scopes.allowed_role_specs_for_scope(eff_sc1, "reviewer", scope_ctx) == [pair_non_claude]
              and yw_models.pick_flags_spec("reviewer", repo="example-org/sample-web", home=home)["spec"] == pair_non_claude)

        state_sc2 = {"scoped_overrides": [{"match": {"repo": "example-org/sample-web"}, "roles": {"worker": [sonnet, hydro]}}]}
        Path(home, ".yw-models.json").write_text(json.dumps(state_sc2), encoding="utf-8")
        eff_sc2 = yw_models.load_effective(home=home)
        check("scoped worker list yields union of pairs in allowed_role_specs_for_scope",
              yw_models_scopes.allowed_role_specs_for_scope(eff_sc2, "reviewer", scope_ctx) == [pair_claude, pair_non_claude])
        p0 = yw_models.pick_flags_spec("reviewer", repo="example-org/sample-web", seed="0", home=home)["spec"]
        p1 = yw_models.pick_flags_spec("reviewer", repo="example-org/sample-web", seed="1", home=home)["spec"]
        check("scoped worker list pairs chosen worker per seed", p0 == pair_claude and p1 == pair_non_claude, (p0, p1))

        state_sc3 = {"scoped_overrides": [{"match": {"repo": "example-org/sample-web"}, "roles": {"worker": hydro, "reviewer": hydro}}]}
        Path(home, ".yw-models.json").write_text(json.dumps(state_sc3), encoding="utf-8")
        check("explicit scoped reviewer wins over pairing",
              yw_models.pick_flags_spec("reviewer", repo="example-org/sample-web", home=home)["spec"] == hydro)

        state_sc4 = {"overrides": {"reviewer": hydro},
                     "scoped_overrides": [{"match": {"repo": "example-org/sample-web"}, "roles": {"worker": hydro}}]}
        Path(home, ".yw-models.json").write_text(json.dumps(state_sc4), encoding="utf-8")
        check("explicit global reviewer override wins over scoped worker pairing",
              yw_models.pick_flags_spec("reviewer", repo="example-org/sample-web", home=home)["spec"] == hydro)

        # 4. Trial and role_pools: reviewer lookup pairs to base worker and never advances trial slots; role_pools.reviewer wins
        trial_state = {"trial": dict(cat["trials"]["builder-ab"], position=0), "role_pools": {"worker": [sonnet, hydro]}}
        Path(home, ".yw-models.json").write_text(json.dumps(trial_state), encoding="utf-8")
        r_tr = yw_models.pick_flags_spec("reviewer", project="twenty", home=home)
        after_trial = yw_models.load_state(home=home)["trial"]
        check("reviewer lookup pairs to base worker and does not advance trial slot",
              r_tr["spec"] == pair_claude and after_trial["position"] == 0, (r_tr, after_trial))
        pool_rev_state = {"role_pools": {"reviewer": [sonnet, hydro]}}
        eff_pr = yw_models.resolve(cat, pool_rev_state)
        check("explicit role_pools.reviewer wins over automatic pairing",
              yw_models.allowed_role_specs(eff_pr, "reviewer") == [sonnet, hydro])

        # 5. Manual override + reset restores automatic pairing
        _cli(home, "reset", "--no-automations")
        _cli(home, "set", "worker", "antigravity", "gemini-4-hydrogen", "medium", "--no-automations")
        _cli(home, "set", "reviewer", "antigravity", "gemini-4-hydrogen", "high", "--no-automations")
        check("manual set reviewer overrides pairing",
              yw_models.load_effective(home=home)["roles"]["reviewer"]["effort"] == "high")
        _cli(home, "reset", "reviewer", "--no-automations")
        check("reset reviewer restores automatic pairing",
              yw_models.load_effective(home=home)["roles"]["reviewer"] == pair_non_claude)

        # 6. Single-role failover worker --quota anthropic and --quota agy never leave reviewer on exhausted quota
        _cli(home, "reset", "--no-automations")
        rc_fa, _, _ = _cli(home, "failover", "worker", "--quota", "anthropic", "--no-automations")
        eff_fa = yw_models.load_effective(home=home)
        check("failover worker --quota anthropic moves worker and reviewer off anthropic",
              rc_fa == 0 and yw_models.role_quota(eff_fa["roles"]["worker"], cat) == "agy"
              and yw_models.role_quota(eff_fa["roles"]["reviewer"], cat) == "agy"
              and _hook(home, review_hydro)[0] == 0 and _hook(home, review_claude)[0] == 2,
              eff_fa["roles"]["reviewer"])

        # Precondition for --quota agy: worker sits on antigravity (e.g. high effort or builder-ab trial)
        _cli(home, "reset", "--no-automations")
        _cli(home, "set", "worker", "antigravity", "gemini-4-hydrogen", "high", "--no-automations")
        rc_fg, _, _ = _cli(home, "failover", "worker", "--quota", "agy", "--no-automations")
        eff_fg = yw_models.load_effective(home=home)
        check("failover worker --quota agy moves worker and reviewer off agy",
              rc_fg == 0 and yw_models.role_quota(eff_fg["roles"]["worker"], cat) == "anthropic"
              and yw_models.role_quota(eff_fg["roles"]["reviewer"], cat) == "anthropic"
              and _hook(home, review_claude)[0] == 0 and _hook(home, review_hydro)[0] == 2,
              eff_fg["roles"]["reviewer"])

        # 7. Sequential both-quotas exhaustion: anthropic -> agy, and agy -> anthropic
        st_ab = {}
        yw_models.apply_failover(cat, st_ab, "worker", quota="anthropic")
        rev_ab = dict(st_ab["overrides"]["reviewer"])
        second_ab = yw_models.apply_failover(cat, st_ab, "worker", quota="agy")
        check("sequential anthropic then agy does not loop and keeps reviewer override",
              second_ab is None and st_ab["overrides"]["reviewer"] == rev_ab, st_ab)

        st_ba = {"overrides": {"worker": dict(hydro, effort="high")}}
        yw_models.apply_failover(cat, st_ba, "worker", quota="agy")
        rev_ba = dict(st_ba["overrides"]["reviewer"])
        second_ba = yw_models.apply_failover(cat, st_ba, "worker", quota="anthropic")
        check("sequential agy then anthropic does not loop and keeps reviewer override",
              second_ba is None and st_ba["overrides"]["reviewer"] == rev_ba, st_ba)

        # 8. A reviewer pool in state on a worker failover (#827)
        mixed = [dict(pair_non_claude, weight=1), dict(pair_claude, weight=1)]

        def pooled(entries):
            return {"preset": "claude", "role_pools": {"reviewer": [dict(e) for e in entries]}}

        def no_reviewer_override(st):
            return "reviewer" not in st.get("overrides", {})

        st_mix = pooled(mixed)
        yw_models.apply_failover(cat, st_mix, "worker", quota="anthropic")
        check("mixed reviewer pool keeps the entries off the used-up quota and gets no override",
              st_mix.get("role_pools") == {"reviewer": mixed[1:]} and no_reviewer_override(st_mix), st_mix)
        st_off = pooled(mixed[1:])
        yw_models.apply_failover(cat, st_off, "worker", quota="anthropic")
        check("antigravity-only reviewer pool stays unchanged",
              st_off.get("role_pools") == {"reviewer": mixed[1:]} and no_reviewer_override(st_off), st_off)
        st_on = pooled(mixed[:1])
        yw_models.apply_failover(cat, st_on, "worker", quota="anthropic")
        check("claude-only reviewer pool is removed and the reviewer is overridden",
              "role_pools" not in st_on and not no_reviewer_override(st_on), st_on)

        for label, start in (("mixed", mixed), ("antigravity-only", mixed[1:])):
            for quota in ("anthropic", None):
                st_all = pooled(start)
                yw_models.apply_failover_all(cat, st_all, quota=quota)
                first = no_reviewer_override(st_all)
                yw_models.apply_failover_all(cat, st_all, quota=quota)
                check("failover all twice, quota %s, leaves the %s pool off the used-up quota" % (quota, label),
                      first and no_reviewer_override(st_all)
                      and st_all.get("role_pools") == {"reviewer": mixed[1:]}, st_all)

    if failures:
        sys.stderr.write("\n".join(failures) + "\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
