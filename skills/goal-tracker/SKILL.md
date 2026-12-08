---
name: goal-tracker
description: Set up a pinned goal tracker issue that holds an ELI5 and the goal with its due date, backed by layer sub-issues, one slice label per work issue, and a sync script that keeps the tickets in order. Use when the owner asks for a "north star tracker", a "pinned tracker", a "goal tracker", to "track a project to done", to "make this issue a tracker", or to follow the "tracker style", or when a backlog serves one goal with a target date and more than one part.
origin: authored
tags: [github-issues, tracker, sub-issues, progress, planning]
version: 1.5.0
---

# Goal tracker

**In one line:** One pinned issue says in plain words what the goal is and when it is due, and a script keeps the tickets under it in order.

Say that line back when you start, so whoever invoked this knows what they got.

The pattern comes from the tracker of edsim-paper, a private repo, read
2026-11-15. The code beside this file is a general copy of its code:

- `tracker_sync.py`: the sync logic.
- `tracker_p3.py`: the rule that no P3 work is under a tracker.
- `test_tracker_p3.py`: its offline self-check, with a fake `gh`.
- `tracker_progress.py`: the rule for the top issue body, the group counts,
  and the start order.
- `test_tracker_sync.py`: its offline self-check. CI runs both tests through
  `hooks/tests/goal-tracker-selftest.py`.
- `tracker.yml`: the optional workflow.
- `tracker-layers.yml`: a template of the label-to-layer map.

`docs/DECISIONS.md` (2026-11-15) says why the copy lives here.

## No P3 work, ever

A tracker never holds P3 work (owner rule 2026-12-08, every repo). No P3 issue
is a sub-issue of a tracker or of anything under it, at any depth, and none is a
row in a tracker body or a layer body. A P3 issue stays open with its `P3`
label and no tracker parent. Do not close it. Do not relabel it. Do not add it
by hand, e.g. with `gh issue create --parent` or `--add-sub-issue`.
An issue labeled `P3` and another priority too, e.g. `P1`, counts as P3.

`tracker_p3.py` holds the rule, and the sync script runs it:

- It never adds a P3 issue. `--migrate --label <N>=...` on a P3 issue exits 1
  before it writes anything. A P3 with a `slice:` label is left where it is.
- Each `--sync`, `--migrate` and `--p3` run reads the whole tree and prints each
  P3 sub-issue and body row. It changes nothing about them without `--apply`.
- `--apply` unlinks each one, cuts each row, reads the tree back, and exits 1 if
  a P3 is still there. This also takes out an issue that got the `P3` label
  after it joined the tree.
- `--counts` and `--order` leave P3 tickets out.

A row is a table line, a list item, or a line that starts with an issue
reference. `--apply` cuts only a tracker row: a table line that is not a header,
or a one-line list item or bare line that starts with the reference, e.g.
`- [ ] #12 old nit`.
It cuts one only when every issue it names is P3. Any other row that names P3
is printed and left for a hand edit: one that also names other work (e.g.
`- #12 blocks #5` with a P2 `#5`, or a pull request of another repo), one that
starts with prose (e.g. `- Later: #12`), or one whose text runs over more
lines. The run exits 1 while such a row is there. Fenced code is not read.

`--sync` and `--migrate` check the tree again after the moves. A ticket can
bring a P3 sub-issue or row with it. That run exits 1, and the next `--apply`
run takes it out.

The bodies read are the tracker's and that of every issue under it that has
sub-issues, at any depth, plus each one titled `Layer: ...` or labeled
`tracker`. A repo with `body: none` still gets its P3 rows cut by `--apply`.

For a tracker with no map file, name the top issue. Dry run first:

    GITHUB_REPOSITORY=<owner>/<repo> python3 tools/tracker_sync.py --p3 --tracker <n>
    GITHUB_REPOSITORY=<owner>/<repo> python3 tools/tracker_sync.py --p3 --tracker <n> --apply

Undo one unlink (`<id>` from `gh api repos/<owner>/<repo>/issues/<child> --jq .id`):

    gh api -X POST repos/<owner>/<repo>/issues/<parent>/sub_issues -F sub_issue_id=<id>

A cut row is in the edit history of the issue body, and in the run's output.

## When a repo gets one

Set one up when the work has a goal with a target date and more than one part,
e.g. a release with code, docs and tests. The owner sees the whole goal on one
page.

Skip it for one ticket, or for a short backlog with no date. The open issue
list is enough there.

## How it differs from the free work check

- The repo's free work check (skill `handoff`) tells the next session which
  ticket to take. A ticket's state is on GitHub: a "blocked by" link, a
  `needs-owner` label, a linked branch.
- The tracker tells the owner what the goal is and when it is due. No session
  takes it. The counts per group come from `--counts` (step 3).

A session starts from the free work check. It reads `docs/tracker.md` (step 3)
to pick the `slice:` label of a new ticket. A start-order reader (e.g. the sweep of
twenty's `~/.orca/bots/twenty/skills/loop.sh`) reads the start order from the
layers with `--order` (step 3).

## Setup

### 1. Ask the owner first, in one AskUserQuestion call

Ask each question as checkboxes, with the recommended option marked.

- **Do tooling tickets go on the tracker?** Options: yes, as their own
  `Layer: Tooling` (recommended), or no, they stay off.
  Ask once, so the layer list does not change after the build.
- **Is this format right?** Show a draft of the top issue's goal line, the
  repo doc `docs/tracker.md` (step 3) and the layer list (step 4). Options: yes, build it (recommended once the draft
  is shown), or change it first. #81, a retro of the edsim-paper session
  that built the tracker three times, asks for this: "Show the owner the
  tracker format before building it".
- **May the repo get the sync workflow?** It spends Actions minutes on five
  issue events (step 8). `~/CLAUDE.md` section 3 says to ask before you add a
  workflow. Options: yes, add it (recommended when issues change often), or
  no, run the script by hand.

### 2. Start from the finished product

List every part that the finished product needs. Then map the open tickets
onto that list, and file a ticket for each part with none. #81 gives the
reason: the first edsim-paper tracker "was built from the open tickets, so
whole paper parts had no ticket". It names the acknowledgments, the data and
code availability statement, one approval per state, the arXiv form fields,
and the owner's read of the draft.

### 3. The top issue, and the repo doc for agents

The top issue is for the owner. Its body holds two lines and nothing else, and
no progress bars (owner decision 2026-12-01, #386). The first is the ELI5: one
line that starts with `ELI5:` and says in plain words what the tracker holds,
e.g. `ELI5: This page counts the tickets of the v2 release, one group per
part.` The second is the goal line, with the due date, e.g. `Goal: v2 is out.
Due 2026-12-16.` Write both with `gh issue edit <n> --body-file <file>`. The
body holds no ticket rows and no how-to: every detail of a ticket
(what it does, its state, an owner step, notes) lives in the ticket itself.

The how-to is for agents, so it lives in the repo, in `docs/tracker.md`. Write
that doc in the setup, in the same PR as the map file (step 6). It has these
parts, each one short:

- **The tracker.** The top issue's number, and its link.
- **Done means.** When one item counts as done, e.g. its PR merged after a
  review that passed.
- **Order.** The layers in time order. A new part goes where it happens in
  time.
- **How to add work.** Give each issue one `slice:` label. The sync script
  does the rest.
- **The recount command**, so a reader can check the counts:

      gh api 'repos/<owner>/<repo>/issues/<n>/sub_issues?per_page=100' --paginate --jq '.[] | "\(.number) \(.title) \(.sub_issues_summary.completed)/\(.sub_issues_summary.total)"'

Pin the issue: `gh issue pin <n>`.

#### The body

Each `--sync` run checks the body against the rule above. It writes the body
only when the body differs from the ELI5 line, a blank line, then the goal
line. The one change it makes alone is to cut the bar block (between
`<!-- tracker-progress:start -->` and `<!-- tracker-progress:end -->`) that
older versions wrote. The bars are derived data, so no text is lost.

The run writes no body, and exits 1 with a message, in these cases:

- The body holds other text (a second line, a section). The message says to
  move it into `docs/tracker.md` or its ticket.
- The body has no `ELI5:` line. Only the owner can write it. The message says
  what to write, e.g. `ELI5: This page counts the tickets of the v2 release,
  one group per part.` Ask the owner for the wording if the goal is not clear.
- The body has no goal line: the second line does not start with `Goal:`, or
  nothing follows it. The message gives the form. The sync does not check the
  due date.
- The goal line is above the ELI5 line.

An `ELI5:` line with no text after it counts as no `ELI5:` line.

The rest of the run still happens: the moves, the layer states, the warnings
and the list of issues with no `slice:` label. So a sync never cuts text that
nobody moved.

A repo that keeps its own body by hand adds the line `body: none` to the map
file (step 6). Then `--sync` never reads or writes the body. The moves, the
layer states, `--order` and `--counts` work as before.

#### Closed work

GitHub lets a parent hold 100 sub-issues. When a layer or the top issue would
pass 90, `--sync` moves its closed sub-issues into an issue titled `Closed work
of #<n>`, then `Closed work of #<n> (2)` when that one holds 100. Each part is a
sub-issue of the top issue. Nobody edits a part by hand.

- Open work never moves into a part. A reopened ticket goes back to its layer.
- An issue with sub-issues, a P3 issue and an exempt one never move into a part.
- On a top issue that holds 100, one closed sub-issue moves into the new part
  before the part is linked. If none can leave, no part is made.
- A part that a failed run left open and unlinked is linked or used again.
- A closed ticket from outside a full parent stays unlinked. This saves writes.
- A parent that cannot take more gives a warning line, and the run still passes.

#### Counts

`--counts` prints one line per layer, in the order of the map file, and writes
nothing. A start-order reader or the loop can use it. It reads the layer
issues and the closed-work parts, never the body. A ticket in a part counts in
the layer of its `slice:` label:

    python3 tools/tracker_sync.py --counts
    Layer: Docs: 3 of 7 closed

#### Start order

The start order is the layer order of the map file, then the order of the
sub-issues inside each layer, as GitHub lists them. Drag a sub-issue in its
layer to move it. Closed tickets drop out. `--order` prints the open tickets
in this order, one per line, and writes nothing:

    python3 tools/tracker_sync.py --order

A start-order reader, e.g. the sweep, calls this and reads the lines. It never
parses the body. `tracker_progress.start_order()` holds the rule, and the test
runs `--order` on a tracker of this shape.

#### Moving an existing tracker

An old tracker body may hold a bar block, ticket details (e.g. a per-ticket table with notes
or an owner step) and how-to sections (Order, How to add work, Recount). The
sync cuts the bar block alone. It refuses a body with any other text, or with
no ELI5 line, until the last step below fixes it. Until then, each
run of the script (dry or not) does its work, prints the issues with no
`slice:` label, then prints the refusal and exits 1. That exit 1 says the last
step is still open. Move every line out of the old body:

1. Write `docs/tracker.md` (step 3). Move into it each how-to section of the
   old body: Done means, Order, How to add work, Recount. Merge it before the
   next step cuts the body.
2. For each row or line of the old body that names a ticket, compare it to
   the ticket. Add each fact the ticket lacks as a comment on it, e.g.
   `gh issue comment <n> --body "From the tracker body: <the fact>"`.
3. Make one layer issue per group (step 4), with the migration (step 7).
4. Move each fact about a group that names no ticket into the body of its
   layer issue, e.g. a due date (`Due: 2026-12-16/17`) or a done means line.
   Use `gh issue edit <layer> --body-file <file>`.
5. Put each ticket under its layer, in the old start order. Give it the
   `slice:` label of its group.
6. Check `python3 tools/tracker_sync.py --order` against the old order.
7. Read the old body once more. Each line must now be in `docs/tracker.md`,
   in a ticket, or in a layer body. Then write the ELI5 line and the goal line
   with `gh issue edit <n> --body-file <file>`, and run `--sync`. If the old
   body has no ELI5, ask the owner what the tracker holds, in plain words,
   and write that. The bar block needs no step: `--sync` cuts it.

### 4. One layer issue per part, and why

GitHub counts only direct sub-issues. This command shows the count of the top
issue:

    gh api repos/<owner>/<repo>/issues/<n> --jq .sub_issues_summary

So a part nested under a part is lost from every count above its parent. #81
gives the second cause of the rebuilds: with the parts nested, "The bar
showed 11 parts and hid the 17 nested ones".

Layers answer this with three levels only: top issue, then layers, then work
issues. The top count is of layers. Each layer has its own count over its
work issues (`--counts`). Never add a fourth level.

The top count moves only when a whole layer closes. Read the layer counts for
the detail.

Name each layer `Layer: <part>`, e.g. `Layer: Docs`. The script finds the
layers by title.

### 5. One `slice:` label per issue

Give every work issue that is not P3 exactly one `slice:` label, e.g. `slice:docs`. Make
each label before the migration, with a description. The migration uses the
description as the body of the new layer issue.

    gh label create slice:docs --force --description "The user docs"

The script skips an issue with two `slice:` labels and prints a warning. It
moves an issue with no `slice:` label out of a layer, back under the top
issue. It lists each such issue under the top issue, with the flag to label it.

An agent that files an issue for a tracked goal gives it a `slice:` label at
once, in the same `gh issue create` call:

    gh issue create --title "<title>" --body "<body>" --label slice:<part>

The body has the five parts of `ship-loop` step 1, with `## ELI5` first.

An issue with no `slice:` label is in no layer, so no count has it, and the
goal reads closer to done than it is. Step 9 finds such issues.

### 6. The label-to-layer map

Copy `tracker-layers.yml` from this folder to `.github/tracker-layers.yml`.
Set `tracker:` to the top issue's number. The script refuses to run while it
is empty. Then write one line per label, with the title of its layer. A repo that keeps
the body by hand adds one `body: none` line, before `layers:`. The map
holds no layer numbers, so the migration can run again safely.

The script reads only the forms in the template: `tracker: <number>`, an
optional `body: none`, the `layers:` line, and each layer as `"slice:<part>": "<title>"` in double
quotes, indented two spaces. `<part>` is lower-case letters, digits and `-`.
A title holds no `"` and no backslash. Comment and blank lines are skipped.
Any other line, or a key given twice, stops the script with its line number.

### 7. The sync script, and the optional workflow

Copy from this folder, once per repo:

- `tracker_sync.py`, `tracker_progress.py`, `tracker_p3.py` and
  `tracker_closed.py` to `tools/`.
- `tracker.yml` to `.github/workflows/tracker.yml`, only if the owner said
  yes in step 1.

The test stays here. It checks the general copy, and it reads the template
beside it. A repo that changes its copy of the script can copy the test too,
and point it at its own map file.

Each `--sync` run puts the whole tracker in order:

- It moves each issue with one `slice:` label under its layer.
- It moves an issue with no `slice:` label back under the top issue.
- It closes each layer whose issues are all closed, and reopens it if not.
  A layer with no issues left to count (P3 and exempt ones do not count) keeps
  its state: no ticket was finished.
- It moves closed sub-issues out of a full layer or top issue (step 3,
  "Closed work").
- It leaves any issue with an exempt label or a `slice:` label in another
  tracker's map unmoved and prints a warning naming the issue and the label.
  Sibling tracker maps beside `--config` (and any `--other-config` paths) are
  checked automatically. Exempt tickets also drop out of `--counts` and `--order`.
- Then it checks the top issue body (step 3). It cuts an old bar block, and it
  refuses a body with other text or with no ELI5 line. It never writes bars.

The workflow is optional. It runs `--sync --apply` on each of its five issue events.
Without it, run the script by hand from the repo root after issues change:

    python3 tools/tracker_sync.py --sync --dry-run
    python3 tools/tracker_sync.py --sync --apply

The first time, make the layers with the migration. Run each step dry first.
The first dry run lists each issue under the top issue that has no `slice:`
label, with the flag to give it one, e.g.
`#<N> under #<T> has no slice: label (give it one: --label <N>=slice:<part>)`.

    python3 tools/tracker_sync.py --migrate --dry-run
    python3 tools/tracker_sync.py --migrate --dry-run --label <N>=slice:<part>
    python3 tools/tracker_sync.py --migrate --label <N>=slice:<part>
    python3 tools/tracker_sync.py --sync --dry-run

Give one `--label` for each issue the first dry run lists. The docstring of
`tools/tracker_sync.py` has the undo steps.

### 8. What it costs

The workflow runs on five issue events: opened, labeled, unlabeled, closed and
reopened. Each one starts a job on `ubuntu-latest`, so each of those events
spends Actions minutes. Ask the owner before you add it (step 1). A run by
hand costs no minutes.

The workflow runs one job at a time. Each run reads the whole tracker, so a
run that GitHub cancels loses nothing.

### 9. Find the issues no tracker counts

After it syncs, each `--sync` run lists each open issue of the repo with no
`slice:` label, one line each. A real line from the twenty repo:

    #581 has no slice: label (Cut scripts/person_match_eval.py below the module size limit)

It skips the top issue, each layer, each closed-work part, each P3 issue, and each issue with a `tracker` label. Add other labels to skip as an `exempt:` list at the end of the map file (exact names or `*` wildcards, case-insensitive). Exempt tickets are left unmoved by `--sync`, excluded from `--counts` and `--order`, and skipped here:

    exempt:
      - "wayfinder:map"
      - "slice:v2-*"

The list is a warning, and the exit code stays 0. With `--strict` the exit
code is 1 while the list has a line. Run it with `--strict` in a CI step or a
weekly check, so an unlabeled issue shows up:

    python3 tools/tracker_sync.py --sync --dry-run --strict

Found 2026-11-23 in the twenty repo: its MVP tracker showed 13 of 45 done
while 9 open MVP tickets had no `slice:` label, and nothing said so. Ask the
owner before you add a workflow or a schedule for this check.

## Hands off to

- The owner questions of step 1: `/yw-workflow:need-me` is the format.
- A part of the finished product with no ticket: `/yw-workflow:ship-loop`
  says what a ticket needs, and builds each one.
- The next session needs to know what to do: `/yw-workflow:handoff` and the
  repo's free work check. The tracker shows progress, and the check says
  what is next.
