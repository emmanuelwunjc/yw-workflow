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

- **Shell readers:** `hooks/bot_relay_shell.py`, `hooks/bot_delegation_shell.py` and `hooks/gh_shell_split.py` (with `hooks/gh_shell_lex.py`) are separate readers of command text. `hooks/message_files.py` uses the reader of the no-write guard, so a change there changes both. Search the importers before you change one of these.
  `hooks/gh_shell_lib.py` takes the option rules of `command` and `exec`, and its `-c` and `eval` rules, from the relay and delegation modules. Keep one copy of each of these rules. A hook test that copies hook files must list every module that the reader imports.
  `hooks/pii_words.py` takes the wrapper, `-c` and `eval` rules from the same modules, so a change there also changes the secret guard. Keep those imports at the top of the file: a caller that loads a guard by path restores `sys.path` before the guard runs.
- **`gh` reader:** Shell families read some text differently, so it reads such text once for each family. Live shells are the reference for each row of `hooks/tests/gh-shell-split-selftest.py`. The values are written out, so the test needs no shell. The reader keeps the commands before an unfinished quote, so it needs no refusal for that case. Split `gh_shell_lib.py` before you add to it.
- **Delegation guard reader:** Put a new reading beside the older ones, and add its name to `LATER` in `hooks/bot_delegation_forms.py`. The strictest reading counts. An edit to an older rule can remove a refusal. Where shells print different results, the output evaluator keeps each possible text.
  Rules for expansions go in `hooks/bot_delegation_expand.py` (the words of a command) and `hooks/bot_delegation_scan.py` (the text before the split), and `hooks/bot_delegation_options.py` imports both. A second reading of a whole command can only add a refusal (`refusal_of_either`). Keep it that way.
- **Git guard second plan:** When a command holds `$`, `hooks/git-safety-guard.sh` also runs `hooks/git_safety_plan.py`, which reads it with the shared reader of the delegation guard. A change to that reader also changes the git guard. The second plan only adds refusals. Keep it that way.
- **Git guard deadline:** `hooks/git-safety-guard.sh` sets one deadline for all its stages (`DENY_LIMIT`). A new stage must take the time that is left, as the two plans do.
- **Delegation guard speed:** Each shortcut depends on one sign in the text (`$`, `#`, `)`, `(` or a newline). A new reading that does not need that sign must change the shortcut too. Compare processor time with `main` after a change.
- **User config keys:** A hook that uses a list of bots or repos from `~/.handrail.toml` reads that file itself, and does not use the merged result of `handrail_config.load()`.
- **Chrome keychain guard:** The file rule of `hooks/chrome_keychain.py` does not ask for the browser program and the headless switch in one argument list, because real scripts build the flag list apart from the program. A `PATH` shim lost as a design: scripts call the browser by its full application path. A test that holds a fault string assembles it from parts, or the installed guard refuses the test.
- **Guard tests:** A test that expects an allowed call also passes when the guard does not see the command. Pair it with a refused case. Run each new row against the earlier code too, because a row can pass there and record no change.
- **Fast self-tests** fork the process through `hooks/tests/fork_run.py`. Fork only while the process has one thread. `threading.active_count()` is not enough proof (`skills/space-cleanup/fork_start.py` says why).
- **Stand-ins for `gh`:** Several self-tests have their own. Search all of `hooks/tests/` before you change the calls of the merge check.
- **Split before you add:** `hooks/memory-write-guard.py`, `hooks/bot-needs-you-guard.py` and the delegation guard modules and their tests are near the module size limit (`wc -l hooks/bot*delegation* hooks/tests/bot-delegation*`), and `hooks/require-code-review.py` is over it. Do not join lines or delete comments to make room. In `require-code-review.py`, the `_dedupe` comment on the number of `gh` calls is old. Correct it with the next edit.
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
- Each owner who wants a different worker model for one bot, or wants bots and repos that write in their language, adds the keys to their own `~/.handrail.toml` (`docs/HOOKS.md` names them). Only the owner edits that file.
- For the owner to check: `cjk_repos` takes the folder name of the main checkout of a repo, so a linked worktree of a listed repo counts too (PR `#1215`).
- A Python 3.9 CI job is the full proof of the 3.9 promise. It costs CI time, so only the owner can approve it. To approve, tell any session "add the Python 3.9 CI job". That session opens the ticket.

## Read next

- `docs/adr/`: one file per decision, and why it went that way.
- `docs/DECISIONS.md`: older decisions and measurements, frozen on
  2026-11-24.
- `gh pr list --state merged --limit 50`: what merged. Each PR body's
  `## Handoff notes` says why.
- `git log -p -- docs/HANDOFF.md`: every earlier version of this file.
