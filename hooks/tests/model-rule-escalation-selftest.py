#!/usr/bin/env python3
"""Self-test for stepped worker escalation in hooks/model-rule.py and `yw-models flags`. No network."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = str(ROOT / "hooks" / "model-rule.py")
CLI = str(ROOT / "tools" / "yw-models")
ALLOW, BLOCK = 0, 2

# PR number -> blocking count of each non-PASS review round
PRS = {10: [], 11: [2], 12: [3, 2], 13: [3, 2, 1], 14: [2, 1, 2], 15: [4, 3, 2, 1]}
MEDIUM = "--model sonnet --effort medium --surface terminal"
HIGH = "--model sonnet --effort high --surface terminal"
TOP = "--model opus --effort high --surface terminal"
# PR number -> (sonnet/high expected, opus/high expected)
EARNED = {10: (BLOCK, BLOCK), 11: (BLOCK, BLOCK), 12: (ALLOW, BLOCK), 13: (ALLOW, BLOCK),
          14: (BLOCK, ALLOW), 15: (BLOCK, ALLOW)}

FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
if args[:2] == ["issue", "view"]:
    print(json.dumps({"body": "Parent PR: #%s" % args[2]}))
    sys.exit(0)
pr = next(a for a in args if a.startswith("repos/")).split("/")[-2]
counts = json.loads(os.environ["FAKE_PRS"])[pr]
reviews = [{"state": "COMMENTED", "body": "BLOCK %d" % n, "submitted_at": "2026-12-07T0%d:00:00Z" % i,
            "user": {"login": "yiming-reviewer[bot]"}} for i, n in enumerate(counts)]
print(json.dumps([reviews]))
"""


def main():
    failures = []

    def check(name, cond, detail=""):
        print("%s %s" % ("PASS" if cond else "FAIL", name))
        if not cond:
            failures.append("%s: %s" % (name, detail))

    with tempfile.TemporaryDirectory() as tmp:
        gh = Path(tmp, "gh")
        gh.write_text(FAKE_GH, encoding="utf-8")
        gh.chmod(0o755)
        repo = Path(tmp, "repo")
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/o/r.git"], cwd=str(repo), check=True)
        projects = Path(tmp, "projects.json")
        projects.write_text(json.dumps({"projects": {"demo": {"repo": "o/r", "orca_repo_id": "repo-1"}}}), encoding="utf-8")
        env = dict(os.environ, HOME=tmp, PATH=tmp + os.pathsep + os.environ.get("PATH", ""),
                   PROJECTS_JSON=str(projects), FAKE_PRS=json.dumps(PRS))

        def cli(*args):
            return subprocess.run([sys.executable, CLI, *args], env=env, capture_output=True, text=True, cwd=str(repo))

        def hook(label, want, pr, flags, name="w-1", agy=False, want_text=""):
            cmd = "YW_ESCALATE=o/r#%d orca worktree create --name %s --agent claude %s" % (pr, name, flags)
            payload = ({"toolCall": {"name": "run_command", "args": {"CommandLine": cmd, "Cwd": str(repo)}}} if agy
                       else {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(repo)})
            got = subprocess.run([sys.executable, HOOK] + (["--agy"] if agy else []), env=env, cwd=str(repo),
                                 capture_output=True, text=True, input=json.dumps(payload))
            if agy:
                out = json.loads(got.stdout) if got.stdout.strip() else {}
                code = BLOCK if out.get("decision") == "deny" else ALLOW
                reason = out.get("reason", "")
                ok = got.returncode == 0
            else:
                code, reason = got.returncode, got.stderr.strip()
                ok = code != BLOCK or len(reason.splitlines()) == 1
            check("%s%s" % (label, " (--agy)" if agy else ""),
                  ok and code == want and want_text in reason and "Traceback" not in got.stderr,
                  "want %d got %d %r %r" % (want, code, reason, got.stderr))

        def flags(*args):
            got = cli("flags", "worker", "--repo", "o/r", "--json", *args)
            return json.loads(got.stdout) if got.returncode == 0 else {"error": got.stderr}

        def picked(data, model, effort, escalated, failover_won=False):
            spec = data.get("spec") or {}
            return ((spec.get("model"), spec.get("effort"), data.get("escalated"), data.get("failover_won"))
                    == (model, effort, escalated, failover_won))

        def ladder_checks(prefix):
            for agy in (False, True):
                for pr, (want_high, want_top) in EARNED.items():
                    hook("%sPR %d %r sonnet/high" % (prefix, pr, PRS[pr]), want_high, pr, HIGH, agy=agy)
                    hook("%sPR %d %r opus/high" % (prefix, pr, PRS[pr]), want_top, pr, TOP, agy=agy)
            for pr, model, effort in ((11, "sonnet", "medium"), (12, "sonnet", "high"), (13, "sonnet", "high"),
                                      (14, "opus", "high"), (15, "opus", "high")):
                data = flags("--pr", str(pr))
                check("%sflags PR %d -> %s/%s" % (prefix, pr, model, effort),
                      picked(data, model, effort, pr != 11), data)

        check("use claude", cli("use", "claude", "--no-automations").returncode == 0)
        ladder_checks("")
        hook("deny names the earned flags", BLOCK, 12, TOP, want_text="--effort high")
        hook("deny names the round count", BLOCK, 11, HIGH, want_text="1 non-PASS review rounds")
        for pr in (14, 15):
            hook("reviewer never escalates, PR %d" % pr, BLOCK, pr, TOP, name="review-1", want_text="worker starts")
        rv = cli("flags", "reviewer", "--repo", "o/r", "--pr", "15", "--json")
        check("flags reviewer PR 15 not escalated", rv.returncode == 0 and not json.loads(rv.stdout)["escalated"], rv.stderr)
        for pr, model in ((12, "sonnet"), (14, "opus")):
            data = flags("--ticket", str(pr))
            check("ticket inherits Parent PR #%d" % pr, picked(data, model, "high", True) and data.get("pr") == pr, data)

        # A scoped override at medium effort walks the same ladder
        state = Path(tmp, ".yw-models.json")
        spec = {"agent": "claude", "model": "sonnet", "effort": "medium", "surface": "terminal"}
        state.write_text(json.dumps({"preset": "claude", "scoped_overrides": [
            {"match": {"repo": "o/r"}, "roles": {"worker": spec}}]}), encoding="utf-8")
        low = flags("--pr", "11")
        check("scoped: 1 round stays scoped medium", low.get("source") == "scoped_override" and picked(low, "sonnet", "medium", False), low)
        ladder_checks("scoped: ")

        # Failover wins over every step
        state.write_text(json.dumps({"preset": "claude"}), encoding="utf-8")
        check("failover worker", cli("failover", "worker", "--quota", "anthropic", "--no-automations").returncode == 0)
        for agy in (False, True):
            for pr in (12, 15):
                for label, args in (("sonnet/high", HIGH), ("opus/high", TOP)):
                    hook("failover PR %d %s" % (pr, label), BLOCK, pr, args, agy=agy, want_text="failover is active")
        for pr, won in ((11, False), (12, True), (14, True), (15, True)):
            data = flags("--pr", str(pr))
            check("failover flags PR %d" % pr,
                  data.get("escalated") is False and data.get("failover_won") is won
                  and (data.get("spec") or {}).get("effort") == "medium", data)

    for line in failures:
        print("FAIL " + line)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
