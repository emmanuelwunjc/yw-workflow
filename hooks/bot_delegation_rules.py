#!/usr/bin/env python3
"""Scope, path resolution, allow-list, and tool classification for bot-delegation-guard.py.

Pure Python 3.9+ stdlib module.
"""
import os
import re
import shlex
from pathlib import Path

from bot_delegation_allowlist import expand_path_text, is_allowlisted_skill_read
from bot_delegation_shell import analyze_shell

SEPARATORS = frozenset({";", "&&", "||", "|", "|&", "&", "\n", "(", ")"})
OUT_REDIRS = frozenset({">", ">>", ">|", "&>", "&>>", "<>"})
SHELL_OP_CHARS = frozenset(";&|()<>\n")
SHELL_OP_RE = re.compile(r"&>>|<<<|<<|>>|\|\||&&|\|&|>\||&>|>&|<>|[;&|()<>\n]")


def _scan_balanced_paren(text, start):
    """Return index right after balanced ')' starting after '(', or None if unclosed."""
    depth, q2, j, n = 1, None, start, len(text)
    while j < n and depth > 0:
        c2 = text[j]
        if c2 == "\\" and q2 != "'":
            j += 2
            continue
        if q2:
            q2 = None if c2 == q2 else q2
        elif c2 in ('"', "'"):
            q2 = c2
        elif c2 in "()":
            depth += 1 if c2 == "(" else -1
        j += 1
    return j if depth == 0 else None


def extract_subshells(text):
    """Yield bodies inside $(...), <(...), >(...), and backticks."""
    i, n, quote = 0, len(text), None
    while i < n:
        ch = text[i]
        if ch == "\\" and quote != "'":
            i += 2
        elif quote == "'":
            quote = None if ch == "'" else quote
            i += 1
        elif ch in ('"', "'"):
            quote = ch if quote is None else (None if quote == ch else quote)
            i += 1
        elif text.startswith("$(", i) or (quote is None and text.startswith(("<(", ">("), i)):
            end = _scan_balanced_paren(text, i + 2)
            yield text[i + 2 : end - 1] if end is not None else text[i + 2 :]
            i = end if end is not None else n
        elif ch == "`":
            j = i + 1
            while j < n and text[j] != "`":
                j += 2 if text[j] == "\\" else 1
            yield text[i + 1 : j]
            i = j + 1
        else:
            i += 1


def mask_process_subs(text):
    """Replace balanced <(...) / >(...) outside quotes with __PROCSUB__; report unclosed."""
    out, i, n, quote = [], 0, len(text), None
    while i < n:
        ch = text[i]
        if ch == "\\" and quote != "'":
            out.append(text[i : i + 2])
            i += 2
        elif quote == "'":
            out.append(ch)
            quote = None if ch == "'" else quote
            i += 1
        elif ch in ('"', "'"):
            out.append(ch)
            quote = ch if quote is None else (None if quote == ch else quote)
            i += 1
        elif quote is None and text.startswith(("<(", ">("), i):
            end = _scan_balanced_paren(text, i + 2)
            if end is None:
                return None, True
            out.append(" __PROCSUB__ ")
            i = end
        else:
            out.append(ch)
            i += 1
    return "".join(out), False


def tokenize_shell(text, strict=False):
    """Tokenize shell text with shlex, falling back to whitespace split.

    strict=True raises ValueError on an unclosed quote and keeps `#` text as words.
    """
    try:
        lx = shlex.shlex(text, posix=True, punctuation_chars=";&|()<>\n")
        lx.whitespace = " \t\r"
        lx.whitespace_split = True
        lx.commenters = "" if strict else "#"
        raw = list(lx)
    except ValueError:
        if strict:
            raise
        raw = text.split()
    tokens = []
    for tok in raw:
        if tok and all(c in SHELL_OP_CHARS for c in tok):
            tokens.extend(SHELL_OP_RE.findall(tok))
        else:
            tokens.append(tok)
    return tokens


def split_segments(tokens):
    """Split shell tokens into [(words, out_redirs, in_redirs, sep_before)]."""
    segs, cur, next_sep = [], [], None
    for tok in tokens:
        if tok in SEPARATORS:
            if cur:
                segs.append((cur, next_sep))
                cur = []
            next_sep = tok
        else:
            cur.append(tok)
    if cur:
        segs.append((cur, next_sep))
    parsed = []
    for seg, sep_before in segs:
        words, out_r, in_r, i = [], [], [], 0
        while i < len(seg):
            tok = seg[i]
            if (tok in OUT_REDIRS or tok == ">&") and i + 1 < len(seg):
                nxt = seg[i + 1]
                if words and words[-1].isdigit():
                    words.pop()
                if not (tok == ">&" and (nxt.isdigit() or nxt == "-")):
                    out_r.append(nxt)
                i += 2
            elif tok == "<" and i + 1 < len(seg):
                in_r.append(seg[i + 1])
                i += 2
            else:
                words.append(tok)
                i += 1
        parsed.append((words, out_r, in_r, sep_before))
    return parsed

ALLOWLIST_TOOLS = frozenset({
    "Agent", "invoke_subagent", "AskUserQuestion", "ask_question",
    "update_steps", "exit_plan_mode", "ExitPlanMode",
    "enter_plan_mode", "EnterPlanMode", "send_message", "SendMessage",
})
WRITE_TOOLS = frozenset({
    "Write", "Edit", "MultiEdit", "NotebookEdit",
    "write_file", "write_to_file", "edit_file",
    "replace_file_content", "multi_replace_file_content", "sed_file", "notebook_edit",
})
READ_TOOLS = frozenset({
    "Read", "Grep", "Glob",
    "read_file", "grep_search", "find_by_name", "list_dir",
})
SHELL_TOOLS = frozenset({
    "Bash", "run_command", "send_command_input", "manage_task", "run_workflow",
})


def bot_home(cwd):
    """Return resolved bot home Path when cwd is under ~/.orca/bots/<bot> with bot.json."""
    if not isinstance(cwd, str) or not cwd.strip():
        return None
    override = os.environ.get("YW_ORCA_BOTS_DIR") or os.environ.get("ORCA_BOTS_DIR")
    bots_root = (
        Path(override).expanduser().resolve()
        if override
        else (Path.home() / ".orca" / "bots").resolve()
    )
    try:
        cwd_path = Path(os.path.expandvars(cwd)).expanduser().resolve()
        rel = cwd_path.relative_to(bots_root)
    except (OSError, ValueError):
        return None
    if not rel.parts:
        return None
    bot_dir = bots_root / rel.parts[0]
    return bot_dir if (bot_dir / "bot.json").is_file() else None


def code_root():
    """Return resolved ~/code directory."""
    return (Path.home() / "code").resolve()


def is_under(path, root):
    """True when path equals root or sits inside root."""
    if path is None or root is None:
        return False
    return path == root or root in path.parents


def resolve_path(raw_path, base_cwd):
    """Expand ~, $HOME, relative paths, and symlinks."""
    text = expand_path_text(raw_path)
    if not text:
        return None
    try:
        p = Path(text)
        if not p.is_absolute():
            p = Path(base_cwd) / p
        return p.resolve()
    except OSError:
        return None


def is_allowlisted_memory_or_scratch(resolved, bot_dir):
    """True for bot's own memory/*, MEMORY.md, and conversation scratch paths (never ~/code/*)."""
    if resolved is None or is_under(resolved, code_root()):
        return False
    if resolved == (bot_dir / "MEMORY.md").resolve():
        return True
    if is_under(resolved, (bot_dir / "memory").resolve()):
        return True
    brain_root = (Path.home() / ".gemini" / "antigravity-cli" / "brain").resolve()
    if is_under(resolved, brain_root):
        rel = resolved.relative_to(brain_root)
        if len(rel.parts) >= 2 and rel.parts[1] == "scratch":
            return True
    parts = resolved.parts
    for i in range(len(parts) - 1):
        if parts[i] == "orca" and parts[i + 1] == "chat-scratch":
            return True
    return False


def is_allowlisted_read(raw_path, resolved, bot_dir, base_cwd):
    """True for read-only memory/scratch, installed/system skills, and bot skill reads."""
    return is_allowlisted_memory_or_scratch(resolved, bot_dir) or is_allowlisted_skill_read(
        raw_path, resolved, bot_dir, base_cwd
    )


def classify_tool_call(tool_name, tool_input, bot_dir, effective_cwd):
    """Classify a tool call -> ('allowlist'|'deny_write'|'repo_read'|'other', detail)."""
    if tool_name in ALLOWLIST_TOOLS:
        return ("allowlist", None)
    inp = tool_input if isinstance(tool_input, dict) else {}
    croot = code_root()

    if tool_name in WRITE_TOOLS:
        raw = (
            inp.get("file_path") or inp.get("notebook_path") or inp.get("Path")
            or inp.get("TargetFile") or inp.get("AbsolutePath") or inp.get("NotebookPath")
            or inp.get("path") or ""
        )
        res = resolve_path(raw, effective_cwd)
        if is_under(res, croot):
            return ("deny_write", f"{tool_name} targeting ~/code/*")
        if is_allowlisted_memory_or_scratch(res, bot_dir):
            return ("allowlist", None)
        return ("other", None)

    if tool_name in READ_TOOLS:
        raw = (
            inp.get("file_path") or inp.get("path") or inp.get("Path")
            or inp.get("SearchPath") or inp.get("SearchDirectory")
            or inp.get("DirectoryPath") or inp.get("AbsolutePath") or ""
        )
        if not raw and tool_name in ("Glob", "Grep"):
            pat = str(inp.get("pattern") or inp.get("glob") or "")
            if pat.startswith(("~/", "$HOME/", "${HOME}/", "/")):
                raw = re.split(r"[*?\[\]]", pat, maxsplit=1)[0] or pat
        target = raw or effective_cwd
        res = resolve_path(target, effective_cwd)
        if is_allowlisted_read(target, res, bot_dir, effective_cwd):
            return ("allowlist", None)
        if is_under(res, croot):
            return ("repo_read", None)
        return ("other", None)

    if tool_name in SHELL_TOOLS:
        if tool_name == "manage_task":
            if inp.get("Action") != "send_input":
                return ("other", None)
            cmd = str(inp.get("Input") or "")
        elif tool_name == "run_workflow":
            cmd = str(inp.get("Script") or "")
        else:
            cmd = str(inp.get("command") or inp.get("CommandLine") or inp.get("Input") or "")
        helpers = (
            resolve_path, is_under, croot, is_allowlisted_memory_or_scratch,
            is_allowlisted_read, extract_subshells, mask_process_subs, tokenize_shell, split_segments,
        )
        return analyze_shell(cmd, bot_dir, effective_cwd, helpers)

    return ("other", None)
