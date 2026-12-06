#!/usr/bin/env python3
"""Transcript merge and handoff-branch detection shared by handoff hooks.

Issue #67: a session that runs `gh pr merge` must run the handoff pass on a
`docs/handoff-*` branch before stopping, and must not be told it can stop
because notes are "already in the PR body".
"""

from __future__ import annotations

import json
import os
import re

_SEG_SEPS = set(";&|()\n")
_SHELL_DELIMS = _SEG_SEPS | set("<> \t\r")
_ENV_ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*", re.DOTALL)
_HEREDOC = re.compile(r"(-?)[ \t]*(?:'([^']+)'|\"([^\"]+)\"|([^\s\"';&|()<>]+))")
_MERGE_VAL = {"-R", "--repo", "-b", "--body", "-F", "--body-file", "-t", "--subject", "-A", "--author-email", "--match-head-commit"}
_GIT_VAL = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--exec-path"}
_BRANCH_SKIP = {"-d", "-D", "--delete", "-l", "--list", "-a", "--all", "-r", "--remotes", "--show-current", "--edit-description", "--unset-upstream"}
_BRANCH_MOVE = {"-m", "-M", "--move", "-c", "-C", "--copy"}
_BRANCH_VAL = {"-u", "--set-upstream-to", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at", "--format", "--sort", "--abbrev"}
_AGY_EXIT_CODE = re.compile(r"^Command exited with code (\d+)\.", re.MULTILINE)


def _skip_heredocs(cmd: str, i: int, heredocs: list) -> int:
    n = len(cmd)
    for delim, strip_tabs in heredocs:
        while delim and i < n:
            nl = cmd.find("\n", i)
            line = cmd[i:] if nl == -1 else cmd[i:nl]
            i = n if nl == -1 else nl + 1
            if (line.lstrip("\t") if strip_tabs else line) == delim:
                break
    return i


def _split_shell_segments(command: str):
    """Split a shell command into unquoted word lists per operator segment."""
    segments, seg, cur, heredocs = [], [], [], []
    in_word, skip_redir, quote, i, n = False, False, None, 0, len(command)

    def flush():
        nonlocal in_word, skip_redir
        if in_word:
            if not skip_redir:
                seg.append("".join(cur))
            cur.clear()
            in_word = skip_redir = False

    while i < n:
        ch = command[i]
        if quote:
            if ch == quote:
                quote = None
            elif quote == '"' and ch == "\\" and i + 1 < n and command[i + 1] in ('"', "\\", "$", "`", "\n"):
                if command[i + 1] != "\n":
                    cur.append(command[i + 1])
                i += 1
            else:
                cur.append(ch)
        elif ch in _SHELL_DELIMS:
            flush()
            if ch in _SEG_SEPS:
                skip_redir = False
                if seg:
                    segments.append(seg)
                    seg = []
            if ch == "\n" and heredocs:
                i, heredocs = _skip_heredocs(command, i + 1, heredocs), []
                continue
            if ch in ("<", ">"):
                if command[i:i + 2] == "<<" and command[i:i + 3] != "<<<":
                    m = _HEREDOC.match(command, i + 2)
                    if m:
                        heredocs.append((m.group(2) or m.group(3) or m.group(4), bool(m.group(1))))
                        i = m.end()
                        continue
                while i + 1 < n and command[i + 1] in "<>&":
                    i += 1
                skip_redir = True
        elif ch == "#" and not in_word:
            nl = command.find("\n", i + 1)
            i = (n if nl == -1 else nl) - 1
        elif ch == "\\":
            i += 1
            if i >= n:
                break
            if command[i] != "\n":
                cur.append(command[i])
                in_word = True
        elif ch in ("'", '"'):
            quote, in_word = ch, True
        else:
            cur.append(ch)
            in_word = True
        i += 1
    flush()
    return None if quote is not None else segments + ([seg] if seg else [])


def _strip_shell_prefixes(seg: list):
    """Strip env assignments and wrapper commands; return (exe, args) or None."""
    idx = 0
    while idx < len(seg):
        base = os.path.basename(seg[idx])
        if _ENV_ASSIGN.fullmatch(seg[idx]) or base in ("command", "builtin", "exec", "time", "nohup"):
            idx += 1
        elif base == "env":
            idx += 1
            while idx < len(seg) and (seg[idx].startswith("-") or _ENV_ASSIGN.fullmatch(seg[idx])):
                idx += 2 if seg[idx] in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string") else 1
        elif base == "timeout":
            idx += 1
            while idx < len(seg) and seg[idx].startswith("-"):
                idx += 2 if seg[idx] in ("-k", "--kill-after", "-s", "--signal") else 1
            idx += 1 if idx < len(seg) else 0
        else:
            break
    return (os.path.basename(seg[idx]), seg[idx + 1:]) if idx < len(seg) else None


def _is_gh_pr_merge(exe: str, args: list) -> bool:
    if exe != "gh":
        return False
    pos, i = [], 0
    while i < len(args) and len(pos) < 2:
        a = args[i]
        if a in ("-h", "--help", "--version"):
            return False
        if a in ("-R", "--repo"):
            i += 2
        else:
            if not a.startswith("-"):
                pos.append(a)
            i += 1
    if pos != ["pr", "merge"]:
        return False
    while i < len(args):
        if args[i] in ("-h", "--help"):
            return False
        i += 2 if args[i] in _MERGE_VAL else 1
    return True


def _flagged_branch(rest: list, flags: tuple, val_flags: set, prefix: str) -> bool:
    """True when any flag in `flags` sets a branch starting with `prefix`."""
    attached = tuple(f + "=" if f.startswith("--") else f for f in flags)
    j = 0
    while j < len(rest):
        a = rest[j]
        if a in flags:
            if j + 1 < len(rest) and rest[j + 1].startswith(prefix):
                return True
            j += 2
            continue
        if any(a.startswith(p) and a[len(p):].startswith(prefix) for p in attached):
            return True
        j += 2 if a in val_flags else 1
    return False


def _creates_handoff_branch(exe: str, args: list, prefix: str = "docs/handoff-") -> bool:
    if exe != "git":
        return False
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in _GIT_VAL else 1
    if i >= len(args):
        return False
    sub, rest = args[i], args[i + 1:]
    if sub in ("checkout", "switch"):
        return _flagged_branch(rest, ("-b", "-B", "-c", "-C", "--create", "--force-create"),
                               {"--orphan", "--conflict", "-U", "--unified", "--pathspec-from-file"}, prefix)
    if sub == "worktree" and rest and rest[0] == "add":
        return _flagged_branch(rest[1:], ("-b", "-B"), {"--reason"}, prefix)
    if sub != "branch" or any(a in _BRANCH_SKIP for a in rest):
        return False
    move = any(a in _BRANCH_MOVE for a in rest)
    pos, j = [], 0
    while j < len(rest):
        if rest[j] in _BRANCH_VAL:
            j += 2
        else:
            if not rest[j].startswith("-"):
                pos.append(rest[j])
            j += 1
    target = pos[1] if move and len(pos) >= 2 else (pos[0] if pos else "")
    return target.startswith(prefix)


def _shell_c_script(exe: str, args: list):
    if exe not in ("bash", "sh", "zsh"):
        return None
    i, saw_c = 0, False
    while i < len(args):
        a = args[i]
        if a == "--":
            i += 1
            break
        if not (a.startswith("-") and len(a) > 1):
            break
        if not a.startswith("--") and "c" in a[1:]:
            saw_c = True
        i += 2 if a in ("-o", "+o") else 1
    return args[i] if saw_c and i < len(args) else None


def _scan_command(cmd: str, state: list, prefix: str, depth: int = 0) -> None:
    if depth >= 2 or not isinstance(cmd, str) or (("gh" not in cmd or "merge" not in cmd) and prefix not in cmd):
        return
    for seg in _split_shell_segments(cmd) or ():
        parsed = _strip_shell_prefixes(seg)
        if not parsed:
            continue
        exe, args = parsed
        inner = _shell_c_script(exe, args)
        if inner is not None:
            _scan_command(inner, state, prefix, depth + 1)
        elif _is_gh_pr_merge(exe, args):
            state[0], state[1] = True, True
        elif _creates_handoff_branch(exe, args, prefix):
            state[1] = False


def _unwrap_agy_command(cmd: str) -> str:
    """Unwrap JSON-string-encoded CommandLine values from compact agy transcripts."""
    if len(cmd) >= 2 and cmd[0] == '"' and cmd[-1] == '"':
        try:
            decoded = json.loads(cmd)
            return decoded if isinstance(decoded, str) else cmd
        except ValueError:
            return cmd
    return cmd


def _agy_generic_failed(entry: dict) -> bool:
    """True when an Antigravity GENERIC step reports an error or nonzero exit code."""
    if entry.get("status") == "ERROR":
        return True
    content = entry.get("content")
    m = _AGY_EXIT_CODE.search(content.split("\n\nCommand output:", 1)[0]) if isinstance(content, str) else None
    return bool(m and int(m.group(1)) != 0)


def _transcript_shell_calls(transcript_path: str):
    calls, failed, pending_agy = [], set(), []
    try:
        with open(transcript_path, "rb") as fh:
            for raw in fh:
                try:
                    entry = json.loads(raw.decode("utf-8", errors="replace"))
                except ValueError:
                    continue
                if not isinstance(entry, dict) or entry.get("isSidechain"):
                    continue
                etype = entry.get("type")
                if etype in ("USER_INPUT", "PLANNER_RESPONSE"):
                    pending_agy.clear()
                    for tc in (entry.get("tool_calls") or ()) if etype == "PLANNER_RESPONSE" else ():
                        if isinstance(tc, dict):
                            args = tc.get("args") or tc.get("arguments")
                            cmd = args.get("CommandLine") or args.get("command") if isinstance(args, dict) and tc.get("name") == "run_command" else None
                            key = (tc.get("id") or ("agy", len(calls))) if isinstance(cmd, str) else None
                            if key is not None:
                                calls.append((key, _unwrap_agy_command(cmd)))
                            pending_agy.append(key)
                elif etype == "GENERIC" and pending_agy:
                    key = pending_agy.pop(0)
                    if key is not None and _agy_generic_failed(entry):
                        failed.add(key)
                elif isinstance(entry.get("message"), dict) and isinstance(entry["message"].get("content"), list):
                    msg = entry["message"]
                    role = msg.get("role") or etype
                    for b in (x for x in msg["content"] if isinstance(x, dict)):
                        btype, inp, name = b.get("type"), b.get("input"), b.get("name")
                        if role == "assistant" and btype == "tool_use" and isinstance(inp, dict):
                            cmd = inp.get("command") if name == "Bash" else (
                                inp.get("CommandLine") or inp.get("command") if name == "run_command" else None)
                            if isinstance(cmd, str):
                                calls.append((b.get("id"), cmd))
                        elif role == "user" and btype == "tool_result" and b.get("is_error") is True and b.get("tool_use_id"):
                            failed.add(b["tool_use_id"])
    except OSError:
        return [], set()
    return calls, failed


def merge_status(transcript_path, branch_prefix: str = "docs/handoff-"):
    """Return (merged_any_pr, unhanded_off_merge) for a session transcript."""
    if not isinstance(transcript_path, str) or not transcript_path:
        return False, False
    calls, failed = _transcript_shell_calls(transcript_path)
    state = [False, False]
    for call_id, cmd in calls:
        if not (call_id and call_id in failed):
            _scan_command(cmd, state, branch_prefix)
    return state[0], state[1]
