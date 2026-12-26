#!/usr/bin/env python3
"""Local git diff and repository helpers for hooks/loop1-plan-guard.py."""
import os
import subprocess

_HEX_CHARS = frozenset("0123456789abcdefABCDEF")


def _attr_env():
    env = dict(os.environ)
    env["GIT_ATTR_NOSYSTEM"] = "1"
    env.pop("GIT_ATTR_SOURCE", None)
    return env


def _valid_oid(oid):
    return isinstance(oid, str) and len(oid) in (40, 64) and set(oid) <= _HEX_CHARS


def _empty_tree_hash(cwd):
    """Return the empty tree object ID for the repository at `cwd`, or None on error."""
    try:
        p = subprocess.run(
            ["git", "-C", cwd, "hash-object", "-t", "tree", "--stdin"],
            input="",
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=_attr_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if p.returncode != 0:
        return None
    oid = p.stdout.strip()
    return oid if _valid_oid(oid) else None


def _git_diff(cwd, args, empty_tree=None):
    tree = _empty_tree_hash(cwd) if empty_tree is None else empty_tree
    if not _valid_oid(tree):
        return None
    try:
        return subprocess.run([
            "git", "-C", cwd, "-c", "diff.relative=false", "-c", "diff.renames=true", "-c", "diff.renameLimit=7000",
            "-c", "core.bigFileThreshold=512m", "-c", "core.attributesFile=" + os.devnull,
            "-c", "attr.tree=" + tree, "diff",
            "--diff-algorithm=myers", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none", "-O/dev/null", *args,
        ], capture_output=True, encoding="utf-8", errors="replace", env=_attr_env())
    except (OSError, subprocess.SubprocessError):
        return None


def _parse_numstat(stdout):
    fields, rows = iter(stdout.split("\0")), []
    for field in fields:
        if len(r := field.split("\t", 2)) == 3:
            if r[2]:
                names = (r[2],)
            else:
                old, new = next(fields, None), next(fields, None)
                if not old or not new:
                    return None
                names = (old, new)
            rows.append((names, int(r[0]) + int(r[1]) if r[0].isdigit() and r[1].isdigit() else 0))
    return rows


def _parse_copy_pairs(stdout):
    """(old, new) copy pairs from `git diff --name-status -z -C -C`, or None when malformed."""
    if not stdout:
        return []
    parts = stdout.split("\0")
    if parts and parts[-1] == "":
        parts.pop()
    pairs, i = [], 0
    while i < len(parts):
        status = parts[i]
        if not status:
            return None
        if status[0] in ("R", "C"):
            if i + 2 >= len(parts) or not parts[i + 1] or not parts[i + 2]:
                return None
            if status[0] == "C":
                pairs.append((parts[i + 1], parts[i + 2]))
            i += 3
        else:
            if i + 1 >= len(parts) or not parts[i + 1]:
                return None
            i += 2
    return pairs


def _diff_parts(cwd, base):
    """(numstat rows, copy pairs) of `git diff <base>...HEAD`, or None when git cannot say."""
    empty_tree = _empty_tree_hash(cwd)
    if empty_tree is None:
        return None
    for ref in ("refs/remotes/origin/" + base, base):
        p = _git_diff(cwd, ["--numstat", "-z", "-M", ref + "...HEAD"], empty_tree=empty_tree)
        if p is None:
            return None
        if p.returncode == 0:
            rows = _parse_numstat(p.stdout)
            ns = _git_diff(cwd, ["--name-status", "-z", "-C", "-C", ref + "...HEAD"], empty_tree=empty_tree)
            if rows is None or ns is None or ns.returncode != 0:
                return None
            pairs = _parse_copy_pairs(ns.stdout)
            return None if pairs is None else (rows, pairs)
    return None


def diff_rows(cwd, base):
    """(names, changed lines) per file of `git diff <base>...HEAD`, or None when git cannot say.
    Counts against origin/<base> first, then the local <base>. The hook does not fetch, so
    origin/<base> can be older than GitHub's base: a branch made from the newer commits counts
    too many lines, and one that deletes or rewrites them can count too few."""
    parts = _diff_parts(cwd, base)
    return None if parts is None else parts[0]


def default_base(cwd):
    try:
        p = subprocess.run(["git", "-C", cwd, "symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
                           capture_output=True, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return "main"
    return p.stdout.strip().removeprefix("origin/") if p.returncode == 0 and p.stdout.strip() else "main"


def _in_git_repo(cwd):
    try:
        p = subprocess.run(["git", "-C", cwd, "rev-parse", "--is-inside-work-tree"],
                           capture_output=True, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return False
    return p.returncode == 0 and p.stdout.strip() == "true"


def _local_review_lines(rule, rows, copies):
    is_prose = rule.is_prose
    extra = [((old, new), 0) for old, new in copies if not is_prose(old) and is_prose(new)]
    return rule.review_lines(rows + extra)
