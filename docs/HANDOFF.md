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

This repo is a standalone engineering workflow and multi-agent orchestration platform for Claude Code, Antigravity CLI (`agy`), and Orca. `README.md` summarizes each skill and hook. `docs/HOOKS.md` documents the hook rules. `tools/check-repo.py` checks the README tables against the tree on every run.

Core subsystems:

- **Guard hooks and CI action:** Runtime hooks are in `hooks/`, and `hooks/hooks.json` wires them. Self-tests are in `hooks/tests/`. `.github/actions/guards/action.yml` is the reusable PR guard check.
- **Orca loop (`orca/loop/`):** Ticket ranking, clash-checked parallel worktree dispatch, patrol precheck, terminal closeout, and cleanup. Tests are in `orca/loop/tests/`.
- **Cross-tool sync and model presets:** `tools/yw-models` switches model and effort presets by role. `agy/sync.py` keeps rules, skills, plugins, settings, and bot homes aligned (`agy/README.md`).
- **Labels:** `tools/label_sync.py` and `tools/label_taxonomy.json` set the priority, type, area, and status labels.
- **Retired:** Mutation testing (`docs/adr/0001-mutation-runner-copied-verbatim.md` is superseded). `lane` issues (`#228`): claim a ticket with `gh issue develop`. `skills/git-lanes/SKILL.md` only points to `git-worktrees`.

Commands (`CLAUDE.md` `## Checks` names the tests, and `.github/workflows/ci.yml` runs the full set):

```bash
./tools/check-repo.py
/usr/bin/python3 ./tools/check-repo.py   # the system Python on macOS
python3 agy/sync.py --check --scope all  # exit 1 means this computer has drift
git log --oneline origin/main..HEAD
```

- **Short handoff layout (`#193`):** This file keeps only `## Start here`, `## Now`, `## Next`, and `## Read next`. Durable trade-offs go to `docs/adr/`. `docs/DECISIONS.md` is frozen history.
- **Every PR raises the plugin version**, a docs-only PR too. Read `git show origin/main:.claude-plugin/plugin.json` before you raise it.
- **This repo is public:** Check every commit on a branch for private detail before you push (`docs/adr/0004-public-repo-holds-no-private-detail.md`).
- **Python 3.9:** The hooks, tools, and self-tests must run on it (`README.md`). CI has no 3.9 job. `hooks/tests/python-floor-selftest.py` is the partial check.

Before you change code:

- **Shell readers:** `hooks/bot_relay_shell.py` and `hooks/bot_delegation_shell.py` are separate readers of command text, on purpose. `hooks/message_files.py` uses the reader of the no-write guard, so a change there changes both. Search the importers before you change one of these.
- **Guard tests:** A test that expects an allowed call also passes when the guard does not see the command. Pair it with a refused case.
- **Fast self-tests** fork the process through `hooks/tests/fork_run.py`. Fork only while the process has one thread. `threading.active_count()` is not enough proof (`skills/space-cleanup/fork_start.py` says why).
- **Stand-ins for `gh`:** Several self-tests have their own. Search all of `hooks/tests/` before you change the calls of the merge check.
- **Split before you add:** `hooks/memory-write-guard.py` is near the module size limit, and `hooks/require-code-review.py` is over it. In `require-code-review.py`, the `_dedupe` comment on the number of `gh` calls is old. Correct it with the next edit.
- **Module size check:** `python3 tools/check_module_size.py` compares commits, so run it after the commit. If `main` moved, rebase first.
- **Clean test environment:** Some tests read the settings of the computer that runs them. The Verification block of `#1191` shows how to remove them.
- **Plan guard:** It refuses `gh pr create` when the `--body-file` path holds a shell variable. Write the path as text.

## Next

1. `parallel`: Take open tickets that have no linked branch, no open blocker, and no `needs-owner` or `wayfinder:grilling` label. Take `P0`, then `P1`, first:
   `gh issue list --state open --label P1 --limit 100`
   `gh issue list --state open --limit 500 --json number,title,labels`
2. A ticket with the label `needs-plan-review` needs a passed plan review on the ticket before the build.

Waits on the owner:

- Items labeled `needs-owner` (`gh issue list --label needs-owner --state open`).
- A Python 3.9 CI job is the full proof of the 3.9 promise. It costs CI time, so only the owner can approve it. To approve, tell any session "add the Python 3.9 CI job". That session opens the ticket.

## Read next

- `docs/adr/`: one file per decision, and why it went that way.
- `docs/DECISIONS.md`: older decisions and measurements, frozen on
  2026-11-24.
- `gh pr list --state merged --limit 50`: what merged. Each PR body's
  `## Handoff notes` says why.
- `git log -p -- docs/HANDOFF.md`: every earlier version of this file.
