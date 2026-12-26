#!/usr/bin/env python3
"""Local git diff and repository helpers for hooks/loop1-plan-guard.py."""
import os
import subprocess

from gh_shell_lib import normalize_repo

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


def _diff_parts(cwd, base, head="HEAD", remote="origin"):
    """(numstat rows, copy pairs) of `git diff <base>...<head>`, or None when git cannot say."""
    if not base or base.startswith("-") or not head or head.startswith("-"):
        return None
    empty_tree = _empty_tree_hash(cwd)
    if empty_tree is None:
        return None
    refs = ("refs/remotes/" + remote + "/" + base,)
    if remote == "origin":
        refs += (base,)
    for ref in refs:
        rev = ref + "..." + head
        p = _git_diff(cwd, ["--numstat", "-z", "-M", rev], empty_tree=empty_tree)
        if p is None:
            return None
        if p.returncode == 0:
            rows = _parse_numstat(p.stdout)
            ns = _git_diff(cwd, ["--name-status", "-z", "-C", "-C", rev], empty_tree=empty_tree)
            if rows is None or ns is None or ns.returncode != 0:
                return None
            pairs = _parse_copy_pairs(ns.stdout)
            return None if pairs is None else (rows, pairs)
    return None


def diff_rows(cwd, base, head="HEAD", remote="origin"):
    """(names, changed lines) per file of `git diff <base>...<head>`, or None when git cannot say.
    Counts against <remote>/<base> first, then the local <base> when remote is origin. The hook does
    not fetch, so <remote>/<base> can be older than GitHub's base: a branch made from the newer
    commits counts too many lines, and one that deletes or rewrites them can count too few."""
    parts = _diff_parts(cwd, base, head=head, remote=remote)
    return None if parts is None else parts[0]


def repo_remotes(cwd):
    """Return {remote_name: normalized_owner_repo} for every fetch remote in `cwd`."""
    try:
        p = subprocess.run(
            ["git", "-C", str(cwd), "remote", "-v"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if p.returncode != 0:
        return {}
    remotes = {}
    for line in p.stdout.splitlines():
        name, sep, rest = line.partition("\t")
        url, mark, _ = rest.rpartition(" (fetch)")
        if not sep or not name or not mark or name in remotes:
            continue
        remotes[name] = normalize_repo(url)
    return remotes


def match_remote(remotes, target):
    """Return the checkout remote matching normalized `target`, preferring `origin`."""
    if not target:
        return None
    if remotes.get("origin") == target:
        return "origin"
    for name, repo in remotes.items():
        if repo == target:
            return name
    return None


def _ref_exists(cwd, ref):
    try:
        p = subprocess.run(
            ["git", "-C", str(cwd), "rev-parse", "--verify", "--quiet", ref + "^{commit}"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return p.returncode == 0


def _is_ancestor(cwd, older, newer):
    try:
        p = subprocess.run(
            ["git", "-C", str(cwd), "merge-base", "--is-ancestor", older, newer],
            capture_output=True, encoding="utf-8", errors="replace", timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return p.returncode == 0


def _owner_remotes(remotes, owner, base_remote):
    want = owner.lower()
    base_repo = remotes.get(base_remote) or ""
    base_name = base_repo.partition("/")[2]
    hits = [
        (name, repo) for name, repo in remotes.items()
        if repo and repo.partition("/")[0] == want
    ]
    hits.sort(key=lambda item: (
        0 if base_name and item[1].partition("/")[2] == base_name else 1,
        0 if item[0] == "origin" else 1,
    ))
    return [name for name, _ in hits]


def resolve_head_ref(cwd, head, remotes, base_remote="origin"):
    """Resolve a `gh pr create --head` value to a local git commit ref, or None."""
    if not head or head.startswith("-"):
        return None
    if head == "HEAD" or head.endswith("$"):
        return "HEAD" if _ref_exists(cwd, "HEAD") else None
    if "$" in head or "`" in head:
        return None
    if ":" in head:
        owner, _, branch = head.partition(":")
        if not owner or not branch or ":" in branch or branch.startswith("-"):
            return None
        matches = _owner_remotes(remotes, owner, base_remote)
        if not matches:
            return None
        remote_refs = ["refs/remotes/%s/%s" % (name, branch) for name in matches]
        local_ref = ("refs/heads/" + branch) if "origin" in matches else None
    else:
        remote_refs = ["refs/remotes/%s/%s" % (base_remote, head)]
        local_ref = "refs/heads/" + head
    remote_ref = next((ref for ref in remote_refs if _ref_exists(cwd, ref)), None)
    has_local = bool(local_ref and _ref_exists(cwd, local_ref))
    if remote_ref:
        return local_ref if has_local and _is_ancestor(cwd, remote_ref, local_ref) else remote_ref
    return local_ref if has_local else None


def _remote_head_branch(cwd, remote):
    try:
        p = subprocess.run(
            ["git", "-C", str(cwd), "symbolic-ref", "--short", "refs/remotes/%s/HEAD" % remote],
            capture_output=True, encoding="utf-8", errors="replace", timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if p.returncode != 0 or not p.stdout.strip():
        return ""
    return p.stdout.strip().removeprefix(remote + "/")


def default_base(cwd, remote="origin"):
    branch = _remote_head_branch(cwd, remote)
    if branch:
        return branch
    if remote != "origin":
        origin_br = _remote_head_branch(cwd, "origin")
        if origin_br and _ref_exists(cwd, "refs/remotes/%s/%s" % (remote, origin_br)):
            return origin_br
    return "main"


def select_pr_refs(cwd, target, head, base):
    """Resolve target remote, head ref, and diff parts for a local `gh pr create`."""
    remotes = repo_remotes(cwd)
    matched = match_remote(remotes, target)
    base_remote = matched or "origin"
    gate_repo = target or remotes.get("origin")
    if target and remotes and matched is None:
        return "ticket", gate_repo, base_remote, None
    in_git = _in_git_repo(cwd)
    head_ref = "HEAD"
    if head is not None:
        if not in_git:
            return "non_git", gate_repo, base_remote, None
        head_ref = resolve_head_ref(cwd, head, remotes, base_remote=base_remote)
        if head_ref is None:
            return "ticket", gate_repo, base_remote, None
    parts = _diff_parts(cwd, base or default_base(cwd, remote=base_remote), head=head_ref, remote=base_remote)
    if parts is None:
        if not in_git:
            return "non_git", gate_repo, base_remote, None
        return ("ticket" if base_remote != "origin" else "unknown"), gate_repo, base_remote, None
    return "diff", gate_repo, base_remote, parts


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
