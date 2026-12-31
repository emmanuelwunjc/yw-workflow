#!/usr/bin/env python3
"""Shell command analyzer for hooks/bot-delegation-guard.py (Python 3.9+ stdlib)."""
import os
import re
from pathlib import Path

from bot_delegation_allowlist import (
    PIPE_FILTER_CMDS, is_allowlisted_gh,
    is_allowlisted_orca, is_safe_pipe_filter,
    mutating_write_targets,
)
from bot_delegation_lex import read_command
from bot_delegation_options import SHELL_NAMES, UNREADABLE, Scan, Stdin, find_script_arg, readable
from bot_delegation_output import expand, output_readers
from bot_delegation_pywrite import program_writes, python_may_write
from bot_delegation_quote import show
from bot_delegation_scan import split_too, unmarked_too
from bot_delegation_wrappers import skip_wrappers, splitters
from bot_relay_shell import eval_text

ORCA_CMD_RE = re.compile(r"^\$\{?ORCA_CLI_COMMAND(?::?-[^}]*)?\}?$")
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
# Used by bot-needs-you-guard.py. loose_heredocs() in bot_delegation_heredoc.py follows the same rules.
HEREDOC_RE = re.compile(
    r"^(?P<head>[^\n]*?)<<-?\s*[\\'\"]?(?P<tag>\w+)['\"]?(?P<tail>[^\n]*)\n"
    r"(?P<body>.*?)^\s*(?P=tag)\s*$",
    re.M | re.S,
)
CODE_REF_RE = re.compile(r"(?:~/|\$\{?HOME\}?/)code(?:/|$)")


# A word that can be `-i`, because the guard cannot read all of it. The text after `-e` and `-f` is not a flag.
HIDDEN_FLAG_RE = re.compile(rf"(?:-(?:[^\Wef]*|-(?:i[a-z-]*)?))?{UNREADABLE}")


def _has_in_place_flag(args, stop_on_eval=False):
    i = 0
    while i < len(args):
        a = args[i]
        if HIDDEN_FLAG_RE.match(a):
            return True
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


def analyze_shell(cmd, bot_dir, effective_cwd, helpers):
    """Analyze a shell command -> ('allowlist'|'deny_write'|'repo_read'|'other', detail).

    A command can have more than one reading. The strictest answer counts.
    """
    def read():
        try:
            return _analyze(cmd, Scan(bot_dir, helpers), str(effective_cwd), Stdin(), 0)
        except ValueError:  # UnreadableText, or a path that no system call takes, e.g. with a zero byte in it
            return ("deny_write", "command text that the guard cannot read")

    return split_too(read)


def _analyze(cmd, scan, cwd, stdin, depth, expands=True):
    """Analyze a command or an inner command, once for each place. Same result as analyze_shell.

    expands: false for an inner command, because expand() finds it in the command around it.
    """
    found = scan.answer((cmd, cwd, depth, stdin, expands), lambda: _analyze_once(readable(cmd), scan, cwd, stdin, depth, expands))
    return unmarked_too(cmd, found, lambda plain: _analyze(plain, scan, cwd, stdin, depth, expands))


def _analyze_once(cmd, scan, cwd, stdin, depth, expands):
    """Analyze a command. Same result as analyze_shell."""
    if depth > 4 or not cmd.strip():
        return ("other", None)
    *_, extract_subshells, mask_process_subs, tokenize_shell, split_segments = scan.helpers
    readers = output_readers(cmd) if expands else []  # first, because it refuses a command that takes too much time
    readings, nested, heredocs = read_command(cmd, extract_subshells, mask_process_subs, tokenize_shell)
    programs = set()
    for head, bodies in heredocs:
        if os.path.basename((tokenize_shell(head) or [""])[0]) in SHELL_NAMES:
            nested += bodies
            programs.update(bodies)
    bodies = [body for _, bodies in heredocs for body in bodies]
    outside = dict.fromkeys([*bodies, *stdin.bodies])
    expanded, inputs = expand(readers, tokenize_shell, split_segments, outside, scan.repeat)
    if heredocs or inputs:
        stdin = Stdin([*bodies, *inputs], stdin.bodies)
    found, folders = set(), {cwd: None}  # each folder that the command goes to, in order
    for words in readings:
        segments = split_segments(words)
        for split in splitters(words):
            cat, reason = _analyze_segments(segments, cmd, scan, cwd, stdin, depth, folders, split)
            if cat == "deny_write":
                return (cat, reason)
            found.add(cat)
    for reading in expanded:
        cat, reason = _analyze_expanded(reading, scan, cwd, stdin, depth, folders)
        if cat == "deny_write":
            return (cat, reason)
    for sub in dict.fromkeys(nested):
        for folder in folders:  # the inner command runs in one of them
            if sub in stdin.bodies and ("shell", folder, depth) in stdin.done:
                continue
            if folder != cwd:
                scan.repeat(len(sub))
            cat, reason = _analyze(sub, scan, folder, stdin, depth + 1, sub in programs)
            if cat == "deny_write":
                return (cat, reason)
            if folder == cwd:  # in the other folders only a write counts
                found.add(cat)
    return ("repo_read" if "repo_read" in found else "other" if "other" in found else "allowlist", None)


def _analyze_expanded(reading, scan, cwd, stdin, depth, folders):
    """Analyze one reading of expand(), where the text of the inner commands is in its place. Only a write counts here."""
    visited = []  # the folders of each command
    for lists, outer in reading:
        went = {}
        for segments in lists:
            words = [word for args, *_ in segments for word in args]
            for folder in [cwd] if outer is None else visited[outer]:
                if folder != cwd:
                    scan.repeat(sum(map(len, words)))
                went[folder] = None
                for split in splitters(words):
                    cat, reason = _analyze_segments(segments, None, scan, folder, stdin, depth, went, split)
                    if cat == "deny_write":
                        return (cat, reason)
        visited.append(went)
    folders.update(visited[0])
    return ("other", None)


def _analyze_segments(segments, cmd, scan, cwd, stdin, depth, folders, split):
    """Analyze the simple commands of one reading of `cmd`. Same result as analyze_shell.

    Adds each folder that the command goes to. split: how to read wrappers, see skip_wrappers().
    `cmd` is None when the text of inner commands is in the simple commands.
    """
    bot_dir, helpers = scan.bot_dir, scan.helpers
    resolve_path, is_under, croot, is_mem_scratch, is_read_allow, *_ = helpers
    shell_cwd, all_allow, has_repo_read = cwd, True, False
    prev_piped_allow = False
    for raw_words, out_r, in_r, sep_before in segments:
        seg_cwd = shell_cwd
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

        words, git_env_dirs, seg_cwd, in_shell = skip_wrappers(raw_words, seg_cwd, resolve_path, split)
        if not words:
            prev_piped_allow = False
            continue
        cmd_word, args = readable(words[0]), words[1:]
        base = os.path.basename(cmd_word)

        if base in ("cd", "pushd"):
            target = next((a for a in args if not a.startswith("-")), None)
            if target and target != "-":
                res = resolve_path(target, seg_cwd)
                if res is not None and in_shell:
                    shell_cwd = str(res)
                    folders[shell_cwd] = None
                    if is_under(res, croot):
                        all_allow, seg_allow = False, False
            prev_piped_allow = False
            continue

        if base in (".", "source"):  # `. /dev/stdin <<E`. Only a write counts here, the file itself is judged below
            for body in stdin.programs(scan, find_script_arg(args, "bash")[0], "shell", seg_cwd, depth):
                cat, reason = _analyze(body, scan, seg_cwd, Stdin(), depth + 1)
                if cat == "deny_write":
                    return (cat, reason)

        if base == "eval" or base in SHELL_NAMES:
            if base == "eval":
                is_c, inline, script_arg = True, eval_text(args), None
            else:
                script_arg, is_c, inline = find_script_arg(args, base)
            programs = [(text, stdin) for text in dict.fromkeys([inline or "", show(inline or "")])] if is_c else []
            programs += [(body, Stdin()) for body in stdin.programs(scan, script_arg, "shell", seg_cwd, depth)]
            for program, its_stdin in programs:
                cat, reason = _analyze(program, scan, seg_cwd, its_stdin, depth + 1)
                if cat == "deny_write":
                    return (cat, reason)
                has_repo_read = has_repo_read or cat == "repo_read"
                all_allow = all_allow and cat == "allowlist"
                seg_allow = seg_allow and cat == "allowlist"
            if not is_c and not scan.is_script(script_arg, seg_cwd):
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
            if is_c and inline and targets_code and cmd is not None and python_may_write(args, inline, cmd if depth == 0 else ""):
                return ("deny_write", "inline python write targeting ~/code/*")
            bodies = stdin.programs(scan, script_arg, "python", seg_cwd, *args)
            if program_writes([*bodies, inline] if is_c else bodies, args, seg_cwd, helpers):  # an argument can be the file
                return ("deny_write", "python program write targeting ~/code/*")
            if is_c or not scan.is_script(script_arg, seg_cwd):
                all_allow, seg_allow = False, False
            prev_piped_allow = seg_allow
            continue

        if scan.is_script(cmd_word, seg_cwd):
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
            readable(subcmd)  # it can also be `-C` and a folder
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
            fcat = scan.read_cmd(tuple(args), seg_cwd, out_allow)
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
