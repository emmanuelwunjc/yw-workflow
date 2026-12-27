#!/usr/bin/env python3
"""Self-test for hooks/no-write-guard.py (#922): writes, targets, the owner yes and the list.

Run: python3 hooks/tests/no-write-guard-selftest.py
"""
import shutil

from no_write_testkit import (ANOTHER, HOME, HOOKS, L, LISTED, O, OTHER_URL, OWNER, PLAIN, ROOT,
                              SETTING, TOP, UNLISTED, URL, blocks, clone, expect, finish, git,
                              home_with, later, passes, repo, run, verdict)

SSH = clone("ssh", f"git@github.com:{L}.git")
FORK = clone("fork", OTHER_URL)
git("-C", str(FORK), "remote", "add", "upstream", URL)
PUSHURL = clone("pushurl", OTHER_URL, remote_origin_pushurl=URL)
RESOLVED = clone("resolved", OTHER_URL, remote_origin_ghresolved=L)

# Each form of "What counts as a write", one case per form.
GH_WRITES = ("issue create -t x -b y", "issue edit 1 --title x", "issue close 1", "issue reopen 1",
             "issue comment 1 --body hi", "issue delete 1 --yes", f"issue transfer 1 {O}", "issue pin 1",
             "issue unpin 1", "issue lock 1", "issue unlock 1", "pr create --title x --body y",
             "pr edit 1 --title x", "pr close 1", "pr reopen 1", "pr comment 1 --body hi",
             "pr review 1 --approve", "pr merge 1 --squash", "pr ready 1", "pr lock 1", "pr unlock 1",
             "pr revert 1", "label create bug", "label edit bug --name x", "label delete bug --yes",
             f"label clone {O}", "release create v1", "release edit v1 --draft", "release delete v1 --yes",
             "release upload v1 a.txt", "release delete-asset v1 a.txt", "workflow run ci.yml",
             "workflow enable ci.yml", "workflow disable ci.yml", "run rerun 1", "run cancel 1",
             "run delete 1", "repo rename new-name", "frobnicate now", "issue frobnicate 1")
blocks([f"gh {form} -R {L}" for form in GH_WRITES], PLAIN)
blocks([f"gh repo {verb} {L}" for verb in ("edit", "archive", "unarchive", "delete", "sync")], PLAIN)
ISSUES = f"repos/{L}/issues"
blocks([f"gh api -X POST {ISSUES}", f"gh api --method PATCH {ISSUES}/1", f"gh api -XDELETE {ISSUES}/1",
        f"gh api {ISSUES} -f title=x", f"gh api {ISSUES} --raw-field title=x", f"gh api {ISSUES} -F title=x",
        f"gh api {ISSUES} --field=title=x", f"gh api {ISSUES} --input body.json",
        f"gh api --frobnicate {ISSUES}", f"gh api -iXDELETE {ISSUES}/comments/1",
        f"gh api /{ISSUES} -f body=hi", f"gh api https://api.github.com/{ISSUES} -f body=hi"], PLAIN)
# A flag and its value before the endpoint, and an endpoint that is not in its plain form.
blocks([f"gh api {flags} {ISSUES}" for flags in (
            "-f title=x", "-ftitle=x", "-f=title=x", "--raw-field title=x", "-F title=x", "--field title=x",
            "--input body.json", "--input=body.json", "-X POST", "-X=POST", "--method POST", "-iX POST", "-if title=x",
            "-H Accept:x -f title=x", "-HAccept:x -X POST", "-X POST --", "-X POST extra", "--frobnicate x")], PLAIN)
blocks(["gh api -f query=x graphql", "gh api --input q.json /graphql", "gh api -f title=x repositories/1234/issues",
        "gh api -X POST repositories/1234/issues", f"gh -X POST api {ISSUES}", f"gh repo --yes delete {L}",
        f"gh api -X POST repos/{O}/../../{ISSUES}", f"gh api -f a=b repos/{O}/%2e%2e/%2E%2E/../{ISSUES}",
        f"gh api -X POST ./{ISSUES}", f"gh api -X POST x/../{ISSUES}", f"gh api -X POST repos//{L}/issues",
        f"gh api -X POST {ISSUES.replace('-', '%2D')}", f"gh api -X POST %72epos/{L}/issues",
        "gh api -X POST \"$EP\"", "gh api -X POST"], PLAIN)
passes([f"gh api -f title=x repos/{O}/issues", f"gh api -X POST -H Accept:x repos/{O}/issues --input body.json",
        f"gh api -X DELETE repos/{O}/issues/1/labels/needs%20you", "gh api -X PATCH notifications/threads/1",
        "gh api --help", "gh -h", "gh issue -h", f"gh api -H Accept:x -q .x {ISSUES}", f"gh api -HAccept:x {ISSUES}"], PLAIN)
blocks(["git push", "git push origin main", "git push origin v1", "git push --tags", "git push -u origin HEAD",
        "git push --delete origin fix/a", "git push origin :fix/a", "git push --force origin main",
        f"git push --repo={URL}", f"git push --repo {URL}", f"git send-pack git@github.com:{L}.git main",
        "git subtree push --prefix=x origin main", "git subtree --prefix x push origin main",
        "git push -o ci.skip origin main", "git --no-pager push", "/usr/bin/git push origin main"], LISTED)

# Reads pass for a listed repo, and writes to an unlisted repo pass.
passes([f"gh issue view 1 -R {L}", f"gh issue list -R {L}", f"gh pr view 1 -R {L}", f"gh pr diff 1 -R {L}",
        f"gh pr checks 1 -R {L}", f"gh pr checkout 1 -R {L}", f"gh repo view {L}", f"gh repo clone {L}",
        f"gh run watch 1 -R {L}", f"gh search issues x --repo {L}", "gh auth status", "gh help repo",
        "gh --version", f"gh -R {L} issue view 1", f"gh issue -R {L} view 1", "gh issue comment --help",
        f"gh api -i {ISSUES} -q .[]", f"gh api -X GET {ISSUES}", f"gh api --method=GET {ISSUES} --paginate",
        f"gh api -XGET {ISSUES} -H Accept:x --jq .x"], PLAIN)
passes(["git fetch", "git pull", f"git clone {URL}", "git status", "git log --oneline", "git stash push -m x",
        "git config user.name x", "git config --get remote.origin.url", "gh issue view 1"], LISTED)
passes([f"gh issue comment 1 -R {O} --body hi", f"gh pr merge 1 -R {O}", f"gh label create bug -R {O}",
        f"gh release create v1 -R {O}", f"gh workflow run ci -R {O}", f"gh repo delete {O} --yes",
        f"gh api -X POST repos/{O}/issues -f title=x"], PLAIN)
passes(["git push", "git push origin main", "gh issue comment 1 --body hi", "gh pr create --fill"], UNLISTED)

# Targets.
blocks([f"gh issue comment 1 -R {L}", f"gh issue comment 1 --repo={L}", f"gh issue comment 1 --repo {L}",
        f"gh issue comment 1 -R{L}", f"gh issue comment 1 -R={L}", f"GH_REPO={L} gh issue comment 1",
        f"env GH_REPO={L} gh issue comment 1", f"gh issue comment https://github.com/{L}/issues/1 -b hi",
        f"gh pr comment https://github.com/{L}/pull/2 -b hi", "gh issue comment 1 -R Example-Org/Public-Tool",
        f"gh issue comment 1 -R {URL}", f"gh issue comment 1 -R github.com/{L}",
        "gh issue comment 1 -R \"$REPO\"", "GH_REPO=$REPO gh issue comment 1"], UNLISTED)
blocks(["git push"], SSH)
blocks(["gh issue comment 1 --body hi"], FORK)  # a listed upstream remote
passes(["git push", "git push origin main"], FORK)  # a push to an unlisted fork stays allowed
blocks(["git push upstream main", "gh pr create --fill"], FORK)
blocks(["git push"], PUSHURL)
blocks(["gh issue comment 1 --body hi"], RESOLVED)
blocks([f"git -C {LISTED} push", f"git -C {TOP} -C listed push origin main", f"env -C {LISTED} git push"], UNLISTED)
blocks([f"env -C{LISTED} git push", f"env -iC{LISTED} git push", f"env --chd={LISTED} git push"], UNLISTED)
passes(["env -i git push", "env -u FOO git push", f"env -C {UNLISTED} git push"], UNLISTED)
# The default push remote is a URL, and not the name of a remote.
for number, key in enumerate(("remote.pushDefault", "branch.main.pushRemote", "branch.main.remote")):
    for url, want in ((URL, blocks), (f"git@github.com:{L}.git", blocks), (OTHER_URL, passes)):
        path = clone(f"default{number}{len(url)}{want.__name__}", OTHER_URL)
        git("-C", str(path), "config", key, url)
        want(["git push"], path)
UNKNOWN = clone("unknown", OTHER_URL)
git("-C", str(UNKNOWN), "config", "remote.pushDefault", "nosuch")
blocks(["git push"], UNKNOWN)
passes([f"git -C {UNLISTED} push"], LISTED)
blocks([f"git push {URL}", f"git push git@github.com:{L}.git HEAD:main"], UNLISTED)
blocks([f"gh repo delete {L} --yes", f"gh repo archive {L}", f"gh repo unarchive {L}",
        f"gh repo edit {L} --description x", f"gh repo sync {L}", f"gh repo fork {L} --clone",
        f"gh issue transfer 1 {L}", f"gh repo delete --yes {L}", "gh repo delete --yes public-tool",
        "gh repo delete public-tool", "gh repo delete \"$R\"", "gh issue transfer 1 \"$R\"",
        "gh repo edit --visibility private"], UNLISTED)
passes(["gh repo sync", "gh repo delete --yes"], UNLISTED)
blocks([f"gh label clone {O}", f"gh issue comment 1 --body https://github.com/{O}/issues/2",
        "gh repo edit --homepage https://example.com/a/b", f"gh pr create --repo={O} --body x -R {L}",
        "GH_REPO=x/y; gh issue comment 1", f"export GH_REPO={O}; gh issue comment 1",
        f"export GH_REPO={O} && unset GH_REPO && gh issue comment 1",
        f"export GH_REPO={O} && env -u GH_REPO gh issue comment 1"], LISTED)
# GH_REPO is taken away again, so `gh` reads the folder.
blocks([f"export GH_REPO={O} && {tail}" for tail in (
            *(f"env {flags} gh issue comment 1" for flags in (
                "-i", "-", "-iv", "--ignore-environment", "-uGH_REPO", "-iuGH_REPO", "--unset=GH_REPO",
                "--unset GH_REPO", "--uns=GH_REPO", "-u \"$V\"", "-u FOO -uGH_REPO")),
            "sudo gh issue comment 1", "declare +x GH_REPO && gh issue comment 1",
            "typeset +x GH_REPO && gh issue comment 1", f"declare +gx GH_REPO={O} && gh issue comment 1",
            *(f"{setter} && gh issue comment 1" for setter in (
                "declare GH_REPO=", "typeset GH_REPO=", "readonly GH_REPO=", "declare -g GH_REPO=''", "local GH_REPO=",
                "declare -r GH_REPO=\"\"", "local GH_REPO", "printf -v GH_REPO ''", "read -r GH_REPO")),
            "GH_REPO= && gh issue comment 1", "GH_REPO= gh issue comment 1")]
       + [f"GH_REPO={O} env -i gh issue comment 1"], LISTED)
blocks([f"export GH_REPO={L} && unset -f GH_REPO && gh issue comment 1",  # only a function of that name
        f"export GH_REPO={L} && env -i A=1 gh issue comment 1", f"env -i GH_REPO={L} gh issue comment 1"], UNLISTED)
passes([f"env -i GH_REPO={O} gh issue comment 1", f"export GH_REPO={O} && env -u FOO gh issue comment 1",
        f"export GH_REPO={O} && env A=1 gh issue comment 1", f"declare -x GH_REPO={O} && gh issue comment 1",
        f"export GH_REPO={O} && readonly GH_REPO && gh issue comment 1"], LISTED)
passes([f"export GH_REPO={O} && gh issue comment 1", f"GH_REPO={O} gh issue comment 1",
        f"gh issue comment https://github.com/{O}/issues/1 -b hi"], LISTED)
blocks(["gh api -X POST repos/{owner}/{repo}/issues/1/comments -f body=hi",
        "gh api -X POST repos/:owner/:repo/issues -f title=x", "gh gist create a.txt"], LISTED)
passes(["gh api repos/{owner}/{repo}/issues"], LISTED)
blocks(["gh api graphql -f query='mutation { x }'", "gh api -X POST repositories/1234/issues",
        f"gh api -iXDELETE {ISSUES}/comments/1", "gh api -X POST \"repos/$R/issues\""], PLAIN)
blocks(["gh api graphql -F query=@q.graphql"], UNLISTED)

# Folders: cd, pushd and git -C.
blocks([f"cd {LISTED} && git push", f"cd {LISTED} && gh pr create --fill", f"pushd {LISTED} && git push",
        f"cd {LISTED}; git push"], UNLISTED)
passes([f"cd {UNLISTED} && git push", f"cd {UNLISTED} && ls && git push"], LISTED)
blocks([f"(cd {UNLISTED}) && git push", f"cd {UNLISTED}; git push", f"cd {UNLISTED} || true; git push",
        f"cd {UNLISTED} | git push", f"cd {UNLISTED} & git push", f"cd {UNLISTED}\ngit push",
        f"! cd {UNLISTED} && git push"], LISTED)
blocks(['cd "$DIR" && git push', 'cd "$DIR" && gh pr create --fill', "cd $(pwd) && git push", "cd - && git push",
        "popd && git push", "cd nowhere && git push", f"cd nowhere; cd {UNLISTED} && git push",
        'git -C "$DIR" push', "git -C nowhere push", "git --git-dir=x/.git push", "git --work-tree x push",
        "GIT_DIR=x/.git git push", "export GIT_DIR=x/.git && git push", "GIT_CONFIG_GLOBAL=x git push",
        "git -c remote.origin.pushurl=x push", "git -c url.a.insteadOf=b push", "git -c push.default=x push",
        "git remote set-url origin x && git push", "git remote add up x; git push up main",
        "git config remote.pushdefault up && git push", "git checkout main && git push",
        "git switch -c fix/a && git push", "git push \"$REMOTE\" main", "git push nosuch main",
        "gh pr checkout 1 && git push", f"gh repo set-default {L} && gh issue comment 1"], UNLISTED)
passes(["git checkout main && git push origin main", "git -c user.name=x push", "git push --push-option=x"],
       UNLISTED)
blocks(["git push"], PLAIN)  # no git repo: the git read fails
passes(["gh issue comment 1 -b hi"], PLAIN)  # no remotes: nothing to reach

# The owner yes, Claude Code: the start folder is CLAUDE_PROJECT_DIR.
YES = f"NO_WRITE_OWNER_YES=1 gh issue comment 1 -R {L} --body hi"
START = {"CLAUDE_PROJECT_DIR": str(OWNER)}
later(lambda done: (verdict(done) == "passes" and len(done.stderr.strip().splitlines()) == 1 and L in done.stderr,
                    f"owner yes passes with one stderr line (got {verdict(done)}, {done.stderr!r})"),
      run, YES, PLAIN, **START)
passes([f"NO_WRITE_OWNER_YES=1 gh pr comment 2 -R {L} -b hi"], OWNER, **START)
blocks([f"gh issue comment 1 -R {L}", f"export NO_WRITE_OWNER_YES=1; gh issue comment 1 -R {L}",
        f"export NO_WRITE_OWNER_YES=1 && gh issue comment 1 -R {L}", f"{YES} && gh issue close 1 -R {L}",
        f"FOO=1 {YES}", f"if true; then :; fi; env {YES}", "NO_WRITE_OWNER_YES=1 gh api graphql -f query=x",
        "cd \"$D\" && NO_WRITE_OWNER_YES=1 git push", f"bash -c 'gh issue comment 1 -R {L}'"], OWNER, **START)
expect("blocks", f"gh issue comment 1 -R {L}", OWNER, label="inherited variable:", NO_WRITE_OWNER_YES="1", **START)
for label, start in (("unset", None), ("outside", str(PLAIN)), ("relative", "sample-bot"), ("empty", ""),
                     ("another bot", str(ANOTHER)), ("bots root", str(OWNER.parent))):
    expect("blocks", YES, OWNER, label=f"start folder {label}:", CLAUDE_PROJECT_DIR=start)
expect("blocks", YES, OWNER, label="an empty session_start_dir wins:", extra={"session_start_dir": ""}, **START)
expect("passes", YES, PLAIN, label="session_start_dir:", extra={"session_start_dir": str(OWNER / "sub")})
expect("blocks", f"cd {OWNER} && {YES}", PLAIN, label="cd into the home:", CLAUDE_PROJECT_DIR=str(PLAIN))

# Every row of "A list that cannot be read".
WRITE, READ = f"gh issue comment 1 -R {O} --body hi", f"gh issue view 1 -R {L}"
OPEN = {"no file": None, "no table": "[local_review]\n", "empty list": "[no_write]\nrepos = []\n",
        "broken file that does not name it": "[[[\n"}
BROKEN = {"broken file naming it": "[no_write\n", "non-table": "no_write = 1\n",
          "no repos key": "[no_write]\nrepo = []\n", "non-list repos": f'[no_write]\nrepos = "{L}"\n',
          "only bad entries": '[no_write]\nrepos = ["not-a-name"]\n'}
for number, (label, text) in enumerate(OPEN.items()):
    home = home_with(text, f"open{number}")
    expect("passes", f"gh issue comment 1 -R {L}", PLAIN, label=label, home=home)
for number, (label, text) in enumerate(BROKEN.items()):
    home = home_with(text, f"broken{number}")
    later(lambda done, label=label: (verdict(done) == "blocks" and ".handrail.toml" in done.stderr,
                                     f"{label}: a write is refused and names the setting ({done.stderr!r})"),
          run, WRITE, PLAIN, home=home)
    expect("passes", READ, PLAIN, label=label, home=home)
both = home_with(SETTING, "both")
(both / ".handrail.json").write_text('{"no_write": {"repos": []}}', encoding="utf-8")
expect("blocks", WRITE, PLAIN, label="TOML and JSON:", home=both)
unreadable = home_with(None, "unreadable")
(unreadable / ".handrail.toml").mkdir()  # a read of a folder fails
expect("blocks", WRITE, PLAIN, label="unreadable file:", home=unreadable)
damaged = home_with(f'[no_write]\nrepos = [3, "{L}"]\n', "damaged")
later(lambda done: (verdict(done) == "blocks" and "damaged" in done.stderr, f"damaged entry note ({done.stderr!r})"),
      run, f"gh issue comment 1 -R {L}", PLAIN, home=damaged)
expect("passes", WRITE, PLAIN, label="damaged entry, unlisted:", home=damaged)
for number, table in enumerate(('owning_bot = "sample-bot"\n', f'[no_write.owning_bot]\n"{L}" = "../x"\n',
                                f'[no_write.owning_bot]\n"{L}" = "sample-bot"\n"{O}" = 3\n',
                                f'[no_write.owning_bot]\n"{O}" = "sample-bot"\n')):
    home = home_with(f'[no_write]\nrepos = ["{L}"]\n{table}', f"owning{number}")
    expect("blocks", YES, PLAIN, label=f"bad owning_bot {number}:", home=home,
           CLAUDE_PROJECT_DIR=str(home / ".orca" / "bots" / "sample-bot"))

# Scope, a repo setting, and a guard that cannot run.
LIST_WRITE = f"gh issue comment 1 -R {L}"
expect("passes", LIST_WRITE, PLAIN, label="no terminal, no bot home:", ORCA_TERMINAL_HANDLE=None)
expect("blocks", LIST_WRITE, OWNER, label="bot home as event cwd:", ORCA_TERMINAL_HANDLE=None)
expect("blocks", LIST_WRITE, PLAIN, label="bot home as start folder:", ORCA_TERMINAL_HANDLE=None, **START)
(UNLISTED / ".handrail.toml").write_text('[no_write]\nrepos = []\n', encoding="utf-8")
expect("blocks", LIST_WRITE, UNLISTED, label="a repo setting changes nothing:")
for label, name, code in (("import error", "no_write_scan.py", "raise ImportError('x')\n"),
                          ("uncaught error", "no_write_targets.py", "def check(*a, **k):\n    raise KeyError\n")):
    hooks = TOP / label.replace(" ", "-") / "hooks"
    shutil.copytree(HOOKS, hooks, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    shutil.copytree(ROOT / "tools", hooks.parent / "tools", ignore=shutil.ignore_patterns("__pycache__"))
    (hooks / name).write_text(code, encoding="utf-8")
    for command, want in ((LIST_WRITE, "blocks"), ("git push", "blocks"), (f"cd /tmp\n{LIST_WRITE}", "blocks"),
                          ("g\\\nh issue close 1", "blocks"), ("git p\\\nush", "blocks"), ("GH issue close 1", "blocks"),
                          (f"echo a\\\\\n{LIST_WRITE}", "blocks"),
                          ("ls -la", "passes")):
        expect(want, command, PLAIN, label=label, hooks=hooks)

finish("no-write-guard")
