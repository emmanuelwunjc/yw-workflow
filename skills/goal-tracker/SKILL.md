---
name: goal-tracker
description: Set up a pinned goal tracker issue whose progress bars update with no hand edits, from layer sub-issues, one slice label per work issue, and a sync script. Use when the owner asks for a "north star tracker", a "pinned tracker", a "progress bar issue", a "goal tracker", to "track a project to done", to "make this issue a tracker", or to follow the "tracker style", or when a backlog serves one goal with a target date and more than one part.
origin: authored
tags: [github-issues, tracker, sub-issues, progress, planning]
version: 1.3.0
---

# Goal tracker

**In one line:** One pinned issue shows how far a goal is, and a script keeps its progress bars current with no hand edits.

Say that line back when you start, so whoever invoked this knows what they got.

The pattern comes from the tracker of edsim-paper, a private repo, read
2026-11-15. The code beside this file is a general copy of its code:

- `tracker_sync.py`: the sync logic.
- `tracker_progress.py`: the progress bars of the top issue body, and the
  start order.
- `test_tracker_sync.py`: its offline self-check. CI runs it through
  `hooks/goal-tracker-selftest.py`.
- `tracker.yml`: the optional workflow.
- `tracker-layers.yml`: a template of the label-to-layer map.

`docs/DECISIONS.md` (2026-11-15) says why the copy lives here.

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
- The tracker tells the owner how far the goal is, one bar per group. No
  session takes it.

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

The top issue is for the owner. Its body holds at most one goal line, then the
progress bars, and nothing else. The goal line names the goal and the due
date, e.g. `Goal: v2 is out. Due 2026-12-16.` The sync script writes the bars
(below). The body holds no ticket rows and no how-to: every detail of a ticket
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
- **The recount command**, so a reader can check the bars:

      gh api 'repos/<owner>/<repo>/issues/<n>/sub_issues?per_page=100' --paginate --jq '.[] | "\(.number) \(.title) \(.sub_issues_summary.completed)/\(.sub_issues_summary.total)"'

Pin the issue: `gh issue pin <n>`.

#### The progress bars

Each `--sync` run writes one bar per group between two marker lines,
`<!-- tracker-progress:start -->` and `<!-- tracker-progress:end -->`, below
the goal line. The run writes the body only when a bar changed.

The run keeps one line of text above the markers as the goal line. If the body
holds any other text (a second line, a section, text below the bars), the run
writes no body and exits 1, with a message that says to move the text into
`docs/tracker.md`. The rest of the run still happens: the moves, the layer
states, the warnings and the list of issues with no `slice:` label. So a sync
never cuts text that nobody moved.

A group is a layer issue (step 4). Its bar counts the layer's sub-issues, in
the order of the map file (step 6), e.g.:

    - Layer: Chat bot answers: █████████░ 94 of 99 closed

Nobody edits a bar by hand. The next run writes it again.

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

An old tracker body may hold ticket details (e.g. a per-ticket table with notes
or an owner step) and how-to sections (Order, How to add work, Recount). The
sync refuses such a body until the last step below cuts it. Until then, each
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
   in a ticket, or in a layer body. Then cut the body to the goal line with
   `gh issue edit <n> --body "<goal line>"`, and run `--sync`.

### 4. One layer issue per part, and why

GitHub counts only direct sub-issues. This command shows the count that the
top issue's bar uses:

    gh api repos/<owner>/<repo>/issues/<n> --jq .sub_issues_summary

So a part nested under a part is lost from every bar above its parent. #81
gives the second cause of the rebuilds: with the parts nested, "The bar
showed 11 parts and hid the 17 nested ones".

Layers answer this with three levels only: top issue, then layers, then work
issues. The top bar counts the layers. Each layer has its own bar over its
work issues. Never add a fourth level.

The top bar moves only when a whole layer closes. So it can show no progress
while many work issues inside the layers are closed. Read the layer lines of
the recount command for the detail.

Name each layer `Layer: <part>`, e.g. `Layer: Docs`. The script finds the
layers by title.

### 5. One `slice:` label per issue

Give every work issue exactly one `slice:` label, e.g. `slice:docs`. Make
each label before the migration, with a description. The migration uses the
description as the body of the new layer issue.

    gh label create slice:docs --force --description "The user docs"

The script skips an issue with two `slice:` labels and prints a warning. It
moves an issue with no `slice:` label out of a layer, back under the top
issue. It lists each such issue under the top issue, with the flag to label it.

An agent that files an issue for a tracked goal gives it a `slice:` label at
once, in the same `gh issue create` call:

    gh issue create --title "<title>" --body "<body>" --label slice:<part>

The body has the six parts of `ship-loop` step 1, with `## ELI5` first.

An issue with no `slice:` label is in no layer, so no bar counts it, and the
goal reads closer to done than it is. Step 9 finds such issues.

### 6. The label-to-layer map

Copy `tracker-layers.yml` from this folder to `.github/tracker-layers.yml`.
Set `tracker:` to the top issue's number. The script refuses to run while it
is empty. Then write one line per label, with the title of its layer. The map
holds no layer numbers, so the migration can run again safely.

The script reads only the forms in the template: `tracker: <number>`, the
`layers:` line, and each layer as `"slice:<part>": "<title>"` in double
quotes, indented two spaces. `<part>` is lower-case letters, digits and `-`.
A title holds no `"` and no backslash. Comment and blank lines are skipped.
Any other line, or a key given twice, stops the script with its line number.

### 7. The sync script, and the optional workflow

Copy from this folder, once per repo:

- `tracker_sync.py` and `tracker_progress.py` to `tools/`.
- `tracker.yml` to `.github/workflows/tracker.yml`, only if the owner said
  yes in step 1.

The test stays here. It checks the general copy, and it reads the template
beside it. A repo that changes its copy of the script can copy the test too,
and point it at its own map file.

Each `--sync` run puts the whole tracker in order:

- It moves each issue with one `slice:` label under its layer.
- It moves an issue with no `slice:` label back under the top issue.
- It closes each layer whose issues are all closed, and reopens it if not.
  A layer with no issues closes at once: the script asks whether all its
  issues are closed, and that is true of an empty layer.
- Then it writes the goal line and the progress bars into the top issue body
  (step 3), only when a bar changed. It refuses a body with other text.

The workflow is optional. It runs `--sync` on each of its five issue events.
Without it, run the script by hand from the repo root after issues change:

    python3 tools/tracker_sync.py --sync --dry-run
    python3 tools/tracker_sync.py --sync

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

It skips the top issue, each layer, and each issue with a `tracker` label. Add other labels to skip, e.g. maps that are no work item, as an
`exempt:` list at the end of the map file:

    exempt:
      - "wayfinder:map"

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
