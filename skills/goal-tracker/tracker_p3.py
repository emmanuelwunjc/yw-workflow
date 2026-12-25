"""A tracker never holds P3 work (owner rule 2026-12-08).

No P3 issue is a sub-issue of a tracker or of anything under one, at any depth,
and none is a row in a tracker body or a layer body. A P3 issue stays open with
its P3 label and no tracker parent. Nothing here closes or relabels it.

scan() reads one tracker tree and returns what breaks the rule. enforce() prints
that list. With apply=True it also unlinks each sub-issue, cuts each tracker
row, reads the tree back, and raises RuntimeError if a P3 is still there. It
returns the rows left for a hand edit. check() lists what is left and writes
nothing.

A row is a table line, a list item, or a line that starts with an issue
reference. A tracker row is a table line that is not a header, or a one-line
list item or bare line that starts with the reference. It is cut only when every
issue it names is P3. Any other row that names P3 (it also names other work, it
is a table header, it starts with prose, or its text runs over more lines) is
printed for a hand edit and left alone, and the run is not clean. A reference reads as #N, repo#N (same owner),
owner/repo#N or an issue URL. In another repo, a pull request or a 404 counts as
other work. Fenced code is not read.

Bodies read: the tracker, each issue under it that has sub-issues, at any
depth, and each one titled as a layer or labeled tracker. A P3 issue, and what
leaves the tree with it, is not a tracker body, so it is not edited. Nor is the
body of a work ticket with no sub-issues.

gh is a function that takes the arguments of `gh api` and returns its stdout.
"""
import json
import re
import sys

P3 = "p3"  # the priority label of tools/label_taxonomy.json that no tracker holds
LAYER_PREFIX = "Layer:"  # the layer title form of the goal-tracker skill
REFUSAL = "it is P3, and a tracker never holds P3 work"

NODE = ("{number, id, state, title, body, labels: [.labels[].name], "
        "repository_url, pull_request: (.pull_request != null), "
        "subs: (.sub_issues_summary.total // 0)}")
REF = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/issues/(\d+)\b"
                 r"|(?<![\w&/#])((?<![.-])(?:[\w.-]+/)?[\w.-]+)?#(\d+)\b")
ROW = re.compile(r"\s*(?:\||[-*+]\s|\d+[.)]\s)")
MARKER = re.compile(r"\s*(?:(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?)?")  # and a checkbox
LINK = re.compile(r"\[[^\]]*\]\(<?https://github\.com/[\w.-]+/[\w.-]+/issues/\d+")
HEADING = re.compile(r"\s*#{1,6}\s")
DELIMITER = re.compile(r"\s*[|:\s-]*-[|:\s-]*")  # the line under a table header
FENCE = re.compile(r"\s*(`{3,}|~{3,})(.*)")


def is_p3(item):
    return any(name.lower() == P3 for name in item.get("labels", ()))


def refuse(item):
    """Raise ValueError when item may not be added under a tracker."""
    if is_p3(item):
        raise ValueError(f"#{item['number']} was not added: {REFUSAL}. Leave it with no "
                         "tracker parent, or ask the owner for another priority.")


def refs(line, repo):
    """The (repo, number) of each issue the line names, in order, each once."""
    owner = repo.split("/")[0]
    found = []
    for m in REF.finditer(line):
        name = m[1] or m[3] or repo
        found.append((name if "/" in name else f"{owner}/{name}", int(m[2] or m[4])))
    return list(dict.fromkeys(found))


def leads(text):
    """True when text starts with an issue reference or a link to an issue."""
    return bool(REF.match(text) or LINK.match(text)
                or (text.startswith("[") and REF.match(text[1:])))


def continues(line):
    """True when line is running text: part of a paragraph or of a longer list item."""
    if not line.strip() or ROW.match(line) or HEADING.match(line) or FENCE.match(line):
        return False
    return line[0].isspace() or not leads(line)


def is_tracker_row(lines, index):
    """True when cutting line index takes out one whole row and no hand-written text."""
    line = lines[index]
    after = lines[index + 1] if index + 1 < len(lines) else ""
    if line.lstrip().startswith("|"):
        return not DELIMITER.fullmatch(after)  # cutting a header breaks the table
    if continues(after) or not leads(line[MARKER.match(line).end():]):
        return False
    if ROW.match(line):
        return True
    return not (line[0].isspace() or (index and continues(lines[index - 1])))


def rows_of(body, repo):
    """(index, line, refs, tracker row?) for each row of a body that names an issue."""
    lines = [x.rstrip("\r") for x in (body or "").split("\n")]
    fence = ""  # the marks that opened the code block we are in
    for index, line in enumerate(lines):
        mark = FENCE.match(line)
        if fence:  # only the same mark, at least as long, with nothing after, closes it
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = ""
            continue
        if mark:
            fence = mark[1]
            continue
        text = line.strip()
        if not (ROW.match(line) or REF.match(text) or text.startswith("[#")):
            continue
        named = refs(line, repo)
        if named:
            yield index, line, named, is_tracker_row(lines, index)


def read_issue(gh, repo, number):
    """One issue, or None when GitHub has no issue of that number. Other errors raise."""
    try:
        out = gh(f"repos/{repo}/issues/{number}", "--jq", NODE)
    except RuntimeError as err:
        if "HTTP 404" in str(err) or "HTTP 410" in str(err):
            return None
        raise
    return json.loads(out)


def sub_issues(gh, repo, number):
    out = gh("--paginate", f"repos/{repo}/issues/{number}/sub_issues?per_page=100",
             "--jq", f".[] | {NODE}")
    return [json.loads(line) for line in out.splitlines()]


def repo_of(item, default):
    url = item.get("repository_url") or ""
    return "/".join(url.split("/")[-2:]) if url else default


def scan(gh, repo, tracker, layer_titles=()):
    """Return (findings, notes, hand) for the tree of one tracker.

    notes are for the reader. hand lists the rows that name P3 and are not cut.

    A finding has: kind ("sub-issue" or "body row"), repo, number, title, state,
    parent_repo and parent (the issue that holds the link or the row), tracker.
    A sub-issue finding has id too, a body row finding has line.
    """
    root = read_issue(gh, repo, tracker)
    if root is None:
        raise ValueError(f"{repo}#{tracker}: no such issue, so no tree to check.")
    findings, notes, hand, cache = [], [], [], {}
    queue, seen = [(repo, root, False)], {(repo, tracker)}  # False: it stays in the tree

    def found(kind, item_repo, item, parent_repo, parent, **extra):
        findings.append({"kind": kind, "repo": item_repo, "number": item["number"],
                         "title": item["title"], "state": item["state"],
                         "parent_repo": parent_repo, "parent": parent, "tracker": tracker, **extra})

    while queue:
        node_repo, node, leaves = queue.pop(0)
        number = node["number"]
        is_root = (node_repo, number) == (repo, tracker)
        holds_rows = not leaves and (is_root or node.get("subs")
                                     or node["title"].startswith(LAYER_PREFIX)
                                     or node["title"] in layer_titles
                                     or any(n.lower() == "tracker" for n in node["labels"]))
        for _, line, named, plain in rows_of(node.get("body"), node_repo) if holds_rows else ():
            for key in named:
                if key not in cache:
                    cache[key] = read_issue(gh, *key)
            real = [(key, cache[key]) for key in named
                    if cache[key] and not cache[key].get("pull_request")]
            held = [(key, item) for key, item in real if is_p3(item)]
            if not held:
                continue
            elsewhere = any(key[0] != node_repo and (cache[key] is None
                            or cache[key].get("pull_request")) for key in named)
            alone = len(held) == len(real) and not elsewhere
            if alone and plain:
                key, item = held[0]
                found("body row", key[0], item, node_repo, number, line=line)
            else:
                names = ", ".join(f"{k[0]}#{k[1]}" for k, _ in held)
                what = "a line with hand-written text" if alone else "a row about other work"
                hand.append(f"{node_repo}#{number} body: {what} names P3 "
                            f"{names}. Not cut. Edit it by hand: {line}")
        if not (is_root or node.get("subs")):
            continue
        for kid in sub_issues(gh, node_repo, number):
            kid_repo = repo_of(kid, node_repo)
            if is_p3(kid):
                found("sub-issue", kid_repo, kid, node_repo, number, id=kid["id"])
                if kid.get("subs"):
                    notes.append(f"{kid_repo}#{kid['number']} is P3 and has {kid['subs']} "
                                 "sub-issues. They leave the tree with it.")
            if (kid_repo, kid["number"]) not in seen:
                seen.add((kid_repo, kid["number"]))
                queue.append((kid_repo, kid, leaves or is_p3(kid)))
    return findings, notes, hand


def describe(finding, home):
    def name(repo, number):
        return f"#{number}" if repo == home else f"{repo}#{number}"

    where = name(finding["parent_repo"], finding["parent"])
    place = (f"sub-issue of {where}" if finding["kind"] == "sub-issue"
             else f"body row in {where}: {finding['line'].strip()}")
    return (f"{name(finding['repo'], finding['number'])} ({finding['title']}) "
            f"[{finding['state']}], tracker #{finding['tracker']}, {place}")


def unlink(gh, findings):
    """Remove each sub-issue link and cut each body row. Never touches the P3 issue."""
    rows = {}
    for finding in findings:
        parent = (finding["parent_repo"], finding["parent"])
        if finding["kind"] == "sub-issue":
            gh("-X", "DELETE", f"repos/{parent[0]}/issues/{parent[1]}/sub_issue",
               "-F", f"sub_issue_id={finding['id']}")
        else:
            rows.setdefault(parent, set()).add(finding["line"])
    for (repo, number), lines in rows.items():
        body = read_issue(gh, repo, number)["body"] or ""  # fresh, so a late edit is kept
        cut = {i for i, line, _, plain in rows_of(body, repo) if plain and line in lines}
        kept = [x for i, x in enumerate(body.split("\n")) if i not in cut]
        gh("-X", "PATCH", f"repos/{repo}/issues/{number}", "-f", "body=" + "\n".join(kept))


def still_linked(gh, findings):
    """The sub-issue findings whose parent still lists them.

    scan() cannot see below an unlinked P3, so each old parent is read again.
    """
    return [f for f in findings if f["kind"] == "sub-issue"
            and any(k["id"] == f["id"] for k in sub_issues(gh, f["parent_repo"], f["parent"]))]


def enforce(gh, repo, tracker, layer_titles=(), apply=False):
    """Print each break of the rule under one tracker. With apply, fix and read back.

    Returns the rows left for a hand edit. The tracker is not clean while any is.
    """
    findings, notes, hand = scan(gh, repo, tracker, layer_titles)
    verb = "unlinks" if apply else "would unlink"
    for finding in findings:
        print(f"P3 {verb}: {describe(finding, repo)}")
    for note in notes + hand:
        print(f"P3 note: {note}")
    if not findings:
        if not hand:
            print(f"P3 check: #{tracker} holds no P3 work.")
    elif not apply:
        print(f"P3 dry run: {len(findings)} to unlink, nothing changed. Add --apply to do it.")
    else:
        unlink(gh, findings)
        left = still_linked(gh, findings) + scan(gh, repo, tracker, layer_titles)[0]
        if left:
            raise RuntimeError("P3 read-back failed, still under the tracker:\n" + "\n".join(
                dict.fromkeys(describe(f, repo) for f in left)))
        print(f"P3 read-back: {len(findings)} unlinked"
              + ("." if hand else f", none left under #{tracker}."))
    if hand:
        print(f"P3 check: #{tracker} is not clean. Rows to edit by hand: {len(hand)}, listed above.")
    return hand


def check(gh, repo, tracker, layer_titles=()):
    """One line for each P3 still under the tracker. Writes nothing."""
    findings, _, hand = scan(gh, repo, tracker, layer_titles)
    return [describe(f, repo) for f in findings] + hand


def run_utf8(main):
    """Run tracker_sync.py's main with UTF-8 output. Here, because that file is at its size limit."""
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    sys.exit(main())
