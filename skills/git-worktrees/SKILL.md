---
name: git-worktrees
description: Run concurrent agents in isolated git worktrees without them colliding. Use before starting multi-file work in a repo where another agent may be active, when asked to "run these in parallel", "use worktrees", when dispatching a reviewer, or when about to git checkout/pull/stash in a repo you did not just create. Also covers where built deliverables live and how their branches merge back to trunk.
origin: authored
tags: [git, worktree, concurrency, multi-agent, merge]
version: 2.0.1
---

# Git worktrees

**In one line:** Gives every concurrent agent its own worktree so they cannot corrupt each other.

Say that line back when you start, so whoever invoked this knows
what they got.

Two agents in one working directory is the failure. File ownership does not
prevent it: `checkout`, `pull` and `stash` move the entire working tree
regardless of who owns which file. Those are different problems and need
different mechanisms.

## Before touching git in a shared repo

Run `git status --short` and `git branch --show-current` first. Uncommitted
changes, or a branch you did not create, mean someone else is in there. Make a
worktree instead of switching.

## Worktrees live inside the repo, in one gitignored `.worktrees/`, numbered

```
# WRONG. The obvious command, and it scatters checkouts through the
# folder that holds real projects.
git worktree add ../gpu-wt-tone -b fix/tone-in-report-header
git worktree add ../gpu-worktrees/cites -b feat/add-inline-source-cites
# ~/Edits/ now: gpu, gpu-wt-tone, gpu-worktrees, ... beside real repos

# RIGHT. From the repo root, one ignored container, zero-padded counter
# that never resets, folder named after its branch and not the repo.
cd ~/Edits/gpu
git worktree add .worktrees/01-tone  -b fix/tone-in-report-header
git worktree add .worktrees/02-cites -b feat/add-inline-source-cites
echo '.worktrees/' >> .gitignore
# ~/Edits/ now: gpu.   ls .worktrees/ -> 01-tone  02-cites
```

The parent holds one folder per project however many worktrees run. `ls .worktrees/`
gives the live count and the order they opened. A worktree is addressable as "02"
in a dispatch note. Deleting the repo takes its worktrees with it.

Concurrent worktrees follow the project `worker_cap` in `projects.json`
(`orca/loop/projects.py get <project> worker_cap`, default `4` when
the file has no entry, none when no settings file was read) before coordination costs exceed parallelism gains. The numbering
makes exceeding `worker_cap` visible.

Each implementer worktree (including `mattpocock-skills:implement-spec` if
installed) counts toward `worker_cap`.

Never rename or move a worktree while an agent is working in it.

## Every builder, fixer or documenter brief ends with the commit line

End every brief you give a builder, fixer or documenter with this line:

```
commit your work on your own branch before you return (on a detached HEAD, `git switch -c chore/wip-<folder>-save` first, 3 to 6 lowercase words), as a WIP commit if it is unfinished, and report the branch and SHA
```

A reviewer brief ends with fresh-eye's "Do not fix anything. Do not commit." instead.

A session in a project repo once closed while a builder worktree held a real build.
The next session, isolated to its own worktree, could not
run git in that worktree. The WIP commit is local, and the stopping session names
its branch, so a session on the same machine can read it. `/yw-workflow:handoff`
covers a worktree that returned without a commit.

## Cwd drift is the recurring accident

A shell that has drifted into a worktree will run `git merge` against the wrong
branch. Use `git -C /abs/path` or an explicit absolute `cd` in every git command,
never a bare relative one. Creating a worktree from inside another worktree
nests it; both have happened in one session.

## A reviewer gets its own worktree, never the author's

Read-only intent is not isolation. A reviewer proves a guard fires by breaking
something and rebuilding, which writes generated files into the tree the author
is editing. Keep the reviewer's worktree on a detached HEAD at the commit under
review (`git worktree add --detach .worktrees/review <sha>` or
`git switch --detach <sha>`), and it can attack the build as hard as it likes
without touching anyone's work.

See the `fresh-eye` skill for how to brief the reviewer.

## Merging back

Review the diff, run the checks fresh, then squash-merge to trunk. Never let two
agents run `git add`/`commit`/`push` against the same checkout at the same time,
even briefly: a commit can capture a half-written file.

Worktrees isolate the filesystem only. Ports, databases and external services
are still shared and need their own coordination.

A squash-merge leaves the source branch unmarked as merged, so `git branch
--merged` will not list it. Do not read that as "never merged".

## Only a handoff branch edits `docs/HANDOFF.md`

Every concurrent branch that appended to the handoff log hit a merge conflict in it, so the
owner moved the notes on 2026-09-21. Any other branch writes what the next session needs
in a `## Handoff notes` section of its PR body. After the merges, one handoff
pass on a `docs/handoff-*` branch sends each note to its home. The session
that merges the PRs runs that pass before it stops. The steps and the command
that collects the notes are in `/yw-workflow:handoff`.
One exception: a change to the Start here block itself edits the file on
any branch, as `/yw-workflow:handoff` says.

## A worktree must not hold its own copy of gitignored input data

Untracked data (an export, a proposal file, a source spreadsheet) exists once
per worktree. Copy it into a worktree and a script run there reads and WRITES the
worktree's copy, reports success, and the file every other script reads is
untouched. Both halves are quiet: the write succeeds, and the read that would
show the truth happens somewhere else. One such run reported seven records
updated, against a copy nobody else reads, and it was repeated in a commit
message and to a person before a reviewer running the same script from a
normal checkout found it.

Read and write that data from the main checkout. The isolation rule above is
about git commands moving the whole tree, so reading and writing one file there
is fine. Only one worktree at a time, though, and its agent says so before it
starts: two worktrees both following this rule would both write that one file. If a
worktree genuinely needs its own copy, delete that copy the moment the run is done.

The mechanism form of this rule is a path resolver that refuses an ambiguous
gitignored path. Nobody has built one, so this section is prose that each script
author has to remember.

## Built deliverables live in `deliverables/`, one folder, never the repo root

```
# WRONG. Generated files sit beside the code that makes them, so a reader
# cannot tell what is source and what is output, and a tracked .xlsx at
# root looks like something a person edited by hand.
repo/report.xlsx  repo/deck.html  repo/memo.md  repo/build_deck.py

# RIGHT.
repo/build_deck.py                 # source: the thing you edit
repo/deliverables/deck.html        # output: the thing you send
repo/deliverables/report.xlsx
```

The folder name answers "what do I open" and "what do I edit" without asking.
Keep filenames fully descriptive: `deliverables/q3-compute-benchmark-slides.html` is
what lands in an email attachment.

Track outputs when they are the product and someone needs the file without a
build. Gitignore them when they are large binaries that churn every build.
Either way they are generated: fix the input, never the output, and say so in
the folder's own README.

When the path changes, every documented build command changes with it, in
`CLAUDE.md` and `README`, and in the PR's `## Handoff notes` for the handoff
pass to carry into `docs/HANDOFF.md`, or the docs send the next person to a file
that is no longer there.

A loose preview copy at the repo root gets swept into an unrelated worktree's
`git add -A`. That has happened. Write previews to the scratchpad.

## Mechanism over prose

When a rule here gets broken, the fix is a mechanism. Prefer, in order: a hook
that blocks it, CI that fails on it, a config setting that forbids it, then
prose. The concurrency rule above was prose for months and broke the first time
it mattered. It is now this plugin's `hooks/git-safety-guard.sh`, which guards
against those commands.

For a repo meant to last: CI runs the repo's own documented checks on every push
and PR, and branch protection on trunk requires that CI to pass and blocks
force-push. Local pre-commit hooks are bypassed with `--no-verify`, so they
complement server-side protection rather than replace it.

## Hands off to

- A worktree finishes: its branch does NOT merge on its own. `/yw-workflow:ship-loop` step 4 dispatches
  `/yw-workflow:fresh-eye` at the branch tip, and the branch merges only after a round comes
  back clean. A branch that merges unreviewed is the failure this whole set exists
  to prevent.
- Setting up a repo that has no CI or branch protection to merge into:
  `/yw-workflow:harden` first.
- The measured findings behind this skill (the venv benchmark, the worktrunk
  evaluation) live in `docs/DECISIONS.md` in this plugin, dated, because they
  age and this procedure does not.
