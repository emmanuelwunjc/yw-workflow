"""Merge trial for the free work check (yw-workflow #389). free_tickets.py calls lines().

Input per FREE ticket: its `Files:` line only (owner, 2026-12-02), e.g.
    Files: scripts/foo.py (`bar`, `Box.lid`), docs/x.md
For each named .py file that an open PR also changes, and each backticked function, class or
top-level variable found in it:
  1. base = merge-base of origin/<base branch> and the PR head: the last commit without the PR.
  2. Build a commit on base that changes every line of those definitions, and nothing else.
  3. `git merge-tree --write-tree` of that commit and the PR head. Exit 0: clean. Exit 1: clash.
Everything else is unknown, and the file rule stays: no `Files:` line, no name found, a file that is
no .py file, a head that cannot be fetched or is already in the base, any other git error.
The trial writes loose objects (and fetches) into git_dir. It never touches its checkout or index.

ponytail: "clean" means clean on the named names. A file or name the line does not list can still
conflict: the later PR resolves it when it merges the base. Python only (ast): add another language
when its tickets name functions.
"""
import ast
import os
import re
import subprocess
import tempfile

CALL_SECS = 300
ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_AUTHOR_NAME": "trial", "GIT_AUTHOR_EMAIL": "trial@invalid",
       "GIT_COMMITTER_NAME": "trial", "GIT_COMMITTER_EMAIL": "trial@invalid"}


class Unknown(Exception):
    pass


def git(repo, *args, data=None, env=None, ok=(0,)):
    try:
        out = subprocess.run(["git", "-C", repo, *args], input=data, capture_output=True, timeout=CALL_SECS,
                             env={**os.environ, **ENV, **(env or {})})
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Unknown(f"git {args[0]}: {e}")
    if out.returncode not in ok:
        err = out.stderr.decode(errors="replace").strip().replace("\n", " ")[:200]
        raise Unknown(f"git {args[0]} exit {out.returncode}: {err}")
    return out


def sha(repo, *args):
    return git(repo, *args).stdout.decode().strip()


def files_line(body):
    return " ".join(re.findall(r"^Files:(.*)$", body, re.M))


def names_path(line, path):
    return re.search(rf"(?<![\w./-]){re.escape(path)}(?![\w/-]|\.\w)", line)


def spans(source, names):
    """(first, last) line numbers of each definition in source whose name, or Class.name, is in names."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    found = []

    def walk(node, owner):
        for c in ast.iter_child_nodes(node):
            if isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if c.name in names or f"{owner}{c.name}" in names:
                    found.append((min([c.lineno, *(d.lineno for d in c.decorator_list)]), c.end_lineno))
                walk(c, f"{c.name}.")
            else:
                if not owner and isinstance(c, (ast.Assign, ast.AnnAssign)):
                    targets = c.targets if isinstance(c, ast.Assign) else [c.target]
                    if any(isinstance(t, ast.Name) and t.id in names for t in targets):
                        found.append((c.lineno, c.end_lineno))
                walk(c, owner)

    walk(tree, "")
    return found


def trial(repo, base, head, path, names):
    """'clash', 'clean', or None when no name is found in path at base. Raises Unknown on a git error."""
    entry = sha(repo, "ls-tree", base, "--", path).split()
    if not entry or not path.endswith(".py"):
        return None
    source = git(repo, "cat-file", "blob", entry[2]).stdout
    found = spans(source, names)
    if not found:
        return None
    text = source.splitlines(keepends=True)
    for i in {i for first, last in found for i in range(first - 1, last)}:
        bare = text[i].rstrip(b"\r\n")
        text[i] = bare + b"  # trial" + text[i][len(bare):]
    with tempfile.TemporaryDirectory() as tmp:
        index = {"GIT_INDEX_FILE": os.path.join(tmp, "index")}
        blob = git(repo, "hash-object", "-w", "--stdin", data=b"".join(text)).stdout.decode().strip()
        git(repo, "read-tree", base, env=index)
        git(repo, "update-index", "--cacheinfo", f"{entry[0]},{blob},{path}", env=index)
        tree = git(repo, "write-tree", env=index).stdout.decode().strip()
    later = sha(repo, "commit-tree", tree, "-p", base, "-m", "trial")
    return "clash" if git(repo, "merge-tree", "--write-tree", later, head, ok=(0, 1)).returncode else "clean"


def fetch(repo, base_branch, pr):
    """(base commit, head commit) of one PR's trial."""
    head = pr["headRefOid"]
    git(repo, "fetch", "-q", "--no-tags", "--no-write-fetch-head", "origin",
        f"+refs/heads/{base_branch}:refs/remotes/origin/{base_branch}", f"refs/pull/{pr['number']}/head")
    base = sha(repo, "merge-base", f"refs/remotes/origin/{base_branch}", head)
    if base == head:
        raise Unknown(f"its head is already in {base_branch}")
    return base, head


def lines(repo, base_branch, prs, tickets, shared, branch_files):
    """The UNKNOWN, CLASH and TRIAL-CLEAN lines. tickets: (number, body) of each FREE ticket."""
    holders = {}
    for p in prs:
        for f in p["files"] or []:
            holders.setdefault(f["path"], []).append(p)
    fetched, unknown, clash, clean = {}, {}, [], []
    for n, body in tickets:
        line = files_line(body)
        names = {t.removesuffix("()") for t in re.findall(r"`([^`]+)`", line)}
        if not names:
            continue
        for path in sorted(holders):
            if path in shared or not path.endswith(".py") or not names_path(line, path):
                continue
            verdicts = []
            for p in holders[path]:
                num = p["number"]
                try:
                    if num not in fetched:
                        try:
                            fetched[num] = fetch(repo, base_branch, p)
                        except Unknown as e:
                            fetched[num] = e
                    if isinstance(fetched[num], Unknown):
                        raise fetched[num]
                    verdicts.append(trial(repo, *fetched[num], path, names))
                except Unknown as e:
                    unknown.setdefault(num, str(e))
                    verdicts.append(None)
                if verdicts[-1] == "clash":
                    clash.append(f"CLASH: #{n} PR #{num} {path}")
            if path not in branch_files and all(v == "clean" for v in verdicts):
                clean.append(f"TRIAL-CLEAN: #{n} {path} " + ", ".join(f"PR #{p['number']}" for p in holders[path]))
    return [f"UNKNOWN: PR #{p} {why}" for p, why in sorted(unknown.items())] + clash + clean
