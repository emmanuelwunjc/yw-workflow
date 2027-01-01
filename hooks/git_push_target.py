#!/usr/bin/env python3
"""What one push changes, and the temp folder rule, for git_push_rule.py.

A push that changes or deletes main or master is refused, unless each push
address is a repository inside a temp folder of the computer and the push is a
command on its own. A push whose destination branch cannot be told is refused.

It runs `git config`, `git symbolic-ref`, `git rev-parse` and
`git remote get-url` only: no network call, no push, no change.
"""
from __future__ import annotations

import fnmatch, functools, os, re, subprocess

import hook_io

MAIN = ("main", "master")
_LONG = ("all branches mirror delete tags follow-tags dry-run porcelain force force-with-lease force-if-includes "
         "repo set-upstream thin receive-pack exec quiet verbose progress prune atomic signed push-option "
         "recurse-submodules verify ipv4 ipv6").split()
_LONG_VALUE = {"push-option", "receive-pack", "exec", "repo", "recurse-submodules"}
CONFIG_KEY = re.compile(r"^(?:(?:push|remote|branch|url|alias|include|includeif)\.|submodule\.recurse(?:$|=))",
                        re.IGNORECASE)
# The variables that change the repository of a git command, or its settings.
REPO_ENV = ("GIT_DIR=", "GIT_WORK_TREE=", "GIT_CONFIG", "GIT_COMMON_DIR=", "GIT_NAMESPACE=")
_OFF = ("false", "no", "off", "0")

_PERMITTED = ("Push a work branch and open a pull request. For a test, one thing is permitted: a push, "
              "as a command on its own, to a repository inside the temp folder.")


class Refused(Exception):
    """The reason to refuse the command."""


def changes(branch: str, why: str = "") -> Refused:
    return Refused(f"CLAUDE.md: this push changes {branch}{why}. {_PERMITTED}")


def unclear(why: str) -> Refused:
    return Refused(f"CLAUDE.md: cannot tell which branch this push changes ({why}). Name the work branch: "
                   f"git push origin <work branch>. {_PERMITTED}")


def text_of(parts: list) -> str:
    return "".join(s for _, s in parts)


def dynamic(parts: list) -> bool:
    return any(q != "'" and ("$" in s or "`" in s or (q is None and "{" in s)) for q, s in parts)


def name_of(word: str) -> str:
    # Windows and macOS find a program in any letter case. On Linux this only refuses more.
    name = os.path.basename(word).lower()
    return name.removesuffix(".exe") if hook_io.WINDOWS else name


def git(folder: str, cvals: list, *args: str) -> tuple[int, str]:
    flags = [f for v in cvals if CONFIG_KEY.match(v) for f in ("-c", v)]
    return answer(("git", "-C", folder, *flags, *args))


@functools.lru_cache(maxsize=None)
def answer(command: tuple) -> tuple[int, str]:
    """One start for each question of a command: the guard only reads, so each reading shares the answer."""
    done = subprocess.run(command, capture_output=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL, timeout=10)
    return done.returncode, done.stdout


def read_config(cache: dict, folder: str, cvals: list, where: tuple = ()) -> dict:
    """The git settings of `folder` with the permitted `-c` values. `cache` keeps them for one command.

    `where` holds the `--git-dir` of a command that names one.
    """
    key = (folder, tuple(cvals), where)
    if key not in cache:
        code, out = git(folder, cvals, *where, "config", "--list", "-z")
        if code:
            raise unclear("the git settings cannot be read")
        found = cache[key] = {}
        for item in filter(None, out.split("\0")):
            name, _, value = item.partition("\n")
            found.setdefault(name, []).append(value)
    return cache[key]


def push(scan, folder: str, args: list, cvals: list, assigns: list) -> None:
    """Refuse one `git push` in `folder` when it changes main. `scan` holds what the command did before it."""
    flags, positional, plain_end, recurse = set(), [], False, None
    words = iter(args)
    for parts in words:
        word = text_of(parts)
        if any(q is None and ("$" in s or "`" in s) for q, s in parts) and ":" not in word:
            raise unclear("a word of the push is in a variable")
        if plain_end or not word.startswith("-") or word == "-":
            positional.append(parts)
        elif word == "--":
            plain_end = True
        elif word.startswith("--"):
            flag, equals, value = word[2:].partition("=")
            if flag.startswith("no-"):
                if len(flag) > 5 and "recurse-submodules".startswith(flag[3:]):
                    recurse = "no"
            else:
                hits = [flag] if flag in _LONG else [f for f in _LONG if f.startswith(flag)]
                if len(hits) != 1:
                    raise unclear(f"the option --{flag} is not known")
                flags.add(hits[0])
                if hits[0] in _LONG_VALUE and not equals:
                    value = text_of(next(words, []))
                if hits[0] == "recurse-submodules":
                    recurse = value
        else:
            for pos, letter in enumerate(word[1:], 1):
                if letter == "o":
                    if pos == len(word) - 1:
                        next(words, None)
                    break
                flags.add({"d": "delete"}.get(letter, letter))
    if "repo" in flags:
        raise unclear("--repo is used: name the repository after push")

    remote, specs = (positional[0], positional[1:]) if positional else (None, [])
    current = scan.branch[folder] if folder in scan.branch else _branch(folder)

    def head() -> str:
        if not current:
            raise unclear("the current branch is not known")
        return current

    def config() -> dict:
        if scan.set_up:
            raise unclear("an earlier part of the command changes the push settings")
        return read_config(scan.configs, folder, cvals)

    def one(key: str) -> str | None:
        return (read_config(scan.configs, folder, cvals).get(key) or [None])[-1]

    if remote is not None and dynamic(remote):
        if not specs:
            raise unclear("the remote is in a variable")
        name = None
    elif remote is not None:
        name = text_of(remote)
    else:
        config()
        name = next(filter(None, (one(f"branch.{current}.pushremote"), one("remote.pushdefault"),
                                  one(f"branch.{current}.remote"))), "origin")
    cfg = read_config(scan.configs, folder, cvals)
    if not specs and _pushes_submodules(folder, recurse, cfg):
        raise unclear("it can also push submodules, and their branches are not checked: "
                      "add --no-recurse-submodules")
    configured = cfg.get(f"remote.{name}.push", [])
    targets = set()
    if flags & {"all", "mirror", "branches"}:
        targets.add("main")
    elif (cfg.get(f"remote.{name}.mirror") or ["false"])[-1].lower() not in ("false", "0", "no", "off"):
        targets.add("main")
    elif not specs and "tags" not in flags:
        config()
        mode = one("push.default") or "simple"
        if configured:
            targets |= {_target(s, [(None, s)], head, None) for s in configured}
        elif mode == "matching":
            targets.add("main")
        elif mode in ("upstream", "tracking", "simple"):
            merge = (one(f"branch.{head()}.merge") or "").removeprefix("refs/heads/")
            if merge in MAIN:
                targets.add(merge)
            elif mode == "simple":
                targets.add(head())
            elif merge:
                targets.add(merge)
            elif folder in scan.branch:
                raise unclear("the upstream of a new branch is not known")
        elif mode != "nothing":
            targets.add(head())

    def mapped(source: str) -> str:
        """The destination of a name with no `:`, as the settings give it."""
        full = source if source.startswith("refs/") else f"refs/heads/{source}"
        for spec in configured:
            left, colon, right = spec.lstrip("+").partition(":")
            left = left if left.startswith("refs/") or not left or left == "HEAD" else f"refs/heads/{left}"
            left = f"refs/heads/{head()}" if left == "HEAD" else left
            if left and fnmatch.fnmatchcase(full, left):
                return (right if colon else full).replace("*", full[len(left.split("*")[0]):])
        if one("push.default") in ("upstream", "tracking"):
            merge = one(f"branch.{source.removeprefix('refs/heads/')}.merge")
            if merge:
                return merge
            if folder in scan.branch or scan.set_up:
                raise unclear("the upstream of this branch is not known")
        return source

    items = iter(specs)
    for parts in items:
        if text_of(parts) == "tag":
            next(items, None)
            continue
        targets.add(_target(text_of(parts), parts, head, None if "delete" in flags else mapped))

    hit = sorted(t for t in targets if t in MAIN)
    if not hit:
        return
    if not scan.alone or assigns or not _local(folder, remote, name, args, flags, cvals, cfg):
        raise changes(hit[0], " and its push address is not a repository in the temp folder, "
                               "or the push is not a command on its own")


def _pushes_submodules(folder: str, asked: str | None, cfg: dict) -> bool:
    """True when a push that names no branch also pushes submodules. `asked` is what --recurse-submodules says."""
    if asked is None:
        whole = (cfg.get("submodule.recurse") or ["false"])[-1].lower()
        mode = (cfg.get("push.recursesubmodules") or ["no"])[-1].lower()
        if mode not in ("on-demand", "only") and whole in _OFF:
            return False
    elif asked in (*_OFF, "check"):
        return False
    code, out = git(folder, [], "rev-parse", "--show-toplevel")
    return code == 0 and os.path.isfile(os.path.join(out.strip(), ".gitmodules"))


def _target(text: str, parts: list, head, mapped) -> str | None:
    """The branch that one refspec changes, "main" when it can change main, else None."""
    text = text.lstrip("+")
    source, colon, target = text.rpartition(":")
    if not colon:
        source, target = "", text
    if (any(c in target for c in "{}()$`") and dynamic(parts)) or not target and not source:
        if text == "" and colon:
            return "main"  # `:` pushes each matching branch
        raise unclear("a destination is in a variable")
    if not target:
        raise unclear("a destination is empty")
    if not colon and mapped:
        if target in ("HEAD", "@"):
            target = head()
        target = mapped(target)
    elif not colon and target in ("HEAD", "@"):
        target = head()
    if "*" in target:
        full = target if target.startswith("refs/") else f"refs/heads/{target}"
        return "main" if any(fnmatch.fnmatchcase(f"refs/heads/{m}", full) for m in MAIN) else None
    short = target.removeprefix("refs/").removeprefix("heads/")
    return short if short in MAIN else None


def _branch(folder: str) -> str | None:
    code, out = git(folder, [], "symbolic-ref", "-q", "HEAD")
    return out.strip().removeprefix("refs/heads/") if code == 0 else None


def _inside(path: str, folder: str) -> bool:
    path, folder = os.path.normcase(path), os.path.normcase(folder)
    try:
        return path != folder and os.path.commonpath([path, folder]) == folder
    except ValueError:  # another drive, or a relative path
        return False


def _temp_folders() -> list:
    """The real temp folders of the guard's own environment that count."""
    named = [hook_io.temp_dir()] if hook_io.WINDOWS else [os.environ.get("TMPDIR"), "/tmp"]
    homes = [os.path.realpath(h) for h in (os.environ.get("HOME"), os.environ.get("USERPROFILE")) if h]
    if not hook_io.WINDOWS and not homes:
        return []
    found = []
    for folder in filter(None, named):
        real = os.path.realpath(hook_io.native_path(folder))
        holds_home = any(os.path.normcase(h) == os.path.normcase(real) or _inside(h, real) for h in homes)
        if os.path.isabs(real) and os.path.dirname(real) != real and not holds_home:
            found.append(real)
    return found


def _path_of(url: str) -> str | None:
    """The absolute local path that a push address names, else None."""
    if url.startswith("file://"):
        url = url[len("file://"):]
        if not url.startswith("/") or "%" in url:
            return None
        if hook_io.WINDOWS:
            url = url[1:]
    if "://" in url or "::" in url or url.startswith(("//", "\\\\")):
        return None
    absolute = re.match(r"[A-Za-z]:[\\/]", url) if hook_io.WINDOWS else url.startswith("/")
    return url if absolute else None


def _temp_repository(url: str, temps: list) -> bool:
    path = _path_of(url)
    if path is None or not temps:
        return False
    real = os.path.realpath(path)
    inside = lambda p: any(_inside(os.path.realpath(p), t) for t in temps)
    dot_git = os.path.join(real, ".git")
    git_dir = dot_git if os.path.exists(dot_git) else real
    if not inside(real) or not (os.path.exists(dot_git) or os.path.isfile(os.path.join(real, "HEAD"))):
        return False
    code, out = git(real, [], f"--git-dir={git_dir}", "rev-parse", "--absolute-git-dir", "--git-common-dir")
    if code:
        return False
    places = [os.path.join(real, line) for line in out.splitlines()]
    return all(inside(p) for p in places + [os.path.join(places[-1], n) for n in ("objects", "refs")])


def _local(folder: str, remote, name: str | None, args: list, flags: set, cvals: list, cfg: dict) -> bool:
    """True when each real push address of this push is a repository in a temp folder."""
    if name is None or (remote is not None and dynamic(remote)) or any(dynamic(w) for w in args):
        return False
    if flags & {"receive-pack", "exec"} or not all(CONFIG_KEY.match(v) and not v.lower().startswith("sub") for v in cvals):
        return False
    if any(text_of(w).startswith("--recurse-submodules") for w in args) or f"remote.{name}.receivepack" in cfg:
        return False
    if f"remote.{name}.url" in cfg or f"remote.{name}.pushurl" in cfg:
        code, out = git(folder, cvals, "remote", "get-url", "--push", "--all", name)
        urls = out.splitlines() if code == 0 else []
    else:
        rewritten = any(k.startswith("url.") and k.endswith(("insteadof",)) and any(v and name.startswith(v) for v in vals)
                        for k, vals in cfg.items())
        urls = [] if rewritten else [name]
    temps = _temp_folders()
    return bool(urls) and all(_temp_repository(u, temps) for u in urls)
