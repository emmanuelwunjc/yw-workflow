# Handoff

## Start here

You are a fresh session. This file and the repo's open tickets are your
whole briefing. Nobody writes you a separate prompt. Do these in order.

1. Load skills `ship-loop`, `git-worktrees` and `fresh-eye` before touching
   anything. Read the repo `CLAUDE.md`.
2. Run the repo's free work check, the command its `CLAUDE.md` names. It
   prints the tickets that may start now, first one first. The repo names
   no free work check: read `## Next` in this file for the tasks, and go
   to step 4.
3. Take tickets. The owner named one: take it. If the check does not print
   it, tell the owner why, and stop. Else take the first two to four the
   check prints. It prints none: tell the owner, and stop. Take each
   ticket with a branch linked to it, in its own worktree (`git-worktrees`):
   `gh issue develop <N> --name <type>/<N>-<slug> --base <trunk> --checkout --worktree .worktrees/<NN>-<slug>`
   (`<slug>` is 3 to 6 lowercase words, max 50 chars, or derive with `orca/loop/branch_name.py`).
   The linked branch marks the ticket taken. If gh refuses, change
   nothing, stop, and tell the owner. Then run `gh issue develop --list <N>`.
   It lists a branch other than yours: another session took the ticket at
   the same time. Delete your branch on GitHub and your worktree, and take
   the next ticket.
4. Read `## Now` in this file. Run the recount commands before trusting
   any number. Start more tickets as earlier ones merge. Ask the owner
   nothing that this file or the tickets answer.

A ticket's state lives on GitHub, never in this file. A "blocked by" link
holds it back. The label `needs-owner` or `wayfinder:grilling` makes it
wait. A linked branch marks it taken. When you stop with a ticket not
finished, push its branch and comment on the ticket where the work stopped.
Delete the branch only when it holds no work: that frees the ticket.
Leave this block alone.

Judgment and reasoning only. No counts, no SHAs, no issue tallies: those rot
within hours. Derive them with `gh issue list` and the scripts in the repo.

## Now

This repo is a standalone engineering workflow and multi-agent orchestration platform for Claude Code, Antigravity CLI (`agy`), and Orca. It ships 17 skills, 4 role agents (`agents/*.md`), 15 wired hooks in `hooks/hooks.json` (including `hooks/bot-delegation-guard.py`), `hooks/no-email-send.py` for `agy`, and the Orca work loop (`orca/loop/`). `README.md` summarizes each skill and hook, `docs/HOOKS.md` documents the hook rules, and `tools/check-repo.py` checks counts and tables on every run.

Core subsystems in place:

- **Guard hooks and CI action:** Runtime hooks live directly in `hooks/` and self-tests live in `hooks/tests/` (`hooks/tests/*-selftest.*`). `.github/actions/guards/action.yml` exposes the reusable PR guard check.
- **Orca loop (`orca/loop/`):** Autonomous ticket ranking, clash-checked parallel worktree dispatch, patrol precheck (`orca/loop/patrol_precheck.sh`), terminal closeout, and cleanup. Loop tests live in `orca/loop/tests/` and run via `bash orca/loop/selftest.sh`.
- **Cross-tool sync and model presets:** `tools/yw-models` switches role-based model and effort presets across Claude Code, `agy`, and Orca. `agy/sync.py` keeps rules, skills, plugins, settings, and bot homes aligned (`agy/README.md`).
- **Four-axis GitHub taxonomy:** `tools/label_sync.py` and `tools/label_taxonomy.json` standardize priority (`P0`..`P3`), type, area, and status labels.
- **Retired mechanisms:** Mutation testing is retired per the 2026-12-03 owner decision (`docs/adr/0001-mutation-runner-copied-verbatim.md` is superseded). `lane` issues and `lane_claim.py` are retired (`#228`); tickets are claimed with `gh issue develop`. `skills/git-lanes/SKILL.md` remains intact for compatibility while sibling repos finish migrating to `git-worktrees`.

Verification commands (`.github/workflows/ci.yml` runs the first three):

```bash
(for t in ./hooks/tests/*-selftest.*; do "$t" || exit 1; done)
bash orca/loop/selftest.sh
./tools/check-repo.py
/usr/bin/python3 ./tools/check-repo.py
python3 agy/sync.py --check --scope all
git log --oneline origin/main..HEAD
```

- **Short handoff layout (`#193`):** This file keeps only `## Start here`, `## Now`, `## Next`, and `## Read next`. Durable trade-offs go to `docs/adr/`. `docs/DECISIONS.md` is frozen history.
- **Owner bypass of Loop 1 (`#803`):** The PR label `human_bypass` skips only the `loop1-gate` guard rule when the account named by the `human-bypass-owner` action input (variable `HUMAN_BYPASS_OWNER`) applied it. `review-gate` (Loop 2) is untouched. The bypass check runs only when Loop 1 would fail. The docs are in `docs/HOOKS.md`, "Owner bypass of Loop 1". Not done: a test on a real PR with a real label. The tests use a fake GitHub API.
- **Every PR raises the plugin version:** Check `git show origin/main:.claude-plugin/plugin.json` before raising `.claude-plugin/plugin.json`.
- **This repo is public:** Check every commit on a branch for private-repo detail before pushing (`docs/adr/0004-public-repo-holds-no-private-detail.md`). Never push local `feat/132*` branches (`#278`).

## Next

1. `after #496`: Execute Stage 3 (`#497`) to overhaul `README.md` as the standalone platform front page and align companion docs (`docs/HOOKS.md`, `agy/README.md`, `skills/*/SKILL.md`, and `.claude-plugin/marketplace.json`).
2. `parallel`: Each consumer repo that pins the guards action by SHA needs its own change before the owner bypass works there: add `labeled` and `unlabeled` to its guards workflow types, pass `human-bypass-owner: ${{ vars.HUMAN_BYPASS_OWNER }}`, bump the pin, and set the variable. No ticket exists yet in `georgetown-mdi-gates4/gates-partner-tracking`. Follow-up nits for the bypass are `#805`.
3. `parallel`: Take any open ticket on GitHub with no linked branch, no open blocker, and no `needs-owner` or `wayfinder:grilling` label:
   `gh issue list --state open --json number,title,labels`

Waits on the owner:

- Items labeled `needs-owner` (`gh issue list --label needs-owner --state open`).

## Read next

- `docs/adr/`: one file per decision, and why it went that way.
- `docs/DECISIONS.md`: older decisions and measurements, frozen on
  2026-11-24.
- `gh pr list --state merged --limit 50`: what merged. Each PR body's
  `## Handoff notes` says why.
- `git log -p -- docs/HANDOFF.md`: every earlier version of this file.
