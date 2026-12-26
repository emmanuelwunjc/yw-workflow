#!/usr/bin/env python3
"""Enforce tiered Loop 1 plan review round caps and non-falling streak limits.

Usage:
  python3 tools/loop1_rounds.py check-dispatch <owner/repo> <issue_number>

Exit 0 when another Loop 1 plan review round may be dispatched (or PASS already
landed). Exit 2 when the tier cap or 3-round non-falling streak is hit, when the
ticket has no language part (skill language-fit), or on GitHub API errors (fail
closed).
"""
import json
import re
import sys
from pathlib import Path

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from review_rounds import (  # noqa: E402
    NON_PASS_VERDICT,
    extract_blocking_counts,
    has_non_falling_streak,
)
from review_verdict import REVIEWER_LOGIN, Refuse, api  # noqa: E402

CONFIG_PATH = _TOOLS_DIR / "loop1_tiers.json"
LANGUAGE_SKILL = "yw-workflow:language-fit"

# Read left to right, so a fence in a comment and a comment in a fence both stay inert.
_INERT = re.compile(
    r"^[ \t]*(?:(?:[-*+]|\d+[.)])[ \t]+)*(?P<fence>`{3,}(?=[^`\n]*$)|~{3,})[^\n]*\n?(?P<code>.*?)(?:^[ \t]*(?P=fence)[`~]*[ \t]*$|\Z)"
    r"|(?P<inline>`[^`\n]+`)"
    r"|<!--.*?(?:-->|\Z)",
    re.M | re.S,
)
_HEADING = re.compile(r" {0,3}(#{1,6})[ \t]+(.*)")
_LANG_TITLE = re.compile(r"(?:(\*\*|__)language(?::\1|\1:?)|language:?)", re.I)
_NO_TEXT = ("", "_No response_")  # GitHub writes the second one for an empty form field


def load_config(path=CONFIG_PATH):
    """Load Loop 1 tier caps and marker configuration from JSON."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def first_line(comment):
    """Return the stripped first line of a comment body, or '' when empty/None."""
    lines = (comment.get("body") or "").splitlines()
    return lines[0].strip() if lines else ""


def _comment_order(item):
    """Sort key matching review_rounds._review_order: timestamp, then id, then index."""
    idx, comment = item
    raw_id = comment.get("id")
    if isinstance(raw_id, int) and not isinstance(raw_id, bool):
        id_key = (0, raw_id)
    else:
        id_key = (1, str(raw_id or ""))
    return (comment.get("submitted_at") or comment.get("submittedAt") or "", id_key, idx)


def sort_comments(comments):
    """Return comments sorted deterministically oldest-first."""
    valid = [c for c in comments if isinstance(c, dict)]
    return [c for _, c in sorted(enumerate(valid), key=_comment_order)]


def select_tier(labels, config):
    """Determine tier name and cap from issue label names."""
    routine_label = config["routine_label"]
    label_names = {
        lbl.get("name") if isinstance(lbl, dict) else str(lbl)
        for lbl in (labels or [])
    }
    tier = "routine" if routine_label in label_names else config["default_tier"]
    return tier, int(config["caps"][tier])


def _latest_reviewer_verdict_is_pass(ordered_comments):
    """True when the newest REVIEWER_LOGIN verdict (PASS/BLOCK/REVIEW) is PASS."""
    verdicts = [
        c for c in ordered_comments
        if (c.get("user") or {}).get("login") == REVIEWER_LOGIN
        and (first_line(c) == "PASS" or NON_PASS_VERDICT.match(first_line(c)))
    ]
    return bool(verdicts) and first_line(verdicts[-1]) == "PASS"


def _last_marker_index(ordered_comments, marker):
    """Return index of the last comment whose whole first line equals marker, or -1."""
    for idx in range(len(ordered_comments) - 1, -1, -1):
        if first_line(ordered_comments[idx]) == marker:
            return idx
    return -1


def _result(allow, tier, cap, rounds, streak_hit, cap_hit, owner_resolved, reason):
    return {
        "allow": allow,
        "exit_code": 0 if allow else 2,
        "tier": tier,
        "cap": cap,
        "rounds": rounds,
        "streak_hit": streak_hit,
        "cap_hit": cap_hit,
        "owner_resolved": owner_resolved,
        "reason": reason,
    }


def evaluate_dispatch(labels, comments, config=None):
    """Evaluate whether a Loop 1 review round may be dispatched."""
    cfg = config or load_config()
    tier, cap = select_tier(labels, cfg)
    ordered = sort_comments(comments)
    total_rounds = len(extract_blocking_counts(ordered))

    if _latest_reviewer_verdict_is_pass(ordered):
        return _result(
            True, tier, cap, total_rounds, False, total_rounds >= cap, False,
            "Loop 1 already passed (tier=%s, rounds=%d/%d)" % (tier, total_rounds, cap),
        )

    pivot_idx = _last_marker_index(ordered, cfg["pivot_marker"])
    streak_comments = ordered[pivot_idx + 1:] if pivot_idx >= 0 else ordered
    streak_hit = has_non_falling_streak(extract_blocking_counts(streak_comments))
    cap_hit = total_rounds >= cap

    if not cap_hit and not streak_hit:
        return _result(
            True, tier, cap, total_rounds, False, False, False,
            "dispatch allowed (tier=%s, rounds=%d/%d)" % (tier, total_rounds, cap),
        )

    owner_idx = _last_marker_index(ordered, cfg["owner_resolved_marker"])
    if owner_idx >= 0 and len(extract_blocking_counts(ordered[owner_idx + 1:])) == 0:
        return _result(
            True, tier, cap, total_rounds, streak_hit, cap_hit, True,
            "1 verification round allowed after %s (tier=%s, rounds=%d/%d)"
            % (cfg["owner_resolved_marker"], tier, total_rounds, cap),
        )

    reasons = []
    if cap_hit:
        reasons.append("round cap reached (%d/%d for %s)" % (total_rounds, cap, tier))
    if streak_hit:
        reasons.append("3-round non-falling streak detected")
    action = (
        "split/pivot (%s resets streak only) or post %s for 1 verification round"
        % (cfg["pivot_marker"], cfg["owner_resolved_marker"])
    )
    return _result(
        False, tier, cap, total_rounds, streak_hit, cap_hit, False,
        "dispatch blocked: %s; %s" % (" and ".join(reasons), action),
    )


def has_language_part(body):
    """True when a `## Language` or `### Language` heading has text below it.

    Code in a block is text, but a heading in a code block or a comment is not a heading.
    """
    def inert(m):
        return m.group("inline") or ("code" if (m.group("code") or "").strip() else "")

    level = 0
    for line in _INERT.sub(inert, (body or "").replace("\r\n", "\n")).split("\n"):
        heading = _HEADING.match(line)
        if heading:
            depth = len(heading.group(1))
            if depth in (2, 3) and _LANG_TITLE.fullmatch(heading.group(2).rstrip(" \t#")):
                level = depth
            elif depth <= level:
                level = 0
        elif level and line.strip() not in _NO_TEXT:
            return True
    return False


def check_dispatch(repo, issue_number, config=None):
    """Fetch issue labels and paginated comments from GitHub and evaluate dispatch."""
    meta = api("repos/%s/issues/%s" % (repo, issue_number))
    if not isinstance(meta, dict):
        raise Refuse("unexpected issue payload for %s#%s" % (repo, issue_number))
    pages = api("repos/%s/issues/%s/comments" % (repo, issue_number), paginate=True)
    if not isinstance(pages, list):
        raise Refuse("unexpected comments payload for %s#%s" % (repo, issue_number))
    comments = [
        c for page in pages for c in (page if isinstance(page, list) else [page])
    ]
    result = evaluate_dispatch(meta.get("labels") or [], comments, config=config)
    if (
        not result["allow"]
        or _latest_reviewer_verdict_is_pass(sort_comments(comments))
        or has_language_part(meta.get("body"))
    ):
        return result
    return dict(result, allow=False, exit_code=2, reason=(
        "dispatch blocked: the ticket has no `## Language` heading with text below it; "
        "load skill %s, add that part to the ticket, and run this again" % LANGUAGE_SKILL
    ))


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if (
        len(args) != 3
        or args[0] != "check-dispatch"
        or "/" not in args[1]
        or not args[2].isdigit()
    ):
        sys.stderr.write(
            "usage: loop1_rounds.py check-dispatch <owner/repo> <issue_number>\n"
        )
        return 2
    try:
        result = check_dispatch(args[1], args[2])
    except (Refuse, OSError, ValueError, KeyError, TypeError) as exc:
        sys.stderr.write("loop1_rounds: fail closed: %s\n" % exc)
        return 2
    print(result["reason"])
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
