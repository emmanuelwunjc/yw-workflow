#!/usr/bin/env python3
"""Self-test for the agy install guards.

1. `agy/sync.py --apply` refuses a plugin cache copy or a linked worktree.
2. The drift notice of hooks/agy-repo-bridge.py names the installed sync_script.
3. A working Python already in hooks.json is not read as plugin drift.
4. SessionStart says one line when the installed agy files differ.

Runs in a temporary HOME with its own primary clone, linked worktree and cache copy.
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
LAG = "differ from this plugin"
GLOBAL = ["--scope", "global"]
# harness.json drops and rewrites these two lines, and refuses a source without them.
RULES = ("# Rules\n- Memory: when I ask about my own notes, query it.\n"
         "- Use AskUserQuestion tool's checkbox format.\n")


def run(argv, env, stdin=""):
    return subprocess.run([str(a) for a in argv], input=stdin, capture_output=True, text=True, env=env)


def sync(root, env, *args):
    return run([sys.executable, root / "agy" / "sync.py", *args], env)


def bridge(root, env, cwd=None):
    done = run([sys.executable, root / "hooks" / "agy-repo-bridge.py"], env,
               stdin=json.dumps({"source": "startup", "cwd": str(cwd or env["HOME"])}))
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout) if done.stdout.strip() else {}
    return out.get("hookSpecificOutput", {}).get("additionalContext", ""), out.get("systemMessage", "")


def make_home(home):
    hooks = home / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "english-only.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    (home / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    (home / ".claude" / "CLAUDE.md").write_text("# Extra\n- Local rule.\n", encoding="utf-8")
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


def unit(done, name):
    return next(u for u in json.loads(done.stdout)["units"] if u["unit"] == name)


def main():
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str).resolve()
        home = tmp / "home"
        env = make_home(home)
        gemini = home / ".gemini"
        plugin = gemini / "config" / "plugins" / "yw-harness"

        clone = copy_repo(tmp / "clone")
        git = ["git", "-C", str(clone), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
               "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false"]
        for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "init"],
                     ["worktree", "add", "-q", "--detach", str(tmp / "wt")]):
            subprocess.run(git + args, check=True, capture_output=True)
        wt = tmp / "wt"
        cache = copy_repo(home / ".claude" / "plugins" / "cache" / "yw-workflow" / "yw-workflow" / "9.9.9")

        # --- 1. --apply refuses a cache copy and a linked worktree ---
        done = sync(clone, env, "--apply", *GLOBAL)
        assert done.returncode == 0, done.stdout + done.stderr
        paths_json = plugin / "paths.json"
        assert json.loads(paths_json.read_text())["sync_script"] == str(clone / "agy" / "sync.py")

        clone_cmd = f"python3 {shlex.quote(str(clone / 'agy' / 'sync.py'))}"
        before = snapshot(gemini)
        for copy, kind in ((wt, "linked git worktree"), (cache, "plugin cache copy")):
            done = sync(copy, env, "--apply", *GLOBAL)
            assert done.returncode == 3, f"{kind}: exit {done.returncode}\n{done.stdout}{done.stderr}"
            assert kind in done.stderr, done.stderr
            assert f"{clone_cmd} --apply --scope global" in done.stderr, done.stderr
            assert snapshot(gemini) == before, f"{kind}: a refused apply wrote files"
            assert sync(copy, env, "--check", *GLOBAL).returncode == 1, f"{kind}: --check must still run"

        # Only Claude's own cache is refused: a clone may sit under any plugins/cache.
        nested = copy_repo(tmp / "code" / "plugins" / "cache" / "yw-workflow")
        done = sync(nested, make_home(tmp / "nested"), "--apply", *GLOBAL)
        assert done.returncode == 0, done.stdout + done.stderr

        # No install yet, or an install that already points at a copy: refuse, name no copy.
        bare = make_home(tmp / "bare")
        done = sync(cache, bare, "--apply", *GLOBAL)
        assert done.returncode == 3 and "primary yw-workflow clone" in done.stderr, done.stderr
        assert not (tmp / "bare" / ".gemini").exists()
        good_paths = paths_json.read_text()
        for bad_script in (cache / "agy" / "sync.py", wt / "agy" / "sync.py", tmp / "gone" / "sync.py"):
            paths_json.write_text(json.dumps(dict(json.loads(good_paths), sync_script=str(bad_script))))
            done = sync(cache, env, "--apply", *GLOBAL)
            assert done.returncode == 3 and "primary yw-workflow clone" in done.stderr, done.stderr
            assert f"python3 {bad_script}" not in done.stderr, done.stderr
        paths_json.write_text(good_paths)

        # --- 2. the drift notice names the clone, never the running copy ---
        (home / "CLAUDE.md").write_text(RULES + "- Drift.\n", encoding="utf-8")
        context, _ = bridge(cache, env)
        assert "sync drift" in context, context
        assert f"{clone_cmd} --check --scope global" in context, context
        assert str(cache) not in context, context
        paths_json.unlink()
        context, _ = bridge(cache, env)
        assert "primary yw-workflow clone" in context and str(cache) not in context, context
        paths_json.write_text(good_paths)
        assert sync(clone, env, "--apply", *GLOBAL).returncode == 0

        # --- 3. a working Python in hooks.json is kept ---
        hooks_json = plugin / "hooks.json"
        other = tmp / "other python"  # the space checks the quoting round trip
        other.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n', encoding="utf-8")
        other.chmod(0o755)

        def set_python(python):
            text = hooks_json.read_text(encoding="utf-8")
            doc = json.loads(text)
            old = shlex.split(doc["yw-guards"]["Stop"][0]["command"])[0]
            hooks_json.write_text(text.replace(json.dumps(shlex.quote(old))[1:-1],
                                               json.dumps(shlex.quote(str(python)))[1:-1]))

        def installed_python():
            return shlex.split(json.loads(hooks_json.read_text())["yw-guards"]["Stop"][0]["command"])[0]

        set_python(other)
        done = sync(clone, env, "--check", *GLOBAL, "--json")
        assert unit(done, "plugin")["status"] == "in_sync", done.stdout
        assert sync(clone, env, "--apply", *GLOBAL).returncode == 0
        assert installed_python() == str(other), "apply replaced a working Python"

        other.unlink()
        done = sync(clone, env, "--check", *GLOBAL, "--json")
        assert unit(done, "plugin")["status"] == "drift", done.stdout
        assert sync(clone, env, "--apply", *GLOBAL).returncode == 0
        assert installed_python() == sys.executable, "apply kept a missing Python"

        set_python(shutil.which("true"))  # runs, but is no Python: the guards would never fire
        done = sync(clone, env, "--check", *GLOBAL, "--json")
        assert unit(done, "plugin")["status"] == "drift", done.stdout
        set_python(sys.executable)

        # --- 4. SessionStart says one line when the installed agy files differ ---
        context, shown = bridge(cache, env)
        assert LAG not in context and not shown, context

        set_python("/elsewhere/python3")  # the interpreter alone is no difference
        assert LAG not in bridge(cache, env)[0]
        set_python(sys.executable)

        good_hook, good_hooks = (plugin / "hook.py").read_text(), hooks_json.read_text()
        lost_event = json.loads(good_hooks)
        del lost_event["yw-guards"]["PreToolUse"]
        for target, text in (
            (plugin / "hook.py", good_hook + "# older\n"),
            (hooks_json, json.dumps(lost_event)),
            (hooks_json, "{not json"),
            (hooks_json, "[]"),
            (plugin / "hook.py", None),
        ):
            (plugin / "hook.py").write_text(good_hook)
            hooks_json.write_text(good_hooks)
            target.unlink() if text is None else target.write_text(text)
            before = snapshot(plugin)
            context, shown = bridge(cache, env)
            lines = [line for line in context.splitlines() if LAG in line]
            assert len(lines) == 1, f"{target.name}={text!r:.40}: {context!r}"
            assert target.name in lines[0], lines[0]
            assert f"{clone_cmd} --apply --scope global" in lines[0], lines[0]
            assert shown == lines[0], "the owner must see the line too"
            assert str(cache) not in context, context
            assert snapshot(plugin) == before, "SessionStart must warn only"

        # An unreadable harness.json drops the mismatch check only.
        (home / "CLAUDE.md").write_text(RULES + "- More drift.\n", encoding="utf-8")
        (home / "repo").mkdir()
        (home / "repo" / "AGENTS.md").write_text("# Bridged rule\n", encoding="utf-8")
        (cache / "agy" / "harness.json").write_text("{not json", encoding="utf-8")
        context, _ = bridge(cache, env, cwd=home / "repo")
        assert "# Bridged rule" in context, context
        assert "sync drift" in context and "primary yw-workflow clone" in context, context
        assert LAG not in context, context

        shutil.rmtree(plugin)
        context, shown = bridge(cache, env)
        assert LAG not in context and not shown, "no agy install, nothing to say"

    print("ok: agy install guards")


if __name__ == "__main__":
    main()
