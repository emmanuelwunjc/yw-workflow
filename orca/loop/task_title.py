#!/usr/bin/env python3
"""The department word at the start of a worker's task title, e.g. "[QA] Test the export" (#926).

usage: task_title.py make --role worker|reviewer --spec-file <f> [--title <t>] [--ticket <n> --repo <o/r>] [--pr <n>]
`make` prints the title and writes warnings to stderr. start.sh calls it. failover.py calls resumed().
The patrol and slot readers call is_review(). The words and limits are in task_titles.json.
Exit 1: no title, because the words file is bad. A title never stops a start.
"""
import argparse
import functools
import json
import os
import re
import subprocess
import sys
import unicodedata

WORDS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "task_titles.json")
TAG_RE = re.compile(r"^\[([^\[\]\s:]+)\]\s*")
# A reviewer by its title text, as review-spec.sh and reviewer specs write it.
REVIEW_TEXT_RE = re.compile(
    r"^(review(?:\s+of|:)?\s+pr[\s_#-]*\d+\b|fix\s+round\b)|adversarial review|\breviewer\b",
    re.I,
)
TYPE_RE = re.compile(r"^[a-z]+(\([^)]*\))?!?:\s*")
# What live_clash.py reads as a ticket, a PR or a lock.
REF_RE = re.compile(r"\[lock:[^\]]*\]?|(?<![\w.-])lock:[^\s)\]]+|\bPR[\s_#-]*(\d+)\b|#(\d+)", re.I)
ROUND = r"(, round \d+)?\)"  # "(#12, round 2)", as the Plain titles rule shows it
OWN_SUFFIX_RE = re.compile(r"\s*\(#\d+" + ROUND + "$")
REVIEWED_RE = re.compile(r"\b(?:review(?:\s+of|:)?|fix\s+round\s+of)\s+pr[\s_#-]*(\d+)\b", re.I)
SPEC_REVIEW_RE = re.compile(r"^(?:review(?:\s+of|:)?|fix\s+round\s+of)\s+pr[\s_#-]*(\d+)\b", re.I)
PR_NUM_RE = re.compile(r"\bPR[\s_#-]*(\d+)\b", re.I)
RESUME = "Resume the stopped work"


def warn(text):
    print(f"WARNING: task title: {text}", file=sys.stderr)


@functools.lru_cache(maxsize=None)
def settings():
    with open(WORDS, encoding="utf-8") as fh:
        cfg = json.load(fh)
    texts = [*cfg["words"], cfg["worker"], cfg["reviewer"]]
    limits = [cfg[k] for k in ("min_words", "max_words", "max_chars")]
    if not (isinstance(cfg["words"], list) and all(isinstance(t, str) and t for t in texts)
            and all(isinstance(n, int) and n > 0 for n in limits)):
        raise ValueError(f"bad values in {WORDS}")
    return cfg


def clean(text):
    """No control characters, and all white space as one space."""
    kept = "".join(c for c in str(text or "") if c.isspace() or unicodedata.category(c)[0] != "C")
    return " ".join(kept.split())


def split(title):
    """(word or "", the text after it)."""
    m = TAG_RE.match(title)
    return (m[1], title[m.end():]) if m else ("", title)


def is_review(title):
    """True: a reviewer. False: the worker word, so read no other text. None: the title does not say."""
    word, rest = split(str(title or ""))
    try:
        cfg = settings()
        if word.lower() == cfg["reviewer"].lower():
            return True
        if word.lower() == cfg["worker"].lower():
            return False
    except (OSError, ValueError, KeyError, TypeError):
        pass  # A bad words file must not stop a patrol: the text pattern still reads the title.
    return True if REVIEW_TEXT_RE.search(rest) else None


def check(title, word):
    cfg = settings()
    if word.lower() not in [w.lower() for w in cfg["words"]]:
        warn(f"unknown word [{word}], the words are in {WORDS}")
    if not cfg["min_words"] <= len(title.split()) <= cfg["max_words"] or len(title) > cfg["max_chars"]:
        warn(f"{title!r} is not {cfg['min_words']} to {cfg['max_words']} words "
             f"and at most {cfg['max_chars']} characters")


def given(role_word, title, suffix=""):
    """A title that a person or agent typed: its word and text stay. Nothing is cut."""
    word, rest = split(clean(title))
    if not word:
        warn(f"no department word, [{role_word}] is added")
        word = role_word
    has_it = suffix and re.search(re.escape(suffix[:-1]) + ROUND, rest)
    out = f"[{word}] {rest}" + (f" {suffix}" if suffix and not has_it else "")
    check(out, word)
    return out


def _cut(text, room, chars):
    if room <= 0 or chars <= 0:
        return ""
    return " ".join(text.split()[:room])[:chars].rstrip(" ,;:.-([")


def made(word, text, own="", suffix="", issue=False, keep_pr=None):
    """A title from an issue, a spec or an old title: cut to the limits, with no number but its own."""
    cfg = settings()
    body = split(clean(text))[1]
    if issue:
        body = split(TYPE_RE.sub("", body))[1]
    before = None
    while body != before:  # a removal can join "PR" and a number: "PR (#3) 12"
        before = body
        body = REF_RE.sub(lambda m: m[0] if own and own in (m[1], m[2]) else "", body)
        body = clean(re.sub(r"[(\[][\s,;:#-]*[)\]]", "", body))
    body = re.sub(r"^(review):\s*(?=pr[\s_#-]*\d+\b)", r"\1 ", body, flags=re.I)
    room = cfg["max_words"] - 1 - len(suffix.split())
    chars = cfg["max_chars"] - len(f"[{word}] ") - (len(suffix) + 1 if suffix else 0)
    cut = _cut(body, room, chars)
    if keep_pr is None:
        keep_pr = word.lower() == cfg["reviewer"].lower()
    if keep_pr and own and not re.search(rf"\bPR[\s_#-]*{re.escape(own)}\b", cut, re.I):
        tag = f"PR {own}"
        tag_words = len(tag.split())
        if room >= tag_words and chars >= len(tag):
            stripped = re.sub(rf"\bPR[\s_#-]*{re.escape(own)}\b|(?<!\w)#{re.escape(own)}\b", "", body, flags=re.I)
            stripped = clean(re.sub(r"[(\[][\s,;:#-]*[)\]]", "", stripped))
            prefix = _cut(stripped, room - tag_words, chars - len(tag) - 1)
            cut = f"{prefix} {tag}".strip()
    out = " ".join(x for x in (f"[{word}]", cut[:1].upper() + cut[1:], suffix) if x)
    check(out, word)
    return out


def resumed(role, old_title):
    """The title of a worker that failover.py starts again. It keeps the old word."""
    cfg = settings()
    word, rest = split(clean(old_title))
    if not rest:
        return f"[{word or cfg[role]}] {RESUME}"
    if not word:
        warn(f"no department word, [{cfg[role]}] is added")
        word = cfg[role]
    tail = OWN_SUFFIX_RE.search(rest)
    body = rest[:tail.start()] if tail else rest
    suffix = tail[0].strip() if tail else ""
    is_rev = role == "reviewer" or is_review(f"[{word}] {body}") is True
    reviewed = (REVIEWED_RE.search(body) or PR_NUM_RE.search(body)) if is_rev else None
    return made(word, body, own=reviewed[1] if reviewed else "", suffix=suffix, keep_pr=is_rev)


def issue_title(ticket, repo):
    try:
        out = subprocess.run(["gh", "issue", "view", ticket, "-R", repo, "--json", "title"],
                             capture_output=True, encoding="utf-8", errors="replace", timeout=30, check=True)
        return clean(json.loads(out.stdout)["title"])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return ""


def first_line(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return next((line.strip() for line in fh if line.strip()), "")


def make(role, spec_file, title="", ticket="", repo="", pr=""):
    cfg = settings()
    word, suffix = cfg[role], f"(#{ticket})" if ticket else ""
    if clean(title):
        out = given(word, title, suffix)
        if role == "reviewer" and is_review(out) is not True:
            warn(f"{out!r} does not read as a review, so the patrol counts this reviewer as a builder")
        return out
    if title:
        warn("empty --title, one is made")
    if role == "worker" and ticket:
        text = issue_title(ticket, repo)
        if text:
            return made(word, text, suffix=suffix, issue=True)
        warn(f"could not read the title of issue {ticket}, the spec gives the words")
        return made(word, first_line(spec_file), suffix=suffix)
    line = first_line(spec_file)
    if role == "worker" and not pr:
        inferred = SPEC_REVIEW_RE.match(clean(line))
        if inferred:
            role, word, pr = "reviewer", cfg["reviewer"], inferred[1]
    if role == "reviewer":
        if not pr:
            inferred = SPEC_REVIEW_RE.match(clean(line))
            pr = inferred[1] if inferred else ""
        return made(word, re.split(r"(?<=[.!?])\s", line)[0], own=pr)
    return made(word, line, own=pr, suffix=suffix)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("make",))
    ap.add_argument("--role", choices=("worker", "reviewer"), required=True)
    ap.add_argument("--spec-file", required=True)
    for flag in ("--title", "--ticket", "--repo", "--pr"):
        ap.add_argument(flag, default="")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        print(make(a.role, a.spec_file, a.title, a.ticket, a.repo, a.pr))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        warn(f"no title: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
