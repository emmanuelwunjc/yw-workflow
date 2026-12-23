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


def refused_install(copy, env):
    """agy/install.py of `copy` refuses, and its text holds no path of that copy."""
    done = subprocess.run([sys.executable, str(copy / "agy" / "install.py")], capture_output=True, text=True, env=env)
    assert done.returncode == 3, f"{copy}: install.py exit {done.returncode}: {done.stderr}"
    assert str(copy) not in done.stderr, done.stderr
    return done.stderr


def check_git_and_case(tmp):
    """Folder names in any case, and a .git file that cannot be read."""
    sys.path.insert(0, str(ROOT / "agy"))
    from installed import disposable_copy

    assert disposable_copy(tmp / "x" / ".claude" / "Plugins" / "Cache" / "p"), "cache names in another case"
    for name, content, mode in (("badbytes", b"\xff", 0o644), ("locked", b"x", 0o000)):
        git = tmp / name / ".git"
        git.parent.mkdir()
        git.write_bytes(content)
        git.chmod(mode)
        if mode or not os.access(git, os.R_OK):  # root reads any file
            assert disposable_copy(git.parent), f"{name}: an unreadable .git file must refuse"


def check_linked_claude(tmp, clone):
    """~/.claude is a link, so the resolved cache path holds no `.claude` part."""
    home = tmp / "linked"
    (tmp / "dotfiles" / "claude").mkdir(parents=True)
    home.mkdir()
    (home / ".claude").symlink_to(tmp / "dotfiles" / "claude")
    env = make_home(home)
    cache = copy_repo(home / ".claude" / "plugins" / "cache" / "yw")
    done = sync(cache, env, "--apply")
    assert done.returncode == 3, f"linked .claude: exit {done.returncode}: {done.stdout}{done.stderr}"
    assert not (home / ".gemini").exists(), "a refused apply wrote files"
    assert sync(clone, env, "--apply").returncode == 0
    paths_json = home / ".gemini" / "config" / "plugins" / "yw-harness" / "paths.json"
    paths_json.write_text(json.dumps({"sync_script": str(cache / "agy" / "sync.py")}), encoding="utf-8")
    (home / "CLAUDE.md").write_text(RULES + "- Drift.\n", encoding="utf-8")
    text = notice(cache, env)
    assert FALLBACK in text and "sync.py" not in text, text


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

        check_git_and_case(tmp)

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
            assert clone_cmd in refused_install(copy, env)
            done = sync(copy, env, "--apply", "--config", str(copy / "agy" / "harness.json"))
            assert done.returncode == 3 and str(copy) not in done.stderr, done.stderr
            assert snapshot(gemini) == before, f"{copy}: a refused apply wrote files"
            for mode in ("--check", "--dry-run"):  # keep-pass: passes on main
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

        # A relative --config outside the copy is printed resolved: the command runs from any folder.
        outside = tmp / "other.json"
        shutil.copy(clone / "agy" / "harness.json", outside)
        done = subprocess.run([sys.executable, str(wt / "agy" / "sync.py"), "--apply", "--config", outside.name, *GLOBAL],
                              capture_output=True, text=True, env=env, cwd=tmp)
        assert done.returncode == 3 and f"--config {shlex.quote(str(outside))}`" in done.stderr, done.stderr

        check_linked_claude(tmp, clone)

        # Keep-pass (passes on main). A clone may sit under a plugins/cache without .claude.
        nested = copy_repo(tmp / "code" / "plugins" / "cache" / "yw-workflow")
        done = sync(nested, make_home(tmp / "nested"), "--apply")
        assert done.returncode == 0, done.stdout + done.stderr

    print("ok: agy install guards")


if __name__ == "__main__":
    main()
