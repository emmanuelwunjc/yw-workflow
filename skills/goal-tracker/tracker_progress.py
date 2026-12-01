"""The progress bars of a goal tracker body, one per group, and the start order (#379).

Each group is a layer issue, a sub-issue of the tracker. Each ticket is a
sub-issue of its group's layer. tracker_sync.py --sync calls render() and
replace(), and writes the body they give: at most one goal line (the goal and
the due date), then the bars, and nothing else (#383). Every detail of a ticket
lives in the ticket. Done means, Order, How to add work and Recount live in the
repo doc GUIDE. replace() refuses a body with any other text, so a sync never
cuts text that nobody moved.

A group is {"title": layer title, "tickets": [(number, "open" or "closed"), ...]},
in the order of the layer's sub-issues on GitHub. Pure functions only.
"""
START, END = "<!-- tracker-progress:start -->", "<!-- tracker-progress:end -->"
WIDTH, FULL, EMPTY = 10, "█", "░"
GUIDE = "docs/tracker.md"  # the repo doc for agents: done means, order, how to add work, recount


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
    """The goal line of body, if it has one, then bars. ValueError on any other text."""
    body = body or ""
    start, end = body.find(START), body.find(END)
    before, after = (body[:start], body[end + len(END):]) if 0 <= start < end else (body, "")
    goal = before.strip()
    if "\n" in goal or after.strip():
        raise ValueError(f"The tracker body holds text besides one goal line and the bars. "
                         f"Move that text into {GUIDE} or into its ticket, cut it from the "
                         f"body, then run --sync again. The body was not written.")
    return f"{goal}\n\n{bars}" if goal else bars


def start_order(groups):
    """The open tickets in start order: layer order, then sub-issue order in each layer."""
    return [item[0] for g in groups for item in g["tickets"] if not closed(item)]
