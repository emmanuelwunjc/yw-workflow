#!/usr/bin/env python3
"""Read the files that a git or gh command takes its message or body from.

hooks/no-ai-attribution.py checks the text that _message_files() returns. The
commands come from the lexer in hooks/no_write_lex.py, which keeps quoting, so
a quoted ">" is a word and the digit in `2>` is part of the redirect.

_words() and OPERATOR are a simpler reading that hooks/tmp-body-guard.py uses.

Tests: hooks/tests/no-ai-attribution-selftest.py
"""
import importlib.util
import os
import re
import shlex
from pathlib import Path

from no_write_lex import ScanError, lex

# Flags through which git commit and gh (pr, issue, release) read a message or
# body from a file. "-" means stdin: a heredoc is in the command text, and a
# `<` or `<>` redirect names a file.
FILE_FLAGS = ("-F", "--file", "--body-file", "--notes-file", "--input")
FIELD_FILE = re.compile(r"=@(.+)$")  # gh api key=@path


VARIABLE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
OPERATOR = set("&|;()<>")


def _words(command):
    """Shell words of `command`, with ";" where a newline ends a command.

    A line whose quotes do not balance, e.g. an apostrophe in a heredoc, makes
    shlex fail on the whole text. Then each line is read alone and only the
    bad line is lost.
    """
    def split(text):
        lexer = shlex.shlex(text.replace("\n", " ; "), posix=True,
                            punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""  # a "#" in a body or an issue URL is no comment
        return list(lexer)
    try:
        return split(command)
    except ValueError:
        words = []
        for line in command.split("\n"):
            try:
                words += split(line) + [";"]
            except ValueError:
                pass
        return words


def _expand(word, shell_vars):
    """The word with $NAME and ${NAME} filled in: from an assignment earlier in
    the command first, then from the environment, then ~."""
    word = VARIABLE.sub(
        lambda m: shell_vars.get(m.group(1) or m.group(2), m.group(0)), word)
    return os.path.expanduser(os.path.expandvars(word))


def _review_hook():
    """require-code-review.py as a module, or None when it cannot load.

    That hook owns the reading of `cd` and of variable assignments, so both
    hooks read them the same way. A load can fail in any way, SystemExit
    included, and then the folder and the variables are unknown.
    """
    try:
        spec = importlib.util.spec_from_file_location(
            "require_code_review",
            Path(__file__).with_name("require-code-review.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except BaseException:
        return None


def _read(name, cwd):
    """Text of the file `name`, or "" when it is stdin, unknown or absent."""
    path = Path(__import__("hook_io").native_path(name))
    if not path.is_absolute():
        if cwd is None:
            return ""
        path = Path(cwd) / path
    try:
        if name != "-" and path.is_file():
            return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        pass
    return ""


def _flag_files(words, cwd, review, stdin):
    """Text of the message files that the git or gh command in `words` reads."""
    start = next((i for i, w in enumerate(words)
                  if os.path.basename(w) in ("git", "gh")), None)
    if start is None:
        return []
    is_git = os.path.basename(words[start]) == "git"
    texts, start_cwd, reads_stdin = [], cwd, False
    for i in range(start + 1, len(words)):
        tok = words[i]
        nxt = words[i + 1] if i + 1 < len(words) else None
        flag, eq, value = tok.partition("=")
        if is_git and tok == "-C" and nxt is not None:
            cwd = review._cd([nxt], cwd) if review else None
            continue
        field = None if is_git else FIELD_FILE.search(tok)
        if field:
            name = field.group(1)
        elif eq and flag in FILE_FLAGS:
            name = value
        elif tok in FILE_FLAGS and nxt is not None:
            name = nxt
        elif tok.startswith("-F") and len(tok) > 2:
            name = tok[2:]
        else:
            continue
        reads_stdin = reads_stdin or name == "-"
        texts.append(_read(name, cwd))
    if reads_stdin:  # the shell opens "<" before git -C moves
        texts += [_read(name, start_cwd) for name in stdin]
    return texts


def _tokens(command):
    """Lexer tokens of `command`. When the lexer cannot follow the whole text,
    each line is read alone and only a bad line is lost."""
    try:
        return lex(command)
    except ScanError:
        tokens = []
        for line in command.split("\n"):
            try:
                tokens += lex(line) + [["op", "\n"]]
            except ScanError:
                pass
        return tokens


def _walk(tokens, cwd, review, shell_vars, texts):
    """Add to `texts` what each command in `tokens` reads. An operator ends a
    command and a redirect does not. $(...) and a heredoc body are read with a
    copy of the folder and the variables, so their changes stay inside. A
    heredoc body is read as commands because a shell may run it."""
    words, stdin = [], []
    for token in tokens + [["op", "\n"]]:
        if token[0] == "word":
            words.append(token[1])
            for sub in token[1].subs:
                _walk(sub, cwd, review, dict(shell_vars), texts)
            continue
        if token[0] == "redir":
            op, target = token[1], token[2]
            if op in ("<", "<>"):  # "<<", "<<<" and "<&" name no file
                stdin.append(target)
            for sub in target.subs:
                _walk(sub, cwd, review, dict(shell_vars), texts)
            if op == "<<":
                _walk(_tokens(target), cwd, review, dict(shell_vars), texts)
            continue
        # Left to right, as the shell does: S=/a S2=$S/b gives S2 /a/b.
        for word in review.shell_assignments(words) if review else ():
            key, eq, value = word.partition("=")
            if eq:
                shell_vars[key] = _expand(value, shell_vars)
        argv = [_expand(w, shell_vars) for w in words]
        while review and argv and (argv[0] in review.SHELL_PREFIXES
                                   or review.ASSIGNMENT.match(argv[0])):
            argv.pop(0)
        if review and argv and argv[0] in ("cd", "pushd"):
            cwd = review._cd(argv[1:], cwd)
        else:
            texts += _flag_files(argv, cwd, review,
                                 [_expand(w, shell_vars) for w in stdin])
        words, stdin = [], []


def _message_files(command, cwd):
    """Text of the files a git or gh command in `command` reads as a message.

    The Write tool can put a footer in msg.txt, and `git commit -F msg.txt`
    then carries nothing in its own text (#109). The walk follows `cd`,
    `git -C` and `NAME=value` assignments made earlier in the command. A file
    that does not exist yet, or sits in a folder the text does not settle, is
    skipped, and the command text is still checked.
    """
    review = _review_hook()
    if review is None:
        cwd = None
    texts = []
    _walk(_tokens(command), cwd, review, {}, texts)
    return "\n".join(texts)
