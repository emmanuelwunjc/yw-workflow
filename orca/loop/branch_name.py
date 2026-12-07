#!/usr/bin/env python3
"""Derive a conforming <type>/<ticket>-<slug> branch name from a GitHub issue.

Reads allowed types, label-to-type mappings, and slug bounds from
hooks/branch_names.json so rules live in one place.
"""
import argparse
import json
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_FILE = ROOT / "hooks" / "branch_names.json"
_PAD_WORDS = ("work", "item", "task")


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


def _branch_regex(cfg):
    types_alt = "|".join(re.escape(t) for t in cfg["types"])
    ticket = cfg["ticket_pattern"]
    s = cfg["slug"]
    w1, w = s["word_first_pattern"], s["word_pattern"]
    rmin, rmax = int(s["min_words"]) - 1, int(s["max_words"]) - 1
    return re.compile(rf"^(?:{types_alt})/(?:{ticket}-)?(?P<slug>{w1}(?:-{w}){{{rmin},{rmax}}})$")


def derive_branch(title, labels, ticket=None, cfg=None):
    """Return a validated branch name <type>/<ticket>-<slug> (or <type>/<slug>)."""
    cfg = load_config() if cfg is None else cfg
    btype = pick_type(labels, cfg)
    slug = make_slug(title, cfg)
    branch = f"{btype}/{ticket}-{slug}" if ticket else f"{btype}/{slug}"
    m = _branch_regex(cfg).match(branch)
    if not m or len(m.group("slug")) > int(cfg["slug"]["max_length"]):
        raise ValueError(f"derived branch '{branch}' does not match branch_names.json")
    return branch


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
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"gh issue view #{ticket} failed: {res.stderr.strip()}")
    return _parse_issue_json(res.stdout)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Derive a conforming branch name for a GitHub ticket.")
    ap.add_argument("--repo", "-R", help="GitHub repo (owner/name)")
    ap.add_argument("--ticket", "-t", help="Numeric ticket ID")
    ap.add_argument("--issue-json", help="JSON from `gh issue view --json labels,title`")
    ap.add_argument("--title", help="Issue title (skips gh)")
    ap.add_argument("--labels", default="", help="Comma-separated label names (used with --title)")
    args = ap.parse_args(argv)

    ticket = str(args.ticket).lstrip("#") if args.ticket else None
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
    main()
