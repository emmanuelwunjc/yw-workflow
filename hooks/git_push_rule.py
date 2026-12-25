#!/usr/bin/env python3
"""The push rule of hooks/git-safety-guard.sh: which parts of a command push.

`check` returns the reason to refuse a command, or None. It reads the command,
the text inside another shell and each alias. For each push, git_push_target.py
decides what the push changes and whether its address is permitted.
"""
from __future__ import annotations

import os, re

import hook_io
from git_push_target import CONFIG_KEY, MAIN, Refused, changes, dynamic, git, name_of, push, read_config, text_of, unclear
from git_safety_path import _ASSIGN_RE, _SHELLS, _read_cmdsub, _reads_stdin, _resolve_path, _tokenize, _walk_commands

_SHELL_NAMES = _SHELLS | {"pwsh", "powershell", "cmd"}
# Programs that only read their arguments: a `git` word there starts nothing.
_INERT = {"echo", "printf", "grep", "egrep", "rg", "cat", "man", "which", "type", "ls", "jq", "sed", "awk", "gh"}
# Git commands that no alias can replace, so their alias is not looked up.
_BUILTIN = set("add am apply bisect blame branch cat-file check-ignore cherry-pick clean clone commit describe diff "
               "fetch for-each-ref format-patch gc grep init log ls-files ls-remote ls-tree merge merge-base mv pull "
               "rebase reflog remote reset restore rev-list rev-parse revert rm show show-ref stash status "
               "switch checkout tag version help config symbolic-ref worktree update-ref".split())
_PUSH_TEXT = re.compile(r"git\b.*\bpush\b", re.DOTALL | re.IGNORECASE)
_QUOTED_BODY = re.compile(r"""<<-?[ \t]*(['"])([\w.-]+)\1.*?\n[ \t]*\2(?![\w.-])""", re.DOTALL)


class Scan:
    """One command line. `whole` is its text, for the rules about text that cannot be read."""

    def __init__(self, whole: str, start: str):
        self.whole, self.start = whole, start
        self.branch = {}  # the branch that an earlier part of the command moves to; None: unknown
        self.set_up = False  # an earlier part changes the push settings
        self.env = False  # an earlier part exports a GIT_ variable
        self.alone = False
        self.configs = {}

    def holds_push(self) -> bool:
        return bool(_PUSH_TEXT.search(self.whole))

    def text(self, text: str, dirs: list, depth: int) -> None:
        """Check each command in shell text."""
        if depth > 5:
            raise unclear("too many levels of aliases or shells")
        try:
            tokens, complex_hd, unterminated = _tokenize(text)
        except ValueError:
            if re.search(r"\bpush\b", text):
                raise unclear("the text cannot be read")
            return
        segments = []
        for base in dirs or [self.start]:
            result = _walk_commands(tokens, base, complex_hd, segments)
            if (unterminated or result["action"] == "deny") and re.search(r"\bpush\b", text):
                raise unclear(result.get("reason") or "a here-document has no end")
        if complex_hd and self.holds_push():
            raise unclear("a here-document runs commands")
        if depth == 0:
            self.alone = _one_push(tokens)
        for words, rest, cmd_dirs, err in segments:
            # The text of one command without its single-quoted parts: the shell runs what is in it.
            line = " ".join("".join(piece for quote, piece in parts if quote != "'") for parts in words)
            for inner in _substitutions(line):
                self.text(inner, cmd_dirs, depth + 1)
            before = words[:len(words) - len(rest)]
            names = [text_of(w) for w in before if _ASSIGN_RE.match(text_of(w))]
            self.command(rest, cmd_dirs, err, names, depth)

    def command(self, words: list, dirs: list, err: str | None, assigns: list, depth: int) -> None:
        if not words:
            self.env = self.env or any(a.startswith("GIT_") for a in assigns)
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
        elif name in ("export", "declare", "typeset"):
            self.env = self.env or any(text_of(w).startswith("GIT_") for w in args)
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
        for i, parts in enumerate(args):
            flag = text_of(parts).lower()
            posix_c = name in _SHELLS and re.fullmatch(r"-[a-z]*c[a-z]*", flag)
            if posix_c or (name not in _SHELLS and flag in ("-c", "-command", "/c", "/k")):
                script = args[i + 1:i + 2] if name in _SHELLS else args[i + 1:]
                if len(script) == 1 and not text_of(script[0]).strip("\"'$@*{}0123456789 "):
                    if self.holds_push():
                        raise unclear("a shell runs text from a variable")
                self.text(" ".join(map(text_of, script)), dirs, depth + 1)
                return
        if _reads_stdin(args) and self.holds_push():
            raise unclear("a shell reads its commands from a pipe or a here-document")

    def git(self, args: list, dirs: list, err: str | None, assigns: list, depth: int) -> None:
        cvals, hidden, i = [], None, 0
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
            if err:
                raise unclear(err)
            if self.env or any(a.startswith(("GIT_DIR=", "GIT_WORK_TREE=", "GIT_CONFIG", "GIT_COMMON_DIR=",
                                             "GIT_NAMESPACE=")) for a in assigns):
                hidden = "a GIT_ variable changes the repository or its settings"
            if hidden:
                raise unclear(hidden)
            for folder in dirs:
                push(self, folder, rest, cvals, assigns)
        elif sub == "send-pack" or (sub == "subtree" and words[:1] == ["push"]):
            for parts in rest[1:]:
                target = text_of(parts).lstrip("+").rpartition(":")[2].removeprefix("refs/heads/")
                if dynamic(parts):
                    raise unclear("a name is in a variable")
                if target in MAIN:
                    raise changes(target)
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
            self.alias(sub, rest, dirs, cvals, hidden, assigns, depth)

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
        for folder in dirs:
            if new and "$" not in new:
                self.branch[folder] = new
            elif len(plain) == 1 and words == plain and git(folder, [], "show-ref", "--verify", "-q",
                                                            f"refs/heads/{plain[0]}")[0] == 0:
                self.branch[folder] = plain[0]
            elif not (sub == "checkout" and plain and os.path.exists(os.path.join(folder, plain[-1]))):
                self.branch[folder] = None

    def alias(self, sub: str, rest: list, dirs: list, cvals: list, hidden: str | None,
              assigns: list, depth: int) -> None:
        for folder in dirs:
            value = (read_config(self.configs, folder, cvals).get(f"alias.{sub.lower()}") or [None])[-1]
            if value is None:
                if self.set_up and self.holds_push():
                    raise unclear(f"an earlier part of the command can define git {sub}")
                continue
            if hidden and "push" in value:
                raise unclear(hidden)
            if value.startswith("!"):
                quoted = ["'" + text_of(w).replace("'", "'\\''") + "'" for w in rest]
                self.text(" ".join([value[1:], *quoted]), [folder], depth + 1)
                continue
            try:
                tokens = _tokenize(value)[0]
            except ValueError:
                if "push" in value:
                    raise unclear(f"the alias {sub} cannot be read")
                continue
            outer = [[(None, w)] for v in cvals for w in ("-c", v)]
            expanded = outer + [w for kind, w in tokens if kind == "word"] + rest
            self.git(expanded, [folder], None, assigns, depth + 1)

def _substitutions(piece: str):
    """The text inside each `$(...)` and pair of backticks."""
    i = piece.find("$(")
    while i != -1:
        end = _read_cmdsub(piece, i)
        inner = piece[i + 2:end - 1]
        if not inner.startswith("("):  # `$((1 + 2))` is arithmetic
            yield inner
        i = piece.find("$(", end)
    # A here-document with a quoted end word is text: its backticks run nothing.
    yield from _QUOTED_BODY.sub("", piece).split("`")[1::2]


def _one_push(tokens: list) -> bool:
    """True when the command line is one `git push`, with at most `-C` and `-c`, and `2>&1`."""
    kept = []
    for token in tokens:
        if token == ("word", [(None, "1")]) and kept[-1:] == [("op", ">&")]:
            kept.pop()
        else:
            kept.append(token)
    while kept[-1:] == [("op", "\n")]:
        kept.pop()
    if not kept or any(kind != "word" for kind, _ in kept):
        return False
    words = [w for _, w in kept]
    if name_of(text_of(words[0])) != "git" or any(dynamic(w) for w in words):
        return False
    i = 1
    while i + 1 < len(words) and text_of(words[i]) in ("-C", "-c"):
        i += 2
    return i < len(words) and text_of(words[i]) == "push"


def check(cmd: str, cwd: str) -> str | None:
    """The reason to refuse `cmd`, run in `cwd`, or None."""
    if "git" not in cmd:
        return None
    start = os.path.normpath(cwd)
    try:
        Scan(cmd, start).text(cmd, [start], 0)
    except Refused as reason:
        return str(reason)
    return None
