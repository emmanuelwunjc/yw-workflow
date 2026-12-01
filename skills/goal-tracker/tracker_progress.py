"""The progress bars of a goal tracker body, one per group, and the start order (#379).

Each group is a layer issue, a sub-issue of the tracker. Each ticket is a
sub-issue of its group's layer. tracker_sync.py --sync calls render() and
writes the bars between the two markers of the tracker body. The text outside
the markers (Goal, Order, How to add work, Recount) is never changed. The body
holds no ticket rows: every detail lives in the ticket.

A group is {"title": layer title, "tickets": [(number, "open" or "closed"), ...]},
in the order of the layer's sub-issues on GitHub. Pure functions only.
"""
START, END = "<!-- tracker-progress:start -->", "<!-- tracker-progress:end -->"
WIDTH, FULL, EMPTY = 10, "█", "░"


def group(title, kids):
    """A group from a layer's sub-issues, each a dict with number and state."""
    return {"title": title, "tickets": [(k["number"], k["state"]) for k in kids]}


def closed(item):
    return item[1].upper() == "CLOSED"


def render(groups):
    """The bars, markers included: one line per group, in the order given."""
    lines = [START]
    for g in groups:
        done, total = sum(map(closed, g["tickets"])), len(g["tickets"])
        filled = WIDTH * done // total if total else 0
        lines.append(f"- {g['title']}: {FULL * filled}{EMPTY * (WIDTH - filled)} "
                     f"{done} of {total} closed")
    return "\n".join(lines + [END])


def replace(body, bars):
    """body with bars in place of the old ones, or with bars on top when it has none."""
    body = body or ""
    start, end = body.find(START), body.find(END)
    if 0 <= start < end:
        return body[:start] + bars + body[end + len(END):]
    return f"{bars}\n\n{body}" if body else bars


def start_order(groups):
    """The open tickets in start order: layer order, then sub-issue order in each layer."""
    return [item[0] for g in groups for item in g["tickets"] if not closed(item)]
