#!/usr/bin/env python3
"""Self-test for more forms of a command that the push rule must read.

No case runs a push. Each case sends one event to the guard.
"""
import os
import sys
import tempfile
from pathlib import Path

from guard_harness import FAILED, POOL, drain, git, stand_in
from push_harness import NET, WINDOWS, bare, outside_temp, permitted, posix, refused, repo, run, use_folders

with tempfile.TemporaryDirectory(dir=outside_temp(), prefix=".push-forms-") as tmp:
    top = Path(os.path.realpath(tmp))
    TEMP, HOME, notes = top / "tmp", top / "home", top / "github-notes"
    for folder in (TEMP, HOME, notes):
        folder.mkdir()
    use_folders(HOME, TEMP)
    feat = repo(top / "feat", "feat/x", url=NET)
    alias = repo(top / "alias", "feat/x", url=NET, alias__pm="push origin main")

    print("=== group 1: the program name ===")
    refused(feat, "GIT push origin main", "Git push origin main", "echo git && GIT push origin main",
            "BASH -c 'Git push origin main'", "/usr/bin/GIT push origin HEAD:main")
    refused(alias, "GIT pm")
    permitted(feat, "GIT push origin feat/x", "Git status")
    if WINDOWS:
        refused(feat, "GIT.EXE push origin main", "Git.Exe push origin main")
        refused(feat, r'& "C:\Program Files\Git\cmd\GIT.EXE" push origin main', tool="PowerShell")

    print("=== group 2: indirect command text ===")
    refused(feat, "env -S 'git push origin main'", "env -S'git push origin main'", "env -iS 'git push origin main'",
            "env --split-string='git push origin main'", "/usr/bin/env -S 'git push origin main'",
            "sudo env -S 'git push origin main'", "source <(echo git push origin main)",
            ". <(echo git push origin main)", "source < <(echo git push origin main)",
            "source /dev/stdin <<< 'git push origin main'", "echo git push origin main | source /dev/stdin")
    permitted(feat, "env -S 'git status'", "env -u X git push origin feat/x", "source <(echo true) && git status",
              "source ./env.sh && git push origin feat/x", ". ./env.sh; git push origin feat/x",
              "env git commit -S -m x && git push origin feat/x")

    print("=== group 3: settings that define a git command ===")
    dots = repo(top / "dots", "feat/x", url=NET, alias__only="push origin main", alias__via="only",
                alias__look="log -1", alias__hop="!git only")
    there = posix(dots / ".git")
    refused(feat, f"git --git-dir={there} only", f"git --git-dir {there} only", f"GIT_DIR={there} git only",
            f"env GIT_DIR={there} git only", f"export GIT_DIR={there}; git only", f"git --git-dir={there} via",
            f"git --git-dir={there} hop", f"GIT_DIR={there} git via", 'git --git-dir="$D" only',
            "git -C .. --git-dir=dots/.git only", "git --config-env=alias.pm=V pm",
            "git --config-env alias.pm=V pm", "git --config-env=include.path=V pm")
    permitted(feat, f"git --git-dir={there} look", f"git --git-dir={there} status",
              f"git --git-dir={there} shortlog -1", f"git --git-dir {there} count-objects",
              f"git --git-dir={there} submodule status", 'git --git-dir="$D" shortlog -1',
              "git --config-env=http.extraheader=V ls-remote")

    print("=== group 4: another repository in the same push ===")
    bare_rule = repo(top / "plain", "feat/x", url=NET, push__recurseSubmodules="on-demand")
    deep = repo(top / "deep", "feat/x", url=NET)
    by_push = repo(top / "by-push", "feat/x", url=NET, push__recurseSubmodules="only")
    by_all = repo(top / "by-all", "feat/x", url=NET, submodule__recurse="true")
    for folder in (deep, by_push, by_all):
        (folder / ".gitmodules").write_text("", encoding="utf-8")
    refused(deep, "git push --recurse-submodules=on-demand", "git push --recurse-submodules=only origin",
            "git push --recurse-submodules on-demand", "git push --recurse-sub=on-demand",
            "git -c push.recurseSubmodules=on-demand push", "git -c submodule.recurse=true push",
            "git -c Submodule.Recurse push origin", "git config submodule.recurse true && git push")
    permitted(deep, "git push", "git push --recurse-submodules=on-demand origin feat/x",
              "git push --recurse-submodules=check", "git push --recurse-submodules=no",
              "git -c submodule.recurse=false push")
    for folder in (by_push, by_all):
        refused(folder, "git push", "git push origin")
        permitted(folder, "git push origin feat/x", "git push --no-recurse-submodules",
                  "git push --recurse-submodules=check", "git status")
    permitted(bare_rule, "git push", "git push --recurse-submodules=on-demand")

    print("=== group 5: an unrelated part of the same command ===")
    permitted(feat, "bash --version && git push origin feat/x", "sh --help; git push origin feat/x",
              "bash --version > git-push.txt", "zsh --version | grep 'git push'", "pwsh --version; git push origin feat/x",
              'git commit -m "$(cat <<EOF\nat $(git rev-parse --short HEAD)\nEOF\n)" && git push origin feat/x')
    refused(feat, "echo git push origin main | bash -s -- --version", "echo git push origin main | sh --norc",
            "python3 <<EOF\n$(git rev-parse HEAD)\nos.system('git push origin main')\nEOF",
            'x="$(sh <<EOF\n$(git rev-parse HEAD)\nEOF\n)" && git push origin feat/x')
    refused(alias, "cat <<EOF\n$(git pm)\nEOF\ngit push origin feat/x", "cat <<EOF\n$(GIT push origin main)\nEOF")
    quiet = repo(top / "quiet", url=NET)
    git("-C", str(quiet), "branch", "topic")
    permitted(quiet, "git switch -q topic && git push -u origin HEAD", "git checkout --quiet topic && git push origin HEAD")
    refused(quiet, "git switch -q main && git push -u origin HEAD", "git switch -q no-such && git push -u origin HEAD",
            "git switch -f topic && git push -u origin HEAD")

    print("=== group 6: text of a here-document ===")

    def doc(end="", head="cat <<EOF"):
        """A substitution whose here-document holds a push of main and a harmless git substitution."""
        return f"$({head}\ngit push origin main\nat $(git rev-parse HEAD)\nEOF\n{end})"

    refused(feat, f'bash -c "{doc()}"', f'sh -c "{doc()}"', f'bash -lc "{doc()}"', f'ssh host "{doc()}"',
            doc(), f'"{doc()}"', f'x={doc()}; $x', f'x="{doc()}"; sh -c "$x"', f'eval "{doc()}"',
            f'x="{doc(head="cat > run.sh <<EOF")}"; sh run.sh', f'echo "{doc(head="cat <<EOF > run.sh")}" && sh run.sh',
            'bash -c "cat > run.sh <<EOF\ngit push origin main\nat $(git rev-parse HEAD)\nEOF\nsh run.sh"',
            'bash -c "cat > run.sh <<EOF\ngit push origin main\nat $(git rev-parse HEAD)\nEOF\n" && sh run.sh',
            f'bash -c "{doc(head="cat - <<EOF")}"', f'git commit -m "{doc(head="cat - <<EOF")}"',
            f'git commit -m "{doc(head="cat <<EOF | sh")}"', f'git commit -m "{doc("sh run.sh" + chr(10))}"',
            f'git commit -m "{doc(head="cat <<EOF > run.sh")}" && sh run.sh', f'git commit -m "x" "{doc()}"',
            f'git commit -F "{doc()}"', f'git -c alias.z=!sh z -m "{doc()}"', f'/tmp/git commit -m "{doc()}"',
            f'env git commit -m "{doc()}"', f'gh alias set --body "{doc()}"', f'gh pr view 1 -t "{doc()}" | sh', f'sh -m "{doc()}"',
            f'x="{doc()}" git commit -m "{doc()}"; $x')
    text = "$(cat <<EOF\nat $(git rev-parse --short HEAD)\nEOF\n)"
    then = "&& git push origin feat/x"
    permitted(feat, f'git commit -m "{text}" {then}', f'git commit -am "{text}" {then}',
              f'git commit --message "{text}" {then}', f'git commit --message="{text}" {then}',
              f'git -C . commit -m "{text}" {then}', f'gh pr create --title t --body "{text}" {then}',
              f'gh pr create -t "{text}" -b "{text}" {then}', f'gh issue create --body="{text}" {then}')
    refused(feat, f'git commit -m "{doc()}" && git push origin main')

    print("=== group 7: the script of a shell is its first operand ===")
    push_main, push_feat = "'git push origin main'", "'git push origin feat/x'"
    # `$OPTS` can hold options, so the words after it are still read.
    before = ("bash -c --", "bash -c -", "bash -c -e", "bash -ce --", "bash -e -c", "bash +e -c", "bash +c", "sh -c --",
              "bash -o pipefail -c", "bash -c -o pipefail", "bash +o posix -c", "bash -O extglob -c", "bash -c -O extglob",
              "bash -co pipefail", "bash -oc pipefail", "bash -euo pipefail -c", "bash -oo errexit pipefail -c",
              "bash -oO errexit extglob -c", "bash --rcfile /dev/null -c", "bash --init-file /dev/null -c",
              "bash -rcfile /dev/null -c", "bash --norc -c", "bash -norc -c", "bash -noprofile -c", "dash -oc errexit",
              "zsh -oerrexit -c", "zsh -o errexit -c", "zsh -co errexit", "zsh --emulate sh -c", "ksh -oerrexit -c",
              "sudo bash -c --", "bash +norc errexit", "bash -e -rcfile", "zsh -rcfile", "bash $OPTS -c", 'bash "$OPTS" -c --',
              "bash $OPTS /dev/null -c", "bash $OPTS pipefail -c", "bash -c $OPTS", 'bash -c "$OPTS"', "bash $OPTS", 'bash "$OPTS"',
              "bash -c $OPTS pipefail", "bash -c -$OPT pipefail", "bash -$OPT", "bash {-e,-c}", "bash -o $OPTS",
              "bash --rcfile $FILE /dev/null -c", "bash -c -- $NONE", "zsh $OPTS errexit -c", "ksh -o $OPTS")
    refused(feat, *(f"{shell} {push_main}" for shell in before))
    permitted(feat, *(f"{shell} {push_feat}" for shell in before))
    refused(feat, f"echo {push_main} | bash -norc", f"echo {push_main} | bash -oO errexit extglob")
    refused(feat, 'bash $OPTS -c "$1" && git push origin feat/x', 'bash -c $OPTS "$1" && git push origin feat/x')
    # After `--`, `-c` is the name of a script file. The words after a script are its arguments.
    permitted(feat, f"bash -- -c {push_main}", f"bash -e -- -c {push_main}", f"bash run.sh -c {push_main}",
              f"bash -c true {push_main}", f"bash -C run.sh {push_main}", 'bash "$DIR/run.sh" && git push origin feat/x',
              f"bash run$N.sh {push_main}", f"bash -- $FILE {push_main}", 'bash "$FILE" "$1" && git push origin feat/x')

    print("=== group 8: each way to push has one destination rule ===")
    trunk = repo(top / "trunk", url=NET)
    ways = ("git push origin", f"git send-pack {NET}", f"git send-pack --receive-pack x {NET}",
            "git subtree push -P sub origin", "git subtree --prefix=sub push origin")
    both = ("main", "master", "HEAD:main", "topic:main", "refs/heads/main", "topic:refs/heads/main", "topic:heads/main",
            "+main", "+HEAD:main", ":main", ":", "+:", "'refs/heads/*'", "'*:*'", "$B", '"$B"', '"HEAD:$B"', '"${B:-main}"',
            "{feat/x,main}", "topic main")
    neither = ("feat/x", "HEAD:feat/x", "+HEAD:feat/x", ":feat/x", "0123abc:refs/heads/checked/one", "main-2",
               '"$SHA:refs/heads/checked/one"', "refs/tags/v1", "'refs/tags/*'")
    many = ("$SHA:feat/x", "${SHA}:feat/x", "+$SHA:feat/x", "$(cat ref):feat/x", '"${refs[@]}:feat/x"', "feat/y $SHA:feat/x")
    for way in ways:
        for folder in (trunk, feat):
            refused(folder, *(f"{way} {name}" for name in both))
            permitted(folder, *(f"{way} {name}" for name in neither))
        if not way.startswith("git push"):  # a source with no quotes can make more than one name
            refused(feat, *(f"{way} {name}" for name in many))
        refused(trunk, f"{way} HEAD", f"{way} @", f"git switch feat/x; {way} HEAD")
        permitted(feat, f"{way} HEAD", f"{way} @", f"git checkout -b feat/y && {way} HEAD")
        refused(feat, f"git checkout main && {way} HEAD")

    print("=== group 9: the options of send-pack and subtree ===")
    url = f"{NET} main"
    refused(feat, "git send-pack --all origin", f"git send-pack {NET} --all", f"git send-pack --mirror {NET}",
            f"git send-pack --al {NET}", f"echo main | git send-pack --stdin {NET}", f"git send-pack --stdin {NET} feat/x",
            f"git send-pack --receive-pack x {url}", f"git send-pack --receive-pack=x {url}", f"git send-pack --exec x {url}",
            f"git send-pack --exec=x {url}", f"git send-pack -o x {url}", f"git send-pack --push-option x {url}",
            f"git send-pack --remote origin {url}", f"git send-pack -f --thin {url}", f"git send-pack -- {url}",
            f"git send-pack {NET} feat/x main", f"git send-pack {NET}", f"git send-pack --receive-pack {url}",
            f"git send-pack --unknown {NET} feat/x", f"git send-pack $OPTS {NET} feat/x", f"git send-pack --exec $X {NET} feat/x",
            "git send-pack {" + NET + ",main} feat/x", 'git send-pack "$@" feat/x', 'git send-pack "${to[@]}" feat/x')
    permitted(feat, *(f"git send-pack {opts} {NET} feat/x" for opts in (
        "--receive-pack x", "--receive-pack=x", "--exec x", "--exec=x", "-o x", "-ox", "--push-option x", "--remote origin",
        "-f", "--no-force", "-v --thin", "--no-thin", "--signed=no", "--force-with-lease=main:0123abc", "--")),
        'git send-pack "$URL" feat/x', f"git send-pack {NET} feat/x --atomic")
    places = ("-P sub", "-Psub", "-qP sub", "--prefix=sub", "--prefix sub", "--pre sub", "-P sub -b split", "-P sub --rejoin -m text",
              "-P sub --annotate=x --onto abc", '-P "$DIR"', '--prefix="$DIR"')
    for opts in places:
        forms = (f"git subtree {opts} push origin", f"git subtree push {opts} origin", f"git subtree push origin {opts}")
        refused(feat, *(f"{form} main" for form in forms))
        permitted(feat, *(f"{form} feat/x" for form in forms))
        permitted(trunk, f"git subtree {opts} split", f"git subtree split {opts}", f"git subtree {opts} add {url}",
                  f"git subtree add {opts} origin main", f"git subtree pull {opts} origin main")
    refused(feat, "git subtree push", "git subtree push -P sub origin", "git subtree push -P sub --unknown origin feat/x",
            "git subtree --unknown x push -P sub origin main", "git subtree push -P sub $REMOTE feat/x",
            'C=push; git subtree "$C" -P sub origin main', "git subtree -P sub push -- origin main")
    # With no quotes, the value of an option can also hold `push`, or take the place of the next word.
    for opts in ("-P $X", "--prefix $X", "--prefix=$X", "-P$X", "-P sub -m $X", "-P sub -b $X", "-P sub --onto $X", "-q$X"):
        refused(feat, f"X='sub push'; git subtree {opts} origin main", f"X='sub push origin'; git subtree {opts} main",
                f"git subtree push {opts} origin feat/x", f"git subtree push origin {opts} feat/x")
    refused(feat, "X='sub push'; git subtree -P add -P $X add main")
    permitted(feat, "git subtree split -P $DIR && git push origin feat/x", "git subtree -P $DIR split",
              "git subtree add -P $DIR origin main && git push origin feat/x")

    print("=== group 10: send-pack and subtree push in a repository that cannot be told ===")
    for tail in (f"send-pack {NET} feat/x", "subtree push -P sub origin feat/x", "subtree -P sub push origin feat/x"):
        refused(feat, f"GIT_DIR=/x/.git git {tail}", f"GIT_NAMESPACE=n git {tail}", f"GIT_CONFIG_COUNT=1 git {tail}",
                f"export GIT_DIR=/x/.git; git {tail}", f"git --git-dir=/x/.git {tail}", f"git --work-tree=/x {tail}",
                f"git --config-env=a.b=C {tail}", f"git -c include.path=/x {tail}", f'cd "$DIR" && git {tail}',
                f'git -C "$DIR" {tail}')
        permitted(feat, f"GIT_SSH=x git {tail}", f"git -C . {tail}", f"git -c user.name=t {tail}")
    permitted(feat, "GIT_DIR=/x/.git git subtree split -P sub", "git --git-dir=/x/.git subtree add -P sub origin main")

    print("=== with no answer, the word push alone refuses ===")
    no_jq = stand_in(top / "no-jq", "jq", "exit 1")
    broken = {"no python3": {"GIT_SAFETY_PYTHON": str(top / "no-such-python")},
              "no jq": {"PATH": f"{no_jq}{os.pathsep}{os.environ['PATH']}"}}
    for fault, env in broken.items():
        refused(feat, 'P=push; git "$P" origin main', "git push origin feat/x", label=f" ({fault})", **env)
        permitted(feat, "git status", label=f" ({fault})", **env)
        permitted(notes, "echo commit push", label=f" ({fault})", **env)
    drain()

    print("=== the early end ===")
    nothing = stand_in(top / "nothing", "jq", "exit 1")
    env = {"GIT_SAFETY_PYTHON": str(top / "no-such-python"), "PATH": f"{nothing}{os.pathsep}{os.environ['PATH']}"}
    permitted(feat, "ls", "echo push commit", label=" (no jq, no python3)", **env)

    print("=== a push of main to the temp folder ===")
    work = repo(top / "work", url=posix(bare(TEMP / "near.git")))
    permitted(work, "git push origin main")
    refused(work, "git -c submodule.recurse=true push origin main")
    drain()

POOL.shutdown()
print(f"RESULT: {len(FAILED)} failed")
raise SystemExit(1 if FAILED else 0)
