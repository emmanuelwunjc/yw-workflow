#!/usr/bin/env python3
"""The plan for git-safety-guard.sh, with each other form of a command that holds `$`."""
from __future__ import annotations

import json
import os
import re
import sys
import threading

import git_push_rule
import git_safety_path
import hook_io

# A here-document end word up to the first `$'...'` or `$"` in it.
_END_WORD = re.compile(r"""(<<-?[ \t]*(?:[^ \t\r\n;&|<>()'"$\\]|'[^']*'|"(?:\\.|[^"\\])*"|\\.|\$\$|\$(?![$'"]))*?)"""
                       r"""(\$'(?:\\.|[^'\\])*'|\$(?="))""")
_ROUNDS = 3
_LIMIT = 5  # seconds for this plan; after that the command is refused


def _spans(text: str) -> dict:
    """{start: (end, bash form, zsh form)} for each place that the shared reader takes."""
    from bot_delegation_forms import BODY, DOUBLE
    from bot_delegation_lex import Reader, new_readings
    from bot_delegation_quote import FOREIGN, ansi_quote, backtick_commands, show
    found, read = {}, text.translate(FOREIGN)  # the reader gets this copy; its places are the same

    class Spy(Reader):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.whole_text = self.text == read  # a here-document body is read by its own reader

        def step(self, i):
            after = super().step(i)
            if self.whole_text and read.startswith("$'", i) and (quote := ansi_quote(read, i)) and after == quote[2]:
                found[i] = (after, show(quote[0]), show(quote[1]))
            return after

        def backtick(self, i, mode):
            after = super().backtick(i, mode)
            if self.whole_text:
                commands, end = backtick_commands(read, i, mode == DOUBLE, mode == BODY)
                if end <= len(read):
                    found[i] = (end,) + (f"$({show(commands[0])}\n)",) * 2
            return after

    new_readings(text, make=Spy)
    return found


def _end_word(match: re.Match, side: int) -> str:
    from bot_delegation_quote import ansi_quote, show
    return match[1] + (show(ansi_quote(match[2], 0)[side]) if match[2] != "$" else "")


def _rewrite(text: str, side: int, end_words: bool) -> str:
    """`text` with each span written as the plain form that the shell reads."""
    for _ in range(_ROUNDS):  # a rewritten span can let the reader see the next one
        new, at = [], 0
        for start, span in sorted(_spans(text).items()):
            if start >= at:
                new += [text[at:start], span[1 + side]]
                at = span[0]
        new = "".join(new) + text[at:]
        if end_words:
            new = _END_WORD.sub(lambda m: _end_word(m, side), new)
        if new == text:
            break
        text = new
    return text


def forms(cmd: str) -> list:
    """Every other text to judge for one command."""
    if "$" not in cmd:
        return []
    from bot_delegation_quote import join_lines
    joined = join_lines(cmd)
    found = {}
    for side in (0, 1):
        for end_words in (False, True):
            found[_rewrite(joined, side, end_words)] = None
    return [new for new in found if new != cmd]


class _Scan(git_push_rule.Scan):
    """The push rule, also on each other form of a nested text, at the same place."""

    def text(self, text, dirs, depth, message=False):
        if not depth:
            return super().text(text, dirs, depth, message)
        start = (dict(self.branch), self.set_up, self.env, self.git_dir)
        ends = []
        for one in [*forms(text), text]:  # each from the same state; the text as written is last
            self.branch, self.set_up, self.env, self.git_dir = dict(start[0]), *start[1:]
            super().text(one, dirs, depth, message)
            ends.append((self.branch, self.set_up, self.env, self.git_dir))
        branch = ends[-1][0]
        for other in ends[:-1]:  # where two forms end on two branches, the branch is not known
            for folder in {*branch, *other[0]}:
                if folder not in branch or folder not in other[0] or branch[folder] != other[0][folder]:
                    branch[folder] = None
        self.set_up = any(end[1] for end in ends)
        self.env = any(end[2] for end in ends)
        self.git_dir = next((end[3] for end in reversed(ends) if end[3] is not None), None)


def _push(text: str, cwd: str, scan: type) -> str | None:
    start = os.path.normpath(cwd)
    try:
        scan(text, start).text(text, [start], 0)
    except git_push_rule.Refused as reason:
        return str(reason)
    return None


def judge(cmd: str, cwd: str, result: dict) -> dict:
    """`result` is the reading with no other forms. This adds each other form to it. An error goes to the caller."""
    if reason := _push(cmd, cwd, _Scan):
        return {"action": "deny", "reason": reason}
    for text in forms(cmd):
        more = git_safety_path.analyze_command(text, cwd)
        if more["action"] == "deny":
            return more
        if reason := _push(text, cwd, _Scan):
            return {"action": "deny", "reason": reason}
        for command in more["commands"]:
            if command not in result["commands"]:
                result["commands"].append(command)
        if more["action"] == "fallback":
            # With no folder named, the start folder is checked. Keep it when a form adds a folder.
            start = [os.path.normpath(cwd)] if result["action"] == "fallback" else []
            dirs = result.get("fallback_dirs") or start
            result.update(action="fallback", fallback_dirs=dirs + [d for d in more["fallback_dirs"] if d not in dirs])
    return result


def plan(cmd: str, cwd: str) -> dict:
    result = git_safety_path.analyze_command(cmd, cwd)
    if result["action"] != "deny" and (reason := git_push_rule.check(cmd, cwd)):
        result = {"action": "deny", "reason": reason}
    return result if result["action"] == "deny" else judge(cmd, cwd, result)


def _too_slow() -> None:
    reason = "git-safety-guard: this command takes too long to read, so it is refused. Run the git command on its own."
    sys.stdout.write(json.dumps({"action": "deny", "reason": reason}))
    sys.stdout.flush()
    os._exit(0)  # the work on the main thread cannot be stopped in another way


def main() -> None:
    event = json.loads(hook_io.read_input())
    limit = threading.Timer(_LIMIT, _too_slow)
    limit.daemon = True
    limit.start()
    result = plan((event.get("tool_input") or {}).get("command") or "", event.get("cwd") or os.getcwd())
    limit.cancel()
    print(json.dumps(result))


if __name__ == "__main__":
    main()
