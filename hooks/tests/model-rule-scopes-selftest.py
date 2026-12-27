#!/usr/bin/env python3
"""Self-test for config-driven scoped_overrides in yw-models and model-rule.py."""
import datetime
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = str(ROOT / "hooks" / "model-rule.py")
CLI = str(ROOT / "tools" / "yw-models")
START_WORKER = str(ROOT / "skills" / "space-cleanup" / "start_worker.py")
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "hooks"))
import yw_models

ALLOW, BLOCK = 0, 2
SONNET = {"agent": "claude", "model": "sonnet", "effort": "high", "surface": "terminal"}
SONNET_CHAT = {"agent": "claude", "model": "sonnet", "effort": "high", "surface": "chat"}
OPUS = {"agent": "claude", "model": "opus", "effort": "high", "surface": "terminal"}
HAIKU = {"agent": "claude", "model": "haiku", "effort": "", "surface": "terminal"}
HYDRO = {"agent": "antigravity", "model": "gemini-4-hydrogen", "effort": "medium", "surface": "terminal"}
PINNED = {**SONNET, "effort": "medium"}
AGY_W = "--agent antigravity --model gemini-4-hydrogen --effort medium --surface terminal"
CL_SONNET = "--agent claude --model sonnet --effort high --surface terminal"
CL_OPUS = "--agent claude --model opus --effort high --surface terminal"
CL_HAIKU = "--agent claude --model haiku --surface terminal"
W_OK = {"match": {"repo": "example-org/sample-web"}, "roles": {"worker": SONNET}}

MALFORMED_STATES = [
    ("non-list", {}),
    ("non-dict rule", ["bad"]),
    ("unknown rule key", [{**W_OK, "extra": 1}]),
    ("non-str id", [{**W_OK, "id": 123}]),
    ("non-str note", [{**W_OK, "note": 123}]),
    ("missing match", [{"roles": {"worker": SONNET}}]),
    ("empty match", [{"match": {}, "roles": {"worker": SONNET}}]),
    ("unknown matcher key", [{"match": {"branch": "main"}, "roles": {"worker": SONNET}}]),
    ("empty repo", [{"match": {"repo": ""}, "roles": {"worker": SONNET}}]),
    ("dotgit repo", [{"match": {"repo": "example-org/.git"}, "roles": {"worker": SONNET}}]),
    ("bad project whitespace", [{"match": {"project": "bad proj"}, "roles": {"worker": SONNET}}]),
    ("empty roles", [{"match": {"repo": "example-org/sample-web"}, "roles": {}}]),
    ("unsupported subagent", [{"match": {"repo": "example-org/sample-web"}, "roles": {"subagent": SONNET}}]),
    ("unsupported automation", [{"match": {"repo": "example-org/sample-web"}, "roles": {"automation": SONNET}}]),
    ("unsupported bot", [{"match": {"repo": "example-org/sample-web"}, "roles": {"bot": SONNET}}]),
    ("invalid effort", [{"match": {"repo": "example-org/sample-web"}, "roles": {"worker": {**SONNET, "effort": "max"}}}]),
    ("invalid surface", [{"match": {"repo": "example-org/sample-web"}, "roles": {"worker": {**SONNET, "surface": "web"}}}]),
    ("invalid until", [{**W_OK, "until": "2026-99-99"}]),
    ("nul byte path", [{"match": {"cwd_prefix": "/tmp/a\x00b"}, "roles": {"worker": SONNET}}]),
]
BAD_PREFIXES = ["/", "/Users", "/home", "~", "~/", "~/..", "/tmp", "/private/tmp", "/private", "/var", "relative/path"]


def init_git(path, origin=None):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(path), check=True)
    if origin:
        subprocess.run(["git", "remote", "add", "origin", origin], cwd=str(path), check=True)


def lookup_cases(check, tmp):
    """Which settings files the loader reads. Each case is its own process, with its own HOME."""
    code = ("import json,sys; sys.path.insert(0,%r); import yw_models_scopes as s\n"
            "for _ in range(3): got={k: p.get('repo') for k, p in s._load_projects_entries()}\n"
            "print(json.dumps(got))") % str(ROOT / "tools")

    def put(folder, repo):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "projects.json").write_text(json.dumps({"projects": {"demo": {"repo": repo}}}), encoding="utf-8")
        return folder

    def load(**extra):
        env = {k: v for k, v in os.environ.items() if k not in ("PROJECTS_JSON", "BOT_HOME", "ORCA_BOTS_DIR")}
        env.update(HOME=str(tmp), USERPROFILE=str(tmp), **{k: str(v) for k, v in extra.items()})
        p = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
        return json.loads(p.stdout or "null"), p.stderr.splitlines()

    check("no settings file: nothing from the public sample", load() == ({}, []), load())
    put(tmp / ".orca" / "bots" / "b", "o/bot")
    check("no BOT_HOME: the entry of a bot file", load() == ({"demo": "o/bot"}, []), load())
    own = put(tmp / "own", "o/own")
    check("BOT_HOME wins over another bot file", load(BOT_HOME=own) == ({"demo": "o/own"}, []), load(BOT_HOME=own))
    moved = put(tmp / "moved" / "c", "o/moved").parent
    check("ORCA_BOTS_DIR moves the folder", load(ORCA_BOTS_DIR=moved) == ({"demo": "o/moved"}, []))
    got, err = load(PROJECTS_JSON=tmp / "none.json", BOT_HOME=own)
    check("missing PROJECTS_JSON: no entry, one stderr line", got == {} and len(err) == 1 and "none.json" in err[0], err)
    (tmp / "bad.json").write_text("{", encoding="utf-8")
    check("bad JSON stays silent", load(PROJECTS_JSON=tmp / "bad.json") == ({}, []))


def main():
    failures, passed = [], 0

    def check(name, cond, detail=""):
        nonlocal passed
        if cond:
            passed += 1
        else:
            failures.append("%s%s" % (name, (": " + str(detail)) if detail else ""))

    with tempfile.TemporaryDirectory() as raw_tmp:
        tmp = os.path.realpath(raw_tmp)
        home = Path(tmp, "home")
        home.mkdir()
        orig_home, orig_pj = os.environ.get("HOME"), os.environ.get("PROJECTS_JSON")
        orig_profile, orig_orca = os.environ.get("USERPROFILE"), os.environ.get("ORCA_CLI_COMMAND")
        state_file, bin_dir, orca_log = home / ".yw-models.json", Path(tmp, "bin"), Path(tmp, "orca.log")
        fake_orca = str(bin_dir / "orca")
        bin_dir.mkdir()

        local_repos = {"result": {"repos": [
            {"id": "rid-sample", "path": "/nonexistent/sample", "displayName": "sample-web",
             "gitRemoteIdentity": {"canonicalKey": "github.com/example-org/sample-web"}},
            {"id": "rid-dup-1", "path": "/nonexistent/dup1", "displayName": "dup-repo",
             "gitRemoteIdentity": {"canonicalKey": "github.com/example-org/dup-one"}},
            {"id": "rid-dup-2", "path": "/nonexistent/dup2", "displayName": "dup-repo",
             "gitRemoteIdentity": {"canonicalKey": "github.com/example-org/dup-two"}},
        ]}}
        remote_repos = {"result": {"repos": [
            {"id": "rid-rem-sample", "path": str(Path(tmp, "local_bait")), "displayName": "remote-sample",
             "gitRemoteIdentity": {"canonicalKey": "github.com/example-org/sample-web"}},
            {"id": "rid-rem-nogri", "path": str(Path(tmp, "local_bait")), "displayName": "remote-nogri"},
        ]}}
        Path(bin_dir, "orca").write_text(
            "#!/usr/bin/env python3\nimport json, os, sys\nargs = sys.argv[1:]\n"
            "with open(os.environ['ORCA_LOG'], 'a') as f: f.write(json.dumps(args) + '\\n')\n"
            "if args[:2] == ['repo', 'list']:\n"
            "    env_name = args[args.index('--environment') + 1] if '--environment' in args else ''\n"
            "    print(os.environ['REMOTE_REPOS' if env_name else 'LOCAL_REPOS']); sys.exit(0)\n"
            "if args[:2] == ['terminal', 'list']: print('{\"result\":{\"terminals\":[]}}'); sys.exit(0)\n"
            "sys.exit(0)\n", encoding="utf-8")
        Path(bin_dir, "orca").chmod(0o755)
        Path(bin_dir, "gh").write_text(
            "#!/usr/bin/env python3\nimport json, sys\n"
            "if sys.argv[1:2] == ['api']:\n"
            "    revs = [{'state': 'COMMENTED', 'body': 'BLOCK 1', 'submitted_at': f'2026-12-0{i}T00:00:00Z', "
            "'user': {'login': 'yiming-reviewer[bot]'}} for i in range(1, 5)]\n"
            "    print(json.dumps([revs] if '--slurp' in sys.argv else revs)); sys.exit(0)\n"
            "sys.exit(2)\n", encoding="utf-8")
        Path(bin_dir, "gh").chmod(0o755)

        sample_repo, other_repo, wt_match = Path(tmp, "sample-web"), Path(tmp, "other-web"), Path(tmp, "wt_matched")
        init_git(sample_repo, "https://github.com/example-org/sample-web.git")
        init_git(other_repo, "https://github.com/example-org/other-web.git")
        init_git(wt_match, "https://github.com/example-org/other-web.git")
        init_git(Path(tmp, "local_bait"), "https://github.com/example-org/sample-web.git")

        bot_dir, bot_dir2 = home / ".orca" / "bots" / "sample-bot", home / ".orca" / "bots" / "sample-bot2"
        bot_dir.mkdir(parents=True)
        bot_dir2.mkdir(parents=True)
        sym_in, outside_dir = Path(tmp, "sym_in_bot"), Path(tmp, "outside")
        sym_in.symlink_to(bot_dir)
        outside_dir.mkdir()
        sym_out = bot_dir / "escape_link"
        sym_out.symlink_to(outside_dir)

        proj_json = Path(tmp, "projects.json")
        proj_json.write_text(json.dumps({"projects": {
            "sample": {"repo": "example-org/sample-web", "orca_repo_id": "rid-proj",
                       "orca_repo_ids": {"RemoteHost": "rid-rem-proj"}},
            "other": {"repo": "example-org/other-web"},
            "ambig-a": {"repo": "example-org/shared-name"},
            "ambig-b": {"repo": "other-org/shared-name"},
        }}), encoding="utf-8")

        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), PROJECTS_JSON=str(proj_json), ORCA_LOG=str(orca_log),
                   ORCA_CLI_COMMAND=fake_orca, LOCAL_REPOS=json.dumps(local_repos), REMOTE_REPOS=json.dumps(remote_repos),
                   PATH=str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))

        def run_hook(cmd, cwd=None, agy=False):
            use_cwd = str(cwd or tmp)
            if agy:
                payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": cmd, "Cwd": use_cwd}}}
                p = subprocess.run([sys.executable, HOOK, "--agy"], env=env, capture_output=True, text=True, cwd=use_cwd, input=json.dumps(payload))
                out = json.loads(p.stdout) if p.stdout.strip() else {}
                return (BLOCK if out.get("decision") == "deny" else ALLOW), out.get("reason", ""), p.stderr
            payload = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": use_cwd}
            p = subprocess.run([sys.executable, HOOK], env=env, capture_output=True, text=True, cwd=use_cwd, input=json.dumps(payload))
            return p.returncode, p.stderr.strip(), p.stderr

        def ywm(*args):
            return subprocess.run([CLI, *args], env=env, capture_output=True, text=True)

        try:
            os.environ["HOME"], os.environ["USERPROFILE"] = str(home), str(home)
            os.environ["PROJECTS_JSON"], os.environ["ORCA_CLI_COMMAND"] = str(proj_json), fake_orca
            # 1. Malformed scoped_overrides fail closed in resolve() and load_effective(strict=False)
            for label, bad_val in MALFORMED_STATES:
                bad_state = {"scoped_overrides": bad_val}
                try:
                    yw_models.resolve(state=bad_state)
                    check("malformed raises ValueError: " + label, False)
                except ValueError:
                    check("malformed raises ValueError: " + label, True)
                state_file.write_text(json.dumps(bad_state), encoding="utf-8")
                eff_fb = yw_models.load_effective(home=home, strict=False)
                check("load_effective fallback on " + label, eff_fb["roles"]["worker"] == PINNED and not eff_fb.get("scoped_overrides"))
            for bad_pfx in BAD_PREFIXES + [str(home), str(home.parent)]:
                try:
                    yw_models.resolve(state={"scoped_overrides": [{"match": {"cwd_prefix": bad_pfx}, "roles": {"worker": SONNET}}]})
                    check("rejects unsafe prefix: " + bad_pfx, False)
                except ValueError:
                    check("rejects unsafe prefix: " + bad_pfx, True)
            try:
                yw_models.resolve(state={"preset": "agy-week", "previous_preset": "claude", "until": "2000-01-01",
                                         "scoped_overrides": [{"match": {"repo": "example-org/.git"}, "roles": {"worker": SONNET}}]})
                check("expired top-level until validates scoped_overrides", False)
            except ValueError:
                check("expired top-level until validates scoped_overrides", True)

            # 2. Scope matching, remote detection, worktree_prefix, cd tracking, and role isolation
            tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
            state_cfg = {
                "preset": "claude", "previous_preset": "claude", "until": "2000-01-01",
                "scoped_overrides": [
                    {"id": "expired-rule", "until": "2020-01-01", "match": {"repo": "example-org/other-web"}, "roles": {"worker": HAIKU}},
                    {"id": "bot-scope", "note": "sample bot", "until": tomorrow,
                     "match": {"cwd_prefix": "~/.orca/bots/sample-bot"}, "roles": {"worker": [SONNET, SONNET_CHAT]}},
                    {"id": "repo-scope", "match": {"repo": ["Example-Org/Sample-Web.git", "example-org/third-web"]}, "roles": {"worker": SONNET}},
                    {"id": "wt-scope", "match": {"worktree_prefix": str(wt_match)}, "roles": {"worker": HAIKU}},
                    {"id": "conj-scope", "match": {"project": "other", "cwd_prefix": str(other_repo)}, "roles": {"worker": HAIKU}},
                ],
            }
            state_file.write_text(json.dumps(state_cfg), encoding="utf-8")
            eff = yw_models.load_effective(home=home)
            check("expired rule omitted while active remain",
                  len(eff.get("scoped_overrides") or []) == 4 and all(r.get("id") != "expired-rule" for r in eff["scoped_overrides"]),
                  eff.get("scoped_overrides"))

            bash_cases = [
                ("repo --repo owner/repo", ALLOW, f"orca agent launch --repo example-org/sample-web {CL_SONNET}", tmp),
                ("repo bare via projects.json", ALLOW, f"orca agent launch --repo sample {CL_SONNET}", tmp),
                ("repo bare via orca displayName", ALLOW, f"orca agent launch --repo sample-web {CL_SONNET}", tmp),
                ("repo name: prefix", ALLOW, f"orca agent launch --repo name:sample-web {CL_SONNET}", tmp),
                ("repo path: prefix", ALLOW, f"orca agent launch --repo path:{sample_repo} {CL_SONNET}", tmp),
                ("repo bare ambiguous projects.json blocked", BLOCK, f"orca agent launch --repo shared-name {CL_SONNET}", tmp),
                ("repo bare ambiguous orca displayName blocked", BLOCK, f"orca agent launch --repo dup-repo {CL_SONNET}", tmp),
                ("repo --repo id:proj", ALLOW, f"orca agent launch --repo id:rid-proj {CL_SONNET}", tmp),
                ("worktree id with orca_repo_ids", ALLOW, f"orca agent launch --worktree id:rid-rem-proj::/w {CL_SONNET}", tmp),
                ("worktree path local repo", ALLOW, f"orca agent launch --worktree path:{sample_repo} {CL_SONNET}", tmp),
                ("local cwd git origin", ALLOW, f"orca agent launch {CL_SONNET}", sample_repo),
                ("global --environment RemoteHost remote worker-start", ALLOW,
                 "orca --environment RemoteHost orchestration worker-start --repo id:rid-rem-sample --agent claude --model sonnet --effort high --spec x", tmp),
                ("remote nogri never reads local bait path", BLOCK,
                 "orca --environment RemoteHost orchestration worker-start --repo id:rid-rem-nogri --agent claude --model sonnet --effort high --spec x", tmp),
                ("pairing-code only skips local daemon and fails closed", BLOCK,
                 "orca orchestration worker-start --pairing-code 1234 --repo id:rid-sample --agent claude --model sonnet --effort high --spec x", tmp),
                ("--environment local treated as local", BLOCK,
                 "orca orchestration worker-start --environment local --repo example-org/sample-web --agent claude --model sonnet --effort high --spec x", tmp),
                ("cwd_prefix bot dir allows terminal", ALLOW, f"orca agent launch {CL_SONNET}", bot_dir),
                ("cwd_prefix bot dir allows chat list spec", ALLOW,
                 "orca orchestration worker-start --agent claude --model sonnet --effort high --spec x", bot_dir),
                ("cwd_prefix symlink inside matches", ALLOW, f"orca agent launch {CL_SONNET}", sym_in),
                ("cwd_prefix symlink outside blocked", BLOCK, f"orca agent launch {CL_SONNET}", sym_out),
                ("cwd_prefix boundary sample-bot2 blocked", BLOCK, f"orca agent launch {CL_SONNET}", bot_dir2),
                ("worktree_prefix path: matches", ALLOW, f"orca agent launch --worktree path:{wt_match} {CL_HAIKU}", tmp),
                ("worktree_prefix id::abs matches", ALLOW, f"orca agent launch --worktree id:other::{wt_match} {CL_HAIKU}", tmp),
                ("worktree_prefix id::rel fails closed", BLOCK, f"orca agent launch --worktree id:other::rel {CL_HAIKU}", tmp),
                ("worktree_prefix current git root matches", ALLOW, f"orca agent launch --worktree current {CL_HAIKU}", wt_match),
                ("worktree_prefix create fails closed", BLOCK, f"orca worktree create --name w-1 {CL_HAIKU}", wt_match),
                ("worktree_prefix new-child fails closed", BLOCK,
                 "orca orchestration worker-start --on RemoteHost --worktree new-child --agent claude --model haiku --spec x", wt_match),
                ("worktree_prefix remote fails closed", BLOCK,
                 f"orca orchestration worker-start --on RemoteHost --worktree path:{wt_match} --agent claude --model haiku --spec x", wt_match),
                ("multi-key conjunction AND matches", ALLOW, f"orca agent launch --repo example-org/other-web {CL_HAIKU}", other_repo),
                ("multi-key conjunction partial match blocked", BLOCK, f"orca agent launch --repo example-org/other-web {CL_HAIKU}", tmp),
                ("role isolation reviewer stays global", BLOCK, f"orca worktree create --name review-1 {CL_SONNET}", sample_repo),
                ("non-matching repo blocked", BLOCK, f"orca agent launch --repo example-org/other-web {CL_SONNET}", other_repo),
                ("cd escape from matched cwd blocked", BLOCK, f"cd {other_repo} && orca agent launch {CL_SONNET}", bot_dir),
                ("cd + subst escape blocked", BLOCK, f"cd {other_repo} && out=$(orca agent launch {CL_SONNET})", bot_dir),
                ("cd $DIR dynamic blocked with no traceback", BLOCK, f"cd $DIR && orca agent launch {CL_SONNET}", bot_dir),
                ("cd - blocked", BLOCK, f"cd - && orca agent launch {CL_SONNET}", bot_dir),
                ("pushd blocked", BLOCK, f"pushd {other_repo} && orca agent launch {CL_SONNET}", bot_dir),
                ("popd blocked", BLOCK, f"popd && orca agent launch {CL_SONNET}", bot_dir),
                ("subshell cd restores cwd", ALLOW, f"(cd {other_repo} && ls); orca agent launch {CL_SONNET}", bot_dir),
                ("chained scoped + unscoped blocks unscoped", BLOCK,
                 f"orca agent launch --repo example-org/sample-web {CL_SONNET} && orca agent launch --repo example-org/other-web {CL_SONNET}", tmp),
                ("4-round YW_ESCALATE from scoped sonnet -> opus", ALLOW,
                 f"YW_ESCALATE=example-org/sample-web#12 orca agent launch --repo example-org/sample-web {CL_OPUS}", tmp),
            ]
            for label, want, cmd, cwd in bash_cases:
                rc, reason, err = run_hook(cmd, cwd=cwd)
                check(label, rc == want and "Traceback" not in err and (want != BLOCK or len(reason.splitlines()) == 1),
                      f"want={want} got={rc} err={err!r}")

            rc_agy, _, err_agy = run_hook(f"orca agent launch --repo example-org/sample-web {CL_SONNET}", cwd=tmp, agy=True)
            check("agy mode allows scoped override", rc_agy == ALLOW and "Traceback" not in err_agy, err_agy)
            rc_agy_cd, _, err_agy_cd = run_hook(f"cd {other_repo} && orca agent launch {CL_SONNET}", cwd=bot_dir, agy=True)
            check("agy mode blocks cd escape", rc_agy_cd == BLOCK and "Traceback" not in err_agy_cd, err_agy_cd)

            orca_log.unlink(missing_ok=True)
            run_hook("orca --environment RemoteHost orchestration worker-start --repo id:rid-rem-sample --agent claude --model sonnet --effort high --spec x", cwd=tmp)
            logged = [json.loads(ln) for ln in orca_log.read_text(encoding="utf-8").splitlines()] if orca_log.exists() else []
            check("remote repo list passed --environment RemoteHost", any("--environment" in c and "RemoteHost" in c for c in logged), logged)

            state_file.write_text(json.dumps({"preset": "claude"}), encoding="utf-8")
            orca_log.unlink(missing_ok=True)
            run_hook(f"orca agent launch --repo id:rid-sample {AGY_W}", cwd=sample_repo)
            check("empty scoped_overrides calls orca zero times", not orca_log.exists() or not orca_log.read_text().strip())

            # 3. pick_flags_spec, CLI flags (--repo=), trial skip, failover precedence, cmd_use / expired preservation
            state_file.write_text(json.dumps({
                **state_cfg,
                "trial": {"name": "ab", "project": "sample", "role": "worker", "count": 4, "position": 1, "roles": [HAIKU, HYDRO]},
            }), encoding="utf-8")
            p_repo = yw_models.pick_flags_spec("worker", repo="example-org/sample-web", home=home)
            check("pick_flags_spec repo scoped_override", p_repo["spec"] == SONNET and p_repo["source"] == "scoped_override", p_repo)
            p_esc = yw_models.pick_flags_spec("worker", repo="example-org/sample-web", home=home, rounds=4)
            check("pick_flags_spec 4-round escalation", p_esc["spec"] == OPUS and p_esc["source"] == "escalation" and p_esc["escalated"], p_esc)
            p_proj = yw_models.pick_flags_spec("worker", project="sample", home=home)
            check("pick_flags_spec resolves repo from project", p_proj["spec"] == SONNET and p_proj["source"] == "scoped_override", p_proj)
            check("trial not advanced when scoped wins", yw_models.load_state(home)["trial"]["position"] == 1)
            p_pick_ok = yw_models.pick_flags_spec("worker", cwd=str(bot_dir), agent="claude", home=home)
            check("pick_flags_spec --pick matching agent", p_pick_ok["spec"] == SONNET, p_pick_ok)
            try:
                yw_models.pick_flags_spec("worker", cwd=str(bot_dir), agent="codex", home=home)
                check("pick_flags_spec --pick mismatch raises ValueError", False)
            except ValueError:
                check("pick_flags_spec --pick mismatch raises ValueError", True)
            p_wt = yw_models.pick_flags_spec("worker", cwd=str(wt_match), home=home)
            check("pick_flags_spec worktree_prefix resolves to None", p_wt["spec"] == PINNED and p_wt["source"] == "preset", p_wt)

            r_cli_eq = ywm("flags", "worker", "--repo=example-org/sample-web", "--json")
            check("cli flags accepts --repo=", r_cli_eq.returncode == 0 and json.loads(r_cli_eq.stdout)["source"] == "scoped_override", r_cli_eq.stderr)

            check("failover CLI applies", ywm("failover", "worker", "--quota", "anthropic", "--no-automations").returncode == 0)
            check("failover blocks scoped haiku in hook", run_hook(f"orca agent launch --worktree path:{wt_match} {CL_HAIKU}", cwd=tmp)[0] == BLOCK)
            check("failover allows failover hydrogen in hook", run_hook(f"orca agent launch --worktree path:{wt_match} {AGY_W}", cwd=tmp)[0] == ALLOW)
            p_fo = yw_models.pick_flags_spec("worker", repo="example-org/other-web", cwd=str(other_repo), home=home)
            check("failover overrides scoped_overrides in pick_flags_spec", p_fo["spec"] == HYDRO and p_fo["source"] != "scoped_override", p_fo)

            state_file.write_text(json.dumps(state_cfg), encoding="utf-8")
            check("cmd_use preserves scoped_overrides", ywm("use", "claude", "--no-automations").returncode == 0
                  and len(yw_models.load_state(home).get("scoped_overrides") or []) == 5)
            state_file.write_text(json.dumps(state_cfg), encoding="utf-8")
            check("expired reset preserves scoped_overrides", ywm("reset", "cli", "--no-automations").returncode == 0
                  and len(yw_models.load_state(home).get("scoped_overrides") or []) == 5)

            # 4. start_worker.py pass-through
            lookup_cases(check, Path(tmp, "lookup"))
            state_file.write_text(json.dumps(state_cfg), encoding="utf-8")
            env["PROJECTS_JSON"] = str(Path(tmp, "none.json"))  # this command loads the entries more than once
            rc, _, err = run_hook(f"orca agent launch --repo sample-web {CL_SONNET}")
            check("missing PROJECTS_JSON: the hook works, one line", rc == ALLOW and err.count("none.json") == 1, (rc, err))
            env["PROJECTS_JSON"] = str(proj_json)
            sw = subprocess.run([
                sys.executable, START_WORKER, "--remote",
                "orca", "orchestration", "worker-start", "--on", "RemoteHost", "--repo", "example-org/sample-web",
                "--agent", "claude", "--model", "sonnet", "--effort", "high", "--spec", "x",
                "--local", "orca", "agent", "launch", "--repo", "example-org/sample-web",
                "--agent", "claude", "--model", "sonnet", "--effort", "high", "--surface", "terminal",
            ], env=env, capture_output=True, text=True, cwd=str(tmp))
            check("start_worker pass-through allows scoped commands", sw.returncode == 0 and "Blocked by the model rule" not in sw.stderr, sw.stderr)
            sw_bad = subprocess.run([
                sys.executable, START_WORKER, "--remote",
                "orca", "orchestration", "worker-start", "--on", "RemoteHost", "--repo", "example-org/other-web",
                "--agent", "claude", "--model", "sonnet", "--effort", "high", "--spec", "x",
                "--local", "orca", "agent", "launch", "--repo", "example-org/other-web",
                "--agent", "claude", "--model", "sonnet", "--effort", "high", "--surface", "terminal",
            ], env=env, capture_output=True, text=True, cwd=str(tmp))
            check("start_worker pass-through blocks unscoped commands", sw_bad.returncode == 2 and "Blocked by the model rule" in sw_bad.stderr, sw_bad.stderr)
        finally:
            os.environ["HOME"], os.environ["USERPROFILE"] = orig_home or "", orig_profile or ""
            if orig_profile is None:
                os.environ.pop("USERPROFILE")
            if orig_pj is None:
                os.environ.pop("PROJECTS_JSON", None)
            else:
                os.environ["PROJECTS_JSON"] = orig_pj
            if orig_orca is None:
                os.environ.pop("ORCA_CLI_COMMAND", None)
            else:
                os.environ["ORCA_CLI_COMMAND"] = orig_orca

    for line in failures:
        print("FAIL " + line)
    print("%d of %d cases pass" % (passed, passed + len(failures)))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
