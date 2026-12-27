#!/usr/bin/env python3
"""Read the branch that a `git` command makes.

hooks/branch-name-guard.py and hooks/loop1-plan-guard.py both call created_branch(),
so they read the same forms: checkout, switch, branch, and worktree add. `args` are
the words after `git`. The caller expands variables and resolves the -C folders.
"""
import os

_GIT_VFLAGS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--exec-path", "--config-env"}
_BRANCH_LIST_FLAGS = {
    "-d", "-D", "--delete", "-l", "--list", "-a", "--all", "-r", "--remotes",
    "--show-current", "--edit-description", "--unset-upstream", "-u",
    "--set-upstream-to", "--merged", "--no-merged", "--contains",
    "--no-contains", "--points-at", "--sort", "--format", "-h", "--help",
}
_BRANCH_LIST_PFX = ("--set-upstream-to=", "--merged=", "--no-merged=", "--contains=", "--no-contains=", "--points-at=", "--sort=", "--format=")
_BRANCH_MOVE_FLAGS = {"-m", "-M", "--move", "-c", "-C", "--copy"}


def _short_bundle_value(args, i, targets):
    arg = args[i]
    if not (arg.startswith("-") and not arg.startswith("--") and len(arg) >= 2):
        return None, i
    for idx, ch in enumerate(arg[1:], 1):
        if ch in targets:
            rest = arg[idx + 1:]
            if rest:
                return rest, i + 1
            if i + 1 < len(args):
                return args[i + 1], i + 2
            return "", i + 1
    return None, i


def _scan_create_flag(args, long_flags, short_flags, skip_flags):
    """The value of the last create flag, which is the one git takes, else None."""
    found, i = None, 0
    while i < len(args):
        a = args[i]
        if a == "--":
            break
        if a in long_flags and i + 1 < len(args):
            found, i = args[i + 1], i + 2
        elif a.startswith(tuple(flag + "=" for flag in long_flags)):
            found, i = a.split("=", 1)[1], i + 1
        elif a in skip_flags:
            i += 2
        else:
            val, after = _short_bundle_value(args, i, short_flags)
            found, i = (found, i + 1) if val is None else (val, after)
    return found


def _check_branch(args):
    is_move = False
    pos, i = [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            pos.extend(args[i + 1:])
            break
        if a in _BRANCH_LIST_FLAGS or a.startswith(_BRANCH_LIST_PFX):
            return None
        if a in _BRANCH_MOVE_FLAGS:
            is_move = True
            i += 1
            continue
        if a.startswith("-") and not a.startswith("--") and len(a) > 1:
            if any(c in "dDlaru" for c in a[1:]):
                return None
            if any(c in "mMcC" for c in a[1:]):
                is_move = True
            i += 1
            continue
        if a.startswith("--"):
            i += 1
            continue
        pos.append(a)
        i += 1
    if not pos:
        return None
    return pos[-1] if is_move else pos[0]


def _first_word(args, skip_flags):
    """The first word that is no flag and no value of a flag in skip_flags, or None."""
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            return args[i + 1] if i + 1 < len(args) else None
        if not a.startswith("-"):
            return a
        i += 2 if a in skip_flags else 1
    return None


def split_git(args):
    """(subcommand, its arguments, the -C folders in order), past git's global options."""
    i, folders = 0, []
    while i < len(args):
        a = args[i]
        if a == "-C" and i + 1 < len(args):
            folders.append(args[i + 1])
            i += 2
        elif a.startswith("-C") and len(a) > 2:
            folders.append(a[2:])
            i += 1
        elif a in _GIT_VFLAGS:
            i += 2
        elif a.startswith("-"):
            i += 1
        else:
            break
    if i >= len(args):
        return "", [], folders
    return args[i], args[i + 1:], folders


def created_branch(args):
    """(the branch name the command makes or None, the -C folders)."""
    sub, rest, folders = split_git(args)
    target = None
    if sub == "checkout":
        target = _scan_create_flag(rest, ("--orphan",), ("b", "B"), ("--conflict", "--pathspec-from-file"))
    elif sub == "switch":
        target = _scan_create_flag(rest, ("--create", "--force-create", "--orphan"), ("c", "C"), ("--conflict",))
    elif sub == "branch":
        target = _check_branch(rest)
    elif sub == "worktree" and rest and rest[0] == "add":
        target = _scan_create_flag(rest[1:], (), ("b", "B"), ("--reason",))
        if target is None and "--orphan" in rest:
            # --orphan takes no value here: git names the branch after the folder.
            path = _first_word(rest[1:], ("--reason",))
            target = os.path.basename(path.rstrip("/")) if path else None
    return target, folders
