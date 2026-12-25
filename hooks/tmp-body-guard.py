#!/usr/bin/env python3
"""Block a gh or git body file at a fixed, shared temp path.

Every session on a machine shares /tmp. A second session can write /tmp/pr.md
before the first one posts it, and the first one then publishes the wrong text.

Blocks `gh pr create|edit|comment|review`, `gh issue create|edit|comment` and
`git commit` when the file after --body-file, -F or --file sits directly under
/tmp, /private/tmp or $TMPDIR and its name has no random part.

A random part is a run of 6 or more letters and digits (between `.`, `-`, `_`)
that is not a plain word or number, e.g. `Ab3dE9`. Allows such a name, a path
that still holds an unknown `$` variable or substitution, any path under
/private/tmp/claude-*/, a path outside the temp dirs, and inline text.

Misses:
  - A command or a body file path that a script, an alias, `sh -c`, a shell
    heredoc (`bash <<EOF`) or `python3 -c` builds. Only the command text is read.
  - A fixed file in a folder below a temp dir (`/tmp/work/pr.md`).
  - A fixed name that looks random (`PrBody.md`, `v2final.md`).
  - A name with an unknown variable (`/tmp/$USER.md`), or a variable that an
    earlier Bash call set.
  - `gh api`, `gh release`, `git tag -F` and `--body "$(cat /tmp/pr.md)"`.
  - The short flags that gh bundles (`-dF path`).

A mktemp name with letters of one case only is blocked (rare): run mktemp again.

Off switch: `[rules] tmp_body_path = false` in `~/.handrail.toml`.
"""
import importlib.util
import json
import os
import posixpath
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_io  # noqa: E402
try:
    import handrail_config
except Exception:  # a missing or broken config must not disarm the guard
    handrail_config = None

GH_VERBS = {"pr": {"create", "edit", "comment", "review"},
            "issue": {"create", "edit", "comment"}}
GH_FLAG = re.compile(r"(?:--body-file(?:=|$)|-F=?)(.*)$")
GIT_FLAG = re.compile(r"(?:--file(?:=|$)|-[aenqsv]*F=?)(.*)$")
VARIABLE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
TMPDIR_PREFIX = re.compile(r"^\$(?:TMPDIR\b|\{TMPDIR(?::-[^}]*)?\})")
SCRATCH = re.compile(r"^(?:/private)?/tmp/claude-[^/]*/")
PLAIN = re.compile(r"(?:[A-Z]?[a-z]*|[A-Z]*)\d*")  # word, Word, WORD, 642
HEREDOC_BODY = re.compile(
    r"((?<!<)<<(?!<)-?\s*[\\'\"]?(\w+)[^\n]*\n).*?^\s*\2\s*$", re.M | re.S)


def _shell():
    """no-ai-attribution.py owns the reading of shell words and assignments."""
    spec = importlib.util.spec_from_file_location(
        "no_ai_attribution", Path(__file__).with_name("no-ai-attribution.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, module._review_hook()


def _temp_dirs():
    dirs = {"/tmp", "/private/tmp"}
    raw = os.environ.get("TMPDIR") or ""
    owns = [os.path.normpath(raw or "/tmp")]
    if raw.startswith("/"):  # also in the form that _resolve keeps
        owns.append(posixpath.normpath(raw))
    for own in owns:
        if own not in ("/", "."):
            plain = own[len("/private"):] if own.startswith("/private/") else own
            dirs |= {plain, "/private" + plain}
    return dirs


def _resolve(word, shell_vars, cwd):
    """The absolute path of `word`, or None when the text does not settle it."""
    word = VARIABLE.sub(
        lambda m: shell_vars.get(m.group(1) or m.group(2), m.group(0)), word)
    word = TMPDIR_PREFIX.sub("/tmp/", word)  # any temp dir stands for $TMPDIR
    if not word or "$" in word or "`" in word:
        return None
    word = os.path.expanduser(word)
    if os.path.sep == "\\":  # both slashes separate with these rules
        word = word.replace("\\", "/")
    # One reading of a path with every set of path rules and Python version.
    if not word.startswith("/") and not os.path.isabs(word):
        if cwd is None:
            return None
        word = (posixpath if cwd.startswith("/") else os.path).join(cwd, word)
    return (posixpath if word.startswith("/") else os.path).normpath(word)


def _shared(path):
    if SCRATCH.match(path) or os.path.dirname(path) not in _temp_dirs():
        return False
    return not any(len(part) >= 6 and part.isalnum()
                   and not PLAIN.fullmatch(part)
                   for part in re.split(r"[._-]", os.path.basename(path)))


def _body_names(words):
    """The body file words of one simple command, when it is a guarded one."""
    program, args = os.path.basename(words[0]), words[1:]
    if program == "gh":
        flag = GH_FLAG
        guarded = any(a in GH_VERBS and b in GH_VERBS[a]
                      for a, b in zip(args, args[1:]))
    elif program == "git":
        flag, i = GIT_FLAG, 0
        while i < len(args) and args[i].startswith("-"):  # global options
            i += 2 if args[i] in ("-C", "-c") else 1
        guarded = args[i:i + 1] == ["commit"]
        args = args[i + 1:]
    else:
        return
    if not guarded:
        return
    for i, arg in enumerate(args):
        match = flag.match(arg)
        if match:
            yield match.group(1) or "".join(args[i + 1:i + 2])


def shared_paths(command, cwd):
    """The fixed shared temp paths that `command` reads as a body file."""
    shell, review = _shell()
    command = HEREDOC_BODY.sub(r"\1", command.replace("\\\n", " "))
    found, shell_vars, seg = [], {}, []
    for tok in shell._words(command) + [";"]:
        if not (tok and set(tok) <= shell.OPERATOR):
            seg.append(tok)
            continue
        words, seg = seg, []
        for word in review.shell_assignments(words):
            key, eq, value = word.partition("=")
            if eq:
                shell_vars[key] = VARIABLE.sub(
                    lambda m: shell_vars.get(m.group(1) or m.group(2),
                                             m.group(0)), value)
        while words and (words[0] in review.SHELL_PREFIXES
                         or review.ASSIGNMENT.match(words[0])):
            words = words[1:]
        if not words:
            continue
        if words[0] in ("cd", "pushd"):
            cwd = _resolve("".join(words[1:2]), shell_vars, cwd)
            continue
        for name in _body_names(words):
            path = None if name == "-" else _resolve(name, shell_vars, cwd)
            if path and _shared(path):
                found.append(name)
    return found


def enabled():
    if handrail_config is None:
        return True
    try:
        return handrail_config.load().enabled("tmp_body_path")
    except Exception as exc:
        sys.stderr.write("handrail: config unreadable (%s), enforcing "
                         "defaults\n" % handrail_config.safe_error(exc))
        return True


def main():
    try:
        payload = json.loads(hook_io.read_input())
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)
    if payload.get("tool_name") != "Bash":
        sys.exit(0)
    command = payload.get("tool_input", {}).get("command", "")
    # cheap test first: this hook runs on every Bash command
    if not re.search(r"\b(?:gh|git)\b", command):
        sys.exit(0)
    found = shared_paths(command, payload.get("cwd") or os.getcwd())
    # the config costs a git call, so read it only when there is a hit
    if found and enabled():
        print("Blocked: %s is a shared temp path. Another session can write "
              "it, and you then publish its text.\n"
              "Fix: run f=$(mktemp -t pr.XXXXXX), write the body there, read "
              'it back, then pass --body-file "$f" (git commit: -F "$f").'
              % ", ".join(dict.fromkeys(found)), file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
