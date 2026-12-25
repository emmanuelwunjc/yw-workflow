#!/usr/bin/env python3
"""Self-test for the push rule of hooks/git-safety-guard.sh.

The guard decides a push by the branch that it changes. A push to main is
permitted only when each push address is a repository inside a temp folder.

No case runs a push. Each case sends one event to the guard. The repositories
are temporary, and a network address is only text in a repository setting.
The guard's temp folder is a folder that the test sets with TMPDIR and TEMP.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from guard_harness import BASH, FAILED, GUARD, POOL, ROOT, check, drain, git, later

WINDOWS = os.name == "nt"


def outside_temp():
    """A folder to work in that no temp folder of the computer holds."""
    temps = [os.path.realpath(tempfile.gettempdir()), os.path.realpath("/tmp")]
    for base in (Path.home(), ROOT):
        real = os.path.normcase(os.path.realpath(base))
        if not any(real.startswith(os.path.normcase(t) + os.sep) for t in temps):
            return str(base)
    sys.exit("RESULT: 1 failed (no folder outside temp)")


def posix(path):
    return str(path).replace("\\", "/")


def link(target, at):
    if WINDOWS:
        import _winapi
        _winapi.CreateJunction(str(target), str(at))
    else:
        os.symlink(target, at, target_is_directory=True)


def run(command, cwd, tool="Bash", event_cwd=None, **env):
    """(exit code, output) of the guard for one command."""
    base = {k: v for k, v in os.environ.items() if k not in ("YW_HOOK_WINDOWS", "OSTYPE")}
    base.update(HOME=str(HOME), USERPROFILE=str(HOME), TMPDIR=str(TEMP), TEMP=str(TEMP), TMP=str(TEMP))
    base.update(env)
    event = {"tool_name": tool, "session_id": "t", "cwd": str(event_cwd or cwd), "tool_input": {"command": command}}
    done = subprocess.run([BASH, str(GUARD)], input=json.dumps(event), env=base, cwd=cwd,
                          capture_output=True, encoding="utf-8", timeout=60)
    return done.returncode, done.stdout


def expect(want, command, cwd, label="", **kw):
    def judge(got):
        code, out = got
        verdict = "refused" if code == 2 or '"deny"' in out else "permitted" if code == 0 else f"exit {code}"
        return verdict == want, f"{want} on {Path(cwd).name}: {command!r}{label} (got {verdict})"
    later(judge, run, command, cwd, **kw)


def refused(cwd, *commands, **kw):
    for command in commands:
        expect("refused", command, cwd, **kw)


def permitted(cwd, *commands, **kw):
    for command in commands:
        expect("permitted", command, cwd, **kw)


def repo(path, branch="main", url=None, **settings):
    git("init", "-q", "-b", branch, str(path))
    git("-C", str(path), "commit", "-q", "--allow-empty", "-m", "i")
    if url:
        git("-C", str(path), "config", "remote.origin.url", url)
        git("-C", str(path), "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
    for key, value in settings.items():
        git("-C", str(path), "config", key.replace("__", "."), value)
    return path


def bare(path):
    git("init", "-q", "--bare", "-b", "main", str(path))
    return path


def upstream(path, branch, merge="main"):
    git("-C", str(path), "config", f"branch.{branch}.remote", "origin")
    git("-C", str(path), "config", f"branch.{branch}.merge", f"refs/heads/{merge}")


with tempfile.TemporaryDirectory(dir=outside_temp(), prefix=".push-selftest-") as tmp:
    top = Path(os.path.realpath(tmp))
    TEMP, HOME, OTHER, ELSE = (top / n for n in ("tmp", "home", "tmp-other", "elsewhere"))
    for folder in (TEMP, HOME, OTHER, ELSE):
        folder.mkdir()
    NET = "https://example.invalid/o/r.git"
    near, far, beside = bare(TEMP / "near.git"), bare(ELSE / "far.git"), bare(OTHER / "o.git")

    # A network push address. `main` has an upstream, `topic` follows main.
    main = repo(top / "main", url=NET)
    upstream(main, "main")
    git("-C", str(main), "branch", "topic")
    feat = repo(top / "feat", "feat/x", url=NET)
    master = repo(top / "master", "master", url=NET)

    print("=== a destination that is main ===")
    refused(feat, "git push origin main", "git push origin HEAD:main", "git push origin topic:main",
            "git push origin refs/heads/main", "git push origin topic:refs/heads/main",
            "git push origin topic:heads/main", "git push origin master", "git push origin :main",
            "git push origin --delete main", "git push --delete origin main", "git push -d origin main",
            "git push --del origin main", "git push origin +HEAD:main", "git push -f origin main",
            "git push --force-with-lease origin topic:main", "git push --force origin topic main",
            "git push origin topic main", "git push -u origin topic:main", "git push -o ci.skip origin main",
            "git push origin main 2>&1", "git push --dry-run origin main", f"git push {NET} main")
    refused(main, "git push", "git push origin", "git push origin HEAD", "git push -u origin HEAD",
            "git push origin @", "git push --force", "git push -f origin", "git push -v")
    refused(master, "git push", "git push origin HEAD")
    refused(feat, f"git -C {posix(main)} push", f'cd "{posix(main)}" && git push',
            "git status && git push origin main", "git push origin feat/x; git push origin main",
            "if git push origin main; then echo ok; fi", "git subtree push --prefix sub origin main",
            f"git send-pack {NET} main")

    print("=== all branches ===")
    refused(feat, "git push --all origin", "git push --mirror origin", "git push --branches origin",
            "git push --mirr origin", "git push origin 'refs/heads/*'", "git push origin '*:*'",
            "git push origin :", "git push origin +:")

    print("=== a configured push ===")
    up = repo(top / "up", "work", url=NET, push__default="upstream")
    upstream(up, "work")
    simple = repo(top / "simple", "work", url=NET, push__default="simple")
    upstream(simple, "work")
    refused(up, "git push", "git push origin", "git push origin work", "git push origin HEAD")
    refused(simple, "git push")
    permitted(simple, "git push -u origin HEAD", "git push origin work")
    matching = repo(top / "matching", "work", url=NET, push__default="matching")
    refused(matching, "git push", "git push origin")
    refused(feat, "git -c push.default=matching push", "git -c remote.origin.mirror=true push",
            "git -c remote.origin.push=HEAD:main push", "git -c include.path=/x push")
    mapped = repo(top / "mapped", "work", url=NET, remote__origin__push="refs/heads/work:refs/heads/main")
    refused(mapped, "git push", "git push origin", "git push origin work")
    mirror = repo(top / "mirror", "work", url=NET, remote__origin__mirror="true")
    refused(mirror, "git push", "git push origin work")

    print("=== an alias ===")
    alias = repo(top / "alias", "feat/x", url=NET, alias__pm="push origin main", alias__pf="push --force origin main",
                 alias__p="push", alias__sh="!git push origin main", alias__two="pm",
                 alias__fn='!f() { git push origin "$1"; }; f', alias__ok="push origin feat/x",
                 alias__st="status -sb", alias__bad="!git push origin 'main")
    refused(alias, "git pm", "git pf", "git p origin main", "git sh", "git two", "git fn main", "git bad",
            "git -c alias.z='push origin main' z", "git -c push.default=matching p", "git --git-dir=.git p",
            "GIT_DIR=.git git p", "git config alias.new 'push origin main' && git new")
    permitted(alias, "git ok", "git st", "git p origin feat/x")

    print("=== text inside another shell, and other forms ===")
    refused(feat, 'bash -c "git push origin main"', 'bash -c "git push -f origin main"', "sh -c 'git push origin main'",
            "bash -lc 'git push origin HEAD:main'", 'eval "git push origin main"', "eval git push origin main",
            'echo "$(git push origin main)"', "echo `git push origin main`", "bash <<< 'git push origin main'",
            "echo 'git push origin main' | sh", "bash <<'EOF'\ngit push origin main\nEOF",
            "env git push origin main", "timeout 60 git push origin main", "command git push origin main",
            "/usr/bin/git push origin main", "git.exe push origin main", "sudo git push origin main",
            "find . -maxdepth 0 -exec git push origin main \\;", "timeout 9 bash -c 'git push origin main'",
            "trap 'git push origin main' EXIT", "echo main | xargs git push origin",
            'G=git; "$G" push origin main', "while git push origin main; do break; done")

    print("=== a destination that the guard cannot tell ===")
    refused(feat, 'git push origin "$BRANCH"', "git push -f origin $BRANCH", 'git push origin "HEAD:$BRANCH"',
            'git push origin "${B:-main}"', "git push origin {feat/x,main}", "git push $REMOTE feat/x",
            'git push "$REMOTE"', 'x="git push origin main"; eval "$x"', "git push --repo=origin",
            "git push --unknown-flag origin feat/x", "GIT_DIR=/x/.git git push origin feat/x",
            "git --git-dir=/x/.git push origin feat/x", "git checkout main && git push",
            "git switch main; git push origin HEAD", "git branch -M main && git push -u origin HEAD",
            "git config push.default matching && git push", "gh pr checkout 5 && git push",
            "git rebase feat/x main && git push", "git symbolic-ref HEAD refs/heads/main && git push",
            "cat <<EOF\n$(git push origin main)\nEOF")
    detached = repo(top / "detached", "work", url=NET)
    git("-C", str(detached), "checkout", "-q", "--detach")
    refused(detached, "git push", "git push origin HEAD")

    print("=== a push of a work branch ===")
    permitted(feat, "git push", "git push origin", "git push origin feat/x", "git push -u origin HEAD",
              "git push origin HEAD", "git push --force origin feat/x", "git push -f",
              "git push origin --delete feat/x", "git push --delete origin feat/x", "git push origin :feat/x",
              "git push --tags", "git push origin --tags", "git push origin tag v1",
              "git push origin 0123abc:refs/heads/checked/one", 'git push origin "$SHA:refs/heads/checked/one"',
              "git push origin refs/tags/v1", "git push origin 'refs/tags/*'", "git push origin main-2",
              'bash -c "git push origin feat/x"', "timeout 60 git push origin feat/x", "git push origin feat/x 2>&1")
    permitted(main, "git push origin topic", "git push origin topic:feat/y", "git push --tags",
              "git checkout -b feat/new && git push -u origin HEAD", "git switch -c feat/new && git push origin HEAD")
    permitted(feat, "git remote -v && git push", "git config user.name t && git push origin feat/x")
    permitted(feat, "gh pr merge 5 --squash", "git status", "echo git push origin main",
              "grep -r 'git push origin main' .", 'git commit -m "docs: say git push origin main"',
              "git commit -m \"$(cat <<'EOF'\nrun git push origin main\nEOF\n)\"",
              "gh pr create --body \"$(cat <<'EOF'\nUse `git push origin main` never, it's $(git push) text\nEOF\n)\"",
              "cat <<'EOF'\ngit push origin main\nEOF")

    print("=== a local push address ===")
    work = repo(top / "work", url=posix(near))
    upstream(work, "main")
    permitted(work, "git push origin HEAD:main", "git push", "git push origin main",
              "git push origin --delete main", "git push --all origin", f"git push {posix(near)} HEAD:main",
              f"git push file://{'/' if WINDOWS else ''}{posix(near)} HEAD:main",
              "git push origin main 2>&1", f"git -C {posix(work)} push origin main",
              "git -c push.default=current push")
    refused(work, f"git push {posix(far)} HEAD:main", f"git push {posix(beside)} HEAD:main",
            f"git push file://{'/' if WINDOWS else ''}{posix(far)} HEAD:main",
            f"git push file://{'/' if WINDOWS else ''}{posix(TEMP)}/ne%61r.git HEAD:main",
            f"git push file://localhost{posix(near)} HEAD:main", "git push ../tmp/near.git HEAD:main",
            f"git push {posix(TEMP)}/no-such.git HEAD:main", f"git push {posix(TEMP)} HEAD:main",
            "git push //server/share/r.git HEAD:main", r"git push '\\server\share\r.git' HEAD:main",
            "git push host:path/r.git HEAD:main", "git push ssh://host/r.git HEAD:main", f"git push {NET} HEAD:main",
            "git push ext::cmd HEAD:main", "git push nowhere HEAD:main", f"git push {posix(TEMP)}/../elsewhere/far.git main")
    print("=== a local push of main is a command on its own ===")
    refused(work, f"git remote set-url origin {posix(far)}; git push origin main", "cd . && git push origin main",
            "git status && git push origin main", "git push origin main && echo ok", "git push origin main | cat",
            "git push origin main > out.txt", "env git push origin main", "X=1 git push origin main",
            "TMPDIR=/ git push origin main", "GIT_SSH=x git push origin main", 'bash -c "git push origin main"',
            "git push --receive-pack=x origin main", "git push --exec=x origin main", "git push --repo=origin",
            "git --config-env=a.b=C push origin main", "git -c core.sshCommand=x push origin main",
            'git push "$R" main', "git push origin main $(echo)")
    refused(work, f"git -c remote.origin.pushurl={NET} push origin main",
            f"git -c url.{NET}.insteadOf={posix(near)} push origin main",
            f"git -c url.{NET}.pushInsteadOf={posix(near)} push {posix(near)} HEAD:main",
            "git -c remote.origin.receivepack=x push origin main")

    def case(name, url, **settings):
        path = repo(top / name, url=url, **settings)
        upstream(path, "main")
        return path

    refused(case("second", posix(near), remote__origin__pushurl=NET), "git push origin main", "git push")
    refused(case("instead", "my:r", **{f"url__{NET}__insteadOf": "my:"}), "git push origin main")
    refused(case("pushinstead", posix(near), **{f"url__{NET}__pushInsteadOf": posix(TEMP)}), "git push origin main")
    refused(case("far-config", posix(far)), "git push origin main", "git push")
    refused(case("pack", posix(near), remote__origin__receivepack="x"), "git push origin main")
    two = case("two", posix(near))
    git("-C", str(two), "config", "--add", "remote.origin.url", posix(far))
    refused(two, "git push origin main")

    print("=== links: the real path decides ===")
    link(far, TEMP / "out.git")
    link(near, ELSE / "in.git")
    link(TEMP, top / "temp-link")
    refused(work, f"git push {posix(TEMP / 'out.git')} HEAD:main")
    permitted(work, f"git push {posix(ELSE / 'in.git')} HEAD:main")
    through = {k: str(top / "temp-link") for k in ("TMPDIR", "TEMP", "TMP")}
    permitted(work, "git push origin main", f"git push {posix(top / 'temp-link' / 'near.git')} HEAD:main", **through)
    pointer = TEMP / "pointer"
    pointer.mkdir()
    (pointer / ".git").write_text(f"gitdir: {posix(far)}\n")
    refused(work, f"git push {posix(pointer)} HEAD:main")
    print("=== a temp folder that does not count ===")
    refused(work, "git push origin main", label=" (home is inside temp)", HOME=str(TEMP / "h"), USERPROFILE=str(TEMP / "h"))
    refused(work, "git push origin main", label=" (home is temp)", HOME=str(TEMP), USERPROFILE=str(TEMP))
    root = {k: Path(top.anchor).as_posix() for k in ("TMPDIR", "TEMP", "TMP")}
    refused(work, f"git push {posix(far)} HEAD:main", label=" (temp is a disk root)", **root)
    if WINDOWS:
        permitted(work, f"git push {str(near).upper().replace(os.sep, '/')} HEAD:main")
        refused(work, "git push /tmp/near.git HEAD:main")

    print("=== PowerShell ===")
    ps = {"tool": "PowerShell"}
    refused(feat, "git push origin main", "& git push origin main", "git push origin $branch", **ps)
    refused(feat, r'& "C:\Program Files\Git\cmd\git.exe" push origin main', **ps)
    permitted(feat, "git push origin feat/x", "git status", **ps)

    print("=== the refusal text ===")
    for command, words in (("git push origin HEAD:main", ("main", "work branch", "pull request", "temp folder")),
                           ('git push origin "$B"', ("work branch", "temp folder"))):
        _, out = run(command, feat)
        check(all(w in out for w in words), f"the refusal of {command!r} says {words}")

    print("=== usual git commands end with exit 0 or 2 ===")
    empty = top / "empty"
    git("init", "-q", "-b", "main", str(empty))
    nowhere = top / "no-repo"
    nowhere.mkdir()
    usual = ("git status", "git log -1", "git diff", "git add -A", "git commit -m x", "git fetch", "git pull",
             "git push", "git push origin main", "git push -u origin feat/x", "git init", "git clone a b",
             "git branch --show-current", "git stash list", "git unknown-word", "git", "ls .github")
    for folder in (empty, nowhere):
        for command in usual:
            later(lambda got, n=f"exit 0 or 2 on {folder.name}: {command}": (got[0] in (0, 2), f"{n} (got {got[0]})"),
                  run, command, folder)
    for command in usual:
        later(lambda got, n=f"exit 0 or 2, event folder is gone: {command}": (got[0] in (0, 2), f"{n} (got {got[0]})"),
              run, command, nowhere, event_cwd=top / "gone")
    drain()
    if not WINDOWS:  # Windows cannot remove the folder that a process is in
        for command in usual:
            done = subprocess.run(
                ["bash", "-c", 'mkdir g && cd g && rmdir ../g && printf %s "$1" | "$2"', "-",
                 json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}), str(GUARD)],
                cwd=nowhere, capture_output=True, timeout=60)
            check(done.returncode in (0, 2), f"exit 0 or 2 in a removed folder: {command} (got {done.returncode})")

    print("=== a push that the guard cannot check is refused ===")
    for fault in ("crashes", "is absent"):
        for module in ("git_push_rule.py", "git_push_target.py"):
            copy = top / f"{fault[:2]}-{module[:-3]}"
            shutil.copytree(GUARD.parent, copy, ignore=shutil.ignore_patterns("tests", "__pycache__"))
            if fault == "crashes":
                (copy / module).write_text("raise SystemExit(1)\n", encoding="utf-8")
            else:
                (copy / module).unlink(missing_ok=True)
            for command, want in (("git push origin feat/x", True), ("git status", False)):
                event = json.dumps({"tool_name": "Bash", "cwd": str(feat), "tool_input": {"command": command}})
                done = subprocess.run([BASH, str(copy / GUARD.name)], input=event, cwd=feat, capture_output=True,
                                      encoding="utf-8", timeout=60)
                check(('"deny"' in done.stdout) is want and done.returncode == 0,
                      f"{module} {fault}: {command!r} refused is {want}")

    print("=== hooks.json starts the guard for each git command ===")
    groups = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    for tool in ("Bash", "PowerShell"):
        entries = [h for g in groups if g["matcher"] == tool for h in g["hooks"] if h["command"].endswith("/" + GUARD.name)]
        check([h.get("if") for h in entries] == [f"{tool}(*git*)"], f"{tool} has one start entry, {tool}(*git*)")
        check(all(h.get("timeout") == 60 and h.get("onFailure") == "block" for h in entries),
              f"the {tool} entry keeps its time limit and failure rule")

    drain()
    for at in (TEMP / "out.git", ELSE / "in.git", top / "temp-link"):
        os.rmdir(at) if WINDOWS else os.unlink(at)  # the clean-up must not follow a link

POOL.shutdown()
print(f"RESULT: {len(FAILED)} failed")
raise SystemExit(1 if FAILED else 0)
