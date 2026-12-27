#!/usr/bin/env python3
"""Self-test: loop1-plan-guard is wired into agy/hook.py and agy/sync_global.py.

Proves four things, with a fake gh (no network) and a temporary HOME:
  (a) agy/hook.py blocks a build on an unreviewed ticket by default.
  (b) It allows the same command when ~/.handrail.toml sets loop1_plan_guard = false.
  (c) It still blocks when only the repo .handrail.toml sets it false (the ratchet).
  (d) agy/sync_global.py maps every hook in hooks/hooks.json, and the core-bot
      profile writes loop1_plan_guard = true into ~/.handrail.toml.
Run: python3 hooks/tests/agy-loop1-sync-selftest.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from agy_plain_copy import ROOT
SYNC_PY = ROOT / "agy" / "sync.py"
HOOK_SRC = ROOT / "agy" / "hook.py"
REPO = "o/r"
COMMAND = "git checkout -b feat/7-add-new-thing"
FAKE_GH = r'''
import json, os, sys
args = sys.argv[1:]
data = json.load(open(os.environ["FAKE_GH_DATA"]))
path = next((a for a in args if a.startswith("repos/")), None)
if args[:1] != ["api"] or path not in data:
    sys.stderr.write("fake gh: HTTP 404\n")
    sys.exit(1)
print(json.dumps([data[path]] if "--slurp" in args else data[path]))
'''
SHIM = r'''
import os, subprocess, sys
_init = subprocess.Popen.__init__
def _patched(self, args, *a, **k):
    if isinstance(args, list) and args[:1] == ["gh"]:
        args = [sys.executable, os.environ["FAKE_GH"]] + args[1:]
    _init(self, args, *a, **k)
subprocess.Popen.__init__ = _patched
'''
FAILS = []


def check(name, ok, detail=""):
    if not ok:
        FAILS.append("%s: %s" % (name, str(detail)[:300]))


def make_env(tmp, home):
    """An env where HOME is `home` and gh is a fake that has no plan verdict on ticket 7."""
    (tmp / "fake_gh.py").write_text(FAKE_GH, encoding="utf-8")
    (tmp / "sitecustomize.py").write_text(SHIM, encoding="utf-8")
    data = {"repos/%s/issues/7" % REPO: {"labels": [], "state": "open"}, "repos/%s/issues/7/comments" % REPO: []}
    (tmp / "data.json").write_text(json.dumps(data), encoding="utf-8")
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), FAKE_GH=str(tmp / "fake_gh.py"),
               FAKE_GH_DATA=str(tmp / "data.json"), PYTHONPATH=str(tmp), PYTHONDONTWRITEBYTECODE="1")
    for key in ("SKIP_LOOP1_GATE", "GH_REPO", "ORCA_BOTS_JSON", "ORCA_REPOS_JSON", "ORCA_AUTOMATIONS_JSON"):
        env.pop(key, None)
    return env


def pre(env, cwd, command=COMMAND):
    """Run the copy of agy/hook.py that install put beside its paths.json, in `pre` mode; return (deny JSON or None, process)."""
    payload = {"conversationId": "t", "cwd": str(cwd),
               "toolCall": {"name": "run_command", "args": {"CommandLine": command, "Cwd": str(cwd)}}}
    done = subprocess.run([sys.executable, env["AGY_TEST_HOOK"], "pre"], input=json.dumps(payload),
                          capture_output=True, text=True, env=env, cwd=str(cwd))
    out = done.stdout.strip()
    return (json.loads(out) if out else None), done


def reason_of(result):
    return (result or {}).get("reason", "")


def hook_cases(tmp, home, env):
    plugin = tmp / "plugin"
    plugin.mkdir()
    (plugin / "yw_shell.py").write_bytes((ROOT / "agy" / "yw_shell.py").read_bytes())
    (plugin / "tool_calls.py").write_bytes((ROOT / "agy" / "tool_calls.py").read_bytes())
    (plugin / "repo_root.py").write_bytes((ROOT / "agy" / "repo_root.py").read_bytes())
    (plugin / "repo_hooks.py").write_bytes((ROOT / "agy" / "repo_hooks.py").read_bytes())
    (plugin / "hook.py").write_text(HOOK_SRC.read_text(encoding="utf-8"), encoding="utf-8")
    paths = {"hooks": str(ROOT / "hooks"), "claude_hooks_dir": str(tmp / "no-claude-hooks"),
             "state": str(tmp / "state")}
    (plugin / "paths.json").write_text(json.dumps(paths), encoding="utf-8")
    env["AGY_TEST_HOOK"] = str(plugin / "hook.py")
    repo = tmp / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "https://github.com/%s.git" % REPO], check=True)

    result, done = pre(env, repo)
    check("a: blocked by default", result and result.get("decision") == "deny"
          and "Loop 1" in reason_of(result), (done.stdout, done.stderr))

    (home / ".handrail.toml").write_text("[rules]\nloop1_plan_guard = false\n", encoding="utf-8")
    result, done = pre(env, repo)
    check("b: user toml switches it off", result is None, (done.stdout, done.stderr))

    (home / ".handrail.toml").unlink()
    (repo / ".handrail.toml").write_text("[rules]\nloop1_plan_guard = false\n", encoding="utf-8")
    result, done = pre(env, repo)
    check("c: repo toml cannot switch it off", result and result.get("decision") == "deny"
          and "Loop 1" in reason_of(result), (done.stdout, done.stderr))


def sync_cases(tmp, home, env):
    sys.path.insert(0, str(ROOT / "agy"))
    import sync_global
    hooks_json = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    unmapped = sync_global._audit_unmapped_claude_hooks({}, hooks_json)
    check("d: zero unmapped hooks", not unmapped, unmapped)
    check("d: loop1 hook is portable", "loop1-plan-guard.py" in sync_global.PORTABLE_CLAUDE_HOOKS)

    conf = json.loads((ROOT / "agy" / "harness.json").read_text(encoding="utf-8"))
    conf["skills"]["plugin_skill_includes"] = {}
    conf_path = home / "harness.json"
    conf_path.write_text(json.dumps(conf), encoding="utf-8")
    bot_home = home / "workspaces" / "demo-bot"
    bot_home.mkdir(parents=True)
    done = subprocess.run([sys.executable, str(SYNC_PY), "--apply", "--profile", "core-bot", "--bot-home",
                           str(bot_home), "--config", str(conf_path)],
                          capture_output=True, text=True, env=env)
    toml = home / ".handrail.toml"
    text = toml.read_text(encoding="utf-8") if toml.is_file() else ""
    check("d: core-bot writes loop1_plan_guard = true", "loop1_plan_guard = true" in text,
          (done.returncode, done.stderr, text))


def main():
    with tempfile.TemporaryDirectory(prefix="agy-loop1-sync-") as tmp_str:
        tmp = Path(tmp_str)
        home = tmp / "home"
        home.mkdir()
        env = make_env(tmp, home)
        sync_cases(tmp, home, env)
        hook_cases(tmp, home, env)
    print("\n".join(FAILS) if FAILS else "agy-loop1-sync-selftest: all cases passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
