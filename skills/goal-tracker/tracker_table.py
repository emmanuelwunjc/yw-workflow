"""The per-ticket table of a goal tracker body: one section per layer (#379).

tracker_sync.py --sync calls render() and writes the result between the two
markers of the tracker body. The text outside the markers (Goal, Order, How to
add work, Recount) is never changed. Pure functions only, no GitHub calls.

A ticket is a dict: number, title, state ("open" or "closed"), labels, body,
branches (count of branches linked with `gh issue develop`) and prs (the open
PRs that close it, by number).

The layout is the one of twenty's V2 tracker (twenty#2194, owner 2026-12-01):
a "## " heading per group, a "Progress:" line, and a table with the columns
Ticket | What it does | State | Owner step | Notes.

Parse rule of the table, for each reader of start order:
  - A ticket row is a line that starts with "| #<number>".
  - Only that first number counts. Other cells may name other issues.
  - Start order is the ticket numbers of the rows, top to bottom.
start_order() applies the rule between the markers. twenty's
~/.orca/bots/twenty/skills/loop.sh applies it to the whole body.
"""
import re

START, END = "<!-- tracker-table:start -->", "<!-- tracker-table:end -->"
OWNER_LABELS = ("needs-owner",)  # orca/loop/projects.json labels.owner_wait
OWNER_STEP = "Read the ticket and answer its question"  # when the row has none
HEADER = ("| Ticket | What it does | State | Owner step | Notes |\n"
          "|---|---|---|---|---|")
ROW = re.compile(r"\| *#(\d+)")
CELL_SPLIT = re.compile(r"(?<!\\)\|")


def state(item):
    """The State cell. The first that holds wins, as in twenty's tools/tracker_table.py:
    closed, PR open #N (GitHub links it), worker on it, waits on owner, open."""
    if item["state"].lower() == "closed":
        return "closed"
    if item["prs"]:
        return "PR open " + ", ".join(f"#{n}" for n in item["prs"])
    if item["branches"]:
        return "worker on it"
    return "waits on owner" if owner_waits(item) else "open"


def owner_waits(item):
    return bool({name.lower() for name in item["labels"]} & set(OWNER_LABELS))


# The fields from_graphql() reads, for the query of tracker_sync.py.
FIELDS = ("number title state body labels(first: 30) { nodes { name } } "
          "linkedBranches(first: 1) { totalCount } "
          "closedByPullRequestsReferences(first: 10, includeClosedPrs: false) "
          "{ nodes { number state } }")


def from_graphql(node):
    """A ticket from one issue of the GraphQL query (FIELDS)."""
    prs = node["closedByPullRequestsReferences"]["nodes"]
    return {"number": node["number"], "title": node["title"], "state": node["state"],
            "labels": [label["name"] for label in node["labels"]["nodes"]],
            "branches": node["linkedBranches"]["totalCount"], "body": node["body"] or "",
            "prs": [p["number"] for p in prs if p["state"] == "OPEN"]}


def layer_fields(body):
    """(due date, done means) from the "Due:" and "Done means:" lines of a layer body."""
    found = {}
    for line in (body or "").splitlines():
        key, _, value = line.strip().partition(":")
        if key in ("Due", "Done means") and value.strip():
            found.setdefault(key, value.strip())
    return found.get("Due", ""), found.get("Done means", "")


def clean(text):
    """One table cell: one line, with each "|" escaped."""
    return re.sub(r"(?<!\\)\|", r"\\|", " ".join((text or "").split()))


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
        number, row = ROW.match(line), cells(line)
        if number and len(row) == 5:
            kept[int(number[1])] = (row[1], row[3], row[4])
    return kept


def render(groups, old_body=""):
    """The table text, markers included. What it does, Owner step and Notes keep
    the text of the same ticket's row in old_body, so a hand edit survives."""
    kept, out = kept_cells(old_body), [START]
    for group in groups:
        tickets = group["tickets"]
        closed = sum(t["state"].lower() == "closed" for t in tickets)
        out += [f"## {group['title']}", ""]
        lines = [f"Due: {group['due']}." if group["due"] else "",
                 f"Done means: {group['done'].rstrip('.')}." if group["done"] else ""]
        if any(lines):
            out += [" ".join(filter(None, lines))]
        out += [f"Progress: {closed} of {len(tickets)} closed", "", HEADER]
        for item in tickets:
            what, step, notes = kept.get(item["number"], ("", "", ""))
            now = state(item)
            step = (step or OWNER_STEP) if now != "closed" and owner_waits(item) else ""
            row = [f"#{item['number']} {clean(item['title'])}",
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
    return [int(m[1]) for m in map(ROW.match, region(body).splitlines()) if m]
