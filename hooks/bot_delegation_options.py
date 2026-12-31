#!/usr/bin/env python3
"""Find the program that a shell or Python runs, for bot_delegation_shell.py (stdlib, 3.9+).

It is a script or an inline program in the options, or the body of a heredoc. The marks that
bot_delegation_output.py puts in place of inner commands are here too. bot_delegation_expand.py and
bot_delegation_scan.py have the rules for expansions, and the other modules get their names from here.
"""
import functools
import os
import re
from fnmatch import fnmatchcase

from bot_delegation_allowlist import classify_read_cmd, is_allowlisted_script
from bot_delegation_expand import (  # noqa: F401
    FILE, ZSH_PREFIXES, base_name, command_words, commands_in, distinct, expansion_forms, with_unset, without_prefix,
)
from bot_delegation_quote import UnreadableText
from bot_delegation_scan import (  # noqa: F401
    CAN_FAIL, CLOSE_NAME, HAD_FLAGS, MARK, NAME_RE, OPEN_NAME, open_braces, plain_redirections,
)
from bot_delegation_wrappers import ASSIGN_RE

# bash also accepts its long options with one dash.
SHELL_LONG = frozenset(
    "debugger dump-po-strings dump-strings help init-file login noediting noprofile norc "
    "posix pretty-print protected rcfile restricted verbose version wordexp".split()
)
LONG_WITH_VALUE = frozenset({"rcfile", "init-file", "emulate", "check-hash-based-pycs"})
SHELL_NAMES = frozenset({"bash", "sh", "zsh"})
GRAMMAR = frozenset("! { } if then elif else fi while until do done case esac".split())
VALUE_LETTERS = {"": "WX", "zsh": "o"}  # "" is Python
STDIN = "-"  # the script path of a program that comes from standard input
STDIN_PATHS = frozenset({"/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"})
MOST_REPEATED = 50_000  # characters
MOST_PROGRAMS = 2_000  # programs and inner commands in one command
UNREADABLE = "\ue102"  # in place of a text that the guard cannot work out, see bot_delegation_print.py
PLACE_RE = re.compile(f"{OPEN_NAME}(\\d+)(h){CLOSE_NAME}")  # where a heredoc starts
# A script path with one of these can be /dev/stdin, e.g. `python3 /dev/$(echo stdin) <<E` or `/dev/std*`.
# So can a name such as `stdin` or `3` after `cd /dev/fd`.
# The lexer puts the first two names in place of an inner command.
UNSURE_RE = re.compile(r"__SUBST__|__PROCSUB__|[$*?\[{]|(?:^|/)(?:stdin|\d+)$")
INPUT_RE = re.compile(r"__PROCSUB__|(?:^|/)(?:stdin|\d+)$|^\{[^{}]*\}$")  # the same without the paths that are only unknown
PIPES = frozenset({"|", "|&"})
PRINT_COMMANDS = ZSH_PREFIXES | {"print"}
PRINT_RE = re.compile(r"\bprint\b")
READS = "\1"  # before a path after `<`
UNKNOWN_RE = re.compile(r"\$[^/]*|__SUBST__|\{.*\}|\{.*|\[[^\[\]/]*\]", re.S)  # a part of a path that can be more than one text
# A path that can be an input when it comes after `cat` or `<`, e.g. `stdin` or `fd/3` after `cd /dev`.
INPUT_PATH_RE = re.compile(
    r"-|\d+|(?:.*/)?(?:stdin|fd/\d+)|(?:(?:\.\./)+|/)dev(?:/(?!(?:null|zero|u?random)$).*)?|/proc/\w+/fd(?:/.*)?", re.S)
STDIN_NAME_RE = re.compile(r"-|0|(?:.*/)?(?:stdin|fd/0)", re.S)  # the ones of them that are standard input
FOLDERS = ("", "dev/", "../", "../dev/", "/dev/", "/proc/self/", "../proc/self/")
STDIN_NAMES = ("-", "0", *(folder + name for folder in FOLDERS for name in ("stdin", "fd/0")))
# The other inputs. Each number in a path counts as 3, so these stand for all of them.
OTHER_NAMES = tuple(start + number for number in ("3", "33", "333") for start in ("", *(folder + "fd/" for folder in FOLDERS)))
MOST_PATTERN = 200  # characters
QUOTES = r"['\"\\]*"  # `c\at` and `"cat"` are the same command
# In a program, with the words behind it. It starts at the `c`, so it reads a long row of quotes one time only.
CAT_RE = re.compile(
    rf"(?<![\w.-])c{QUOTES}a{QUOTES}t{QUOTES}(?![\w./-])((?:\"[^\"]*\"|'[^']*'|\\.|[^;&|()\n]|(?<=[<>])[&|]|&(?=>))*)")
OTHER_INPUT_RE = re.compile(r"<&|\bfd\b|/(?:dev|proc)/(?!null\b|stdin\b)")  # same, for another input
FROM_RE = re.compile(r"<[ \t]*([^\s;&|()<>]+)")  # same, a path after `<`
# Same, what is between two paths. In `cat 10>&1`, zsh reads a path `10`.
BETWEEN_RE = re.compile(r"(?:(?<!\S)(?:\d|\{\w+\}))?&?[<>]+[&|]?(?:\d*-?(?![^\s<>&]))?|\s+")


def readable(text):
    """Return the text of a program, or of the options before it. The guard refuses one that it cannot read."""
    if UNREADABLE in text:
        raise UnreadableText
    return text


def fill(words, texts):
    """Put the texts in place of the names. Outside quotes, the shell splits a text into words. A file keeps its name."""
    result, is_open = [], 0  # is_open: how many `${` are open. The shell does not read the text of an inner command again
    for word in words:
        parts, whole = NAME_RE.split(word), bool(ASSIGN_RE.match(word))  # [text, number, kind, text, number, ...]
        found, is_open = [parts[0]], open_braces(parts[0], is_open)
        for number, kind, after in zip(parts[1::3], parts[2::3], parts[3::3]):
            text = f"{OPEN_NAME}{number}f{CLOSE_NAME}" if kind == "f" else next(texts)
            text = text.translate(MARK) if is_open and "}" in text else text  # it does not end the `${`
            if kind == "w" and not whole:
                first, *more = re.split(r"[ \t\n]+", text)
                found[-1] += first
                found += more
            else:
                found[-1] += text
            found[-1] += after
            is_open = open_braces(after, is_open)
        result += [part for part in found if part] if "w" in parts[2::3] else ["".join(found)]
    return result


def is_program(words):
    """True when a word is the name of a shell, of Python or of `eval`."""
    names = map(base_name, words)
    return any(name in SHELL_NAMES or name == "eval" or name.startswith("python") for name in names)


def reads_input(words):
    """True when a simple command gets a shell or Python program from its input, or from `<(...)`."""
    command = command_words(words)[0]
    name = os.path.basename(command[0]) if command else ""
    if not (name in SHELL_NAMES or name in (".", "source") or name.startswith("python")):
        return False
    script_arg = find_script_arg(command[1:], "" if name.startswith("python") else name if name in SHELL_NAMES else "bash")[0]
    return script_arg == STDIN or bool(INPUT_RE.search(script_arg or ""))


def _is_input(path, piped=False):
    """True when a path can be an input of the command, such as `-`, `/dev/stdin`, `/dev/fd/3` or `/dev/fd/$#`.

    piped: a pipe is the standard input, so only another input counts.
    """
    path = re.sub(r"^(?:\.\./)+", "../", _plain_path(UNKNOWN_RE.sub("*", path)))
    if "*" in path or "?" in path:
        pattern = re.sub(r"\d+", "3", path)
        if len(path) > MOST_PATTERN or any(fnmatchcase(name, pattern) for name in OTHER_NAMES) or (
                not piped and any(fnmatchcase(name, path) for name in STDIN_NAMES)):
            return True
    return bool(INPUT_PATH_RE.fullmatch(path)) and not (piped and STDIN_NAME_RE.fullmatch(path))


def copies_input(segments):
    """True when a command, in the form of split_segments(), can have a `cat` that prints the input of the whole command."""
    return any(_copies_input(args, in_r, separator in PIPES) for args, _, in_r, separator in segments)


def _program_copies(program, piped):
    """True when the text of a program has a `cat` that can print its input. piped: see _is_input()."""
    for text in distinct([program, re.sub(QUOTES, "", program)]):  # the second one finds `c\at`
        found = CAT_RE.findall(text)
        # `"3">&1` is a path and `3>&1` is none. So the quotes go away after the split.
        paths = [re.sub(QUOTES, "", path) for path in BETWEEN_RE.split(" ".join(found + FROM_RE.findall(text))) if path]
        if found and (not piped or OTHER_INPUT_RE.search(text) or any(_is_input(path, True) for path in paths)):
            return True
    return False


def _copies_input(args, in_r, piped):
    """Same for one simple command. piped: a pipe is its input, so only another input counts, e.g. `cat <&3`."""
    for form in expansion_forms([*args, *(READS + path for path in in_r)]):
        paths = [word[1:] for word in form if word[:1] == READS]
        words = without_prefix([word for word in form if word[:1] != READS])
        for name, *rest in filter(None, commands_in(words)):
            if base_name(name) in SHELL_NAMES or name == "eval":  # `eval cat`
                if _program_copies(" ".join(rest), piped and not any(_is_input(path, True) for path in paths)):
                    return True
            elif base_name(name) == "cat":
                if any(_is_input(path, True) for path in rest + paths):  # also `cat 3<file`, where `3` is in rest
                    return True
                prints_input = any(map(_is_input, rest)) or all(word[:1] == "-" for word in rest)
                goes_in = not (paths and all(paths)) or any(map(_is_input, paths))
                if prints_input and goes_in and not piped:
                    return True
    return False


def has_print(words, split):
    """True when a simple command in the words is `print` of zsh, or a shell program with that word."""
    if "print" not in " ".join(words):
        return False
    for args, *_ in split(words):
        names = {base_name(command[0]) for command in commands_in(args) if command}
        if "print" in args and PRINT_COMMANDS.intersection(names):
            return True
        if (SHELL_NAMES | {"eval"}).intersection(names) and PRINT_RE.search(" ".join(args)):
            return True
    return False


def _plain_path(path):
    """Return a path with no doubled slashes and no `.` or `..` that it does not need."""
    return os.path.normpath(re.sub("/+", "/", path))


def is_stdin(path):
    """True when a path is standard input."""
    return _plain_path(path) in STDIN_PATHS


def find_script_arg(args, shell=""):
    """Return (script path or STDIN, runs an inline program, the program). `shell` is "" for Python."""
    letters, inline, stdin, i = VALUE_LETTERS.get(shell, "oO"), False, False, 0
    while i < len(args) and args[i][:1] in (("-", "+") if shell else ("-",)):
        a, i = readable(args[i]), i + 1
        if a in ("-", "--"):
            stdin = stdin or (a == "-" and not shell)  # for a shell, `-` only ends the options
            break
        if a.startswith("--") or (shell == "zsh" and a.startswith("+-")) or (shell and a[1:] in SHELL_LONG):
            i += a.lstrip("+-") in LONG_WITH_VALUE
            continue
        for at, letter in enumerate(a[1:], 2):
            rest = a[at:]
            if letter == "c" and not shell:
                return None, True, readable(rest or (args[i] if i < len(args) else ""))
            if letter == "m" and not shell:
                return None, False, None
            inline = inline or letter == "c"
            stdin = stdin or (letter == "s" and bool(shell))
            if letter in letters:
                if rest and shell in ("", "zsh"):  # the value is the rest of the word
                    break
                i += 1
    operand = readable(args[i]) if i < len(args) else None
    if inline:
        return None, True, operand or ""
    return (STDIN if stdin or operand is None or is_stdin(operand) else operand), False, None


class Scan:
    """What all parts of one command share."""

    def __init__(self, bot_dir, helpers):
        resolve_path, is_under, croot, in_scratch, is_read_allow, *others = helpers
        remember = functools.lru_cache(maxsize=4096)  # to look up a path is slow

        def look_up(path, folder):
            """Same as resolve_path(). A path that the guard cannot read can be in the code folder."""
            return croot if UNREADABLE in path else resolve_path(path, folder)

        self.helpers = (remember(look_up), remember(is_under), croot, in_scratch, remember(is_read_allow), *others)
        self.is_script = remember(lambda word, folder: is_allowlisted_script(word, folder, bot_dir, self.helpers[0]))
        self.read_cmd = remember(
            lambda args, folder, out: classify_read_cmd(list(args), folder, bot_dir, self.helpers[0], self.helpers[4], out)
        )
        self.bot_dir, self.left = bot_dir, MOST_REPEATED
        self.answers = {}  # {(program, its folder, depth, its standard input): answer}

    def answer(self, place, analyze):
        """Return the answer for a program in its place. It is analyzed only once."""
        if place not in self.answers:
            if len(self.answers) >= MOST_PROGRAMS:
                raise UnreadableText
            self.answers[place] = analyze()
        return self.answers[place]

    def repeat(self, size):
        """Count the size of a text that is analyzed once more, e.g. for another folder. A limit keeps the time linear."""
        self.left -= size + 50
        if self.left < 0:
            raise UnreadableText


class Stdin:
    """The heredoc bodies that a command and its inner commands can read as a program."""

    def __init__(self, bodies=(), outer=()):
        self.bodies, self.done = dict.fromkeys([*bodies, *outer]), set()
        self.fresh = not outer  # nobody read these bodies before

    def programs(self, scan, script_arg, *place):
        """Return the bodies when the script path is or can be standard input, once for each place."""
        if place in self.done or not (script_arg == STDIN or UNSURE_RE.search(script_arg or "")):
            return []
        for body in map(readable, self.bodies):
            if not self.fresh:
                scan.repeat(len(body))
        self.fresh = False
        self.done.add(place)
        return list(self.bodies)
