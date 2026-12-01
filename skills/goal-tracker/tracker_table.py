"""The per-ticket table of a goal tracker body: one section per layer (#379).

tracker_sync.py --sync calls render() and writes the result between the two
markers of the tracker body. The text outside the markers (Goal, Order, How to
add work, Recount) is never changed. Pure functions only, no GitHub calls.

A ticket is a dict: number, title, state ("open" or "closed"), labels, body,
branches (count of branches linked with `gh issue develop`) and prs (the open
PRs that close it, each {number, url}).

Parse rule of the table, for each reader of start order:
  - A ticket row is a line that starts with "| <digits> |". The digits are the
    start position, counted from 1 over the whole table, top to bottom.
  - The second cell starts with "#<number>", the ticket. It is the only
    "#<digits>" text in the row: render() writes a reference in any other cell
    as "issue <digits>".
  - Start order is the ticket numbers of the rows, top to bottom.
start_order() applies the rule. twenty's ~/.orca/bots/twenty/skills/loop.sh
takes every "#<digits>" of each line that starts with "| <digit>", so it gets
the same order.
"""
import re

START, END = "<!-- tracker-table:start -->", "<!-- tracker-table:end -->"
OWNER_LABELS = ("needs-owner",)  # orca/loop/projects.json labels.owner_wait
OWNER_STEP = "Read the ticket and answer its question"  # when the row has none
HEADER = ("| # | Ticket | What it does | State | Owner step | Notes |\n"
          "|---|---|---|---|---|---|")
ROW = re.compile(r"\| *(\d+) *\|")
CELL_SPLIT = re.compile(r"(?<!\\)\|")
REF = re.compile(r"#(\d+)")


def state(item):
    """The State cell: closed, waits on owner, PR open (with link), worker on it, or open."""
    if item["state"].lower() == "closed":
        return "closed"
    if {name.lower() for name in item["labels"]} & set(OWNER_LABELS):
        return "waits on owner"
    if item["prs"]:
        return "PR open: " + ", ".join(f"[PR {p['number']}]({p['url']})" for p in item["prs"])
    return "worker on it" if item["branches"] else "open"


# The fields from_graphql() reads, for the query of tracker_sync.py.
FIELDS = ("number title state body labels(first: 30) { nodes { name } } "
          "linkedBranches(first: 1) { totalCount } "
          "closedByPullRequestsReferences(first: 10, includeClosedPrs: false) "
          "{ nodes { number url state } }")


def from_graphql(node):
    """A ticket from one issue of the GraphQL query (FIELDS)."""
    prs = node["closedByPullRequestsReferences"]["nodes"]
    return {"number": node["number"], "title": node["title"], "state": node["state"],
            "labels": [label["name"] for label in node["labels"]["nodes"]],
            "branches": node["linkedBranches"]["totalCount"], "body": node["body"] or "",
            "prs": [{"number": p["number"], "url": p["url"]} for p in prs if p["state"] == "OPEN"]}


def layer_fields(body):
    """(due date, done means) from the "Due:" and "Done means:" lines of a layer body."""
    found = {}
    for line in (body or "").splitlines():
        key, _, value = line.strip().partition(":")
        if key in ("Due", "Done means") and value.strip():
            found.setdefault(key, value.strip())
    return found.get("Due", ""), found.get("Done means", "")


def clean(text):
    """One table cell: one line, "|" escaped, and no "#<digits>" (see the parse rule)."""
    text = " ".join((text or "").split())
    return REF.sub(r"issue \1", re.sub(r"(?<!\\)\|", r"\\|", text))


def first_sentence(body):
    """What it does: the first sentence of the ## ELI5 section, else of the body."""
    lines = (body or "").splitlines()
    heads = [i for i, line in enumerate(lines) if line.strip().lower() == "## eli5"]
    for line in lines[heads[0] + 1 if heads else 0:]:
        if line.strip() and not line.lstrip().startswith("#"):
            return re.split(r"(?<=[.!?])\s", line.strip(), maxsplit=1)[0]
    return ""


def cells(line):
    return [c.strip() for c in CELL_SPLIT.split(line.strip())[1:-1]]


def region(body):
    """The text between the markers, or the whole body when it has none."""
    start, end = body.find(START), body.find(END)
    return body[start:end] if 0 <= start < end else body


def kept_cells(body):
    """{ticket: (what it does, owner step, notes)} from the rows of an earlier render."""
    kept = {}
    for line in region(body or "").splitlines():
        row = cells(line) if ROW.match(line) else []
        number = REF.match(row[1]) if len(row) == 6 else None
        if number:
            kept[int(number[1])] = (row[2], row[4], row[5])
    return kept


def render(groups, old_body=""):
    """The table text, markers included. What it does, Owner step and Notes keep
    the text of the same ticket's row in old_body, so a hand edit survives."""
    kept, out, position = kept_cells(old_body), [START], 0
    for group in groups:
        tickets = group["tickets"]
        closed = sum(t["state"].lower() == "closed" for t in tickets)
        out += [f"### {group['title']}", ""]
        lines = [f"Due: {group['due']}." if group["due"] else "",
                 f"Done means: {group['done'].rstrip('.')}." if group["done"] else ""]
        if any(lines):
            out += [" ".join(filter(None, lines))]
        out += [f"Progress: {closed}/{len(tickets)} closed.", "", HEADER]
        for item in tickets:
            position += 1
            what, step, notes = kept.get(item["number"], ("", "", ""))
            now = state(item)
            step = (step or OWNER_STEP) if now == "waits on owner" else ""
            row = [str(position), f"#{item['number']} {clean(item['title'])}",
                   clean(what or first_sentence(item["body"])), now, clean(step), clean(notes)]
            out.append("| " + " | ".join(row) + " |")
        out.append("")
    return "\n".join(out[:-1] + [END]) if groups else f"{START}\n{END}"


def replace(body, table):
    """body with table in place of the old one, or with table on top when it has none."""
    body = body or ""
    start, end = body.find(START), body.find(END)
    if 0 <= start < end:
        return body[:start] + table + body[end + len(END):]
    return f"{table}\n\n{body}" if body else table


def start_order(body):
    """The ticket numbers of the table rows, top to bottom (the parse rule above)."""
    rows = [cells(line) for line in region(body).splitlines() if ROW.match(line)]
    return [int(m[1]) for m in (REF.match(r[1]) for r in rows if len(r) > 1) if m]
