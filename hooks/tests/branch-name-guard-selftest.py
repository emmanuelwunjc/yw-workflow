#!/usr/bin/env python3
"""Self-test for hooks/branch-name-guard.py. Run after any edit to the hook.

Verifies branch format validation, exceptions, all seven blocked command forms,
existing remote branch push allowances, shell quoting/subshells, handrail
config ratchet, block message format/example, and documented known misses.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "hooks" / "branch-name-guard.py"
DATA = ROOT / "hooks" / "branch_names.json"

failures = []
cases = 0


def run_hook(cmd, cwd, home=None):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    if home is not None:
        env["HOME"] = str(home)
    payload = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(cwd)}
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=str(cwd),
        env=env,
    )


def check(label, cmd, want_block, cwd, home=None, want_text=None):
    global cases
    cases += 1
    if not HOOK.is_file():
        failures.append(f"FAIL {label}: missing hook {HOOK}")
        return
    res = run_hook(cmd, cwd, home=home)
    blocked = res.returncode == 2
    if blocked != want_block:
        failures.append(
            f"FAIL {label}: expected {'BLOCK (exit 2)' if want_block else 'ALLOW (exit 0)'}, "
            f"got exit {res.returncode}\n  cmd: {cmd}\n  stderr: {res.stderr.strip()}"
        )
        return
    if want_text and want_text not in res.stderr:
        failures.append(f"FAIL {label}: missing {want_text!r} in stderr {res.stderr!r}")


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )


spec = json.loads(DATA.read_text(encoding="utf-8"))

with tempfile.TemporaryDirectory() as tmp_str:
    tmp = Path(tmp_str)
    home = tmp / "home"
    home.mkdir()
    bare = tmp / "remote.git"
    repo = tmp / "repo"
    other = tmp / "other"

    subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    git(repo, "commit", "--allow-empty", "-m", "init")
    git(repo, "remote", "add", "origin", str(bare))
    git(repo, "push", "-q", "-u", "origin", "main")

    # Pre-existing remote branches with old/legacy names (open PRs keep their names).
    git(repo, "checkout", "-q", "-b", "cleanup-speed")
    git(repo, "commit", "--allow-empty", "-m", "existing remote branch")
    git(repo, "push", "-q", "-u", "origin", "cleanup-speed")

    git(repo, "checkout", "-q", "-b", "emmanuelwunjc/legacy-pr-branch")
    git(repo, "push", "-q", "origin", "emmanuelwunjc/legacy-pr-branch")

    # Tag for tag-push allow test:
    git(repo, "tag", "v1.40.35")

    # Local-only unpushed non-conforming branch (created before hook or via script):
    git(repo, "checkout", "-q", "-b", "eel")
    git(repo, "checkout", "-q", "main")

    # Second repo on non-conforming branch for git -C tests:
    subprocess.run(["git", "init", "-q", "-b", "main", str(other)], check=True)
    git(other, "commit", "--allow-empty", "-m", "init")

    # 1. Valid conforming branch names
    valid_names = [
        "fix/2628-missing-data-line",
        "feat/2644-generic-count-tool",
        "docs/12-update-hook-guide-docs",
        "chore/1-a-b-c-d-e-f",
        "refactor/496-reorg-hook-tests-by-topic",
        "test/100-add-branch-guard-selftest",
        "perf/99-cache-git-ref-lookups",
        "feat/enforce-branch-name-hook",
        "chore/bump-plugin-patch-version",
        "fix/handle-v2-api-errors",
        "feat/add-http-2-client",
        "feat/" + ("a" * 8) + "-" + ("b" * 8) + "-" + ("c" * 8) + "-" + ("d" * 7) + "-" + ("e" * 7) + "-" + ("f" * 7),
        "feat/123-" + ("a" * 8) + "-" + ("b" * 8) + "-" + ("c" * 8) + "-" + ("d" * 7) + "-" + ("e" * 7) + "-" + ("f" * 7),
    ]
    for name in valid_names:
        check(f"valid checkout -b {name}", f"git checkout -b {name}", False, repo, home)

    # 2. Exceptions
    exceptions = [
        "main",
        "master",
        "docs/handoff-2026-12-07",
        "archive/old-work-branch",
        "dependabot/pip/requests-2.31.0",
        "release-please--branches--main",
        "release-please/v1.2.3",
        "gh-readonly-queue/main/pr-123-abc",
    ]
    for name in exceptions:
        check(f"exception checkout -b {name}", f"git checkout -b {name}", False, repo, home)

    # 3. Old and invalid names blocked (plus format + example in message)
    invalid_names = [
        "eel",
        "geoduck",
        "agent-1a2b3c",
        "loop-2646-read",
        "cleanup-speed",
        "emmanuelwunjc/model-rule-remote",
        "ticket-10",
        "wip/three-word-slug",
        "feat/two-words",
        "feat/123-two-words",
        "feat/a-b-c-d-e-f-g",
        "feat/123-a-b-c-d-e-f-g",
        "feat/Upper-Case-Slug",
        "feat/under_score_slug",
        "feat/non-ascii-caf\u00e9-slug",
        "feat/" + ("a" * 16) + "-" + ("b" * 16) + "-" + ("c" * 17),
        "feat/123-" + ("a" * 16) + "-" + ("b" * 16) + "-" + ("c" * 17),
        "feat/" + ("a" * 8) + "-" + ("b" * 8) + "-" + ("c" * 8) + "-" + ("d" * 8) + "-" + ("e" * 7) + "-" + ("f" * 7),
        "feat/123-" + ("a" * 8) + "-" + ("b" * 8) + "-" + ("c" * 8) + "-" + ("d" * 8) + "-" + ("e" * 7) + "-" + ("f" * 7),
    ]
    for name in invalid_names:
        check(
            f"invalid checkout -b {name}",
            f"git checkout -b {name}",
            True,
            repo,
            home,
            want_text=spec["example"],
        )
    check(
        "block message prints exact allowed format",
        "git checkout -b eel",
        True,
        repo,
        home,
        want_text=spec["format_help"],
    )

    # 4. All 7 command families + flag variations + safe non-create commands
    # 4a. git checkout
    check("checkout -B bad", "git checkout -B geoduck", True, repo, home)
    check("checkout -qb bad", "git checkout -qb eel", True, repo, home)
    check("checkout --orphan bad", "git checkout --orphan agent-1a2b3c", True, repo, home)
    check("checkout existing branch", "git checkout cleanup-speed", False, repo, home)
    check("checkout --detach", "git checkout --detach origin/main", False, repo, home)
    check("checkout -- path", "git checkout -- README.md", False, repo, home)

    # 4b. git switch
    check("switch -c bad", "git switch -c loop-2646-read", True, repo, home)
    check("switch -C bad", "git switch -C cleanup-speed", True, repo, home)
    check("switch --create bad", "git switch --create emmanuelwunjc/model-rule-remote", True, repo, home)
    check("switch --create=bad", "git switch --create=eel", True, repo, home)
    check("switch --force-create bad", "git switch --force-create geoduck", True, repo, home)
    check("switch --orphan bad", "git switch --orphan eel", True, repo, home)
    check("switch -c good", "git switch -c fix/2628-missing-data-line", False, repo, home)
    check("switch --detach", "git switch --detach HEAD", False, repo, home)
    check("switch -d", "git switch -d origin/main", False, repo, home)

    # 4c. git branch
    check("branch <new> bad", "git branch eel", True, repo, home)
    check("branch -f <new> bad", "git branch -f geoduck origin/main", True, repo, home)
    check("branch -m old bad", "git branch -m cleanup-speed loop-2646-read", True, repo, home)
    check("branch -M bad", "git branch -M agent-1a2b3c", True, repo, home)
    check("branch -c old bad", "git branch -c main cleanup-speed", True, repo, home)
    check("branch <new> good", "git branch feat/2644-generic-count-tool", False, repo, home)
    check("branch -m old good", "git branch -m eel fix/2628-missing-data-line", False, repo, home)
    check("branch list", "git branch", False, repo, home)
    check("branch -vv", "git branch -vv", False, repo, home)
    check("branch --merged main", "git branch --merged main", False, repo, home)
    check("branch --contains HEAD", "git branch --contains HEAD", False, repo, home)
    check("branch -d bad", "git branch -d eel", False, repo, home)
    check("branch -D bad", "git branch -D loop-2646-read", False, repo, home)
    check("branch -u", "git branch -u origin/main", False, repo, home)

    # 4d. git worktree add -b
    check("worktree add -b bad", "git worktree add .worktrees/01 -b eel", True, repo, home)
    check("worktree add -B bad", "git worktree add -B agent-1a2b3c .worktrees/01", True, repo, home)
    check("worktree add -fb bad", "git worktree add -fb geoduck .worktrees/01", True, repo, home)
    check("worktree add -b good", "git worktree add .worktrees/01 -b fix/2628-missing-data-line", False, repo, home)
    check("worktree add --detach", "git worktree add --detach .worktrees/rev HEAD", False, repo, home)

    # 4e. git push of a new branch vs existing remote branch
    check("push -u origin new bad", "git push -u origin eel", True, repo, home)
    check("push origin HEAD:bad", "git push origin HEAD:loop-2646-read", True, repo, home)
    check("push -u origin new good", "git push -u origin fix/2628-missing-data-line", False, repo, home)
    check("push existing remote branch with upstream", "git push origin cleanup-speed", False, repo, home)
    check(
        "push -u existing remote branch without local upstream",
        "git push -u origin emmanuelwunjc/legacy-pr-branch",
        False,
        repo,
        home,
    )
    # Current branch is non-conforming and unpushed:
    git(repo, "checkout", "-q", "eel")
    check("push current unpushed bad branch", "git push", True, repo, home)
    check("push origin current unpushed bad branch", "git push -u origin", True, repo, home)
    # Current branch tracks origin/main (never pushed under its own name):
    git(repo, "switch", "-q", "-c", "emmanuelwunjc/loop-1-2", "origin/main")
    check("push -u origin HEAD on branch tracking origin/main", "git push -u origin HEAD", True, repo, home)
    check("push on branch tracking origin/main", "git push", True, repo, home)
    check("push origin HEAD on branch tracking origin/main", "git push origin HEAD", True, repo, home)
    # Current branch is on remote with upstream:
    git(repo, "checkout", "-q", "cleanup-speed")
    check("push current existing remote branch", "git push", False, repo, home)
    git(repo, "checkout", "-q", "main")
    check("push --delete bad branch", "git push --delete origin cleanup-speed", False, repo, home)
    check("push :delete bad branch", "git push origin :cleanup-speed", False, repo, home)
    check("push --tags", "git push --tags", False, repo, home)
    check("push tag name", "git push origin v1.40.35", False, repo, home)

    # 4f. gh issue develop --name
    check("gh issue develop --name bad", "gh issue develop 2628 --name loop-2646-read", True, repo, home)
    check("gh issue develop -n bad", "gh issue develop 2628 -R o/r -n eel", True, repo, home)
    check("gh issue develop --name=bad", "gh issue develop 2628 --name=agent-1a2b3c", True, repo, home)
    check("gh issue develop without --name", "gh issue develop 2628 --checkout", True, repo, home)
    check("gh issue develop --name good", "gh issue develop 2628 -R o/r --name fix/2628-missing-data-line", False, repo, home)
    check("gh issue develop --list", "gh issue develop --list 2628", False, repo, home)
    check("gh issue develop -l", "gh issue develop -l 2628", False, repo, home)
    check("gh issue develop --help", "gh issue develop --help", False, repo, home)

    # 4g. orca worktree create
    check("orca worktree create without --branch", "orca worktree create --name eel --json", True, repo, home)
    check("orca worktree create loop-2646-read", "orca worktree create --name loop-2646-read --json", True, repo, home)
    check(
        "orca worktree create --branch user-prefixed old",
        "orca worktree create --name model-rule-remote --branch emmanuelwunjc/model-rule-remote --json",
        True,
        repo,
        home,
    )
    check(
        "orca worktree create --branch good",
        "orca worktree create --name loop-2628-1 --branch fix/2628-missing-data-line --json",
        False,
        repo,
        home,
    )
    check(
        "orca worktree create --branch=good",
        "orca worktree create --name review-570 --branch=chore/570-review-round-one --json",
        False,
        repo,
        home,
    )
    check("orca worktree create --help", "orca worktree create --help", False, repo, home)

    # 5. Shell syntax, wrappers, subshells, comments, data
    check("echo does not block", 'echo "git checkout -b eel"', False, repo, home)
    check("comment does not block", "git status # git checkout -b eel", False, repo, home)
    check("heredoc data does not block", "cat <<'EOF' > x.md\ngit checkout -b eel\nEOF", False, repo, home)
    check("bash -c blocks", "bash -c 'git switch -c geoduck'", True, repo, home)
    check("bash heredoc blocks", "bash <<'EOF'\ngit checkout -b eel\nEOF", True, repo, home)
    check("cmdsub blocks", 'echo "$(git checkout -b eel)"', True, repo, home)
    check("var assignment bad blocks", 'B=eel; git checkout -b "$B"', True, repo, home)
    check("var assignment good allows", 'B=fix/2628-missing-data-line; git checkout -b "$B"', False, repo, home)
    check("unknown var blocks", 'git checkout -b "$UNKNOWN_BRANCH"', True, repo, home)
    check("git -C bad blocks", f"git -C {other} checkout -b eel", True, repo, home)
    check("cd && push new bad blocks", f"cd {other} && git push -u origin cleanup-speed", True, repo, home)

    # 6. Known misses (hook reads only command text; scripts, wrappers, aliases are not caught)
    check("known miss: script file", "bash ./scripts/make-branch.sh", False, repo, home)
    check("known miss: git wrapper", "wt switch -c eel", False, repo, home)
    check("known miss: git alias", "git co eel", False, repo, home)
    check("known miss: python subprocess", "python3 -c \"import subprocess; subprocess.run(['git', 'checkout', '-b', 'eel'])\"", False, repo, home)

    # 7. Handrail config ratchet: repo cannot turn off, user can
    (repo / ".handrail.toml").write_text("[rules]\nbranch_name_guard = false\n", encoding="utf-8")
    check("ratchet: repo cannot disable", "git checkout -b eel", True, repo, home)
    (home / ".handrail.toml").write_text("[rules]\nbranch_name_guard = false\n", encoding="utf-8")
    check("ratchet: user can disable", "git checkout -b eel", False, repo, home)
    (home / ".handrail.toml").unlink()
    (repo / ".handrail.toml").unlink()

    # 8. Temporary per-repo exception: ticket-<n> passes in twenty only (branch_names.json).
    def clone(name, slug):
        path, store = tmp / name, tmp / f"{name}.git"
        subprocess.run(["git", "init", "--bare", "-q", str(store)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
        git(path, "commit", "--allow-empty", "-m", "init")
        url = f"https://github.com/{slug}.git"
        git(path, "remote", "add", "origin", url)
        git(path, "config", f"url.{store}.insteadOf", url)  # ls-remote stays on disk
        return path

    twenty = clone("twenty", "georgetown-mdi-gates4/twenty")
    plugin = clone("plugin", "emmanuelwunjc/yw-workflow")
    t = "georgetown-mdi-gates4/twenty"
    forms = [
        "git checkout -b ticket-123",
        "git switch -C ticket-123 origin/ticket-123",
        "git branch ticket-123",
        "git worktree add -b ticket-123 ../wt",
        "git push -u origin ticket-123",
        "git push origin HEAD:refs/heads/ticket-123",
        "gh issue develop 123 --base main --name ticket-123",
        "orca worktree create --name w --branch ticket-123",
    ]
    for cmd in forms:
        check(f"twenty clone allows: {cmd}", cmd, False, twenty, home)
        check(f"yw-workflow blocks: {cmd}", cmd, True, plugin, home)
    check("git -C into twenty", f"git -C {twenty} checkout -b ticket-123", False, plugin, home)
    check("git -C out of twenty", f"git -C {plugin} checkout -b ticket-123", True, twenty, home)
    check("cd into twenty then develop", f"cd {twenty} && gh issue develop 123 --name ticket-123", False, plugin, home)
    check("gh -R twenty from elsewhere", f"gh issue develop 123 -R {t} --name ticket-123", False, plugin, home)
    check("gh --repo= twenty, other case", "gh issue develop 123 --repo=Georgetown-MDI-Gates4/Twenty --name ticket-123", False, plugin, home)
    check("gh -R other repo from a twenty clone", "gh issue develop 123 -R emmanuelwunjc/yw-workflow --name ticket-123", True, twenty, home)
    check("gh --branch-repo other repo", f"gh issue develop 123 -R {t} --branch-repo o/other --name ticket-123", True, twenty, home)
    check("orca --repo path: twenty", f"orca worktree create --repo path:{twenty} --branch ticket-123", False, plugin, home)
    # Orca selectors: the hook asks `orca repo show`. A fake orca answers for two registered repos.
    fake = tmp / "bin"
    fake.mkdir()
    (fake / "orca").write_text(
        "#!/bin/sh\n"
        "[ \"$1 $2 $3 $5\" = 'repo show --repo --json' ] || exit 2\n"
        "case \"$4\" in\n"
        f"  twenty|name:twenty|id:rid-twenty|rid-twenty) url=https://github.com/{t}.git ;;\n"
        "  yw-workflow|name:yw-workflow|id:rid-yw) url=https://github.com/emmanuelwunjc/yw-workflow.git ;;\n"
        "  *) echo '{\"ok\":false,\"error\":{\"code\":\"repo_not_found\"}}'; exit 1 ;;\n"
        "esac\n"
        "printf '{\"ok\":true,\"result\":{\"repo\":{\"gitRemoteIdentity\":{\"remoteUrl\":\"%s\"}}}}' \"$url\"\n",
        encoding="utf-8",
    )
    (fake / "orca").chmod(0o755)
    real_path = os.environ["PATH"]
    os.environ["PATH"] = f"{fake}{os.pathsep}{real_path}"
    linked = tmp / "twenty-worktree"
    git(twenty, "worktree", "add", "-q", "--detach", str(linked))
    create = "orca worktree create --repo {} --branch ticket-5"
    for where in (twenty, linked):
        for sel in ("twenty", "name:twenty", "id:rid-twenty", "rid-twenty"):
            check(f"{where.name}: --repo {sel}", create.format(sel), False, where, home)
            check(f"{where.name}: --repo={sel}", f"orca worktree create --repo={sel} --branch ticket-5", False, where, home)
    for sel in ("yw-workflow", "name:yw-workflow", "id:rid-yw"):
        check(f"yw-workflow clone: --repo {sel}", create.format(sel), True, plugin, home)
        check(f"twenty clone, other repo: --repo {sel}", create.format(sel), True, twenty, home)
    check("the selector decides, not the folder", create.format("twenty"), False, plugin, home)
    check("unknown selector", create.format("nosuchrepo"), True, twenty, home)
    check("unresolved variable selector", create.format('"id:$RID"'), True, twenty, home)
    for flag in ("--project yw-workflow", "--project-host-setup x", "--environment other", "--pairing-code orca://pair?x"):
        check(f"repo not knowable here: {flag}", f"orca worktree create {flag} --branch ticket-5", True, twenty, home)
    check("--environment local still resolves", "orca worktree create --environment local --repo twenty --branch ticket-5", False, plugin, home)
    (fake / "orca").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    check("orca cannot answer: fail closed", create.format("twenty"), True, twenty, home)
    os.environ["PATH"] = real_path
    for name in ("ticket-", "ticket-abc", "ticket-123b", "ticket-1-2", "xticket-123", "eel"):
        check(f"twenty still blocks {name}", f"git checkout -b {name}", True, twenty, home)
    check("outside any repo", "git checkout -b ticket-123", True, tmp, home)

print(
    f"branch-name-guard: all {cases} checks pass"
    if not failures
    else f"branch-name-guard: {len(failures)} FAILED\n" + "\n".join(failures)
)
sys.exit(1 if failures else 0)
