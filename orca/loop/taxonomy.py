"""Shared 4-axis label priority and patrol-skip helpers for orca/loop."""
import json
import os

_TAXONOMY_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "tools",
    "label_taxonomy.json",
)
_DEFAULT_PRIORITY = ("P0", "P1", "P2")
_DEFAULT_PLAN_HOLD = ("needs-plan-review",)
_DEFAULT_SKIP = (
    "P3",
    "type:planning",
    "blocked",
    "needs-owner",
    "needs-plan-review",
    "tracker",
    "on-hold",
    "deferred",
)


def _load():
    try:
        with open(_TAXONOMY_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {
            "priority_order": list(_DEFAULT_PRIORITY),
            "patrol_skip": list(_DEFAULT_SKIP),
        }


def priority_order(labels_cfg):
    custom = (labels_cfg or {}).get("priority")
    if isinstance(custom, list) and custom:
        return [str(x) for x in custom]
    return list(_load().get("priority_order") or _DEFAULT_PRIORITY)


def plan_hold_labels_lower(labels_cfg):
    """Return lowercase hold labels for tickets awaiting Ticket-Plan Review PASS."""
    cfg = labels_cfg or {}
    custom = cfg.get("plan_hold")
    if isinstance(custom, str) and custom.strip():
        return {custom.strip().lower()}
    if isinstance(custom, list) and custom:
        return {str(x).strip().lower() for x in custom if str(x).strip()}
    return {str(x).lower() for x in _DEFAULT_PLAN_HOLD}


def skip_labels_lower(labels_cfg, extra_hold=()):
    data = _load()
    cfg = labels_cfg or {}
    raw = list(data.get("patrol_skip") or _DEFAULT_SKIP)
    raw.extend(cfg.get("skip") or [])
    if cfg.get("owner_wait"):
        raw.append(cfg["owner_wait"])
    raw.extend(extra_hold or ())
    return {str(x).lower() for x in raw if x}


def is_skipped(issue_labels, labels_cfg, extra_hold=()):
    lower_issue = {str(x).lower() for x in issue_labels}
    return bool(lower_issue & skip_labels_lower(labels_cfg, extra_hold))


def ticket_rank(issue_labels, labels_cfg):
    """Return (priority_index, legacy_slice_rank) for sorting free tickets."""
    cfg = labels_cfg or {}
    order = [p.lower() for p in priority_order(cfg)]
    lower_issue = {str(x).lower() for x in issue_labels}
    prio_rank = next((idx for idx, p in enumerate(order) if p in lower_issue), len(order))
    first = cfg.get("first")
    last = cfg.get("last")
    if last and last in issue_labels:
        slice_rank = 2
    elif first and any(l.startswith(first) for l in issue_labels):
        slice_rank = 0
    else:
        slice_rank = 1
    return (prio_rank, slice_rank)
