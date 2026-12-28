#!/usr/bin/env python3
"""Find the program that a shell or Python runs, for bot_delegation_shell.py (stdlib, 3.9+).

It is a script or an inline program in the options, or the body of a heredoc. The marks that
bot_delegation_output.py puts in place of inner commands are here too.
"""
import functools
import itertools
import os
import re

from bot_delegation_allowlist import classify_read_cmd, is_allowlisted_script
from bot_delegation_forms import SUBSTITUTION
from bot_delegation_quote import UnreadableText
from bot_delegation_wrappers import ASSIGN_RE, KEYWORDS, skip_wrappers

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
OPEN_NAME, CLOSE_NAME = "\ue100", "\ue101"  # around the name of an inner command
# The kind of an inner command. q: in quotes, w: it gives words, f: it is a file, as in `<(...)`.
NAME_RE = re.compile(f"{OPEN_NAME}(\\d+)([qwf]){CLOSE_NAME}")
PLACE_RE = re.compile(f"{OPEN_NAME}(\\d+)(h){CLOSE_NAME}")  # where a heredoc starts
# A script path with one of these can be /dev/stdin, e.g. `python3 /dev/$(echo stdin) <<E` or `/dev/std*`.
# So can a name such as `stdin` or `3` after `cd /dev/fd`.
# The lexer puts the first two names in place of an inner command.
UNSURE_RE = re.compile(r"__SUBST__|__PROCSUB__|[$*?\[{]|(?:^|/)(?:stdin|\d+)$")
INPUT_RE = re.compile(r"__PROCSUB__|(?:^|/)(?:stdin|\d+)$")  # the same without the paths that are only unknown
DEFAULT_RE = re.compile(r"\$\{\w*:?[-=+]([^{}]*)\}")  # `${x:-text}` and `${x:+text}` can be the text
# An expansion with no other one in it. It gives nothing, or its text, e.g. in `${x:-text}`, `${x/part/text}` or `$12`.
EXPANSION_RE = re.compile(
    r"\$\{(?:[\w*@!#?$\[\]()\0]*|-)(?::?[-=+]|//?[^{}/]*/)([^{}]*)\}|\$\{[^{}]*\}|\$\d(\d*)"
    rf"|\$[=~^]*(?:[A-Za-z_]\w*|[*@!-])(?:\[[^\[\]{{}}]*\])?|{SUBSTITUTION}"
)
CHOICE_RE = re.compile(r"\$\d\d|\$\{[^{}]*?[-=+/]")  # each expansion with a text
ZSH_FLAGS_RE = re.compile(r"\$\{\([^(){}\n]*\)")  # `${(f)x}`. The tokenizer splits a word at a parenthesis.
HAD_FLAGS = "${["  # so it becomes `${[x}`
MOST_CHOICES = 4  # side by side, that are tried in each mix
MOST_NESTED = 20  # expansions in one another
PIPES = frozenset({"|", "|&"})
ZSH_PREFIXES = frozenset({"noglob", "nocorrect", "coproc", "-", "repeat"})  # words of zsh before a command
PRINT_COMMANDS = ZSH_PREFIXES | {"print"}
PRINT_RE = re.compile(r"\bprint\b")
START, END = r"(?<![^\s;&|()])", r"(?=[\s;&|()]|$)"  # of a word
PLAIN = START + r"(?<!\\\s)"  # the same, but `\ ` is a part of the word before it
# The only redirections that surely work and do not change where output 1 goes. `2>&-` can make the next one fail.
SAFE_OUTPUT_RE = re.compile(
    rf"{PLAIN}(?:2>(?:&1|[>|]?[ \t]*/dev/(?:null|stdout))|1?>(?:&1|[ \t]*/dev/(?:stdout|fd/1))){END}"
)
OTHER_RE = re.compile(rf"{START}(?:[02-9]|\d{{2,}}|\{{[^\s{{}}]+\}})(?=>)")  # an output that is not output 1
FILE = "__PROCSUB__"  # the word for `<(...)` that the other modules know
READS = "\1"  # before a path after `<`
CAN_FAIL = "/dev/stdout"  # the target that plain_redirections() adds
INPUT_AGAIN_RE = re.compile(rf"(?:{PLAIN}\d+)?<&[ \t]*([^\s;&|()<>-][^\s;&|()<>]*?)-?{END}")  # `<&0`, `<&${x:-0}`
# A path that can be an input when it comes after `cat` or `<`, e.g. `stdin` after `cd /dev`, `/dev/std*` or `{a,-}`.
INPUT_PATH_RE = re.compile(r"-|\d+|(?:.*/)?stdin|/dev/fd/\d+|/proc/\w+/fd/\d+|/(?:dev|proc)/.*[*?\[{].*"
                           r"|.*[{,]-[,}].*|[^{]*\{.*(?:dev/|stdin).*", re.S)
OTHER_INPUT_RE = re.compile(r"/dev/fd/\d+|/proc/\w+/fd/\d+")
CAT_RE = re.compile(r"(?:^|[\s;&|(/{])cat(?=[\s;&|)<]|$)")
INPUT_NUMBER_RE = re.compile(rf"{PLAIN}0(?=<(?![<(&>]))")  # `0<file`


def distinct(items):
    """Return the items with no doubles, in order."""
    return list(dict.fromkeys(items))


def readable(text):
    """Return the text of a program, or of the options before it. The guard refuses one that it cannot read."""
    if UNREADABLE in text:
        raise UnreadableText
    return text


def base_name(word):
    """Same as os.path.basename(), but faster. This runs for each word."""
    return word.rpartition("/")[2]


def fill(words, texts):
    """Put the texts in place of the names. Outside quotes, the shell splits a text into words. A file keeps its name."""
    result = []
    for word in words:
        parts, whole = NAME_RE.split(word), bool(ASSIGN_RE.match(word))  # [text, number, kind, text, number, ...]
        found = [parts[0]]
        for number, kind, after in zip(parts[1::3], parts[2::3], parts[3::3]):
            text = f"{OPEN_NAME}{number}f{CLOSE_NAME}" if kind == "f" else next(texts)
            if kind == "w" and not whole:
                first, *more = re.split(r"[ \t\n]+", text)
                found[-1] += first
                found += more
            else:
                found[-1] += text
            found[-1] += after
        result += [part for part in found if part] if "w" in parts[2::3] else ["".join(found)]
    return result


def command_words(words):
    """Return (the words of the command behind assignments and wrappers, the words before it)."""
    first = words[0] if words else ""
    if first not in KEYWORDS and base_name(first) not in KEYWORDS and not ASSIGN_RE.match(first):  # most commands
        return words, []
    command = skip_wrappers(words, "", lambda path, folder: None)[0]
    return command, words[:max(len(words) - len(command), 0)]


def _choices(text):
    """Return each way to choose which expansions act as if the variable is not set. None: each one gives its text."""
    count = min(len(CHOICE_RE.findall(text)), MOST_CHOICES)
    return [(None,), *itertools.product((True, False), repeat=count)]


def _expanded(words, choice):
    """Return the words with their expansions done, with a zero byte between them. choice: from _choices()."""
    text, choice = "\0".join(words), itertools.cycle(choice or (True,))
    if next(choice) is None:
        text = re.sub(r"\$\w+", "", text)

    def value(found):
        text = found[1] or found[2] or ""
        is_unset = next(choice) if text else None
        is_default = found.string[found.start(found.lastindex or 0) - 1] in "-="  # `${x:-text}` gives it for no value
        return text if is_unset in (None, is_default) else ""

    for _ in range(MOST_NESTED):
        text, count = EXPANSION_RE.subn(value, text)
        if not count:
            return text
    raise UnreadableText


def expansion_forms(words):
    """Return the words, and the words with their expansions done in each way. A name of an inner command gives nothing."""
    plain = [NAME_RE.sub(lambda name: FILE if name[2] == "f" else "", word or "''") for word in words]
    texts = distinct(_expanded(plain, choice) for choice in _choices(" ".join(plain)))
    return [words, *([word for word in text.split("\0") if word] for text in texts)]


def _without_unset(words):
    """Return the words with the expansions in the name of the command done, e.g. `touch a` for `$x to${y}uch a`."""
    at = len(list(itertools.takewhile(lambda word: word in KEYWORDS or ASSIGN_RE.match(word), words)))
    forms = []
    for text in distinct(_expanded(words[at:], choice) for choice in _choices(" ".join(words[at:]))):
        n, name = next(((n, name) for n, name in enumerate(text.split("\0"), at) if name), (at, ""))
        if name and name != words[at]:
            forms.append([*words[:at], name, *words[n + 1:]])
    return forms


def _without_prefix(words):
    """Return the words with no words of zsh before the command, e.g. `bash` for `repeat 2 noglob bash`."""
    kept, rest = [], iter(words)
    for word in rest:
        if word in KEYWORDS or ASSIGN_RE.match(word):
            kept.append(word)
        elif word not in ZSH_PREFIXES:
            return [*kept, word, *rest]
        elif word == "repeat":
            next(rest, None)
    return kept


def with_unset(ways):
    """Return the lists of words of a command, and the lists for an expansion that gives nothing or its default text.

    A command after a word such as `repeat 2` is in the lists too.
    """
    ways = ways + [_without_prefix(way) for way in ways if not ZSH_PREFIXES.isdisjoint(way)]
    if not any("$" in word or SUBSTITUTION in word for way in ways for word in way):
        return ways
    # An unknown part of a word can be empty, e.g. `to$(false)uch`.
    ways = ways + [[word.replace(SUBSTITUTION, "") or word for word in way] for way in ways if SUBSTITUTION in " ".join(way)]
    ways += [[DEFAULT_RE.sub(r"\1", word) for word in way] for way in ways if DEFAULT_RE.search(" ".join(way))]
    return ways + [form for way in ways for form in _without_unset(way)]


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


def _commands_in(args):
    """Return the command of a list of words, and each one behind `{` or `]]`, e.g. in `if [[ a ]] { cat; }` of zsh."""
    parts = itertools.groupby(args, ("{", "]]").__contains__)
    return [command_words(list(part))[0] for is_mark, part in parts if not is_mark]


def _is_input(path):
    """True when a path can be an input of the command, such as `-`, `/dev/stdin` or `/dev/fd/3`."""
    return bool(INPUT_PATH_RE.fullmatch(os.path.normpath(re.sub("/+", "/", path))))


def copies_input(segments):
    """True when a command, in the form of split_segments(), can have a `cat` that prints the input of the whole command."""
    return any(_copies_input(args, in_r, separator in PIPES) for args, _, in_r, separator in segments)


def _copies_input(args, in_r, piped):
    """Same for one simple command. piped: a pipe is its input, so only another input counts, e.g. `cat <&3`."""
    for form in expansion_forms([*args, *(READS + path for path in in_r)]):
        paths = [word[1:] for word in form if word[:1] == READS]
        words = _without_prefix([word for word in form if word[:1] != READS])
        for name, *rest in filter(None, _commands_in(words)):
            if base_name(name) in SHELL_NAMES or name == "eval":  # `eval cat`
                if not piped and CAT_RE.search(" ".join(rest)):
                    return True
            elif base_name(name) == "cat":
                if any(OTHER_INPUT_RE.search(path) and not is_stdin(path) for path in rest + paths):
                    return True
                prints_input = any(map(_is_input, rest)) or all(word[:1] == "-" for word in rest)
                goes_in = not (paths and all(paths)) or any(map(_is_input, paths)) or any(map(str.isdigit, rest))  # `cat 3<file`
                if prints_input and goes_in and not piped:
                    return True
    return False


def has_print(words, split):
    """True when a simple command in the words is `print` of zsh, or a shell program with that word."""
    if "print" not in " ".join(words):
        return False
    for args, *_ in split(words):
        names = {base_name(command[0]) for command in _commands_in(args) if command}
        if "print" in args and PRINT_COMMANDS.intersection(names):
            return True
        if (SHELL_NAMES | {"eval"}).intersection(names) and PRINT_RE.search(" ".join(args)):
            return True
    return False


def plain_redirections(text):
    """Return a command with no redirections that change nothing. Each other one of an output such as 2 can fail.

    split_segments() drops the number, so such a command gets one more target. Then its text is not known.
    `<&0` becomes `</dev/fd/0`, because split_segments() does not know it.
    """
    text = ZSH_FLAGS_RE.sub(HAD_FLAGS, text)
    if ">" in text:
        text = OTHER_RE.sub(f" >{CAN_FAIL} ", SAFE_OUTPUT_RE.sub(" ", text))
    return INPUT_NUMBER_RE.sub(" ", INPUT_AGAIN_RE.sub(r" </dev/fd/\1 ", text)) if "<" in text else text


def is_stdin(path):
    """True when a path is standard input."""
    return os.path.normpath(re.sub("/+", "/", path)) in STDIN_PATHS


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
