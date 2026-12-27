#!/usr/bin/env python3
"""Self-test: agy is applied only from a primary clone (#606), and the check of
the installed agy files says the truth (#838).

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

from agy_plain_copy import ROOT as PLAIN  # a root that may run --apply
from fork_run import forker

ROOT = Path(__file__).resolve().parents[2]
RUN = forker(tempfile.gettempdir() + "/agy-guard-pyc")  # warm forks, no interpreter start-up
FOLDER = tempfile.TemporaryDirectory(prefix="agy-guard-")
# Runs agy/sync.py of the folder in its first argument, without the slow self-check after an apply.
NO_SELF_CHECK = Path(FOLDER.name) / "sync_no_self_check.py"
NO_SELF_CHECK.write_text("""import sys
sys.path.insert(0, sys.argv.pop(1))
import probe
import sync
probe.failure = lambda plugin_dir: None
sys.exit(sync.run())
""", encoding="utf-8")
LAG = "differ from this plugin"
GLOBAL = ["--scope", "global"]
FALLBACK = "run it from your primary clone"
# harness.json drops and rewrites these two lines, and refuses a source without them.
RULES = ("# Rules\n- Memory: when I ask about my own notes, query it.\n"
         "- Use AskUserQuestion tool's checkbox format.\n")


def sync(root, env, *args, self_check=False):
    script = [root / "agy" / "sync.py"] if self_check else [NO_SELF_CHECK, root / "agy"]
    return RUN([sys.executable, *map(str, script), *args, *GLOBAL], capture_output=True, text=True, env=env)


def notice(root, env):
    done = RUN([sys.executable, str(root / "hooks" / "agy-repo-bridge.py")],
                          input=json.dumps({"cwd": env["HOME"]}), capture_output=True, text=True, env=env)
    assert done.returncode == 0 and done.stdout, done.stderr
    return json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"]


def refused_install(copy, env):
    """agy/install.py of `copy` refuses, and its text holds no path of that copy."""
    done = RUN([sys.executable, str(copy / "agy" / "install.py")], capture_output=True, text=True, env=env)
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
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    for key in ("AGY_STATE", "ORCA_BOTS_JSON", "ORCA_REPOS_JSON", "ORCA_AUTOMATIONS_JSON"):
        env.pop(key, None)
    return env


def copy_repo(dst):
    shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules", "tests", "docs"))
    return dst


def snapshot(top):
    return {str(p): p.read_bytes() for p in sorted(top.rglob("*")) if p.is_file()}


def check_other_clone(tmp, env, session, paths_json):
    """The installed files match a clone that is ahead of, or behind, the running plugin."""
    for name, version, says, not_says in (("ahead", "9.0.0", "Update the Claude plugin", "--apply"),
                                          ("behind", "0.0.1", "Pull the clone", "--resolve")):
        clone = copy_repo(tmp / name)
        with (clone / "agy" / "hook.py").open("a", encoding="utf-8") as fh:
            fh.write("# another release\n")
        spec = clone / "agy" / "installed.py"
        spec.write_text(spec.read_text().replace('command("stop", 30)', 'command("stop", 31)'), encoding="utf-8")
        manifest = clone / ".claude-plugin" / "plugin.json"
        manifest.write_text(json.dumps(dict(json.loads(manifest.read_text()), version=version)), encoding="utf-8")
        done = sync(clone, env, "--apply", "--resolve", "prefer-cc")
        assert done.returncode == 0, done.stdout + done.stderr
        shown = session()[1]
        assert says in shown and not_says not in shown, f"{name}: {shown!r}"

    good = paths_json.read_text(encoding="utf-8")
    for content in (None, "{", "[]", json.dumps({"sync_script": str(tmp / "gone" / "agy" / "sync.py")})):
        paths_json.unlink(missing_ok=True)
        if content is not None:
            paths_json.write_text(content, encoding="utf-8")
        shown = session()[1]
        assert LAG in shown and FALLBACK in shown, f"{content}: {shown!r}"
    paths_json.write_text(good, encoding="utf-8")
    assert sync(PLAIN, env, "--apply", "--resolve", "prefer-cc").returncode == 0


def check_installed_files(tmp):
    """The installed hook.py and hooks.json: no false drift, one warning when they differ."""
    home = tmp / "installed"
    env = make_home(home)
    plugin = home / ".gemini" / "config" / "plugins" / "yw-harness"
    hooks_json, hook_py = plugin / "hooks.json", plugin / "hook.py"
    other = tmp / "other python"  # a second path to a Python 3, with a space to check the quoting
    other.symlink_to(sys.executable)

    def python_of():
        return shlex.split(json.loads(hooks_json.read_text())["yw-guards"]["Stop"][0]["command"])[0]

    def set_python(python):
        old, new = (json.dumps(shlex.quote(str(x)))[1:-1] for x in (python_of(), python))
        hooks_json.write_text(hooks_json.read_text().replace(old, new))

    def plugin_status():
        done = sync(PLAIN, env, "--check", "--json")
        return next(u["status"] for u in json.loads(done.stdout)["units"] if u["unit"] == "plugin")

    def session(root=PLAIN, cwd=home):
        done = RUN([sys.executable, str(root / "hooks" / "agy-repo-bridge.py")],
                   input=json.dumps({"cwd": str(cwd)}), capture_output=True, text=True, env=env)
        assert done.returncode == 0, done.stderr
        out = json.loads(done.stdout) if done.stdout.strip() else {}
        return out.get("hookSpecificOutput", {}).get("additionalContext", ""), out.get("systemMessage", "")

    assert LAG not in "".join(session()), "no agy install, nothing to say"

    assert sync(PLAIN, env, "--apply").returncode == 0
    set_python(other)  # as if the other Python 3 had installed the files
    assert plugin_status() == "in_sync", "another Python 3 is not drift"
    assert LAG not in "".join(session()), "installed by one Python 3, started by another"
    assert sync(PLAIN, env, "--apply").returncode == 0 and python_of() == str(other), "apply replaced a Python"

    good_hook, good_hooks = hook_py.read_text(), hooks_json.read_text()
    hooks_json.write_text(good_hooks)
    set_python(sys.executable)
    assert sync(PLAIN, env, "--apply").returncode == 0  # baseline: the usual install, one Python
    good_hooks = hooks_json.read_text()
    lost_event = json.loads(good_hooks)
    del lost_event["yw-guards"]["PreToolUse"]
    state = home / ".gemini" / "yw-harness-state" / "sync-state.json"
    good_state = state.read_text()

    def restore():
        hook_py.write_text(good_hook)
        hooks_json.write_text(good_hooks)
        state.write_text(good_state)

    hand_edits = [("hook.py", lambda: hook_py.write_text(good_hook + "# local edit\n")),
                  ("hooks.json", lambda: hooks_json.write_text(json.dumps(lost_event))),
                  ("hooks.json", lambda: set_python(shutil.which("true")))]
    other_breaks = [("hook.py", hook_py.unlink),
                    ("hooks.json", lambda: hooks_json.write_text("[]")),
                    ("hooks.json", lambda: set_python(tmp / "gone" / "python3"))]
    # A hand edit is tried twice: as it is, and after a plain --apply saved it as the baseline.
    for name, damage, saved in [(*edit, saved) for edit in hand_edits for saved in (False, True)] + [
            (*edit, False) for edit in other_breaks]:
        restore()
        damage()
        if saved:  # apply keeps the edit, and its self-check does not pass an edited hooks.json: exit 4
            done = sync(PLAIN, env, "--apply", self_check=True)
            assert done.returncode == (4 if name == "hooks.json" else 0), name
        before = snapshot(plugin)
        context, shown = session()
        assert context.count(LAG) == 1 and name in shown, f"{name}: {context!r}"
        assert shown in context and f"{PLAIN / 'agy' / 'sync.py'}" in shown, shown
        assert "other conflicts" in shown, shown
        assert snapshot(plugin) == before, "SessionStart must warn only"
        command = shlex.split(shown.split("`")[1])  # run exactly what the warning prints
        done = RUN([sys.executable, *command[1:]], capture_output=True, text=True, env=env)
        assert done.returncode == 0, f"{name}: {done.stdout}{done.stderr}"
        assert LAG not in session()[1], f"{name}: the printed command did not repair ({saved})"

    # A relative interpreter would run a file of the opened repo: never start it.
    restore()
    (home / "relpy").write_text("#!/bin/sh\ntouch ran\necho 3\n", encoding="utf-8")
    (home / "relpy").chmod(0o755)
    set_python("./relpy")
    done = RUN([sys.executable, str(PLAIN / "hooks" / "agy-repo-bridge.py")], input=json.dumps({"cwd": str(home)}),
               capture_output=True, text=True, env=env, cwd=home)
    assert LAG in done.stdout and not (home / "ran").exists(), done.stdout

    check_other_clone(tmp, env, session, paths_json=plugin / "paths.json")

    hook_py.write_text(good_hook)
    hooks_json.write_text(good_hooks)
    set_python(sys.executable)
    assert sync(PLAIN, env, "--apply").returncode == 0  # the usual install is the baseline
    set_python(shutil.which("true"))
    assert plugin_status() == "drift", "a command that is no Python 3 is drift"
    hooks_json.write_text(good_hooks)
    set_python(other)  # keep `other` once more
    assert sync(PLAIN, env, "--apply").returncode == 0
    other.unlink()  # an upgrade removed the named Python
    assert plugin_status() == "drift"
    assert sync(PLAIN, env, "--apply").returncode == 0 and python_of() == sys.executable

    # Keep-pass (passes on main): an unreadable harness.json drops no other message.
    broken = copy_repo(home / "broken")
    (broken / "agy" / "harness.json").write_text("{not json", encoding="utf-8")
    (home / "repo").mkdir()
    (home / "repo" / "AGENTS.md").write_text("# Bridged rule\n", encoding="utf-8")
    (home / "CLAUDE.md").write_text(RULES + "- Drift.\n", encoding="utf-8")
    context, shown = session(broken, home / "repo")
    assert "# Bridged rule" in context and "sync drift" in context and not shown, context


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
        done = RUN([sys.executable, str(wt / "agy" / "sync.py"), "--apply", "--config", outside.name, *GLOBAL],
                              capture_output=True, text=True, env=env, cwd=tmp)
        assert done.returncode == 3 and f"--config {shlex.quote(str(outside))}`" in done.stderr, done.stderr

        check_linked_claude(tmp, clone)
        check_installed_files(tmp)

        # Keep-pass (passes on main). A clone may sit under a plugins/cache without .claude.
        nested = copy_repo(tmp / "code" / "plugins" / "cache" / "yw-workflow")
        done = sync(nested, make_home(tmp / "nested"), "--apply")
        assert done.returncode == 0, done.stdout + done.stderr

    print("ok: agy install guards")


if __name__ == "__main__":
    main()
