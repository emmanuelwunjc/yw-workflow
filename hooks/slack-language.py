#!/usr/bin/env python3
"""Block an `orca slack post` whose text is in a disallowed script.

A bot that posts to Slack must write in the allowed languages. Before this hook
that held only through a wrapper the bot had to remember to use. This hook
reads the Bash command instead, so every bot on a machine with the plugin is
covered.

Reads:
  - Every argument after `orca slack post` in command position (the place,
    `--text`, a bare text).
  - The file `--text-file <path>` names, relative to the command's cwd after
    any preceding `cd`, `pushd`, or `popd`, up to 40,000 characters.
  - `--text-file -`, `/dev/stdin`, and `/dev/fd/0` read stdin, which a hook
    cannot see, so they are blocked.

Misses:
  - The final message of a Slack-woken turn, which Orca sends without a tool
    call. `~/.claude/hooks/orca-final-language.py` covers it, on the owner's
    machine only.
  - Text the shell makes at run time: `$VAR`, `$(cat file)`, `sh -c`, a file
    written earlier in the same command.
  - `orca bot reply` and every other route to Slack.

Limits:
  - A missing or unreadable text file passes, because `orca` itself fails on it.
  - File reads stop at 40,000 characters (Slack's post limit), so disallowed
    text past that offset is not read.
  - A preceding `cd` to a shell variable or `cd -` makes relative `--text-file`
    paths unknown, so they are skipped.
  - A channel or person name in a disallowed script is blocked too.
  - A user config that cannot load leaves the rule at its default, which is off.
    A broken repo config is ignored so a user-enabled rule stays on.
    A bad `disallowed` value (empty, non-dict, or inverted/empty range) keeps
    the switch and uses the default ranges.

Settings in `.handrail.toml`: `[rules] slack_language = true` turns it on.
`[slack_language] disallowed` maps a script name to [first, last] code point
ranges. Self-test: slack-language-selftest.py.
"""
import json
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_io  # noqa: E402
try:
    import handrail_config
except Exception:  # without the config the rule stays at its default, off
    handrail_config = None

PUNCT = set(";&|()<>\n")
REDIR_OP = re.compile(r"^([;&|()\n]*?)(&>>?|<<|<|>)(?!\()")
TEXT_FILE = "--text-file"
STDIN_PATHS = frozenset({"-", "/dev/stdin", "/dev/fd/0"})
MAX_FILE_CHARS = 40000
SHELLS = frozenset(("bash", "sh", "zsh"))
KEYWORDS = frozenset(("!", "{", "if", "then", "elif", "else", "while", "until", "do"))
WRAPPERS = frozenset(("env", "timeout", "time", "nohup", "command", "exec", "xargs", "sudo", "nice", "caffeinate"))
ASSIGNMENT = re.compile(r"^\w+\+?=")
_TAG_RE = re.compile(r"\s*(?:'([^'\n]+)'|\"([^\"]+)\"|\\([^\s;<>|&]+)|([^\s'\"\\;<>|&]+))")


def _command_positions(segment):
    """Indexes of a simple command that can name its program."""
    for i, word in enumerate(segment):
        if word in KEYWORDS or ASSIGNMENT.match(word):
            continue
        return range(i, len(segment)) if Path(word).name in WRAPPERS else range(i, i + 1)
    return range(0)


def _reads_shell(before, after):
    """True when the heredoc feeds a shell (e.g. `sh <<EOF` or `cat <<EOF | sh`)."""
    last_cmd = re.split(r"[;|&(]", before)[-1]
    last_cmd = re.sub(r"\d*>>?\s*\S+", " ", last_cmd)
    words = last_cmd.split()
    if any(Path(words[i]).name in SHELLS for i in _command_positions(words)):
        return True
    return bool(re.search(r"\|\s*(?:\S*/)?(?:ba|z)?sh\b", after))


def _scan_line_heredocs(line, quote):
    """Return (heredocs_to_strip, end_quote) for one line."""
    strip, i, n = [], 0, len(line)
    while i < n:
        ch = line[i]
        if quote:
            if ch == "\\" and quote == '"':
                i += 1
            elif ch == quote:
                quote = None
        elif ch == "\\":
            i += 1
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t;&|()"):
            break
        elif line.startswith("<<", i):
            if line.startswith("<<<", i):
                i += 2
            else:
                tabs = i + 2 < n and line[i + 2] == "-"
                m = _TAG_RE.match(line, i + (3 if tabs else 2))
                if m:
                    tag = m.group(1) or m.group(2) or m.group(3) or m.group(4)
                    if not _reads_shell(line[:i], line[m.end():]):
                        strip.append((tag, tabs))
                    i = m.end() - 1
        i += 1
    return strip, quote


def _strip_heredocs(command):
    """Drop bodies of non-shell heredocs so prose inside them is not parsed."""
    lines, out, quote, i = command.splitlines(keepends=True), [], None, 0
    while i < len(lines):
        out.append(lines[i])
        strip, quote = _scan_line_heredocs(lines[i].rstrip("\r\n"), quote)
        i += 1
        for tag, tabs in strip:
            while i < len(lines):
                body = lines[i].rstrip("\r\n")
                i += 1
                if (body.lstrip("\t") if tabs else body) == tag:
                    break
    return "".join(out)


def _cd_target(args, cwd):
    """Updated cwd after a `cd` or `pushd` segment, or None if unknown."""
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "-":
        if args[i] == "--":
            i += 1
            break
        i += 1
    if i >= len(args):
        return Path.home()
    target = args[i]
    if target == "-" or "$" in target or "`" in target:
        return None
    if target == "~" or target.startswith("~/"):
        return Path(target).expanduser()
    if cwd is None:
        return Path(target) if Path(target).is_absolute() else None
    return Path(cwd) / target


def post_calls(command, initial_cwd="."):
    """Yield (cmd_cwd, args) for each `orca slack post` in command position."""
    cleaned = _strip_heredocs(command).replace("\\\n", " ")
    lexer = shlex.shlex(cleaned, posix=True, punctuation_chars="".join(PUNCT))
    lexer.whitespace, lexer.whitespace_split, lexer.commenters = " \t\r", True, ""
    try:
        tokens = list(lexer)
    except ValueError:  # unbalanced quotes: the shell refuses it anyway
        return
    cwd = Path(initial_cwd) if initial_cwd is not None else None
    dir_stack, subshell_stack, seg, skip_target = [], [], [], False
    for token in tokens + [";"]:
        if not (token and set(token) <= PUNCT):
            if not skip_target:
                seg.append(token)
            skip_target = False
            continue
        skip_target = False
        redir = REDIR_OP.match(token)
        if redir:
            token, skip_target = redir.group(1), True
            if not token:
                if seg and seg[-1].isdigit() and seg[-2:-1] not in ([TEXT_FILE], ["cd"], ["pushd"]):
                    seg.pop()  # drop fd prefix such as 2 in 2>/dev/null
                continue
        if seg:
            positions = list(_command_positions(seg))
            if positions:
                head, rest = Path(seg[positions[0]]).name, seg[positions[0] + 1:]
                if head in ("cd", "pushd"):
                    if head == "pushd":
                        dir_stack.append(cwd)
                    cwd = _cd_target(rest, cwd)
                elif head == "popd":
                    cwd = dir_stack.pop() if dir_stack else None
            for i in positions:
                if Path(seg[i]).name == "orca" and seg[i + 1:i + 3] == ["slack", "post"]:
                    yield cwd, seg[i + 3:]
            seg = []
        for ch in token:
            if ch == ")" and subshell_stack:
                cwd, dir_stack = subshell_stack.pop()
            elif ch == "(":
                subshell_stack.append((cwd, list(dir_stack)))


def text_files(args):
    """The paths `--text-file` names, in either spelling."""
    for i, arg in enumerate(args):
        if arg == TEXT_FILE and i + 1 < len(args):
            yield args[i + 1]
        elif arg.startswith(TEXT_FILE + "="):
            yield arg[len(TEXT_FILE) + 1:]


def first_hit(text, disallowed):
    """(script name, code point) for the first disallowed character, or None.

    The name comes from a config a repo may set, and it lands in the block
    message the model reads, so it goes through safe_path like a path does.
    """
    for ch in text:
        point = ord(ch)
        for name, ranges in disallowed.items():
            if any(lo <= point <= hi for lo, hi in ranges):
                return handrail_config.safe_path(name, limit=40), point
    return None


def problems(command, cwd, disallowed):
    found = []
    for cmd_cwd, args in post_calls(command, cwd):
        hit = first_hit(" ".join(args), disallowed)
        if hit:
            found.append("an argument holds %s text (U+%04X)" % hit)
        for name in text_files(args):
            if name in STDIN_PATHS:
                found.append("`--text-file %s` reads stdin, which this check cannot see: "
                             "write the text to a file and pass its path" % name)
                continue
            if cmd_cwd is None and not Path(name).is_absolute():
                continue
            target = Path(name) if cmd_cwd is None else cmd_cwd / name
            try:
                with open(target, encoding="utf-8", errors="replace") as fh:
                    text = fh.read(MAX_FILE_CHARS)
            except OSError:
                continue  # orca reports a missing file itself
            hit = first_hit(text, disallowed)
            if hit:
                found.append("`%s` holds %s text (U+%04X)" % ((handrail_config.safe_path(name),) + hit))
    return found


def valid(disallowed):
    """True when the value is a non-empty map of non-empty [first, last] ranges."""
    def is_int(x):
        return isinstance(x, int) and not isinstance(x, bool)
    return isinstance(disallowed, dict) and bool(disallowed) and all(
        isinstance(ranges, list) and bool(ranges) and all(
            isinstance(pair, list) and len(pair) == 2
            and all(is_int(x) for x in pair) and 0 <= pair[0] <= pair[1] <= 0x10FFFF
            for pair in ranges)
        for ranges in disallowed.values())


def settings(cwd):
    """(on, disallowed) from config. A bad `disallowed` keeps the switch."""
    if handrail_config is None:
        return False, {}
    default = handrail_config.VALUE_DEFAULTS["slack_language"]["disallowed"]
    try:
        config = handrail_config.load(cwd)
    except Exception as exc:
        sys.stderr.write("handrail: config unreadable (%s), slack_language "
                         "stays off\n" % handrail_config.safe_error(exc))
        return False, default
    disallowed = config.value("slack_language", "disallowed")
    if not valid(disallowed):
        sys.stderr.write("handrail: [slack_language] disallowed must be a non-empty "
                         "map of non-empty [first, last] integer ranges, using the default\n")
        disallowed = default
    return config.enabled("slack_language"), disallowed


def main():
    try:
        payload = json.loads(hook_io.read_input())
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)
    if payload.get("tool_name") != "Bash":
        sys.exit(0)
    command = payload.get("tool_input", {}).get("command", "")
    if "slack" not in command or "post" not in command:
        sys.exit(0)  # the config costs a git call, so skip it when it cannot matter
    cwd = payload.get("cwd") or "."
    on, disallowed = settings(cwd)
    if not on:
        sys.exit(0)
    found = problems(command, cwd, disallowed)
    if found:
        print("Blocked: this Slack post holds text in a script the "
              "config disallows. Rewrite it without that script.\n- " + "\n- ".join(found), file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
