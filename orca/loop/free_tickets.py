import json, os, subprocess, sys
# The free work check of one project (twenty ticket #689, owner decisions of the #672 grill, 2026-11-23).
# Usage: free_tickets.py [--project <name>]. The repo, labels and caps come from projects.json (projects.py).
# It reads GitHub state and one line of a ticket, `Files:`, never other words of an issue (owner, 2026-12-02,
# yw-workflow #389): labels, "blocked by" links, sub-issues,
# branches linked with `gh issue develop`, old ticket-<n> branch names (branch_name.py), open PRs, and the
# review verdicts of the PRs that hold files (tools/review_rounds.py).
# Output, in this order:
#   CAP: <n> open PRs ...   more than pr_cap non-draft PRs are open: nothing else is printed
#   TAKEN: #<n> <branch> [PR #<p>]  a branch linked to ticket <n>, and its open PR when it has one (slots.py reads it)
#   OLD: #<n> <branch>      an old ticket-<n> branch with no link: the ticket is taken (never FREE). Its files
#                           are not BUSY and it counts as no worker, so an abandoned branch holds nothing else.
#   WORKERS: <n>/<cap>      taken tickets with no open PR yet (a linked branch that is no PR head).
#                           slots.py adds live work and prints SLOTS: the most workers the sweep may START.
#   NO SLICE: #<n>          an open ticket with no work label (labels.work: a prefix or a list of prefixes): reported, never started
#   PLAN-WAIT: #<n> (<label>)  an open ticket held on Ticket-Plan Review (e.g. needs-plan-review): never FREE
#   BUSY: <path> <where>    a file that an open PR or a taken ticket's branch changes (the real diff)
#   SHARED: <path> <where>  a BUSY file on the project's shared_files list: no clash. The later PR merges
#                           main and resolves the one-line clash before review (twenty: the owner, 2026-11-24).
#   PASSED: <path> PR #<p>[, PR #<p>]  every holder of this BUSY file is an open PR whose latest verdict by the
#                           trusted reviewer is PASS: no clash for any ticket. No taken branch holds the file.
#   UNKNOWN: PR #<p> <why>  a merge trial or a review lookup could not run: the file rule stays for that PR
#   CLASH: #<n> PR #<p> <path>  the merge trial of FREE ticket <n> against PR <p> conflicts
#   TRIAL-CLEAN: #<n> <path> PR #<p>[, PR #<p>]  every holder of this BUSY file merges clean with the names
#                           on ticket <n>'s `Files:` line: no clash with those PRs. Any doubt prints no line.
#                           A PR that passed review gets no trial: it never blocks, so it is on no CLASH line.
#   PASS_HOLDER: #<n> over PR #<p>  the `Files:` line of FREE ticket <n> names a PASSED file of PR <p>. The
#                           sweep reports it and passes `--over <p>` to start.sh.
#   FREE: #<n>              a ticket that may start now, best first. Every free ticket prints, so the sweep
#                           can skip one that clashes or waits on the owner and take the next (bug of 2026-11-24).
# A ticket is FREE when it is open, has a work label and no sub-issues (no tracker, no layer), no open
# blocker (the GitHub link only), none of the labels.skip labels, and is not taken: no linked branch, no old
# ticket-<n> branch and no open PR that closes it. Order: labels.first (a prefix) by number, then other work labels by number, then
# labels.last only when nothing else is free (a project repo: slice:mvp-*, other slices, slice:nits).
# The sweep drops a FREE ticket that would change a BUSY file, unless a TRIAL-CLEAN line covers it. Which
# files a ticket will change is known only to a reader of the ticket, so this script does not guess them.
# A file on a PASSED line drops no ticket.
# GitHub calls per run: 1 PR list, 1 list of old ticket-<n> refs, 1 paged GraphQL query, 1 compare per linked
# branch with no PR, and with a FREE ticket 1 review list per PR that holds a file. A merge trial also runs
# 1 `git fetch` per PR it needs, in the project's git_dir.
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "..", "tools")]
import branch_name  # noqa: E402
import clash_trial  # noqa: E402
import projects  # noqa: E402
import review_rounds  # noqa: E402
import taxonomy  # noqa: E402

NAME, _ = projects.from_argv(sys.argv[1:])
P = projects.project(NAME)
R, BASE = P["repo"], P.get("base", "main")
WORKER_CAP, PR_CAP = P["worker_cap"], P["pr_cap"]
L = P.get("labels") or {}
SHARED = set(P.get("shared_files", []))  # files whose clash is one line (a takeOrder item, a COPY line)
WORK = L.get("work")
SLICE = (WORK,) if isinstance(WORK, str) else tuple(WORK or ())
PR_FILES_MAX = 100  # `gh pr list --json files` gives at most this many files per PR
QUERY = """query($owner: String!, $name: String!, $endCursor: String) {
  repository(owner: $owner, name: $name) {
    issues(states: OPEN, first: 100, after: $endCursor) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number
        body
        labels(first: 30) { nodes { name } }
        subIssues { totalCount }
        blockedBy(first: 20) { nodes { state } }
        linkedBranches(first: 5) { nodes { ref { name } } }
        closedByPullRequestsReferences(first: 1, includeClosedPrs: false) { totalCount }
      } } } }"""


def gh(*args):
    out = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if out.returncode:
        raise SystemExit(f"free_tickets: gh {' '.join(args[:2])} failed: {out.stderr.strip()[:500]}")
    return json.loads(out.stdout)


def issues():
    owner, name = R.split("/")
    pages = gh("api", "graphql", "--paginate", "--slurp", "-F", f"owner={owner}", "-F", f"name={name}",
               "-f", "query=" + QUERY)
    errors = [e for p in pages for e in p.get("errors") or []]
    if errors:  # a ticket it could not read is never FREE
        raise SystemExit(f"free_tickets: gh api graphql failed: {errors}")
    return [i for p in pages for i in p["data"]["repository"]["issues"]["nodes"]]


def rank(labels):
    return taxonomy.ticket_rank(labels, L)


def passed_prs(prs):
    """(numbers of the PRs whose latest trusted verdict is PASS, UNKNOWN lines). A failed lookup is no PASS."""
    passed, unknown = set(), []
    for p in prs:
        if all(f["path"] in SHARED for f in p["files"] or []):
            continue  # it holds nothing that could block
        try:
            if review_rounds.latest_verdict_is_pass(review_rounds.fetch_pr_reviews(R, p["number"])):
                passed.add(p["number"])
        except review_rounds.RoundLookupError as e:
            unknown.append(f"UNKNOWN: PR #{p['number']} review lookup failed: {' '.join(str(e).split())}")
    # A cut file list of a PR with no PASS may hide a holder of any file: then no PR frees a file.
    if any(len(p["files"] or []) >= PR_FILES_MAX and p["number"] not in passed for p in prs):
        passed = set()
    return passed, unknown


def passed_files(prs, passed, branch_files):
    """{path: [PR numbers]} of the files that only passed PRs hold."""
    holders = {}
    for p in prs:
        for f in p["files"] or []:
            holders.setdefault(f["path"], []).append(p["number"])
    return {path: sorted(nums) for path, nums in sorted(holders.items())
            if path not in SHARED and path not in branch_files and passed.issuperset(nums)}


def pass_holder_lines(tickets, files):
    """A PASS_HOLDER line for each PR that holds a passed file named on a ticket's `Files:` line."""
    for n, body in tickets:
        line = clash_trial.files_line(body)
        for p in sorted({p for path, nums in files.items() if clash_trial.names_path(line, path) for p in nums}):
            yield f"PASS_HOLDER: #{n} over PR #{p}"


def main():
    prs = gh("pr", "list", "-R", R, "--state", "open", "--limit", "200",
             "--json", "number,headRefName,headRefOid,files,isDraft")
    waiting = sum(not p["isDraft"] for p in prs)
    if waiting > PR_CAP:
        print(f"CAP: {waiting} open PRs, more than {PR_CAP}: start nothing")
        return
    heads = {p["headRefName"]: p["number"] for p in prs}
    busy = {f["path"]: f"PR #{p['number']}" for p in prs for f in p["files"] or []}
    old = branch_name.legacy_branches(gh("api", branch_name.legacy_refs_path(R)))
    plan_holds = taxonomy.plan_hold_labels_lower(L)
    workers, free, branch_files, bodies = 0, [], set(), {}
    for i in sorted(issues(), key=lambda i: i["number"]):
        n, labels = i["number"], {l["name"] for l in i["labels"]["nodes"]}
        if i["subIssues"]["totalCount"]:
            continue
        branches = [b["ref"]["name"] for b in i["linkedBranches"]["nodes"] if b["ref"]]
        unlinked_old = n in old and old[n] not in branches
        if unlinked_old:
            print(f"OLD: #{n} {old[n]}")
        for b in branches:
            print(f"TAKEN: #{n} {b}" + (f" PR #{heads[b]}" if b in heads else ""))
        closing_pr = i["closedByPullRequestsReferences"]["totalCount"]
        no_pr = [b for b in branches if b not in heads]
        if no_pr:
            workers += 1
        for b in no_pr:
            for path in gh("api", f"repos/{R}/compare/{BASE}...{b}", "--jq", "[.files[].filename]"):
                busy.setdefault(path, f"#{n} branch {b}")
                branch_files.add(path)
        held = sorted(l for l in labels if l.lower() in plan_holds)
        if held:
            print(f"PLAN-WAIT: #{n} ({held[0]})")
            continue
        if taxonomy.is_skipped(labels, L):
            continue
        if SLICE and not any(l.startswith(SLICE) for l in labels):
            print(f"NO SLICE: #{n}")
        elif not (branches or unlinked_old or closing_pr
                  or any(b["state"] == "OPEN" for b in i["blockedBy"]["nodes"])):
            free.append((rank(labels), n))
            bodies[n] = i.get("body") or ""
    print(f"WORKERS: {workers}/{WORKER_CAP}")
    for path, where in sorted(busy.items()):
        print(f"{'SHARED' if path in SHARED else 'BUSY'}: {path} {where}")
    if any(r[1] < 2 for r, _ in free):
        free = [f for f in free if f[0][1] < 2]
    free.sort()
    tickets = [(n, bodies[n]) for _, n in free]
    passed, unknown = passed_prs(prs) if free else (set(), [])
    files = passed_files(prs, passed, branch_files)
    for path, nums in files.items():
        print(f"PASSED: {path} " + ", ".join(f"PR #{p}" for p in nums))
    for line in unknown:
        print(line)
    if P.get("git_dir"):
        open_prs = [p for p in prs if p["number"] not in passed]
        for line in clash_trial.lines(P["git_dir"], BASE, open_prs, tickets, SHARED, branch_files):
            print(line)
    for line in pass_holder_lines(tickets, files):
        print(line)
    for _, n in free:
        print(f"FREE: #{n}")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    sys.exit(main())
