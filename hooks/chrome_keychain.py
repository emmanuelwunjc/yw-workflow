#!/usr/bin/env python3
"""Find a headless Chrome start that can open the macOS keychain window.

A Chrome program that gets --headless and no --use-mock-keychain can ask for the
keychain, with a window on the screen. Playwright, Puppeteer, ChromeDriver,
chrome-launcher and agent-browser add the switch by themselves, so only a direct
program start, and a library option that removes the switch, are faults.

scan_text() reads the text of a script. command_faults() reads a shell command and
each script that it runs. Neither starts anything. Stdlib only.
"""
import os
import re
from pathlib import Path

import gh_shell_lib
import gh_shell_split
import hook_io

FLAG = "--use-mock-keychain"
MESSAGE = ("A headless Chrome start with no --use-mock-keychain can open a macOS keychain window. "
           "Add --use-mock-keychain. For a false match, put the comment "
           "`chrome-keychain: allow <reason>` on the line.")
OPT_OUT_MESSAGE = ("This option removes --use-mock-keychain from the browser library, so a macOS keychain "
                   "window can open. Keep the switch. For a false match, put the comment "
                   "`chrome-keychain: allow <reason>` on the line.")
SUFFIXES = frozenset(".py .sh .bash .zsh .command .js .mjs .cjs .ts .tsx .jsx .rb .go .yml .yaml".split())
NAMES = frozenset(("Makefile", "package.json"))
MAX_BYTES = 1_000_000

EXEMPT = re.compile(r"chrome-keychain: allow[ \t]+[^\s\"']")
COMMENT = re.compile(r"[ \t]*(?:#(?!!)|//|/\*|\*(?:[ \t/]|$))")
# A comment after code. The first group keeps a string that holds `#` or `//`.
TRAILING = re.compile(r"""('(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*")|(?<=[ \t;])(?:#|//[ \t](?!.*--headless)).*""")
HEADLESS = re.compile(r"--headless(?![\w/-])")
# The text names the browser program: a path, a program name, or a variable or helper that holds one.
MARKER = re.compile(
    r"Google(?:\\)? Chrome|Chromium\.app|google-chrome|chromium-browser|chrome-headless-shell|headless_shell"
    r"|\bCHROM(?:E|IUM)(?:_(?:BIN|PATH|EXE|BINARY))?\b|\bchrom(?:e|ium)(?:_path|_bin|_binary|_exe)?\(\)"
    r"|\bchrome_path\b|['\"`](?:chrome|chromium)['\"`]"
    # the bare name with a flag or a variable after it, and a path that ends in it
    r"|(?<![\w.=-])(?<!browser )(?<!install )(?:chrome|chromium)[ \t]+(?:--?[a-z]|[\"']?\$)"
    r"|/(?:chrome|chromium)(?![\w./-])"
    # the bare name at the start of a command, of a string or of a package.json script, and before a line break
    r"|(?m:(?:^|[;&|(]|\brun:)[ \t]*(?:chrome|chromium)[ \t])|\"[ \t]*:[ \t]*\"(?:chrome|chromium) "
    r"|['\"`](?:chrome|chromium)[ \t]|(?m:(?:chrome|chromium)[ \t]+\\$)")
LAUNCH_LIBRARY = re.compile(r"playwright|puppeteer|chrome-?launcher", re.I)
TOKEN = re.compile(r"""'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|`(?:\\.|[^`\\])*`|[()\[\]{}]|--headless(?![\w/-])""")
ADD_ARGUMENT = frozenset(("add_argument", "add_arguments", "addArguments"))
LAUNCH = frozenset(("launch", "launch_persistent_context", "launchPersistentContext"))
OPT_OUT_TRUE = re.compile(
    r"\bignore(?:_default_args|DefaultArgs|DefaultFlags|_default_flags)\b[\"']?[ \t]*[:=][ \t]*(?:true|True)\b")
OPT_OUT_LIST = re.compile(
    r"\b(?:ignore_default_args|ignoreDefaultArgs|excludeSwitches|exclude_switches)\b[\"']?\s*[:=,(]?\s*"
    r"\[[^\]]*mock-keychain")

PROGRAM = re.compile(r"(?:Google Chrome(?: for Testing| Canary| Beta| Dev)?|Chromium|chrome|chromium"
                     r"|chromium-browser|google-chrome(?:-stable|-beta)?|chrome-headless-shell|headless_shell)")
UNSET = re.compile(r"\$\{?CHROM(?:E|IUM)(?:_(?:BIN|PATH))?\}?")
VARIABLE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
# Words in front of a program that the shared reader leaves there.
LEADS = hook_io.SHELL_PREFIXES | {"xargs", "xvfb-run", "open", "setsid", "caffeinate", "stdbuf", "gtimeout", "arch"}
SHELLS = frozenset(("sh", "bash", "zsh", "dash"))
INTERPRETER = re.compile(r"python[\d.]*|node|bun|deno|ruby|tsx")


def code_file(name, text):
    """True for a file that the rule reads."""
    path = Path(name)
    return path.suffix.lower() in SUFFIXES or path.name in NAMES or (not path.suffix and text.startswith("#!"))


def _library_call(names, library):
    return any(name in ADD_ARGUMENT or (library and name in LAUNCH) for name in names)


def _direct_headless(code):
    """The places of each --headless that is not an argument of a library call."""
    library, stack = bool(LAUNCH_LIBRARY.search(code)), []
    for match in TOKEN.finditer(code):
        token = match[0]
        if token in "([{":
            before = re.search(r"(\w+)[ \t]*$", code[max(0, match.start() - 60):match.start()])
            stack.append(before[1] if token == "(" and before else "")
        elif token in ")]}":
            if stack:
                stack.pop()
        elif not _library_call(stack, library):
            found = HEADLESS.search(token)
            if found:
                yield match.start() + found.start()


def scan_text(text):
    """[(line number, message)] for the text of one script."""
    lines = text.split("\n")
    code = "\n".join("" if COMMENT.match(line) else TRAILING.sub(lambda m: m[1] or "", line) for line in lines)
    places = []
    if FLAG not in code:
        if MARKER.search(code):
            places += [(at, MESSAGE) for at in _direct_headless(code)]
        places += [(m.start(), OPT_OUT_MESSAGE) for m in OPT_OUT_TRUE.finditer(code)]
    for m in OPT_OUT_LIST.finditer(code):
        places.append((m.start(), OPT_OUT_MESSAGE))
    found = {}
    for at, message in places:
        number = code.count("\n", 0, at) + 1
        if not EXEMPT.search(lines[number - 1]):
            found.setdefault(number, message)
    return sorted(found.items())


def read_script(path):
    """The text of a script, or None: missing, not a file, too large or binary."""
    try:
        if not os.path.isfile(path) or os.path.getsize(path) > MAX_BYTES:
            return None
        data = Path(path).read_bytes()
    except (OSError, ValueError):
        return None
    return None if b"\0" in data else data.decode("utf-8", "replace")


class _Any(set):
    """The shared reader yields the commands of the programs in a set. This one holds each program."""

    def __contains__(self, program):
        return True


def _expand(word, env):
    return VARIABLE.sub(lambda m: env.get(m[1] or m[2], m[0]), word)


def _script_faults(path):
    text = read_script(path)
    if text is None or not code_file(path, text):
        return []
    return [f"{path}:{number}: {message}" for number, message in scan_text(text)]


def _code_faults(code, where):
    return [f"{where}, line {number}: {message}" for number, message in scan_text(code)]


def _takes_value(base, option):
    """True when the next word belongs to this option, so it is not the script."""
    if base in SHELLS:
        return bool(re.fullmatch(r"-[a-zA-Z]*[oO]", option))
    if base.startswith("python"):
        return option in ("-W", "-X")
    return option in ("-r", "--require", "--import", "--loader")


def _run_faults(program, args, env, cwd, stdin, depth):
    """The faults of one command whose program is known."""
    base = os.path.basename(program)
    if PROGRAM.fullmatch(base) or UNSET.fullmatch(program):
        words = " ".join(args)
        headless = base in ("chrome-headless-shell", "headless_shell") or HEADLESS.search(words)
        return [MESSAGE] if headless and FLAG not in words else []
    if base in LEADS:
        for i, word in enumerate(args):
            if PROGRAM.fullmatch(os.path.basename(word)) or UNSET.fullmatch(word) or os.path.basename(word) in SHELLS:
                return _run_faults(word, args[i + 1:], env, cwd, stdin, depth)
        return []
    if base in ("uv", "poetry") and args[:1] == ["run"] and len(args) > 1:
        rest = args[1:]
        if rest[0].endswith(".py"):
            return _script_faults(gh_shell_lib.join_cwd(cwd, rest[0]))
        return _run_faults(rest[0], rest[1:], env, cwd, stdin, depth)
    if base == "eval":
        return command_faults(" ".join(args), cwd, depth + 1)
    shell = base in SHELLS
    if base in ("source", "."):
        return _script_faults(gh_shell_lib.join_cwd(cwd, args[0])) if args else []
    if not shell and not INTERPRETER.fullmatch(base):
        return []
    skip = False
    for i, word in enumerate(args):
        if skip:
            skip = False
            continue
        inline = re.fullmatch(r"-[a-z]*c", word) if shell or base.startswith("python") else word in ("-e", "--eval")
        if inline and i + 1 < len(args):
            return command_faults(args[i + 1], cwd, depth + 1) if shell else _code_faults(args[i + 1], base)
        if word == "-m":
            return []
        if word == "-":
            break
        skip = _takes_value(base, word)
        if not word.startswith("-"):
            return _script_faults(gh_shell_lib.join_cwd(cwd, word))
    if stdin is None:
        return []
    return command_faults(stdin, cwd, depth + 1) if shell else _code_faults(stdin, base)


def command_faults(command, cwd, depth=0):
    """The faults of a shell command and of the scripts that it runs."""
    if not command or depth > 3:
        return []
    command = "\n".join(line for line in command.split("\n") if not EXEMPT.search(line))
    found = []
    for items, heredocs in gh_shell_split.split_commands(command):
        words = [word for tokens, *_ in items if isinstance(tokens, list) for word in tokens]
        for name, args, env, where, _, stdin in gh_shell_lib._walk(items, heredocs, {}, str(cwd), _Any()):
            args = [part for word in args for part in (_expand(word, env).split() if word.startswith("$") else [word])]
            path = next((w for w in words if "/" in w and os.path.basename(w) == name), None)
            program = _expand(name, env) if name.startswith("$") else name
            found += _run_faults(program, args, env, where, stdin, depth)
            # A script that is the program itself, e.g. ./run.sh.
            if path and not PROGRAM.fullmatch(name):
                found += _script_faults(gh_shell_lib.join_cwd(where, _expand(path, env)))
    return list(dict.fromkeys(found))
