#!/usr/bin/env python3
"""The push rule of hooks/git-safety-guard.sh: which parts of a command push.

`check` returns the reason to refuse a command, or None. It reads the command,
the text inside another shell and each alias. git_push_text.py reads the words.
For each push, git_push_target.py decides what the push changes and whether its
address is permitted.
"""
from __future__ import annotations

import os, re
from itertools import takewhile

import hook_io
from git_push_target import (CONFIG_KEY, REPO_ENV, Refused, _branch, _target, answer, changes, dynamic, git, name_of, push,
                             read_config, text_of, unclear)
from git_push_text import (_INERT, PLUMBING, _env_splits, _messages, _one_push, _only_cat, _substitutions, read_options,
                           shell_operands, splits)
from git_safety_path import _ASSIGN_RE, _SHELLS, _reads_stdin, _resolve_path, _strip_prefix, _tokenize, _walk_commands
from git_safety_words import plain_quotes

_SHELL_NAMES = _SHELLS | {"pwsh", "powershell", "cmd"}
# Git commands that no alias can replace, so their alias is not looked up.
_BUILTIN = set("add am apply bisect blame branch cat-file check-ignore cherry-pick clean clone commit describe diff "
               "fetch for-each-ref format-patch gc grep init log ls-files ls-remote ls-tree merge merge-base mv pull "
               "rebase reflog remote reset restore rev-list rev-parse revert rm show show-ref stash status "
               "switch checkout tag version help config symbolic-ref worktree update-ref".split())
_PUSH_TEXT = re.compile(r"git\b.*\bpush\b", re.DOTALL | re.IGNORECASE)


_REPO_ADVICE = ("CLAUDE.md: a variable picks the repository or the settings of this commit, so its branch cannot be "
                "checked. Use git -C <folder> and remove the variable, also a GIT_CONFIG one.")


def _repo_var(word: str) -> bool:
    """True when `word`, a name with or with no value, is a variable in REPO_ENV."""
    return (word if "=" in word else f"{word}=").startswith(REPO_ENV)


class Scan:
    """One command line. `whole` is its text, for the rules about text that cannot be read."""

    def __init__(self, whole: str, start: str):
        self.whole, self.start = whole, start
        self.branch = {}  # the branch that an earlier part of the command moves to; None: unknown
        self.set_up = False  # an earlier part changes the push settings
        self.env = False  # an earlier part exports a GIT_ variable
        self.repo_env = False  # an earlier part sets a variable in REPO_ENV
        self.plain = False  # this is the reading with no `$` on a `$'...'` quote
        self.quoted = False  # a text of this command has such a quote
        self.alone = False
        self.git_dir = None  # the words of an exported GIT_DIR
        self.configs = {}

    def holds_push(self) -> bool:
        return bool(_PUSH_TEXT.search(self.whole))

    def text(self, text: str, dirs: list, depth: int, message: bool = False) -> None:
        """Check each command in shell text. `message`: a command takes the output of this text as text.

        A command with a `$'...'` quote, here or in a nested text, is read a second time without that `$`.
        Each reading starts from the same state.
        """
        self._text(text, dirs, depth, message)
        if not depth and self.quoted:
            again = type(self)(plain_quotes(self.whole), self.start)
            again.plain, again.configs = True, self.configs
            again._text(text, dirs, depth, message)

    def _text(self, text: str, dirs: list, depth: int, message: bool) -> None:
        other = plain_quotes(text)
        self.quoted = self.quoted or other != text
        if self.plain:
            text = other
        if depth > 5:
            raise unclear("too many levels of aliases or shells")
        bodies = []
        try:
            tokens, complex_hd, unterminated = _tokenize(text, bodies)
        except ValueError:
            if re.search(r"\bpush\b", text):
                raise unclear("the text cannot be read")
            return
        segments = []
        for base in dirs or [self.start]:
            result = _walk_commands(tokens, base, complex_hd, segments)
            if (unterminated or result["action"] == "deny") and re.search(r"\bpush\b", text):
                raise unclear(result.get("reason") or "a here-document has no end")
        # A here-document is text only where the command takes text, and `cat` does no more than pass it on.
        text_only = message and bodies and _only_cat(tokens)
        if complex_hd and not text_only and self.holds_push():
            raise unclear("a here-document runs commands")
        for inner in (found for body in bodies for found in _substitutions(body)):
            # The folder of a here-document is not followed, so a push inside one is refused.
            if _PUSH_TEXT.search(inner):
                raise unclear("a here-document runs commands")
            self.text(inner, dirs, depth + 1)
        if depth == 0:
            self.alone = _one_push(tokens)
        for words, rest, cmd_dirs, err in segments:
            # The text of one command without its single-quoted parts: the shell runs what is in it.
            line = " ".join("".join(piece for quote, piece in parts if quote != "'") for parts in words)
            messages = _messages([text_of(w) for w in words])
            for inner in _substitutions(line):
                message = inner in messages
                if message:
                    messages.remove(inner)  # the same text in another place is not a message
                self.text(inner, cmd_dirs, depth + 1, message)
            before = words[:len(words) - len(rest)]
            names = [text_of(w) for w in before if _ASSIGN_RE.match(text_of(w))]
            if _env_splits([text_of(w) for w in words]) and self.holds_push():
                raise unclear("env -S makes a command from a text")
            self.command(rest, cmd_dirs, err, names, depth)

    def command(self, words: list, dirs: list, err: str | None, assigns: list, depth: int) -> None:
        if not words:
            self.env = self.env or any(a.startswith("GIT_") for a in assigns)
            self.repo_env = self.repo_env or any(map(_repo_var, assigns))
            return
        head = text_of(words[0])
        name = name_of(head)
        args = words[1:]
        if name == "git":
            self.git(args, dirs, err, assigns, depth)
        elif name in _SHELL_NAMES:
            self.shell(name, args, dirs, depth)
        elif name in ("eval", "trap"):
            script = args[:1] if name == "trap" else args
            if any(dynamic(w) for w in script) and self.holds_push():
                raise unclear(f"{name} runs text from a variable")
            self.text(" ".join(map(text_of, script)), dirs, depth + 1)
        elif name in ("source", ".") and (not args or text_of(args[0]).startswith("/dev/")):
            # With no file name here, the text that runs is not a file that the guard can see.
            if self.holds_push():
                raise unclear(f"{name} reads its commands from another command")
        elif name in ("export", "declare", "typeset"):
            self.env = self.env or any(text_of(w).startswith("GIT_") for w in args)
            self.repo_env = self.repo_env or any(_repo_var(text_of(w)) for w in args)
            for parts in args:
                if text_of(parts).startswith("GIT_DIR="):
                    self.git_dir = _strip_prefix(parts, len("GIT_DIR="))
        elif name == "gh":
            if [text_of(w) for w in args[:2]] == ["pr", "checkout"]:
                self.branch = dict.fromkeys(dirs or [self.start])
        elif dynamic(words[0]):
            if any(text_of(w) == "push" for w in args):
                raise unclear("the program name is in a variable")
        elif name not in _INERT:
            for i, parts in enumerate(args):
                other = name_of(text_of(parts))
                if len(parts) == 1 and parts[0][0] is None and (other == "git" or other in _SHELL_NAMES or other == "eval"):
                    if name in ("xargs", "parallel") and self.holds_push():
                        raise unclear(f"{name} adds names to the push")
                    self.command(args[i:], dirs, err, assigns, depth + 1)
                    break

    def shell(self, name: str, args: list, dirs: list, depth: int) -> None:
        if name in _SHELLS:
            runs, hidden, words = shell_operands(name, args)
            # When a variable hides which word is the script, each word is read as one, and a later -c counts.
            runs = runs or hidden and any(re.fullmatch(r"[-+]\w*c\w*", text_of(w)) for w in words)
            scripts, stdin = [[w] for w in (words if hidden else words[:runs])], not words or _reads_stdin(args)
        else:
            at = next((i for i, w in enumerate(args) if text_of(w).lower() in ("-c", "-command", "/c", "/k")), len(args))
            runs, scripts, stdin = at < len(args), [args[at + 1:]], at == len(args) and _reads_stdin(args)
        for script in filter(None, scripts):
            if runs and len(script) == 1 and not text_of(script[0]).strip("\"'$@*{}0123456789 ") and self.holds_push():
                raise unclear("a shell runs text from a variable")
            self.text(" ".join(map(text_of, script)), dirs, depth + 1)
        if runs and any(scripts):
            return
        prints = args and all(text_of(a) in ("--version", "--help") for a in args)  # it reads no commands
        if stdin and not prints and self.holds_push():
            raise unclear("a shell reads its commands from a pipe or a here-document")

    def git(self, args: list, dirs: list, err: str | None, assigns: list, depth: int) -> None:
        cvals, hidden, i, env_keys = [], None, 0, []
        git_dir = next(([(None, a[len("GIT_DIR="):])] for a in assigns if a.startswith("GIT_DIR=")), self.git_dir)
        while i < len(args) and text_of(args[i]).startswith("-"):
            flag, value = text_of(args[i]), args[i + 1] if i + 1 < len(args) else []
            if flag.startswith("-C"):
                value, step = (value, 2) if flag == "-C" else ([(None, flag[2:])], 1)
                if not err:
                    found, err = _resolve_path(value, dirs or [self.start])
                    dirs = found or dirs
                i += step
            elif flag == "-c":
                cvals.append(text_of(value))
                if cvals[-1].lower().startswith("include"):
                    hidden = "-c includes a settings file"
                i += 2
            else:
                if flag == "--git-dir":
                    git_dir = value
                elif flag.startswith("--git-dir="):
                    git_dir = _strip_prefix(args[i], len("--git-dir="))
                if flag.startswith("--config-env"):
                    setting = flag.partition("=")[2] if "=" in flag else text_of(value)
                    env_keys.append(setting.rpartition("=")[0].lower())
                if flag.startswith(("--git-dir", "--work-tree", "--namespace", "--config-env")):
                    hidden = f"git {flag.split('=')[0]} is used"
                i += 2 if flag in ("--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix") else 1
        if i >= len(args):
            return
        sub, rest, dirs = text_of(args[i]), args[i + 1:], dirs or [self.start]
        words = [text_of(w) for w in rest]
        if dynamic(args[i]):
            if re.search(r"\bpush\b", self.whole):
                raise unclear("the git command is in a variable")
        elif sub == "push":
            self.known(err, hidden, assigns)
            for folder in dirs:
                push(self, folder, rest, cvals, assigns)
        elif sub == "commit" and (self.repo_env or any(map(_repo_var, assigns))):
            raise Refused(_REPO_ADVICE)
        elif sub in PLUMBING and self.plumbing(sub, rest, dirs, err, hidden, assigns):
            return
        elif sub in ("checkout", "switch"):
            self.move(dirs, sub, words)
        elif sub == "branch" and any(w in ("-m", "-M", "--move") for w in words):
            self.branch.update(dict.fromkeys(dirs))
            self.set_up = True
        elif sub in ("rebase", "symbolic-ref"):
            # With a second name, each of these moves HEAD to another branch.
            if len([w for w in words if not w.startswith("-")]) > (2 if "--onto" in words else 1):
                self.branch.update(dict.fromkeys(dirs))
        elif self.settings_change(sub, words):
            self.set_up = True
        elif sub not in _BUILTIN:
            if any(k == f"alias.{sub.lower()}" or k.startswith("include") for k in env_keys):
                raise unclear(f"a variable defines git {sub}")
            self.alias(sub, rest, dirs, cvals, hidden, git_dir, assigns, depth)

    def known(self, err: str | None, hidden: str | None, assigns: list) -> None:
        """Refuse a push when its repository or the settings of that repository cannot be told."""
        if err:
            raise unclear(err)
        if self.env or any(a.startswith(REPO_ENV) for a in assigns):
            hidden = "a GIT_ variable changes the repository or its settings"
        if hidden:
            raise unclear(hidden)

    def plumbing(self, sub: str, rest: list, dirs: list, err: str | None, hidden: str | None, assigns: list) -> bool:
        """Refuse `git send-pack` or `git subtree push` when it changes main. False: this command does not push."""
        flags, words, unknown = read_options(sub, rest)
        if sub == "subtree":
            first = words.pop(0) if words else []
            before = takewhile(lambda w: w is not first, rest)  # a value here with no quotes can also hold `push`
            if (unknown or dynamic(first) or any(map(splits, before))) and re.search(r"\bpush\b", self.whole):
                raise unclear("the subtree command cannot be read")
            if text_of(first) != "push":
                return False
        self.known(err, hidden, assigns)
        if unknown:
            raise unclear(f"the option {unknown} is not known")
        if flags & {"all", "mirror"}:
            raise changes("main")
        # With no name, send-pack pushes each branch that the remote also has.
        if "stdin" in flags or len(words) < 2:
            raise unclear("no branch is named")
        if any(map(splits, rest)):
            raise unclear("a word of the push is in a variable")
        for folder in dirs:
            for parts in words[1:]:
                target = _target(text_of(parts), parts, lambda: self.head(folder), None)
                if target:
                    raise changes(target)
        return True

    def head(self, folder: str) -> str:
        branch = self.branch[folder] if folder in self.branch else _branch(folder)
        if not branch:
            raise unclear("the current branch is not known")
        return branch

    @staticmethod
    def settings_change(sub: str, words: list) -> bool:
        plain = [w for w in words if not w.startswith("-")]
        if sub == "config":
            if any(w in ("-e", "--edit", "edit") for w in words):
                return True
            reads = any(w.startswith("--get") or w in ("-l", "--list", "get", "list") for w in words)
            return not reads and len(plain) > 1 and any(CONFIG_KEY.match(w) or "$" in w for w in plain)
        if sub == "remote":
            return bool(plain) and plain[0] in ("add", "set-url", "rename", "remove", "rm", "set-head", "set-branches")
        return sub == "branch" and any(w.startswith(("-u", "--set-upstream", "--unset-upstream")) for w in words)

    def move(self, dirs: list, sub: str, words: list) -> None:
        """Where `git checkout` or `git switch` leaves the branch."""
        if "--" in words:
            return
        new = next((words[i + 1] for i, w in enumerate(words[:-1]) if w in ("-b", "-B", "-c", "-C", "--orphan")), None)
        plain = [w for w in words if not w.startswith("-")]
        only_name = all(w in plain or w in ("-q", "--quiet") for w in words)
        for folder in dirs:
            if new and "$" not in new:
                self.branch[folder] = new
            elif len(plain) == 1 and only_name and git(folder, [], "show-ref", "--verify", "-q",
                                                            f"refs/heads/{plain[0]}")[0] == 0:
                self.branch[folder] = plain[0]
            elif not (sub == "checkout" and plain and os.path.exists(os.path.join(folder, plain[-1]))):
                self.branch[folder] = None

    def alias(self, sub: str, rest: list, dirs: list, cvals: list, hidden: str | None,
              git_dir: list | None, assigns: list, depth: int) -> None:
        for folder in dirs:
            where = ()
            if git_dir is not None:
                found, err = _resolve_path(git_dir, [folder])
                if err:
                    if sub in git(folder, [], "--list-cmds=main,others")[1].split():
                        continue  # no alias can replace a command of git
                    raise unclear(f"git {sub} can be an alias of a repository that cannot be read")
                where = (f"--git-dir={found[0]}",)
            value = (read_config(self.configs, folder, cvals, where).get(f"alias.{sub.lower()}") or [None])[-1]
            if value is None:
                if self.set_up and self.holds_push():
                    raise unclear(f"an earlier part of the command can define git {sub}")
                continue
            if hidden and "push" in value:
                raise unclear(hidden)
            if value.startswith("!"):
                quoted = ["'" + text_of(w).replace("'", "'\\''") + "'" for w in rest]
                outer_dir, self.git_dir = self.git_dir, git_dir  # git gives the alias its GIT_DIR
                self.text(" ".join([value[1:], *quoted]), [folder], depth + 1)
                self.git_dir = outer_dir
                continue
            try:
                tokens = _tokenize(value)[0]
            except ValueError:
                if "push" in value:
                    raise unclear(f"the alias {sub} cannot be read")
                continue
            outer = [[(None, w)] for v in cvals for w in ("-c", v)] + [[("'", w)] for w in where]
            expanded = outer + [w for kind, w in tokens if kind == "word"] + rest
            self.git(expanded, [folder], None, assigns, depth + 1)


def check(cmd: str, cwd: str) -> str | None:
    """The reason to refuse `cmd`, run in `cwd`, or None."""
    start = os.path.normpath(cwd)
    answer.cache_clear()  # the repository can change between two commands of one process
    try:
        Scan(cmd, start).text(cmd, [start], 0)
    except Refused as reason:
        return str(reason)
    return None
