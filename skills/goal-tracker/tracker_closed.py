"""Closed-work layers: keep each parent under GitHub's cap of 100 sub-issues (#626).

When a layer or the tracker would pass KEEP, closed sub-issues move into
"Closed work of #<tracker>", then "(2)", each a sub-issue of the tracker. Open
work never moves there, nor does an issue with sub-issues. Pure functions: the
caller gives new_part(), which is the one step that writes.
"""
import re

LIMIT = 100  # GitHub's cap on the sub-issues of one parent
KEEP = 90  # past this, closed sub-issues move out, so hand adds still fit


def title(tracker, part):
    return f"Closed work of #{tracker}" + (f" ({part})" if part > 1 else "")


def is_part(name, tracker):
    return bool(re.fullmatch(rf"Closed work of #{tracker}( \([0-9]+\))?", name))


def make_room(moves, children, layers, parts, tracker, new_part, stays):
    """Keep each layer and the tracker within KEEP sub-issues, then within LIMIT.

    moves: [(issue, target)]. children: {parent number: [sub-issues]}. parts: the
    closed-work layer numbers, oldest first. new_part(n, first) makes and links
    part n and returns (its number, how many sub-issues it already holds). first
    is a closed sub-issue of a full tracker that moves into it before the link,
    or None. stays(issue) is true for an issue the sync must leave where it is.
    Returns (moves into closed work, the other moves, warnings). A third item
    True on a closed-work move says new_part already made it.
    """
    archive, warnings, parts = [], [], list(parts)
    filled = {part: len(children[part]) for part in parts}
    fixed = {*layers.values(), *parts}
    moving = {item["number"] for item, _ in moves}
    # Two counts. used: the tracker's links that exist now, which only new_part changes.
    # out: tracker sub-issues planned to leave, whose calls have not run yet.
    used, out = len(children.get(tracker, [])), 0
    on_tracker = {kid["number"] for kid in children.get(tracker, [])}

    def movable(kid):
        return (kid["state"] == "closed" and not kid.get("subs") and not stays(kid)
                and kid["number"] not in fixed and kid["number"] not in moving)

    def slot(item):
        """Put item in closed work. False when no part can take it."""
        nonlocal used, out
        if parts and filled[parts[-1]] < LIMIT:
            out += item["number"] in on_tracker
            filled[parts[-1]] += 1
            archive.append((item, parts[-1]))
            return True
        first = None
        if used >= LIMIT:  # a full tracker: one sub-issue leaves before the part is linked
            first = next((k for k in children[tracker] if movable(k)), None)
            if first is None:
                return False
            moving.add(first["number"])
            used -= 1
        part, held = new_part(len(parts) + 1, first)
        used += 1
        parts.append(part)
        filled[part] = held
        if first:  # new_part moved it, so no call is left to plan
            filled[part] += 1
            archive.append((first, part, True))
        return item["number"] == (first or {}).get("number") or slot(item)

    for parent in [*layers.values(), tracker]:
        kids = {kid["number"]: kid for kid in children.get(parent, [])}
        incoming = [i for i, target in moves if target == parent and i["number"] not in kids]
        leaving = {i["number"] for i, target in moves if target != parent and i["number"] in kids}
        late = [i for i in incoming if i["state"] == "closed"]
        total = (used if parent == tracker else len(kids)) - len(leaving) + len(incoming) - len(late)
        # A closed ticket from outside links only while there is room. Moving a whole
        # backlog of them would hit GitHub's rate limit and fail the run.
        left = {i["number"] for i in late[max(0, KEEP - total):]}
        moves = [m for m in moves if m[1] != parent or m[0]["number"] not in left]
        total += len(late) - len(left)
        if left:
            warnings.append(f"{len(left)} closed tickets left where they are: #{parent} is full.")
        others = total - used  # the tracker's own pass: what arrives, less what leaves
        for item in [k for k in kids.values() if movable(k)]:
            if total <= KEEP:
                break
            if item["number"] in moving:  # it left to make room for a part
                continue
            if not slot(item):  # on a full tracker, item itself can be the one that leaves
                break
            moving.add(item["number"])
            # A part made just now adds a sub-issue to the tracker, so read both counts again.
            total = used - out + others if parent == tracker else total - 1
        for item in incoming[::-1]:
            if total > LIMIT and item["state"] != "closed":
                moves = [m for m in moves if m[0]["number"] != item["number"]]
                warnings.append(f"#{item['number']} not moved: #{parent} is full "
                                f"({LIMIT} sub-issues) and nothing can leave. Split it by hand.")
                total -= 1
    return archive, moves, warnings
