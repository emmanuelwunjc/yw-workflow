#!/usr/bin/env python3
"""Shell command analyzer for hooks/bot-delegation-guard.py (Python 3.9+ stdlib)."""
import os
import re
from pathlib import Path

from bot_delegation_allowlist import (
    PIPE_FILTER_CMDS, classify_read_cmd, is_allowlisted_gh,
    is_allowlisted_orca, is_allowlisted_script, is_safe_pipe_filter,
    mutating_write_targets,
)
from bot_delegation_lex import read_command
from bot_delegation_options import find_script_arg
from bot_delegation_pywrite import python_may_write
from bot_delegation_quote import UnreadableText

ORCA_CMD_RE = re.compile(r"^\$\{?ORCA_CLI_COMMAND(?::?-[^}]*)?\}?$")
KEYWORDS = frozenset(
    "! { } if then elif else fi while until do done case esac "
    "time nohup command exec builtin env sudo nice caffeinate timeout xargs".split()
)
ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=(.*)$")
GIT_WRITE_SUBS = frozenset(
    "commit push add checkout switch merge rebase cherry-pick reset clean "
    "apply stash rm mv pull tag am revert restore init clone".split()
)
GIT_BRANCH_READ_FLAGS = frozenset(
    "-l --list -a --all -r --remotes --show-current -v -vv --verbose "
    "--contains --no-contains --merged --no-merged --abbrev --no-abbrev --color --no-color".split()
)
GIT_OPTS_WITH_VAL = frozenset(
    "-C -c --git-dir --work-tree --namespace --super-prefix --exec-path --config-env".split()
)
MUTATING_CMDS = frozenset(
    "rm mv cp mkdir rmdir touch chmod chown ln truncate install dd unlink tee".split()
)
READ_CMDS = frozenset(
    "cat head tail less more nl bat grep egrep fgrep rg ag ack find fd ls ll tree "
    "stat file wc du diff cmp sed awk jq yq strings xxd hexdump od readlink realpath".split()
)
SHELL_NAMES = frozenset({"bash", "sh", "zsh"})
# Used by bot-needs-you-guard.py. loose_heredocs() in bot_delegation_heredoc.py follows the same rules.
HEREDOC_RE = re.compile(
    r"^(?P<head>[^\n]*?)<<-?\s*[\\'\"]?(?P<tag>\w+)['\"]?(?P<tail>[^\n]*)\n"
    r"(?P<body>.*?)^\s*(?P=tag)\s*$",
    re.M | re.S,
)
CODE_REF_RE = re.compile(r"(?:~/|\$\{?HOME\}?/)code(?:/|$)")


def _has_in_place_flag(args, stop_on_eval=False):
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--" or not a.startswith("-"):
            break
        if not stop_on_eval and a in ("-e", "-f"):
            i += 2
            continue
        if a.startswith("--in-place") or (not a.startswith("--") and "i" in a[1:]):
            return True
        if stop_on_eval and not a.startswith("--") and ("e" in a[1:] or "E" in a[1:]):
            break
        i += 1
    return False


def _git_info(args, seg_cwd, env_dirs, resolve_path):
    dirs, i = list(env_dirs), 0
    while i < len(args) and args[i].startswith("-"):
        a = args[i]
        if a in GIT_OPTS_WITH_VAL and i + 1 < len(args):
            if a in ("-C", "--git-dir", "--work-tree"):
                d = resolve_path(args[i + 1], seg_cwd)
                if d is not None:
                    dirs.append(d)
            i += 2
            continue
        raw = (
            a[2:] if (a.startswith("-C") and len(a) > 2)
            else (a.split("=", 1)[1] if a.startswith(("--git-dir=", "--work-tree=")) else None)
        )
        if raw is not None:
            d = resolve_path(raw, seg_cwd)
            if d is not None:
                dirs.append(d)
        i += 1
    subcmd = args[i] if i < len(args) else ""
    return subcmd, (args[i + 1 :] if i < len(args) else []), (dirs or [Path(seg_cwd).resolve()])


def _is_git_branch_write(sub_args):
    mut = {"-d", "-D", "-m", "-M", "-c", "-C", "--delete", "--move", "--copy", "--set-upstream-to", "--unset-upstream"}
    pos = []
    for a in sub_args:
        if a in mut or a.startswith("--set-upstream-to="):
            return True
        if a.startswith("-") and not a.startswith("--") and any(c in a[1:] for c in "dDmMcC"):
            return True
        if not a.startswith("-") and a not in GIT_BRANCH_READ_FLAGS:
            pos.append(a)
    return bool(pos) and not any(a in GIT_BRANCH_READ_FLAGS for a in sub_args)


def _skip_wrappers(words, seg_cwd, resolve_path):
    git_dirs, i = [], 0
    while i < len(words):
        w = words[i]
        m = ASSIGN_RE.match(w)
        if m:
            if w.split("=", 1)[0] in ("GIT_DIR", "GIT_WORK_TREE"):
                d = resolve_path(m.group(1), seg_cwd)
                if d is not None:
                    git_dirs.append(d)
            i += 1
        elif w in KEYWORDS or os.path.basename(w) in KEYWORDS:
            i += 2 if (os.path.basename(w) == "timeout" and i + 1 < len(words) and words[i + 1].lstrip("-").isdigit()) else 1
        else:
            break
    return words[i:], git_dirs


def analyze_shell(cmd, bot_dir, effective_cwd, helpers, depth=0):
    """Analyze a shell command -> ('allowlist'|'deny_write'|'repo_read'|'other', detail).

    A command can have more than one reading. The strictest answer counts.
    """
    if depth > 4 or not cmd.strip():
        return ("other", None)
    *_, extract_subshells, mask_process_subs, tokenize_shell, split_segments = helpers
    try:
        readings, nested, heredocs = read_command(cmd, extract_subshells, mask_process_subs, tokenize_shell)
    except UnreadableText:
        return ("deny_write", "command text that the guard cannot read")
    for head, bodies in heredocs:
        if os.path.basename((tokenize_shell(head) or [""])[0]) in SHELL_NAMES:
            nested += bodies
    found = set()
    for sub in dict.fromkeys(nested):
        cat, reason = analyze_shell(sub, bot_dir, effective_cwd, helpers, depth + 1)
        if cat == "deny_write":
            return (cat, reason)
        found.add(cat)
    for words in readings:
        cat, reason = _analyze_segments(split_segments(words), cmd, bot_dir, effective_cwd, helpers, depth)
        if cat == "deny_write":
            return (cat, reason)
        found.add(cat)
    return ("repo_read" if "repo_read" in found else "other" if "other" in found else "allowlist", None)


def _analyze_segments(segments, cmd, bot_dir, effective_cwd, helpers, depth):
    """Analyze the simple commands of one reading of `cmd`. Same result as analyze_shell."""
    resolve_path, is_under, croot, is_mem_scratch, is_read_allow, *_ = helpers
    seg_cwd, all_allow, has_repo_read = str(effective_cwd), True, False
    prev_piped_allow = False
    for raw_words, out_r, in_r, sep_before in segments:
        is_piped_from_allow = sep_before == "|" and prev_piped_allow
        seg_allow = True
        out_allow = bool(out_r)
        for target in out_r:
            if target == "/dev/null":
                continue
            res = resolve_path(target, seg_cwd)
            if is_under(res, croot):
                return ("deny_write", f"redirect into ~/code/* ({target})")
            if not is_mem_scratch(res, bot_dir):
                all_allow, out_allow, seg_allow = False, False, False
        for src in in_r:
            sres = resolve_path(src, seg_cwd)
            if not is_read_allow(src, sres, bot_dir, seg_cwd) and is_under(sres, croot):
                has_repo_read, all_allow, seg_allow = True, False, False

        words, git_env_dirs = _skip_wrappers(raw_words, seg_cwd, resolve_path)
        if not words:
            prev_piped_allow = False
            continue
        cmd_word, args = words[0], words[1:]
        base = os.path.basename(cmd_word)

        if base in ("cd", "pushd"):
            target = next((a for a in args if not a.startswith("-")), None)
            if target and target != "-":
                res = resolve_path(target, seg_cwd)
                if res is not None:
                    seg_cwd = str(res)
                    if is_under(res, croot):
                        all_allow, seg_allow = False, False
            prev_piped_allow = False
            continue

        if base == "eval" or base in SHELL_NAMES:
            if base == "eval":
                is_c, inline, script_arg = True, " ".join(args), None
            else:
                script_arg, is_c, inline = find_script_arg(args, base)
            if is_c:
                cat, reason = analyze_shell(inline or "", bot_dir, seg_cwd, helpers, depth + 1)
                if cat == "deny_write":
                    return (cat, reason)
                has_repo_read = has_repo_read or cat == "repo_read"
                all_allow = all_allow and cat == "allowlist"
                seg_allow = seg_allow and cat == "allowlist"
            elif not is_allowlisted_script(script_arg, seg_cwd, bot_dir, resolve_path):
                all_allow, seg_allow = False, False
            prev_piped_allow = seg_allow
            continue

        if base == "python" or base.startswith("python3"):
            script_arg, is_c, inline = find_script_arg(args)
            targets_code = (
                is_under(resolve_path(".", seg_cwd), croot)
                or CODE_REF_RE.search(inline or "")
                or str(croot) in (inline or "")
            )
            if is_c and inline and targets_code and python_may_write(args, inline, cmd if depth == 0 else ""):
                return ("deny_write", "inline python write targeting ~/code/*")
            if is_c or not is_allowlisted_script(script_arg, seg_cwd, bot_dir, resolve_path):
                all_allow, seg_allow = False, False
            prev_piped_allow = seg_allow
            continue

        if is_allowlisted_script(cmd_word, seg_cwd, bot_dir, resolve_path):
            prev_piped_allow = seg_allow
            continue
        if base == "orca" or ORCA_CMD_RE.match(cmd_word):
            if not is_allowlisted_orca(args):
                all_allow, seg_allow = False, False
            prev_piped_allow = seg_allow
            continue
        if base == "gh":
            if not is_allowlisted_gh(args):
                all_allow, seg_allow = False, False
            prev_piped_allow = seg_allow
            continue
        if base == "git":
            subcmd, sub_args, dirs = _git_info(args, seg_cwd, git_env_dirs, resolve_path)
            arg_hits = [a for a in sub_args if not a.startswith("-") and is_under(resolve_path(a, seg_cwd), croot)]
            targets_code = any(is_under(d, croot) for d in dirs) or bool(arg_hits)
            if targets_code and (subcmd in GIT_WRITE_SUBS or (subcmd == "branch" and _is_git_branch_write(sub_args))):
                return ("deny_write", f"git {subcmd} targeting ~/code/*")
            if targets_code:
                has_repo_read = True
            all_allow, prev_piped_allow = False, False
            continue

        extra_mut = mutating_write_targets(base, args)
        is_mut = extra_mut is not None or base in MUTATING_CMDS or (base == "sed" and _has_in_place_flag(args)) or (base == "perl" and _has_in_place_flag(args, True))
        if is_mut:
            paths = extra_mut if extra_mut is not None else [a for a in args if not a.startswith("-")]
            if base == "cp":
                t_dirs = [args[j + 1] for j, a in enumerate(args[:-1]) if a == "-t"]
                dests = t_dirs or (paths[-1:] if len(paths) >= 2 else paths)
                if any(is_under(resolve_path(p, seg_cwd), croot) for p in dests):
                    return ("deny_write", "cp into ~/code/*")
                if any(is_under(resolve_path(p, seg_cwd), croot) for p in paths[:-1]):
                    has_repo_read = True
            elif any(is_under(resolve_path(p, seg_cwd), croot) for p in paths):
                return ("deny_write", f"{base} targeting ~/code/*")
            if not (paths and all(is_mem_scratch(resolve_path(p, seg_cwd), bot_dir) for p in paths)):
                all_allow, seg_allow = False, False
            prev_piped_allow = seg_allow
            continue

        if is_piped_from_allow and base in PIPE_FILTER_CMDS:
            fcat = is_safe_pipe_filter(args, seg_cwd, bot_dir, resolve_path, is_read_allow)
        elif base in READ_CMDS:
            fcat = classify_read_cmd(args, seg_cwd, bot_dir, resolve_path, is_read_allow, out_allow)
        else:
            fcat = None
        if fcat is not None:
            has_repo_read = has_repo_read or fcat == "repo_read"
            if fcat != "allowlist":
                all_allow, seg_allow = False, False
            prev_piped_allow = seg_allow
            continue

        if base in ("echo", "printf") and out_allow:
            prev_piped_allow = seg_allow
            continue
        all_allow, prev_piped_allow = False, False

    return ("allowlist", None) if (all_allow and not has_repo_read) else (("repo_read", None) if has_repo_read else ("other", None))
