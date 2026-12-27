#!/usr/bin/env python3
"""Is one simple command a write, and which repos can it reach (#922).

`check` takes the commands of no_write_scan.scan and returns one `Write` per
`gh` or `git push` write. It reads git config and never runs `gh`. A target that
it cannot read is reported, and the guard then refuses the command.
"""
import os
import re
import subprocess
from dataclasses import dataclass, field
from urllib.parse import unquote

from gh_shell_lib import join_cwd, normalize_repo
from no_write_scan import DATA, git_split, program_name

_URL = re.compile(
    r"(?:(?:https?|ssh|git)://(?:[^@/\s]+@)?(?:www\.|api\.|ssh\.)?github\.com(?::\d+)?/(?:repos/)?"
    r"|[\w.-]+@github\.com:|(?:www\.)?github\.com/)"
    r"([\w.-]+)/([\w.-]+?)(?:\.git)?(?=[/?#]|$)", re.IGNORECASE)
_CONFIG_KEY = re.compile(r"^(?:remote|url|branch|push|include|includeif)\.", re.IGNORECASE)
_API_VALUES = {"-X", "--method", *DATA["api_write_flags"], *DATA["api_value_flags"]}
_REPO_VERBS = ("delete", "archive", "unarchive", "edit", "sync", "fork")
_PUSH_VALUES = ("-o", "--push-option", "--receive-pack", "--exec")
_SUBTREE_VALUES = ("-P", "--prefix", "-m", "--message", "-b", "--branch", "--onto", "-S")


class Unreadable(Exception):
    pass


@dataclass
class Write:
    command: object                      # the no_write_scan.Command
    repos: set = field(default_factory=set)  # lower-case owner/repo it can reach
    unreadable: str = ""                 # why a target cannot be read, or ""

    def name(self, raw, what):
        """Add a repo name from the command."""
        found = None if raw is None or getattr(raw, "dyn", False) else normalize_repo(raw)
        if found:
            self.repos.add(found)
        else:
            self.unreadable = self.unreadable or f"the {what} is not a literal owner/repo"


def url_repo(word):
    """The repo of an argument that is one GitHub URL as a whole."""
    found = None if re.search(r"\s", word) else _URL.match(word)
    return f"{found[1]}/{found[2]}".lower() if found else None


def _git(folder, *args, none_ok=False):
    """The output of one git read. `none_ok`: exit 1 means that there is no value."""
    try:
        done = subprocess.run(["git", "-C", folder, *args], capture_output=True, encoding="utf-8",
                              errors="replace", timeout=5, env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.SubprocessError) as err:
        raise Unreadable(f"git cannot read {folder}") from err
    if done.returncode == 0 or (none_ok and done.returncode == 1):
        return done.stdout.strip()
    if args == ("rev-parse", "--git-dir") and "not a git repository" in done.stderr:
        return ""
    raise Unreadable(f"git cannot read {folder}")


def _folders(command, steps=()):
    """The folders this command can run in, after each `git -C`."""
    if not all(path and os.path.isdir(path) for path in command.cds):
        raise Unreadable("a `cd` names a folder that is not there")
    out = []
    for folder in command.folders:
        for step in steps:
            if step.dyn:
                raise Unreadable("a `-C` folder is built at run time")
            folder = folder and join_cwd(folder, step)
        if not folder or not os.path.isdir(folder):
            raise Unreadable("the folder of the command cannot be read")
        out.append(folder)
    return out


def _remote_repos(folder):
    """Each repo that `gh` can pick in this folder."""
    if not _git(folder, "rev-parse", "--git-dir"):
        return set()
    lines = _git(folder, "config", "--get-regexp", r"^remote\..*\.(url|pushurl|gh-resolved)$",
                 none_ok=True).splitlines()
    lines += [line.rsplit(" ", 1)[0] for line in _git(folder, "remote", "-v").splitlines()]
    return {normalize_repo(line.split(None, 1)[-1]) for line in lines} - {None}


def _gh_parts(args):
    """(words without -R, the -R values, True when one of them names the target)."""
    words, repos, named, i = [], [], False, 0
    while i < len(args):
        a, step = args[i], 1
        if a == "--":
            words += args[i:]
            break
        if a in ("-R", "--repo"):
            repos.append(args[i + 1] if i + 1 < len(args) else None)
            named, step = True, 2
        elif a.startswith(("--repo=", "-R")):
            value = a[7:] if a.startswith("--") else a[2:].removeprefix("=")
            repos.append(None if a.dyn else value)
            named |= a.startswith("--") or a.startswith("-R=") or "/" in value
        else:
            bundle = re.match(r"^-[A-Za-z]+?R=?(.*)$", a)  # only adds a name: it can be a value
            if bundle and "/" in (value := bundle[1] or (args[i + 1] if i + 1 < len(args) else "")):
                repos.append(value)
            words.append(a)
        i += step
    return words, repos, named


def _is_read(words):
    if words in (["--version"], ["--help"], ["-h"]):
        return True
    if words and words[0] in DATA["read_groups"]:
        return True
    if words[1:] in (["--help"], ["-h"]) or words[2:] == ["--help"]:
        return True
    return " ".join(words[:2]) in DATA["read_commands"]


def _api(args, write):
    """(True when `gh api` writes, True when the endpoint names the repo)."""
    writes, method, words, unknown, i = False, "GET", [], False, 0
    while i < len(args):
        a, step = args[i], 1
        flag, attached, value = a.partition("=")
        short = re.match(r"-([is]*)([XHqtpfF])(=?)(.*)$", a, re.DOTALL)
        if short:  # `-XPOST`, `-X=POST` or a bundle, e.g. `-iX POST`
            flag, attached, value = "-" + short[2], short[3] or short[4], short[4]
            writes |= bool(short[1])
        if a == "--":
            words += args[i + 1:]
            break
        if flag in _API_VALUES:
            if not attached:
                value, step = str(args[i + 1]) if i + 1 < len(args) else "", 2
            method = value if flag in ("-X", "--method") else method
            writes |= flag in DATA["api_write_flags"]
        elif a.startswith("-") and len(a) > 1:
            unknown |= a not in DATA["api_bool_flags"]
        else:
            words.append(a)
        i += step
    if not (writes or unknown or method.upper() != "GET" or len(words) > 1):
        return False, False
    if unknown or len(words) != 1:
        write.unreadable = "`gh api` has an unknown flag, or not exactly one endpoint"
    return True, _endpoint(words[0] if words else "", write)


def _endpoint(word, write):
    """True when the endpoint of a `gh api` write names the repo."""
    path = re.split(r"[?#]", re.sub(r"^https?://[^/]+/", "", word, flags=re.IGNORECASE), maxsplit=1)[0]
    parts = unquote(path).strip("/").split("/")
    root = parts[0].lower()
    if {"", ".", ".."} & set(parts) or root in ("graphql", "repositories") or re.search(r"[$`{*\[\\]", root):
        write.unreadable = write.unreadable or f"`gh api {word}` does not name the repo in the plain form"
    if root != "repos" or len(parts) < 3:
        return False
    if (parts[1], parts[2]) in ((":owner", ":repo"), ("{owner}", "{repo}")):
        return False
    write.name(None if re.search(r"[$`{*\[\\]", parts[1] + parts[2]) else f"{parts[1]}/{parts[2]}", "api path")
    return True


def _positional(words, write):
    """True when the argument right after the verb names the target."""
    group, verb, rest = words[0], words[1] if len(words) > 1 else "", words[2:]
    if group.startswith("-") or (group in ("repo", "issue") and verb.startswith("-")):
        write.unreadable = "a flag stands before the subcommand"
    bare = [i for i, a in enumerate(rest) if not a.startswith("-")]
    if group == "repo" and verb in _REPO_VERBS:
        if bare[:1] == [0] and bare[1:2] != [1]:
            write.name(rest[0], "repo argument")
            return True
        if bare:
            write.unreadable = f"put owner/repo right after `gh repo {verb}`"
    elif group == "issue" and verb == "transfer":
        if bare[:2] != [0, 1]:
            write.unreadable = "use `gh issue transfer <number|url> <owner/repo>`"
            return False
        write.name(rest[1], "destination repo")
        return url_repo(rest[0]) is not None
    elif group in ("issue", "pr") and rest:
        return url_repo(rest[0]) is not None
    return False


def _gh(command, setup):
    """The Write of one `gh` command, or None for a read."""
    words, repos, named = _gh_parts(command.words[1:])
    write = Write(command)
    if _is_read(words):
        return None
    if words[:1] == ["api"]:
        writes, literal = _api(words[1:], write)
        if not writes:
            return None
        named |= literal
    elif words:
        named |= _positional(words, write)
    for raw in repos:
        write.name(raw, "-R value")
    for raw in command.repos:
        write.name(raw, "GH_REPO value")
    for word in command.words[1:]:
        found = url_repo(word) or (url_repo(word.partition("=")[2]) if word.startswith("-") else None)
        if found:
            write.repos.add(found)
    if not (named or command.by_env):
        try:
            if command.git_env or setup:
                raise Unreadable("the command changes the git setup first")
            for folder in _folders(command):
                write.repos |= _remote_repos(folder)
        except Unreadable as err:
            write.unreadable = write.unreadable or str(err)
    return write


def _push_args(sub, args):
    """(the repository argument or None, the --repo / --remote values)."""
    repository, named, i = None, [], 0
    while i < len(args):
        a, step = args[i], 1
        if a in ("--repo", "--remote") and i + 1 < len(args):
            named.append(args[i + 1])
            step = 2
        elif a.startswith(("--repo=", "--remote=")):
            value = a.partition("=")[2]
            named.append(None if a.dyn else value)
        elif sub == "push" and (a in _PUSH_VALUES or re.fullmatch(r"-[A-Za-np-z]*o", a)):
            step = 2
        elif sub == "subtree" and a in _SUBTREE_VALUES:
            step = 2
        elif not a.startswith("-") and repository is None:
            repository = a
        i += step
    return repository, named


def _default_remotes(folder):
    """The configured push target, a name or a URL. With none, `origin` or else each remote."""
    branch = _git(folder, "symbolic-ref", "--short", "-q", "HEAD", none_ok=True)
    keys = [f"branch.{branch}.pushremote", "remote.pushdefault", f"branch.{branch}.remote"]
    for key in keys if branch else keys[1:2]:
        value = _git(folder, "config", "--get", key, none_ok=True)
        if value:
            return [value]
    remotes = _git(folder, "remote").split()
    return ["origin"] if "origin" in remotes or not remotes else remotes


def _push_to(folder, specs, write):
    """Add the repos that a push to `specs` (remote names or URLs) reaches."""
    remotes = _git(folder, "remote").split()
    for spec in specs:
        if spec is None or getattr(spec, "dyn", False):
            raise Unreadable("the remote is built at run time")
        if spec in remotes:
            urls = _git(folder, "remote", "get-url", "--push", "--all", spec).splitlines()
        elif "/" in spec or ":" in spec or spec == ".":
            urls = [spec, _git(folder, "ls-remote", "--get-url", spec)]
        else:
            raise Unreadable(f"`{spec}` is not a remote of the folder")
        write.repos |= {url_repo(url) or normalize_repo(url) for url in urls} - {None}


def _push(command, options, sub, args, setup, moved):
    write = Write(command)
    repository, named = _push_args(sub, args)
    for spec in (repository, *named):
        if spec and url_repo(spec):
            write.repos.add(url_repo(spec))
    try:
        for name, value in options:
            if name in ("--git-dir", "--work-tree") or (name in ("-c", "--config-env") and _CONFIG_KEY.match(value)):
                raise Unreadable(f"`git {name}` changes the git setup")
        if command.git_env or setup:
            raise Unreadable("the command changes the git setup first")
        specs = [s for s in (repository, *named) if s is not None]
        if not specs and sub == "send-pack":
            raise Unreadable("`send-pack` names no repository")
        for folder in _folders(command, [value for name, value in options if name == "-C"]):
            if specs:
                _push_to(folder, specs, write)
            elif moved:
                raise Unreadable("the branch changes before the push")
            else:
                _push_to(folder, _default_remotes(folder), write)
    except Unreadable as err:
        write.unreadable = str(err)
    return write


def _changes_setup(sub, args):
    """True when this git command changes where a later push or `gh` call goes."""
    bare = [a for a in args if not a.startswith("-")]
    if sub == "remote":
        return bare[:1] in (["add"], ["set-url"], ["rename"], ["remove"], ["rm"])
    if sub != "config":
        return False
    if {"--edit", "-e"} & set(args):
        return True
    reads = {"--get", "--get-all", "--get-regexp", "--list", "-l", "get", "list"}
    changes = {"--add", "--unset", "--unset-all", "--replace-all", "--remove-section", "--rename-section"}
    return (any(_CONFIG_KEY.match(a) for a in args) and not reads & set(args)
            and (len(bare) > 1 or bool(changes & set(args))))


def check(commands):
    """One Write for each `gh` or `git push` write, in order."""
    writes, setup, moved = [], False, False
    for command in commands:
        program = program_name(command.words[0])
        if program == "gh":
            write = _gh(command, setup)
            if write:
                writes.append(write)
            words = _gh_parts(command.words[1:])[0]
            setup |= words[:2] == ["repo", "set-default"]
            moved |= words[:2] == ["pr", "checkout"]
        elif program == "git":
            options, sub, args = git_split(command.words[1:])
            verb, rest = sub, args
            if sub == "subtree":
                bare = [i for i, a in enumerate(args) if not a.startswith("-")
                        and not (i and args[i - 1] in _SUBTREE_VALUES)]
                verb = str(args[bare[0]]) if bare else ""
                rest = args[bare[0] + 1:] if bare else []
            if sub in ("push", "send-pack") or (sub == "subtree" and verb == "push"):
                writes.append(_push(command, options, sub, rest, setup, moved))
            setup |= _changes_setup(sub, args)
            moved |= sub in ("checkout", "switch") or (
                sub == "branch" and any(a.startswith(("-u", "--set-upstream-to")) for a in args))
    return writes
