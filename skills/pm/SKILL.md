---
name: pm
description: The one chat the owner talks to. Status mode reports what changed, where it is heading, what it lacks and which tickets are taken, and first starts a worker on each free ticket, unless the work-in-progress limit is reached. It reads git, gh, docs/HANDOFF.md and the repo's free work check. Batch mode writes a spec per ticket, starts builder and reviewer agents, and loops to a clean review. It reports once per batch and never edits files itself. Batch mode wants Orca (the `orca` CLI) and falls back to the yw-workflow builder, reviewer and fixer subagents without it. Use when asked for project status, what happened, what to work on next, to "run these tickets", "run a batch", or "be the PM".
origin: authored
tags: [project-management, orchestration, orca, status, coordination]
version: 1.3.0
---

# PM

**In one line:** Gives you one chat that reports status and runs builder and reviewer agents, through Orca when it is installed and subagents when not.

Say that line back when you start, so whoever invoked this knows what they
got.

Two modes. Status mode reads, and starts a worker on each free ticket. Batch
mode runs other agents and edits nothing.

## The one rule

**Derivable state is computed, never stored. Authored judgment is the only
thing written down.** A count, a SHA or a test total read out of a doc is a
claim with a timer on it. Run the command instead.

## A repo that keeps its review reports local

Before you post a review, a verdict or a finding, run `local_review.py listed`,
as `fresh-eye` "A repo that keeps its review reports local" says. When the repo
is in `[local_review]`, nothing about a review goes to GitHub: post no plan or
PR verdict, file no finding ticket, write no `Rounds:` line and put no finding
in a PR body. The reviewer writes the report. Post as usual only on
`not listed` with exit 1. On every result but that and exit 0, stop, post
nothing and tell the owner. This section wins over every other part of this skill.

## Status mode

Answer four questions: what changed, where is it heading, what does it lack,
which tickets are taken. Read from the primary checkout, because a worktree can
lag trunk:

```bash
MAIN=$(git worktree list --porcelain | sed -n '1s/^worktree //p')
git -C "$MAIN" fetch origin --quiet
gh pr list --state merged --limit 15          # what changed
gh pr list --state open                       # what is in flight
gh issue list --state open --limit 50         # what it lacks
git -C "$MAIN" worktree list                  # which folders hold work
```

Then read authored judgment:

| Question | Source |
|---|---|
| Where is it heading | the `## Next` of `$MAIN/docs/HANDOFF.md`, and the free work check that the repo `CLAUDE.md` names |
| Which tickets are taken | each open issue with a linked branch: `gh issue develop --list <N>` prints its branches |
| Who is live now | ListAgents, if the harness has it |
| Why a decision went that way | `$MAIN/docs/adr/` (`NNNN-slug.md`), and `$MAIN/docs/DECISIONS.md` (frozen) for older decisions, if either exists |

**Before any status report, start the free work.** First apply the owner's
limit on work in progress. List the branches that wait for review or merge:
each open PR, and each worktree branch with a commit from the last 24 hours
that is not on main and has no merged PR.

```bash
{ gh pr list --state open --json headRefName --jq '.[].headRefName'
  git -C "$MAIN" worktree list --porcelain | sed -n 's|^branch refs/heads/||p' |
    while read -r b; do
      [ -n "$(git -C "$MAIN" log -1 --since=24.hours --format=%h "origin/main..$b")" ] &&
      [ "$(gh pr list --head "$b" --state merged --json number --jq length)" = 0 ] &&
      echo "$b"
    done; } | sort -u
```

Leave out the branches of running workers. Running means started, with no
`worker_done` on the Orca path, or no completion notice from the subagent on
the fallback path. Look up the project `pr_cap` and `worker_cap` from
`projects.json` (`python3 orca/loop/projects.py get <project> pr_cap` and
`worker_cap`; fallback `4` only when the file has no entry, none when no file was read).
Active reviews handled by an independent reviewer bot do not block new builders
below `pr_cap`. When remaining unmerged branches reach `pr_cap`, start no new
ticket; start a reviewer or fixer on one of them, and say so in the report.
Else run the
repo's free work check, step 2 of the `## Start here` block in
`$MAIN/docs/HANDOFF.md`. Start a worker on each ticket it prints, in its
order, with steps 2 and 3 of batch mode, while the limit holds. The check
decides what is free: a ticket with an open blocker, a `needs-owner`,
`needs-plan-review`, or `wayfinder:grilling` label, or a linked branch never starts. The repo names
no free work check: take the tasks of the `## Next` of `docs/HANDOFF.md`
instead. The report names each worker started. When the check prints
nothing, the report says so in one line.

In the answer, keep a derived fact ("4 PRs open") apart from a judgment ("the
weakest area is X"), and name whose judgment it is. Name the source of each
claim. Say which source was missing, in one line. To rewrite the handoff,
load `/yw-workflow:handoff`. Status mode does not write it.

## Batch mode

**Rule 1: the PM edits no files in the repo.** It writes specs, starts
workers, answers them, pushes branches, opens and merges PRs, and reports.
Every change to the repo is a worker's commit, the handoff included. A PM that
edits is a builder that nobody reviews. The PM tells each worker where to work
and what proves it done. The worker does its own git work, with `git-worktrees`.

### 1. Pick the path, and say it

```bash
[ -n "$ORCA_WORKSPACE_ID" ] \
  && [ "${ORCA_WORKSPACE_ID#*::}" = "$(git worktree list --porcelain | sed -n '1s/^worktree //p')" ] \
  && command -v orca >/dev/null && orca status | grep -qx "runtimeReachable: true" \
  && orca skills list | grep -q "^orchestration:" && echo orca || echo fallback
```

Orca sets `ORCA_WORKSPACE_ID` in a chat that runs in an Orca terminal. Its
part after `::` is the Orca workspace that terminal opened in. The Orca path
starts workers in that folder, so it must be the repo's primary checkout. It
prints `orca`: use the Orca path. It prints `fallback`: say this one line to
the owner before anything else, then use the fallback path:

    Orca is missing, or this chat is not in an Orca terminal at the primary checkout, so this batch runs on subagents. They skip your SessionStart and Stop hooks.

### 1b. Run the Ticket-Plan Review Loop

Single-file trivial fixes skip this step and enter `### 2. Write one spec per
ticket` directly. For multi-ticket batches or non-trivial architectural and
cross-module work, complete Loop 1 before creating branches or launching
builder workers:

1. For new project skeletons or new multi-section features, complete the
   `yw-workflow:split-first` File-Ownership Map before creating branches or
   launching builder workers (one-off scripts, small non-expanding
   single-concern tools, and everyday/routine single-point edits are exempt).
   Load `yw-workflow:language-fit` and write the `## Language` part of each
   ticket: new code names its language, the question that decided and the
   evidence. Keep waiting multi-ticket backlog issues labeled
   `needs-plan-review` so `free_tickets.py` emits `PLAN-WAIT:` and automatic patrol skips them while
   planning review runs.
2. Dispatch the full multi-ticket root-cause plan to an independent reviewer
   (the configured reviewer bot or the `fresh-eye` subagent) and loop until
   `PASS` before launching Loop 2 builders (tiered cap: `2` for
   `loop1:routine`, `4` by default for `complex`; see round-cap check below).
   When sending the plan to a reviewer bot, read its address from the
   `reviewer_bot` key in `~/.orca/space-cleanup/config.local.json` (saved as
   UTF-8 with no byte order mark so `skills/space-cleanup/live_limit.py` can
   read it):

   ```bash
   python3 -c "import json,pathlib,sys; p=pathlib.Path.home()/'.orca/space-cleanup/config.local.json'; m='STOP: the reviewer bot is not set. Set the key reviewer_bot in '+str(p)+'. Do not guess an address.'; sys.excepthook=lambda *a: print(m, file=sys.stderr); v=json.loads(p.read_text(encoding='utf-8-sig')).get('reviewer_bot'); print(v) if isinstance(v,str) and v.strip() else sys.exit(m)"
   ```

   Use the address it prints. If this command exits non-zero, stop at this
   step: do not guess an address and do not pick another reviewer. This stop
   applies only to the step that sends work to a reviewer bot. Setups with no
   reviewer bot keep the `fresh-eye` subagent path. Map the 5-point checklist (`ship-loop` `## 0.`) into the 5 fatal
   defect classes below (root-cause soundness and architecture compliance under
   `(b)`; modularity and non-conflicting parallel file boundaries under `(c)`;
   traceability and verification under `(e)`). Loop 1 may `BLOCK` **only** on
   these 5 fatal defect classes:
   - **(a) Misunderstood goal or owner requirement.**
   - **(b) Architecture or hard-rule violation:** Project invariants,
     hardcoding, contract breakage, dark mode, piecemeal patches / root-cause
     soundness, and a missing `## ELI5` or skipped `.github/ISSUE_TEMPLATE/`
     section (**AUTOMATIC BLOCK**).
     - **Language (`yw-workflow:language-fit`):** New code with no
       `## Language` part, or with no evidence in it, blocks. A change inside
       an existing file needs only the one line that the skill gives. The
       number of languages in a repo never blocks, and no language is the
       default.
   - **(c) Scope, split, or size violation:** Scope creep, file conflicts with
     active PRs, unsplit modules exceeding the repo limit from
     `hooks/module_size_lib.py` (never hardcode a line count), and the
     mandatory 3-check **AUTOMATIC BLOCK** gate from `ship-loop` (`## 0.`) and
     `fresh-eye`:
     - **1. Single-concern atomicity:** One clear concern per ticket and `<= 4`
       non-test source files, unless the plan states an explicit split-exemption
       or pure mechanical deletion/rename rationale.
     - **2. Isolated TDD attribution:** Each concern has a failing-then-passing
       verification test whose failure proves that specific concern broke.
     - **3. Parallelism:** Independent concerns split into separate tickets/PRs
       with minimal shared-file overlap so workers can run in parallel.
     - **File layout (`yw-workflow:split-first`):** ONLY for new project
       skeletons or new multi-section features, packing multiple independent
       sections into one shared file is a Loop 1 blocker per
       `yw-workflow:split-first`. One-off scripts, small non-expanding
       single-concern tools, and everyday/routine single-point edits are
       explicitly exempt.
   - **(d) Data-integrity, security, privacy/PII, irreversible-write, or
     unapproved spend (`>= $5`, per owner decision) risk.**
   - **(e) Missing verifiable acceptance criteria.**
   Every other finding (issue prose wording, test variable names, doc line
   numbers, minor formatting) MUST be recorded as a non-blocking nit for Loop 2
   and never blocks Loop 1.
   The 3 mechanical layers (`ship-loop` `## 0.`) back this: the verdict tool
   `tools/loop1_verdict.py`, the shell hook `hooks/loop1-plan-guard.py`, and the
   launchers `orca/loop/start.sh` and `skills/space-cleanup/start_worker.py`. A
   ticket start without a Reviewer `PASS` exits non-zero, so check the ticket
   before dispatch. `SKIP_LOOP1_GATE=1` is the owner's escape only.
   Before dispatching each Loop 1 review round, run
   `python3 ${CLAUDE_PLUGIN_ROOT}/tools/loop1_rounds.py check-dispatch <owner/repo> <issue_number>`
   (or `python3 tools/loop1_rounds.py check-dispatch <owner/repo> <issue_number>`
   inside this repo). Exit `0` permits dispatch; exit `2` forbids dispatch
   (including GitHub API errors, which fail closed). It also exits `2` when the
   ticket has no PASS yet and no `## Language` heading with text below it: load
   `yw-workflow:language-fit`, add the part, and run it again. Caps are
   `2` rounds for `loop1:routine` and `4` rounds by default for `complex` (`complex` is the
   default; apply `loop1:routine` only to routine UI, copy, and small fixes with
   no hook, guard, data, or spend effect, and omit it when in doubt). Change
   direction if the blocking count fails to fall across 3 consecutive rounds,
   and post `LOOP1_PIVOT` as the whole first line of an issue comment after a
   change of direction (resets only the 3-round streak, never the cap). At the
   cap, split the plan or ask the owner through `/yw-workflow:need-me`, and post
   `LOOP1_OWNER_RESOLVED` as the whole first line of an issue comment ONLY to
   record an owner answer (permitting one verification round).
3. Obtain owner sign-off whenever scope, budget, or policy trade-offs exist.
4. Remove `needs-plan-review` and dispatch in **waves**: look up the project
   `worker_cap` and `pr_cap` from `projects.json` (via
   `orca/loop/projects.py get <project> worker_cap` and `pr_cap`; default `4`
   applies only when the file has no entry, not when no file was read), group approved tickets
   with disjoint file boundaries into bounded parallel waves up to
   `worker_cap` (respecting `pr_cap` and `SLOTS`, where active reviews handled
   by an independent reviewer bot do not block new builders below `pr_cap`),
   and sequence dependent or shared-file tickets across later waves so
   concurrent workers never collide.

### 2. Write one spec per ticket

A spec stands alone. The worker sees nothing else. It holds:

- the ticket number and its acceptance boxes, copied in.
- "The PM assigns your work, so skip step 3 of the Start here block. The PM linked branch <branch> to ticket #N for you."
- the branch name, `<type>/<N>-<slug>` (3 to 6 lowercase kebab-case words, at most 50 chars, e.g. `fix/42-missing-data-line`).
- what the worker may edit, and what it must not touch.
- the evidence that proves it is done: the literal commands and their expected result. For a deploy task, require the live smoke test against the running service.
- the rules a worker must keep that no hook will check for it (see the fallback cost below).
- for a builder, the line "End your report with a `## Handoff notes` section for the PR body, per `/yw-workflow:handoff`."
- the last line, for a builder, fixer or documenter: "commit your work on your own branch before you return (on a detached HEAD, `git switch -c chore/wip-<folder>-save` first, 3 to 6 lowercase words), as a WIP commit if it is unfinished, and report the branch and SHA".

Each review round gets one reviewer spec: the `fresh-eye` prompt skeleton,
filled in for this branch. It ends with "Do not fix anything. Do not commit."

### 3. Run each ticket as a `ship-loop`

The PM takes the ticket before it starts the builder: it links the branch
(`<type>/<N>-<slug>`, per `hooks/branch_names.json` or `orca/loop/branch_name.py`)
with `gh issue develop <N> --name <branch> --base "$(gh repo view --json defaultBranchRef --jq .defaultBranchRef.name)"`,
as step 3 of the `## Start here` block in `docs/HANDOFF.md` says. If gh
refuses, start no builder, and say why in the report. Then run
`gh issue develop --list <N>`. It lists a second branch: another session took
the ticket. Delete the new branch on GitHub, start no builder, and say so.
The linked branch marks the ticket taken until the PR merges and the branch
is deleted.

`.worktrees/` must be in the repo's `.gitignore`, per `git-worktrees`. When
`git -C "$MAIN" check-ignore -q .worktrees/` exits 1, the first builder spec
adds it. Set `MAIN` with the line from status mode, in the same command.

Each ticket gets its own branch, its own review and its own PR, so each merge
is one reviewed commit. The owner chose this on 2026-11-13, over the combined
PR for several small reviewed branches in the owner's `CLAUDE.md`. A combined head would
need a review of its own. This also replaces the one review per related group
in `ship-loop` step 6. Builder, then a review round by a reviewer that did not
write the change, then fixes, then a new round at the fixed commit. Stop on a
clean round, or at the four-round stop, as `ship-loop` step 6 defines
them. Tickets that touch different
files run in parallel, up to the project `worker_cap` from `projects.json`
(`orca/loop/projects.py get <project> worker_cap`, fallback `4` only when the file
has no entry, none when no file was read), per `git-worktrees`.

A round has the one reviewer from step 2. The round is one entry on the
`Rounds:` line, as `ship-loop` step 6 says.

- **File size in a pull request:** Joined lines or removed comments whose only effect is a shorter file are a `BLOCK`. When the repo has no CI size check, the reviewer runs it: `python3 <plugin root>/tools/check_module_size.py --repo-root <review tree> --base <merge base>`. A refusal is a finding.
- Size exemption: when the pull request text has a `size-exemption:` line, accept it only for a small repair with a true reason. To accept, copy the line exactly into your `PASS` review, directly below the verdict row. Put all accepted lines there, before other text. To reject, use `BLOCK`, or do not copy the line. Do not put the line on a row of its own, also not below a quote or a list. Say why in the report. The size check refuses until a PASS review with the line is posted, and this alone is no finding. With no CI size check, state "accepted" or "rejected" for the line in your report.

Who does what at the end:

| Step | Who |
|---|---|
| Push the branch and open the PR | the PM, once a review round is clean. Orca's brief tells each worker not to post to GitHub, so the PM does every GitHub step. It writes the PR body to a file outside the repo, in the sections of the PR template (`ship-loop` step 6): `## ELI5` first, two or three plain sentences a five-year-old could follow, then the ticket link, the builder's `## Handoff notes`, the `Rounds:` line, and each finding left unfixed, with its reason. Then it runs `git -C "$MAIN" push -u origin <branch>` and `gh pr create --head <branch> --title "<title>" --body-file <file>` |
| Each finding that is real but out of scope | the PM files it as a ticket with `gh issue create` before the merge, per `ship-loop` step 5, in the five parts of `ship-loop` step 1 with `## ELI5` first, and names the ticket in the PR body |
| Each review verdict | rounds before the PR opens are in its `Rounds:` line. The PM posts the clean verdict, and each later one, on the PR as a comment review pinned to the reviewed commit. The `gh api` command is in `fresh-eye` "Closing the loop". The repo's review hook reads it before a merge |
| The `Rounds:` line in the PR body | the PM. It goes into the body file when the PR opens. A round after that goes in with `gh pr edit`. On the fallback path each round carries its reviewer's `subagent_tokens`. Orca reports no token count, so an Orca round is its verdict and count alone, e.g. `Rounds: BLOCK 2 · PASS` |
| Merge | the PM, with `gh pr merge <number> --squash --match-head-commit <reviewed SHA>`, under the owner's standing authorization: a clean review and CI clean at the same commit. The SHA flag makes GitHub refuse a merge of any other commit |
| The handoff pass after the merges | a documenter worker, in its own worktree like every worker, on a `docs/handoff-*` branch per `/yw-workflow:handoff`. A decision that passes the three tests (hard to reverse, surprising without context, and the result of a real trade-off) goes to `docs/adr/NNNN-slug.md`. It is reviewed like any other change |

### 4. Answer the workers

A worker question that `CLAUDE.md`, the ticket or the repo answers: answer it,
and cite where. Ask the owner only for a call none of those settle. Batch
those calls into one AskUserQuestion, each with a recommended option.

### 5. Report once per batch

One digest when every ticket has settled. Per ticket: the outcome, the
evidence (PR, review verdict, the command output that proves it), and what is
still open. Bold only what the owner must do. Each owner step says why
only the owner can do it, and gives the literal command or link, per the
owner-step rule in `/yw-workflow:need-me`.

**Deploy tasks (live smoke test):** A deploy report says "done" only with the live smoke test result.
A deploy is done only after the running service answers one real request, and the done report names that request and its result.

## Orca path

The Orca workflow lives in `orca/` of this plugin (`orca/README.md` links every file). A bot that runs the work loop on its own (free work check, sweep, cleanup) loads skill `orca-loop`. The steps below run the PM's own batch.

Orca supplies the worker sessions and the wake-ups. Git supplies the
isolation. Each Orca worker is a full Claude Code session, so it loads
`CLAUDE.md`, the skills and every hook, including the SessionStart and Stop
hooks.

1. Load Orca's own guide once: `orca skills get orchestration`. Follow it for
   the commands. It changes with each Orca release, so it is not copied here.
2. Start each worker in the PM's folder, then end the turn. Orca wakes the PM.
   Each worker runs as a CLI terminal using the active model preset
   (`tools/yw_models.py`). Run `yw-models flags worker` (or
   `yw-models flags reviewer` for a reviewer) first as its own step. Pass the
   printed literal `--agent`, `--model`, optional `--effort`, and
   `--surface terminal` flags directly to `orca agent launch --worktree current --json`
   (avoid `$(...)` shell command substitution because `hooks/model-rule.py`
   checks commands before expansion). Verify `outcome.handle` in the JSON
   output starts with `term_` before running `orca orchestration worker-start --terminal <term_ handle>`.
   Never pass `--agent`, `--model`, or `--effort` alongside `--terminal`, and
   never call `worker-start` without `--terminal` (which `hooks/model-rule.py`
   blocks). The title follows **Plain titles** in skill `orca-bot`. The quoted
   `'SPEC'` keeps every `$`, backtick and backslash of the spec as written:

   ```bash
   yw-models flags worker
   ```

   ```bash
   orca agent launch <literal --agent --model [--effort] --surface terminal flags> --worktree current --json
   ```

   ```bash
   orca orchestration worker-start --terminal <term_ handle> \
     --task-title "[<word>] <what the worker does> (#<ticket>)" --spec-file - <<'SPEC'
   <the spec from step 2 of batch mode>
   SPEC
   ```

   The heredoc ends at the first line that is exactly `SPEC`, so no line of
   the spec may be only that word.

   **Live-terminal pre-start check (mandatory):** Before launching or relaunching
   any worker or operational job (including after an Orca server restart),
   verify live terminal state via `orca worktree ps --json --limit 100000`
   across local and paired servers (`--environment <env>` for omitted hosts,
   enforcing `truncated == false`) or run `orca/loop/live_clash.py` (`--ticket`,
   `--pr`, or `--lock-key`). A server restart notice can leave an older worker's
   PTY terminal alive, so check live terminals before starting a duplicate.
   `orca/loop/start.sh` and `skills/space-cleanup/start_worker.py` enforce this
   check automatically and exit `10` on a live clash or `11` when verification
   fails.

3. The spec's first line tells the worker where to work: "Load
   `/yw-workflow:git-worktrees`. Make your own worktree in `.worktrees/` of the
   primary checkout, on branch `<branch>`. Do all your work and every git
   command there." A reviewer's first line names a detached worktree at the
   SHA the builder reported. The worker is a full session with the `git-worktrees`
   rules and the hooks, so the git commands are its job. A round starts its
   reviewer as a worker.
4. Send fixes to the builder that wrote the code. Orca reopens a closed
   worker for it. `send` and `reply` take the text only as `--body`, and
   findings hold backticks and `$`. So write the text to a file outside the
   repo first, e.g. in the scratchpad, and pass it whole:

   ```bash
   orca orchestration send --to dispatch:<dispatch_id> --subject fix --body "$(cat <file>)"
   ```

5. Answer a worker `question` the same way:

   ```bash
   orca orchestration reply --id <message_id> --body "$(cat <file>)"
   ```

6. Clean up every worktree the batch made. `git -C "$MAIN" worktree list`
   names them. Remove each one with `git -C "$MAIN" worktree remove <path>`
   (use `--force` if untracked test artifacts remain).
   Delete a branch with `git -C "$MAIN" branch -D <branch>` after its PR
   merged, or when it was a throwaway.

Orca's guide says to let `worker-start` make each worker's workspace. This
skill knowingly differs. A new Orca workspace needs `orca repo add`, and
`orca` 1.4.250 has no command that removes a repo. On the first smoke run
that left a record only `orca project setup-delete --force` could clear.
Workers that use git worktrees in the PM's folder leave nothing in Orca
that git cannot remove.

**Seen in the smoke runs.** Three of five smoke builders (runs 2, 3 and 4)
had a commit refused by the git safety hook. Each time, the same Bash call
also ran a git command on the primary checkout, e.g.
`git -C <primary> status --short`. The hook takes any `-C` path in a call
over any `cd`, so it judged `main`. Put this in each builder spec: "Run each
commit in a Bash call of its own, as `git -C <worktree path> commit`, with
the path unquoted, or as a plain `git commit` with your worktree as the
shell folder."

Orca keeps a terminal that `worker-start` did not make. So close each one
after its `worker_done`: `orca terminal close --terminal <handle> --tab`.
A batch adds a Run and its Tasks to Orca's log, which `orca orchestration
run-list` shows. It adds no repo, no workspace and no folder to Orca, so git
removes all that the batch made.

**Known gap, on both paths.** Each reviewer keeps Bash, and an Orca worker
has every tool. So the spec's "Do not fix anything. Do not commit." is a sentence
that nothing enforces. Note the local branch tip before the round. When the
review of the round ends, the tip must be the same and
`git -C <builder worktree> status --short` must print nothing. Else throw that
round away and start its reviewer again.

Every Orca worker starts in the primary checkout. The PM and the other workers
share that folder. The worker leaves it for its own worktree in its first
step. Until it leaves, the shared-folder risk of `git-worktrees` applies. The
spec's first line is the primary guard. The git safety hook still refuses a
commit on `main`.

Rule 1 has the same gap. The PM keeps its Write and Edit tools, so "the PM
edits no files" holds only as long as the PM keeps it. The check is the same:
`git status --short` in the PM's folder prints nothing at the end of a batch.

## Fallback path

Use the Agent tool, one worktree per agent (`isolation: "worktree"`, per
`git-worktrees`):

| Role | `subagent_type` |
|---|---|
| Builder | `yw-workflow:builder` |
| Reviewer | `yw-workflow:reviewer` (no Write or Edit tool) |
| Fixer | `yw-workflow:fixer` |
| Documenter (the handoff pass) | `yw-workflow:documenter` |

Each role file sets `model: sonnet`, so a helper runs on Sonnet under a PM on
any model. Pass no other model (owner, 2026-12-02).

**The cost.** A subagent does not run SessionStart hooks, and the Stop hook
does not check its output. So it starts without the rules those hooks inject,
and nothing blocks a reply that breaks them. The PreToolUse hooks still fire
on its tool calls. Put the rules it must keep into the spec, in full: e.g. the
writing rules, the commit rules, the no-attribution rule.

## Hands off to

- A ticket is not ready to build: `/yw-workflow:grill` first.
- The review loop itself: `/yw-workflow:ship-loop` and `/yw-workflow:fresh-eye`.
- A call only the owner can make: `/yw-workflow:need-me`.
- The handoff after the batch merges: `/yw-workflow:handoff`, run by a documenter worker.
