#!/usr/bin/env python3
"""Home folder paths in GitHub write commands, and the deny text of
hooks/pii-env-guard.py.

A path such as /Users/<name>/ shows the user name of a person. The guard calls
this module for two kinds of text of a `gh` write: the command, and each file
the command sends. A path that is only a file or folder argument of the command
(--body-file, cd, -F field=@path, a redirect) is not text to send.

A posting script can ask the guard about its body file before it sends. Give
the hook a Bash event with the command `gh issue comment 1 --body-file <path>`.
"""
import json
import os
import re
import shlex
from collections import Counter

from pii_shell import _shell_lines_without_heredocs, _split_pipelines
from pii_words import _skip_options, _strip_prefixes, _words_of

CATEGORY = "home_path"
# User names that stand for no person.
PLACEHOLDERS = ("<name>", "$USER", "you", "user", "runner", "example")

CATEGORY_LABELS = {
    "email_address": "real email address",
    "gcp_billing_id": "GCP billing account ID",
    "gcp_service_account": "concrete GCP service account address",
    "private_key_or_token": "private key header or API token",
    "hardcoded_env_assignment": "hardcoded sensitive environment variable assignment",
    "env_file_commit": "staging or committing a local .env file",
    CATEGORY: "home folder path with a user name",
}
ENV_ADVICE = (
    " Put real values in a gitignored .env or .env.local file, read them from "
    "environment variables at runtime, and keep only placeholder values in .env.example."
)
HOME_ADVICE = " In text for GitHub, write ~ in place of the home folder."
QUOTED_ADVICE = (
    " A gh write in this command can be text inside quotes. The guard cannot tell such"
    " text from a command that runs. Write each path in this command relative to the"
    " working folder."
)

# /Users/<name>/ and /home/<name>/ (also behind a drive such as /c or /mnt/c),
# C:\Users\<name>\ and C:/Users/<name>/. Only a Windows form has a name with a space.
HOME_RE = re.compile(
    r"(?:(?<![\w.~>)\]}-])(?:(?:/mnt)?/[A-Za-z])?/(?:Users|home)/"
    r"""(?P<unix>[^\\/\s"'`*?|:]+)/"""
    r"|(?<!\w)[A-Za-z]:[\\/]+(?i:Users)[\\/]+"
    r"""(?P<windows>[^\\/\r\n\t"'`*?|:]+)[\\/])"""
)

GH_OPTS_WITH_VALUE = {"-R", "--repo"}
GH_GROUPS = {"pr", "issue", "release", "gist"}
GH_WRITES = {"create", "edit", "comment", "review", "merge", "close", "reopen"}
API_BODY_FLAGS = ("-f", "-F", "--field", "--raw-field", "--input")
FILE_FLAGS = ("--body-file", "--notes-file", "--input", "-F", "--field")
FOLDER_COMMANDS = {"cd", "pushd"}
BEFORE_COMMAND = {"{", "!", "then", "do", "else", "builtin", "command", "time"}
PUNCTUATION = "();<>|&\n"
CAT_PATH = re.compile(r"""\$\(\s*(?:cat\s+(?:--\s+)?|<\s*)(?:"([^"]+)"|'([^']+)'|([^\s)]+))""")


def names(text, allow_regexes=()):
    """The user names of the home folder paths in `text`."""
    found = []
    for m in HOME_RE.finditer(text):
        name = m.group("unix") or m.group("windows")
        if name in PLACEHOLDERS or not any(c.isalnum() for c in name):
            continue
        if not any(p.search(m.group(0)) for p in allow_regexes):
            found.append(name)
    return found


def text_hits(text, allow_regexes=()):
    """(category, matched) pairs for a text that goes to GitHub."""
    return [(CATEGORY, name) for name in names(text, allow_regexes)]


def is_gh_write(words):
    """True when the words of one command part send text with `gh`."""
    words = _strip_prefixes(words)
    if not words or os.path.basename(words[0]) != "gh":
        return False
    i = _skip_options(words, 1, GH_OPTS_WITH_VALUE)
    if i >= len(words):
        return False
    if words[i] == "api":
        return any(w.startswith(API_BODY_FLAGS) for w in words[i + 1:])
    if words[i] not in GH_GROUPS:
        return False
    j = _skip_options(words, i + 1, GH_OPTS_WITH_VALUE)
    return j < len(words) and words[j] in GH_WRITES


def runs_gh_write(parts):
    """True when a part is a `gh` write. `parts` come from the splitter that reads quotes."""
    return any(is_gh_write([w.strip("()") for w in _words_of(p.strip().lstrip("("))])
               for p in parts)


def home_advice(payload):
    """The advice for a home folder path refusal. An error here never stops the refusal."""
    try:
        shell = payload.get("tool_name") == "Bash"
        command = payload["tool_input"].get("command") if shell else None
        if not command:  # QUOTED_ADVICE speaks about a command
            return HOME_ADVICE
        shell_text = _shell_lines_without_heredocs(str(command))[0]
        parts = _split_pipelines(shell_text, split_commands=True)
        return HOME_ADVICE if runs_gh_write(parts) else QUOTED_ADVICE
    except Exception:
        return HOME_ADVICE


def _tokens(shell_text):
    lexer = shlex.shlex(shell_text, posix=True, punctuation_chars=PUNCTUATION)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:  # an open quote: no word counts as an argument
        return []


def _is_operator(token):
    return bool(token) and not token.strip(PUNCTUATION)


def _path_arguments(shell_text):
    """The words of `shell_text` that name a file or folder, and are not sent."""
    tokens = _tokens(shell_text)
    found = []
    for i, token in enumerate(tokens):
        before = tokens[i - 1] if i else ""
        after = tokens[i + 1] if i + 1 < len(tokens) else ""
        at_start = not before or _is_operator(before) or before in BEFORE_COMMAND
        if _is_operator(token):
            # `<<` and `<<<` give text, not a file.
            if ("<" in token or ">" in token) and "<<" not in token:
                found.append(after)
        elif token in FOLDER_COMMANDS and at_start:
            found.append(next((w for w in tokens[i + 1:i + 4] if not w.startswith("-")), ""))
        elif token == "-C" and i and os.path.basename(before) == "git":
            found.append(after)
        elif token == "cat" and before.endswith("(") and i > 1 and tokens[i - 2].endswith("$"):
            found.append(after)
        else:
            found.extend(_flag_paths(token, after))
        found.extend(next(g for g in m.groups() if g) for m in CAT_PATH.finditer(token))
    return found


def _flag_paths(token, after):
    """The path that a file flag holds, in `token` or in the word after it."""
    for flag in FILE_FLAGS:
        if token == flag:
            value = after
        elif token.startswith(flag + "=") or (flag == "-F" and token.startswith(flag)):
            value = token[len(flag):].removeprefix("=")
        else:
            continue
        if "=@" in value:
            return [value.split("=@", 1)[1]]
        # `key=value` is a field: its value is sent.
        return [] if "=" in value else [value]
    return []


def command_hits(command, shell_text, allow_regexes=()):
    """Hits in the command of a `gh` write, without its path arguments.

    `shell_text` is `command` without its heredoc bodies. Each path argument
    takes away one occurrence, so the same path in the text still counts.
    """
    sent = Counter(names(command, allow_regexes))
    for word in _path_arguments(shell_text):
        sent -= Counter(names(word, allow_regexes))
    return [(CATEGORY, name) for name in sent.elements()]


def deny(categories, citation="", payload=None):
    """Print the PreToolUse deny. It names the categories and no matched value.

    `payload` selects the home path advice. The refusal does not depend on the selection.
    """
    labels = list(dict.fromkeys(CATEGORY_LABELS.get(c, c) for c in categories))
    reason = "Blocked by pii-env-guard: matched categories: " + ", ".join(labels) + "."
    if set(categories) - {CATEGORY}:
        reason += ENV_ADVICE
    if CATEGORY in categories:
        reason += home_advice(payload)
    if citation:
        reason += " " + citation
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }))
