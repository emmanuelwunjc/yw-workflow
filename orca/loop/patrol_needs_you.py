#!/usr/bin/env python3
"""STALE_NEEDS_YOU detector for patrol_check.py and patrol_gh.py (read-only).

A "needs_you" item is stale when the owner question is already answered:
a worker is live on it, or every linked PR and issue is merged or closed.
This module makes no subprocess and no network call. It reads only the data the
caller already has, and it stays silent when a state is unknown.
Python 3.9 stdlib only.
"""
import time

OWNER_LABEL = "needs-owner"
DONE_STATES = ("MERGED", "CLOSED")


def _has_owner_label(item):
    return any(((lb.get("name") if isinstance(lb, dict) else lb) or "").lower() == OWNER_LABEL
               for lb in (item.get("labels") or []))


def _finished_state(kind, target_repo, num, obj, repo, prs_by_num, issues_by_num, open_prs_truncated):
    """Return "MERGED" or "CLOSED" when the target is known to be finished, else None."""
    if repo and target_repo == repo and prs_by_num is not None and issues_by_num is not None:
        if num in prs_by_num or num in issues_by_num:
            return None
        # A cut-off PR list cannot prove that an absent PR is closed. The issue list is complete.
        if kind == "issue" or not open_prs_truncated:
            cached = (obj.get("state") or "").upper()
            return cached if cached in DONE_STATES else "CLOSED"
    cached = (obj.get("state") or "").upper()
    return cached if cached in DONE_STATES else None


def check_stale_needs_you(item, idx, default_repo, project_name, *, repo=None, prs_by_num=None,
                          issues_by_num=None, open_prs_truncated=False, excluded_prs=None,
                          item_has_working_agent_fn=None, item_targets_fn=None, now_ts=None):
    """Return a "STALE_NEEDS_YOU ..." finding line for a needs_you item, or None.

    repo, prs_by_num and issues_by_num are the open GitHub state of the project.
    Leave them as None when there is no GitHub lookup (--no-github).
    """
    import patrol_check  # late: patrol_check imports this module
    item_has_working_agent_fn = item_has_working_agent_fn or patrol_check.item_has_working_agent
    item_targets_fn = item_targets_fn or patrol_check.item_targets
    if (item.get("status") or "").lower() != "needs_you" or _has_owner_label(item):
        return None
    if patrol_check.is_snoozed(item, time.time() if now_ts is None else now_ts):
        return None

    head = f"STALE_NEEDS_YOU item #{item.get('number')}:"
    # "ps_only" is the index before usage-limit stops were marked as held: a stopped worker is not live.
    if item_has_working_agent_fn(item, idx.get("ps_only", idx), default_repo, project_name):
        return f"{head} a worker is live on this item"

    # Only links prove an answer. A blank title drops the PR and ticket refs that are guessed from it.
    issues, prs, _ = item_targets_fn(dict(item, title=""), default_repo, project_name)
    excluded = excluded_prs or ()
    targets = [("PR", tr, n, obj) for tr, n, obj in prs if not (n in excluded and (not repo or tr == repo))]
    targets += [("issue", tr, n, obj) for tr, n, obj in issues]
    done = []
    for kind, target_repo, num, obj in targets:
        state = _finished_state(kind, target_repo, num, obj, repo, prs_by_num, issues_by_num, open_prs_truncated)
        if state is None:
            return None
        done.append(f"{kind} #{num} {state.lower()}")
    if not done:
        return None
    return f"{head} all linked work is finished ({', '.join(dict.fromkeys(done))})"
