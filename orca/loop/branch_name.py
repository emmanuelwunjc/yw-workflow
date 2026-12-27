#!/usr/bin/env python3
"""The one place for ticket branches: their names, and the hold that marks a ticket taken.

Reads allowed types, label-to-type mappings, slug bounds and the old ticket-<n>
prefix from hooks/branch_names.json so rules live in one place.

    branch_name.py --repo <owner/name> --ticket <n>     print the derived name
    branch_name.py --take --project <p> --ticket <n>    link that branch to the ticket and
                                                        print it. Exit 1 when it is taken.
    branch_name.py --ensure --project <p> --ticket <n>  for start.sh: print
                                                        "held|took <held> <worktree branch>"

A ticket is held by its linked branch, or by the head of an open PR that closes it.
An old ticket-<n> branch on GitHub, linked or not, also means taken.
"""
import argparse
import importlib.util
import json
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_FILE = ROOT / "hooks" / "branch_names.json"
GUARD_FILE = ROOT / "hooks" / "branch-name-guard.py"
_PAD_WORDS = ("work", "item", "task")
# A name with only these characters is one plain argument to git and to a shell.
SAFE_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+@=-]*")
TICKET = re.compile(r"#?([1-9][0-9]*)")


def load_config(path=DATA_FILE):
    """Load branch naming rules and label mappings from hooks/branch_names.json."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def pick_type(labels, cfg):
    """Map issue type labels to a branch type, falling back to default_type."""
    label_set = {str(lbl).strip().lower() for lbl in (labels or []) if lbl}
    for key, btype in (cfg.get("label_types") or {}).items():
        if key.lower() in label_set:
            return btype
    return cfg.get("default_type", "feat")


def make_slug(title, cfg):
    """Build a lowercase ASCII kebab-case slug within configured word and length bounds."""
    s = cfg["slug"]
    min_words = int(s["min_words"])
    max_words = int(s["max_words"])
    max_len = int(s["max_length"])
    first_re = re.compile(f"^{s['word_first_pattern']}$")

    ascii_title = (
        unicodedata.normalize("NFKD", title or "")
        .encode("ascii", "ignore")
        .decode("ascii")
        .lower()
    )
    words = re.findall(r"[a-z0-9]+", ascii_title)
    if words and not first_re.match(words[0]):
        words.insert(0, "task")
    words = words[:max_words]

    pad_idx = 0
    while len(words) < min_words:
        cand = _PAD_WORDS[pad_idx % len(_PAD_WORDS)]
        pad_idx += 1
        if not words and not first_re.match(cand):
            continue
        words.append(cand)

    while len("-".join(words)) > max_len and len(words) > min_words:
        words.pop()

    while len("-".join(words)) > max_len:
        best_i, best_len = -1, 1
        for i in range(len(words) - 1, -1, -1):
            w = words[i]
            if len(w) <= 1 or (i == 0 and not first_re.match(w[:-1])):
                continue
            if len(w) > best_len:
                best_len = len(w)
                best_i = i
        if best_i == -1:
            words[0] = words[0][1:] if len(words[0]) > 1 and first_re.match(words[0][1:]) else "w"
        else:
            words[best_i] = words[best_i][:-1]

    return "-".join(words)


def _load_guard():
    spec = importlib.util.spec_from_file_location("branch_name_guard", GUARD_FILE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def derive_branch(title, labels, ticket=None, cfg=None):
    """Return a validated branch name <type>/<ticket>-<slug> (or <type>/<slug>)."""
    cfg = load_config() if cfg is None else cfg
    btype = pick_type(labels, cfg)
    slug = make_slug(title, cfg)
    branch = f"{btype}/{ticket}-{slug}" if ticket else f"{btype}/{slug}"
    guard = _load_guard()
    if not guard.is_valid_branch(branch, guard.build_spec(cfg)):
        raise ValueError(f"derived branch '{branch}' does not match branch_names.json")
    return branch


def safe_ref(name):
    """Return a branch name that is safe as a git argument and in a worker brief, else raise RuntimeError."""
    if not SAFE_REF.fullmatch(name):
        why = "it must start with a letter or digit, then hold only letters, digits and . _ / + @ = -"
    elif subprocess.run(["git", "check-ref-format", "--branch", name], capture_output=True).returncode:
        why = "git check-ref-format refuses it"
    else:
        return name
    raise RuntimeError(f"unsafe branch name {name!r}: {why}. Please rename the branch")


def _gh(*args, cwd=None):
    res = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd)
    if res.returncode:
        raise RuntimeError(f"gh {' '.join(args[:2])} failed: {res.stderr.strip()[:500]}")
    return res.stdout


def legacy_refs_path(repo, cfg=None):
    """The REST path that lists every old ticket-<n> branch of a repo."""
    cfg = load_config() if cfg is None else cfg
    return f"repos/{repo}/git/matching-refs/heads/{cfg['legacy_ticket_prefix']}"


def legacy_branches(refs, cfg=None):
    """Map ticket number to its old ticket-<n> branch, from the matching-refs JSON."""
    cfg = load_config() if cfg is None else cfg
    pattern = re.compile(f"refs/heads/({re.escape(cfg['legacy_ticket_prefix'])}({cfg['ticket_pattern']}))")
    return {int(m[2]): m[1] for m in (pattern.fullmatch(r["ref"]) for r in refs) if m}


def held_branches(repo, ticket):
    """The branches that hold a ticket now: linked ones, else heads of open PRs that close it."""
    linked = [line.split("\t")[0] for line in _gh("issue", "develop", "--list", ticket, "-R", repo).splitlines() if line]
    if linked:
        return linked
    prs = json.loads(_gh("pr", "list", "-R", repo, "--state", "open", "--limit", "200",
                         "--json", "closingIssuesReferences,headRefName,isCrossRepository"))
    # A fork's branch is not on origin, and an outsider names it: it never reaches a worker brief.
    return [p["headRefName"] for p in prs
            if not p.get("isCrossRepository") and any(str(i["number"]) == ticket for i in p.get("closingIssuesReferences") or [])]


def take(proj, ticket):
    """Link a new conforming branch to a free ticket and return its name."""
    repo = proj["repo"]
    old = legacy_branches(json.loads(_gh("api", legacy_refs_path(repo)))).get(int(ticket))
    holders = held_branches(repo, ticket) or ([old] if old else [])
    if holders:
        raise RuntimeError(f"#{ticket} is taken by {' '.join(holders)}")
    branch = derive_branch(*fetch_issue(repo, ticket), ticket=ticket)
    refs = json.loads(_gh("api", f"repos/{repo}/git/matching-refs/heads/{branch}"))
    if any(r["ref"] == f"refs/heads/{branch}" for r in refs):
        # gh issue develop on an existing name can reset it and close its PR.
        raise RuntimeError(f"#{ticket}: {branch} is already on GitHub, delete or link it by hand")
    git_dir = proj.get("git_dir")  # gh issue develop fails outside a git folder, also with -R
    _gh("issue", "develop", ticket, "-R", repo, "--name", branch, "--base", proj.get("base", "main"),
        cwd=git_dir if git_dir and Path(git_dir).is_dir() else None)
    return branch


def ensure(proj, ticket):
    """For start.sh: (held|took, the ticket's branch, a conforming name for the new worktree)."""
    holders = held_branches(proj["repo"], ticket)
    if len(holders) > 1:
        raise RuntimeError(f"#{ticket} has more than one branch: {' '.join(holders)}")
    how, branch = ("held", safe_ref(holders[0])) if holders else ("took", take(proj, ticket))
    guard = _load_guard()
    if guard.is_valid_branch(branch, guard.build_spec(load_config())):
        return how, branch, branch
    return how, branch, derive_branch(*fetch_issue(proj["repo"], ticket), ticket=ticket)


def _parse_issue_json(raw):
    data = json.loads(raw)
    title = data.get("title") or ""
    labels = [
        lbl.get("name") if isinstance(lbl, dict) else str(lbl)
        for lbl in (data.get("labels") or [])
    ]
    return title, [lbl for lbl in labels if lbl]


def fetch_issue(repo, ticket):
    """Fetch issue title and label names via gh issue view."""
    res = subprocess.run(
        ["gh", "issue", "view", str(ticket), "-R", repo, "--json", "labels,title"],
        capture_output=True,
        text=True, encoding="utf-8", errors="replace",
    )
    if res.returncode != 0:
        raise RuntimeError(f"gh issue view #{ticket} failed: {res.stderr.strip()}")
    return _parse_issue_json(res.stdout)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Derive a conforming branch name for a GitHub ticket.")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--take", action="store_true", help="Link the branch to a free ticket")
    mode.add_argument("--ensure", action="store_true", help="Read the ticket's branch, or take one")
    ap.add_argument("--project", default="", help="Project in projects.json (with --take or --ensure)")
    ap.add_argument("--repo", "-R", help="GitHub repo (owner/name)")
    ap.add_argument("--ticket", "-t", help="Numeric ticket ID")
    ap.add_argument("--issue-json", help="JSON from `gh issue view --json labels,title`")
    ap.add_argument("--title", help="Issue title (skips gh)")
    ap.add_argument("--labels", default="", help="Comma-separated label names (used with --title)")
    args = ap.parse_args(argv)

    match = TICKET.fullmatch(args.ticket or "")
    if args.ticket and not match:
        ap.error(f"--ticket needs a positive whole number, got: {args.ticket}")
    ticket = match[1] if match else None
    if args.take or args.ensure:
        if not ticket:
            ap.error("--take and --ensure need --ticket")
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import projects

        proj = projects.project(args.project)
        try:
            print(take(proj, ticket) if args.take else " ".join(ensure(proj, ticket)))
        except RuntimeError as exc:
            sys.exit(f"branch_name: {exc}")
        return
    if args.issue_json is not None:
        title, labels = _parse_issue_json(args.issue_json)
    elif args.title is not None:
        title = args.title
        labels = [x.strip() for x in args.labels.split(",") if x.strip()]
    elif args.repo and ticket:
        title, labels = fetch_issue(args.repo, ticket)
    else:
        ap.error("pass --issue-json, --title, or both --repo and --ticket")

    print(derive_branch(title, labels, ticket=ticket))


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    main()
