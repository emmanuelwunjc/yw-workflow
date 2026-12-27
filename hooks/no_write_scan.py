#!/usr/bin/env python3
"""Shell command text to simple commands, for hooks/no-write-guard.py (#922).

Text only: it reads no file and no git config (its word lists load once).
`scan` returns each simple command with the folders and GH_REPO values it can
run with, and a problem when a `gh` or `git push` word cannot be accounted for.
The tokens come from hooks/no_write_lex.py.
"""
import json
import re
from dataclasses import dataclass
from pathlib import Path

from gh_shell_lib import join_cwd, unwrap_cmd
from hook_io import SHELL_PREFIXES
from no_write_lex import MAX_DEPTH, ScanError, lex

DATA = json.loads((Path(__file__).parent / "no_write_data.json").read_text(encoding="utf-8"))
PUSH_VERBS = ("push", "send-pack", "subtree")
_ASSIGN = re.compile(r"^([A-Za-z_]\w*)\+?=(.*)$", re.DOTALL)
_GIT_ENV = re.compile(r"^GIT_(?:DIR|WORK_TREE|COMMON_DIR|CONFIG\w*)$")
_GIT_VALUE_OPTIONS = ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env",
                      "--super-prefix", "--attr-source")
_OUTSIDE = ("env", "nice", "timeout", "sudo", "nohup")  # a `cd` behind one does not move the shell
# Options before the command that leave its folder alone. Another one can move it.
_SAFE_OPTIONS = {
    "env": re.compile(r"-|--|-[iv0]+|-[iv0]*u.*|-C|--chdir=.*|--ignore-environment|--unset=.*|--null|--debug"),
    "sudo": re.compile(r"--|-[AEHPknS]+|-[ug].*|--preserve-env.*")}
_KEEPS_REPO = re.compile(r"-C|--chdir=.*|-u|--unset=(?!GH_REPO$).*|-[v0]*u(?!GH_REPO$).+|-[v0]+|--null|--debug|--")
# Program names in any letter case: Windows and a usual macOS disk find `GH` too.
_GH_TEXT = re.compile(r"(?<![\w.-])gh(?![\w-])", re.IGNORECASE)
_GIT_TEXT = re.compile(r"(?<![\w.-])git(?![\w-])", re.IGNORECASE)
_VERB_TEXT = re.compile(r"(?<![\w-])(?:%s)(?![\w-])" % "|".join(PUSH_VERBS))


def holds_text(text):
    """True when the text can name `gh` or a push, however it is quoted."""
    return any(_GH_TEXT.search(t) or (_GIT_TEXT.search(t) and _VERB_TEXT.search(t))
               for t in (text, re.sub(r"""\\\r?\n|\$(?=['"])|['"\\]""", "", text)))


@dataclass
class Command:
    words: list      # the program and its arguments, after prefixes and wrappers
    first: str       # the first word as written
    folders: tuple   # the folders it can run in. None: one that cannot be read
    cds: tuple       # each folder that a `cd` or `env -C` named up to here
    repos: tuple     # GH_REPO values it can see. None: one that cannot be read
    by_env: bool     # one of those values is surely set, so it names the target
    git_env: bool    # GIT_DIR or another of its kind is set in the command


class _Value:
    """What `cd` or `export GH_REPO=` replaces. Only a chain of `&&` makes the new value sure."""

    def __init__(self, start):
        self.new, self.old, self.broken = {start}, set(), False

    def replace(self, new, sure):
        self.old |= self.new
        self.new, self.broken = set(new), not sure

    def all(self):
        return self.new | self.old if self.broken else self.new

    def copy(self):
        other = _Value(None)
        other.new, other.old, other.broken = set(self.new), set(self.old), self.broken
        return other


class _State:
    def __init__(self, cwd, inherited):
        self.folder, self.repo = _Value(cwd), _Value("")
        self.extra = {inherited} if inherited else set()  # values that only add a name
        self.cds, self.lost, self.git_env = [], False, False

    def copy(self):
        other = _State("", "")
        other.folder, other.repo = self.folder.copy(), self.repo.copy()
        other.extra, other.cds = set(self.extra), list(self.cds)
        other.lost, other.git_env = self.lost, self.git_env
        return other


def git_split(args):
    """(global options, subcommand, its arguments) of the words after `git`."""
    options, i = [], 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] in _GIT_VALUE_OPTIONS and i + 1 < len(args):
            options.append((str(args[i]), args[i + 1]))
            i += 2
        else:
            name, _, value = args[i].partition("=")
            options.append((name, value))
            i += 1
    return options, str(args[i]) if i < len(args) else "", args[i + 1:]


def program_name(word):
    return word.rsplit("/", 1)[-1].lower().removesuffix(".exe")


def _option_effects(prefix):
    """(GH_REPO can be gone, the folder can differ) from the `env` and `sudo` options in `prefix`."""
    tool, gone, moved = "", False, False
    for word in prefix:
        if program_name(word) in _OUTSIDE:
            tool = program_name(word)
            gone |= tool == "sudo"  # it starts with a clean environment
        elif word.startswith("GH_REPO="):
            gone = False
        elif tool in _SAFE_OPTIONS and (word.startswith("-") or (word.dyn and "=" not in word)):
            gone |= not _KEEPS_REPO.fullmatch(word)
            moved |= not _SAFE_OPTIONS[tool].fullmatch(word)
    return gone, moved


def _strip(words):
    """The program and its arguments, the assignments before it, and `env -C` as a folder."""
    lookup = next((j for j, w in enumerate(words[:-1])
                   if w == "command" and re.fullmatch(r"-p*[vV]p*", words[j + 1])), None)
    if lookup is not None and not _strip(words[:lookup])[0]:
        return words[lookup:], {}, ""
    rest, env, chdir = words, {"GH_REPO": "\0"}, ""
    while True:
        before = len(rest)
        while rest and (rest[0] in SHELL_PREFIXES or rest[0] == "coproc"):
            rest = rest[1:]
        rest, env, chdir = unwrap_cmd(rest, env, chdir or ".")
        if len(rest) == before:
            return rest, env, "" if chdir == "." else chdir


class _Walk:
    def __init__(self):
        self.commands, self.problem = [], None

    def refuse(self, why):
        self.problem = self.problem or why

    def run(self, tokens, state, depth):
        """Walk one token list. `state` is changed as the shell would change it."""
        if depth > MAX_DEPTH:
            raise ScanError("commands are nested too deep")
        words, redirects, joins = [], [], []
        for item in [*tokens, ["op", ""]]:
            if item[0] == "redir":
                redirects.append(item)
            elif item[0] == "word" and (item[1] not in ("{", "}") or item[1].quoted):
                words.append(item[1])
            elif words or redirects:
                after = item[1] if item[0] == "op" else ";"
                self.command(words, redirects, state, joins, after, depth)
                words, redirects, joins = [], [], [after]
            else:
                joins.append(item[1] if item[0] == "op" else ";")

    def command(self, words, redirects, state, joins, after, depth):
        real = [op for op in joins if op not in ("\n", "(")] or (["\n"] if "\n" in joins else [])
        if any(op != "&&" for op in real):
            state.folder.broken = state.repo.broken = True
        for word in [*words, *(item[2] for item in redirects)]:
            for tokens in word.subs:
                self.run(tokens, state.copy(), depth + 1)
        for word in (item[2] for item in redirects if item[1] != "<<"):
            if program_name(word) == "gh":
                self.refuse("a redirection writes to a file named gh")
        rest, env, chdir = _strip(words)
        start = len(words) - len(rest)
        stripped = [program_name(w) for w in words[:start]]
        if "env" in stripped and any(re.match(r"--split-string|-\w*S", w) for w in words[:start]):
            self.refuse("`env -S` builds the command from one string")
        self.account(words, rest, start)
        dyn = {w.partition("=")[0] for w in words[:start] if w.dyn}
        if not rest:  # assignments alone
            for name, value in env.items():
                if name == "GH_REPO" and value != "\0":
                    state.extra.add(None if name in dyn else value)
                    if not value:
                        state.repo.new.add("")
                state.git_env |= bool(_GIT_ENV.match(name))
            return
        program, args = program_name(rest[0]), rest[1:]
        sure = not (real and real[-1] in ("||", "|")) and "!" not in words[:start] and after != "|"
        if program in ("cd", "pushd", "popd") and not set(stripped) & set(_OUTSIDE):
            self.change_folder(program, args, state, sure and rest[0] == program)
        elif program in ("export", "declare", "typeset", "readonly", "unset", "local"):
            self.declare(program, args, state, sure)
        child = self.child(words[:start], env, chdir, dyn, state)
        self.commands.append(Command(
            list(rest), str(words[0]), (*sorted(child.folder.all()), *([None] if child.lost else [])),
            tuple(child.cds), tuple((child.repo.all() | child.extra) - {""}), "" not in child.repo.all(),
            child.git_env))
        self.inside(program, args, redirects, state, child, depth)

    def account(self, words, rest, start):
        """Each `gh` word and `git push` word must be one that the guard reads."""
        program = program_name(rest[0]) if rest else ""
        lookup = program == "command" and len(rest) > 1 and rest[1].startswith("-")
        for at, word in enumerate(words):
            push = program_name(word) == "git" and any(w in PUSH_VERBS for w in words[at + 1:])
            if not (program_name(word) == "gh" or push):
                continue
            if at == start or (at > start and (program in ("gh", "git") or program in DATA["text_only"] or lookup)):
                continue
            self.refuse(f"`{words[0]} ...` holds a gh or git push that the guard cannot follow")

    def change_folder(self, program, args, state, sure):
        names = [a for a in args if not re.fullmatch(r"-[LPe@]+|--", a)]
        if program == "popd" or len(names) > 1 or (program == "pushd" and not names) or (
                names and (names[0].dyn or names[0] == "-" or names[0].startswith("+"))):
            state.lost = True
            return
        target = names[0] if names else "~"
        new = {join_cwd(f, target) for f in state.folder.all()}
        state.cds += sorted(new)
        state.folder.replace(new, sure)

    def declare(self, program, args, state, sure):
        exported = program == "export" or any(re.fullmatch(r"-\w*x\w*", a) for a in args)
        removed = program == "unset" or "-n" in args or any(re.fullmatch(r"\+\w*x\w*", a) for a in args)
        for arg in args:
            found = _ASSIGN.match(arg)
            name = found[1] if found else str(arg)
            if removed:
                if name == "GH_REPO":
                    state.repo.replace({""}, sure and "-f" not in args)
                continue
            state.git_env |= bool(_GIT_ENV.match(name))
            if found and name == "GH_REPO":
                value = None if arg.dyn else found[2]
                if exported:
                    state.repo.replace({value}, sure)
                else:
                    state.extra.add(value)

    def child(self, prefix, env, chdir, dyn, state):
        """The state that the command sees: `state` with what stands before the command."""
        child = state.copy()
        gone, moved = _option_effects(prefix)
        if chdir:
            child.folder.replace({join_cwd(f, chdir) for f in state.folder.all()}, True)
            child.cds += sorted(child.folder.all())
        own = env.get("GH_REPO", "")  # `env -u` takes the name away
        if own != "\0":
            child.repo.replace({None if "GH_REPO" in dyn else own}, True)
        if gone:
            child.repo.new.add("")
        child.lost |= moved
        child.git_env |= any(_GIT_ENV.match(name) for name in env)
        return child

    def inside(self, program, args, redirects, state, child, depth):
        """The commands that this command runs from its own text."""
        fed = " ".join(item[2] for item in redirects if item[1] in ("<<", "<<<"))
        if program in ("xargs", "parallel"):
            self.refuse(f"`{program}` builds its command from input")
        elif program == "eval":
            text = args[1:] if args[:1] == ["--"] else args
            if any(a.dyn for a in text):
                self.refuse("`eval` runs text that is built at run time")
            else:  # it runs in this shell, so its `cd` and `export` stay
                # What stood before `eval` ends with it, so the old value counts again.
                old = {name: getattr(state, name).all() for name in ("repo", "folder")
                       if getattr(state, name).all() != getattr(child, name).all()}
                self.run(lex(" ".join(text), depth + 1), child, depth + 1)
                vars(state).update(vars(child))
                for name, values in old.items():
                    getattr(state, name).new |= values
        elif program in DATA["shells"]:
            self.shell(args, child, depth)
        elif program in ("source", ".") and args and (args[0].proc or args[0] == "/dev/stdin"):
            self.refuse("a sourced stream runs text that the guard cannot read")
        elif self.runs_text(program, args) and holds_text(" ".join([*args, fed])):
            self.refuse(f"`{program}` runs a command from its own arguments")

    def shell(self, args, state, depth):
        takes_c, i = False, 0
        while i < len(args) and args[i].startswith(("-", "+")) and len(args[i]) > 1:
            if args[i] in ("--version", "--help"):
                return
            takes_c |= bool(re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", args[i]))
            if args[i] == "--":
                i += 1
                break
            i += 2 if args[i] in ("-o", "-O", "+o", "+O", "--rcfile", "--init-file") else 1
        script = args[i] if i < len(args) else None
        if takes_c and script is not None and not script.dyn:
            self.run(lex(script, depth + 1), state.copy(), depth + 1)
        elif takes_c or script is None or script.proc or script in ("-", "/dev/stdin") or "-s" in args[:i]:
            self.refuse("a shell runs text that the guard cannot read")

    def runs_text(self, program, args):
        if program == "su":
            return any(a.startswith(("-c", "--command")) for a in args)
        if program == "git":
            _, sub, rest = git_split(args)
            if sub == "rebase":
                return any(a.startswith(("-x", "--exec")) for a in rest)
            return sub == "submodule" and "foreach" in rest
        return program.lower() in DATA["text_runners"]


def scan(command, cwd, inherited_repo=""):
    """(simple commands, problem). The problem is text, or None."""
    walk = _Walk()
    try:
        walk.run(lex(command.replace("\r\n", "\n")), _State(join_cwd(str(cwd), "."), inherited_repo), 0)
    except (ScanError, RecursionError) as err:
        walk.refuse(str(err))
    return walk.commands, walk.problem
