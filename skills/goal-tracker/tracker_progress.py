"""The body of a goal tracker issue, the group counts, and the start order (#379, #386).

Each group is a layer issue, a sub-issue of the tracker. Each ticket is a
sub-issue of its group's layer. The body of the tracker is for the owner and
holds two lines: an ELI5 (what the tracker holds, in plain words) and the goal
with its due date. It holds no progress bars (#386). tracker_sync.py --sync
calls shape() and writes the body it gives.

shape() cuts the bar block that older versions wrote (it is derived data, so no
text is lost). It refuses any other text, and it refuses a body with no ELI5 or
no goal line, because only the owner can write those. A refusal writes nothing
and says what to do. Done means, Order, How to add work and Recount live in the
repo doc GUIDE. Every detail of a ticket lives in the ticket.

A group is {"title": layer title, "tickets": [(number, "open" or "closed"), ...]},
in the order of the layer's sub-issues on GitHub. counts() and start_order() read
only the groups, never the body. Pure functions only.
"""
import fnmatch

import tracker_p3

# The markers of the old bar block, kept only so shape() can find and cut it.
START, END = "<!-- tracker-progress:start -->", "<!-- tracker-progress:end -->"
ELI5, GOAL = "ELI5:", "Goal:"
GUIDE = "docs/tracker.md"  # the repo doc for agents: done means, order, how to add work, recount
# Labels of issues that serve the work but are no work item, so no tracker lists them.
# "lane" left this list when lane issues retired (#228, from twenty #672).
DEFAULT_EXEMPT = ("tracker",)


def exempt_labels(labels, exempt=()):
    """Sorted labels matching DEFAULT_EXEMPT or exempt (case-insensitive, * globs)."""
    patterns = [p.lower() for p in (*DEFAULT_EXEMPT, *exempt)]
    matched = []
    for label in labels:
        low = label.lower()
        if any(fnmatch.fnmatchcase(low, pat) if "*" in pat else low == pat for pat in patterns):
            matched.append(label)
    return sorted(matched)


def skip_warning(item, exempt=(), other_slices=()):
    """Warning when item has an exempt label or a slice in another tracker's map."""
    labels = item.get("labels", ())
    bad_exempt = exempt_labels(labels, exempt)
    other_set = {s.lower() for s in other_slices}
    slices = sorted(n.lower() for n in labels if n.lower().startswith("slice:"))
    bad_other = [s for s in slices if s in other_set]
    if not bad_exempt and not bad_other:
        return ""
    num = item["number"]
    if bad_other and bad_exempt:
        return (f"#{num} skipped: {', '.join(bad_other)} is in another tracker's map "
                f"(exempt: {', '.join(bad_exempt)}).")
    if bad_other:
        return f"#{num} skipped: {', '.join(bad_other)} is in another tracker's map."
    exempt_low = {b.lower() for b in bad_exempt}
    extra_slices = [s for s in slices if s not in exempt_low]
    extra = f" (not moving {', '.join(extra_slices)})" if extra_slices else ""
    return f"#{num} skipped: {', '.join(bad_exempt)} is exempt{extra}."


def group(title, kids, exempt=()):
    """A group from a layer's sub-issues, skipping P3 ones and any with an exempt label."""
    tickets = [(k["number"], k["state"]) for k in kids
               if not exempt_labels(k.get("labels", ()), exempt) and not tracker_p3.is_p3(k)]
    return {"title": title, "tickets": tickets}


def closed(item):
    return item[1].upper() == "CLOSED"


def counts(groups):
    """(title, closed, total) per group, in the order given."""
    return [(g["title"], sum(map(closed, g["tickets"])), len(g["tickets"])) for g in groups]


def shape(body):
    """The body as the ELI5 line, a blank line, then the goal line. ValueError if it cannot be."""
    body = body or ""
    start, end = body.find(START), body.find(END)
    if 0 <= start < end:
        body = body[:start] + body[end + len(END):]  # the old bars, derived, so nothing is lost
    lines = [x.strip() for x in body.splitlines() if x.strip()]
    eli5 = [x for x in lines if x.startswith(ELI5)]
    rest = [x for x in lines if not x.startswith(ELI5)]
    refuse = "The body was not written."
    if len(eli5) > 1 or len(rest) > 1:
        raise ValueError(f"The tracker body holds text besides one {ELI5} line and one {GOAL} "
                         f"line. Move that text into {GUIDE} or into its ticket, cut it from "
                         f"the body, then run --sync again. {refuse}")
    if not eli5 or not eli5[0].removeprefix(ELI5).strip():
        raise ValueError(f"The tracker body has no ELI5 line. Write one line that starts with "
                         f"`{ELI5}` and says in plain words what the tracker holds, e.g. "
                         f"`{ELI5} This page counts the tickets of the v2 release, one group "
                         f"per part.` Put it above the goal line, then run --sync again. {refuse}")
    if not rest or not rest[0].startswith(GOAL) or not rest[0].removeprefix(GOAL).strip():
        raise ValueError(f"The tracker body has no goal line. Write one line that starts with "
                         f"`{GOAL}` and names the goal and the due date, e.g. `{GOAL} v2 is "
                         f"out. Due 2026-12-16.`, then run --sync again. {refuse}")
    if lines[0] != eli5[0]:
        raise ValueError(f"Put the {ELI5} line first and the {GOAL} line second, then run "
                         f"--sync again. {refuse}")
    return f"{eli5[0]}\n\n{rest[0]}"


def start_order(groups):
    """The open tickets in start order: layer order, then sub-issue order in each layer."""
    return [item[0] for g in groups for item in g["tickets"] if not closed(item)]
