#!/usr/bin/env python3
"""Self-test: agy is applied only from a primary clone (#606).

`agy/sync.py --apply` refuses a plugin cache copy and a linked worktree, and the
drift notice of hooks/agy-repo-bridge.py names the installed clone script.
Runs in a temporary HOME with its own clone, linked worktree and cache copy.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GLOBAL = ["--scope", "global"]
FALLBACK = "run it from your primary clone"
# harness.json drops and rewrites these two lines, and refuses a source without them.
RULES = ("# Rules\n- Memory: when I ask about my own notes, query it.\n"
         "- Use AskUserQuestion tool's checkbox format.\n")


def sync(root, env, *args):
    return subprocess.run([sys.executable, str(root / "agy" / "sync.py"), *args, *GLOBAL],
                          capture_output=True, text=True, env=env)


def notice(root, env):
    done = subprocess.run([sys.executable, str(root / "hooks" / "agy-repo-bridge.py")],
                          input=json.dumps({"cwd": env["HOME"]}), capture_output=True, text=True, env=env)
    assert done.returncode == 0 and done.stdout, done.stderr
    return json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"]


def make_home(home):
    hooks = home / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "english-only.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    (home / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    (home / "CLAUDE.md").write_text(RULES, encoding="utf-8")
    env = dict(os.environ, HOME=str(home))
    for key in ("AGY_STATE", "ORCA_BOTS_JSON", "ORCA_REPOS_JSON", "ORCA_AUTOMATIONS_JSON"):
        env.pop(key, None)
    return env


def copy_repo(dst):
    shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules"))
    return dst


def snapshot(top):
    return {str(p): p.read_bytes() for p in sorted(top.rglob("*")) if p.is_file()}


def main():
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str).resolve()
        home = tmp / "home"
        env = make_home(home)
        gemini = home / ".gemini"
        paths_json = gemini / "config" / "plugins" / "yw-harness" / "paths.json"

        clone = copy_repo(tmp / "clone")
        git = ["git", "-C", str(clone), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
               "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false"]
        wt = tmp / "wt"
        for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "init"],
                     ["worktree", "add", "-q", "--detach", str(wt)]):
            subprocess.run(git + args, check=True, capture_output=True)
        cache = copy_repo(home / ".claude" / "plugins" / "cache" / "yw-workflow" / "yw-workflow" / "9.9.9")

        # No install yet: refuse, write nothing, name no script.
        done = sync(cache, env, "--apply")
        assert done.returncode == 3 and FALLBACK in done.stderr, f"{done.returncode}: {done.stderr}"
        assert "sync.py" not in done.stderr, done.stderr
        assert not gemini.exists(), "a refused apply wrote files"

        done = sync(clone, env, "--apply")
        assert done.returncode == 0, done.stdout + done.stderr
        good = paths_json.read_text(encoding="utf-8")
        clone_cmd = f"python3 {shlex.quote(str(clone / 'agy' / 'sync.py'))}"
        before = snapshot(gemini)
        for copy in (wt, cache):
            done = sync(copy, env, "--apply")
            assert done.returncode == 3, f"{copy}: exit {done.returncode}\n{done.stdout}{done.stderr}"
            assert f"{clone_cmd} --apply --scope global" in done.stderr, done.stderr
            assert snapshot(gemini) == before, f"{copy}: a refused apply wrote files"
            for mode in ("--check", "--dry-run"):
                assert sync(copy, env, mode).returncode != 3, f"{copy}: {mode} must still run"

        # The drift notice names the clone script, never the running copy.
        (home / "CLAUDE.md").write_text(RULES + "- Drift.\n", encoding="utf-8")
        text = notice(cache, env)
        assert f"{clone_cmd} --check --scope global" in text and str(cache) not in text, text

        # No paths.json, or one that names a copy or a missing file: name no script.
        bad = [None, "[]"] + [json.dumps({"sync_script": str(root / "agy" / "sync.py")})
                              for root in (cache, wt, tmp / "gone")]
        for content in bad:
            paths_json.unlink(missing_ok=True)
            if content is not None:
                paths_json.write_text(content, encoding="utf-8")
            text = notice(cache, env)
            assert FALLBACK in text and "sync.py" not in text, f"{content}: {text}"
            if content != "[]":  # sync.py itself rejects a paths.json that is no object
                done = sync(cache, env, "--apply")
                assert done.returncode == 3 and FALLBACK in done.stderr, f"{content}: {done.stderr}"
                assert "sync.py" not in done.stderr, done.stderr
        paths_json.write_text(good, encoding="utf-8")

        # Only Claude's own cache is refused: a clone may sit under any plugins/cache.
        nested = copy_repo(tmp / "code" / "plugins" / "cache" / "yw-workflow")
        done = sync(nested, make_home(tmp / "nested"), "--apply")
        assert done.returncode == 0, done.stdout + done.stderr

    print("ok: agy install guards")


if __name__ == "__main__":
    main()
