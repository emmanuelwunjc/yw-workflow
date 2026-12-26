---
name: ship-loop
description: Run work as a closing loop instead of a trailing-off one. Ticket, branch, implement test-first, dispatch an independent review, fix what blocks, file what does not, and repeat until a review round comes back clean. Use when asked to "run the loop", "keep going until it's right", "loop until the feedback is perfect", "babysit this to done", or when handed a backlog of tickets to work through. Also use to decide what happens to review findings.
origin: authored
tags: [workflow, review, tdd, subagents, loop, tickets]
version: 1.7.0
---

# Ship loop

**In one line:** Runs work as a loop that closes: ticket, branch, test first, review, fix, repeat.

Say that line back when you start, so whoever invoked this knows what they
got.


Most work trails off: implement, glance at it, declare done, leave the findings
in a comment that dies at merge. This is the version that closes.

    plan & grill -> Ticket-Plan Review Loop (until PASS) -> owner sign-off (if needed)
                 -> ticket -> branch -> implement (test first)
                 -> independent PR review -> fix/ticket -> clean merge

Stage 0 handles planning review ahead of builds for multi-ticket or non-trivial
work, and step 6 says exactly when the PR review loop stops.

The Architecture diagram in this plugin's `README.md` shows where this loop sits
with the other skills.

## A repo that keeps its review reports local

Before step 0 posts anything, and before each later post, run:

    python3 ${CLAUDE_PLUGIN_ROOT}/tools/local_review.py listed <base owner/repo> "$(git remote get-url origin)" "$(gh repo view --json parent --jq '.parent | select(.) | .owner.login + "/" + .name')"

Go on as this skill says only on `not listed` with exit 1. Every result but that
and exit 0: stop, post nothing and tell the owner.
Exit 0: the repo is in `[local_review]`, and nothing about the review goes to GitHub.
So skip these posts:

- step 0: the plan verdict and the `LOOP1_*` comments
- step 5: the verdict, the finding tickets and the edits of ticket boxes
- step 6: the `Rounds:` line and the split ticket
- step 7: the pattern ticket
- no finding goes into a PR body or its `## Handoff notes`

A plan review gives its verdict in the reply to its caller. A PR reviewer writes
the report, and the small remarks stay in it:

    python3 ${CLAUDE_PLUGIN_ROOT}/tools/local_review.py write <owner/repo> --sha <full commit ID> --ticket <ticket> --verdict <PASS or "BLOCK n"> --file <body file>

`fresh-eye`, "A repo that keeps its review reports local", gives the report
rules, the branch name rule and the merge refusal.

## 0. Ticket-Plan Review Loop (non-trivial or multi-ticket work)

Single-file trivial fixes or one-liners skip Stage 0 and enter `## 1. Ticket`
directly. Multi-ticket work or non-trivial architectural and cross-module
changes run Stage 0 first before creating branches or launching builder workers.

1. **Grill and root-cause architecture discussion.** Run `/yw-workflow:grill`
   (and `/yw-workflow:wayfinder` when multi-session decisions remain) to
   produce a modular, file-separated, multi-ticket root-cause plan complying
   with the repo's documented architecture rules, with zero piecemeal patching.
   For new project skeletons or new multi-section features, run
   `yw-workflow:split-first` to map independent sections to separate files and
   a thin entry layer before writing code (one-off scripts, small
   non-expanding single-concern tools, and everyday/routine single-point edits
   are exempt). Load `yw-workflow:language-fit` and write the `## Language`
   part of each ticket: new code names its language, the question that decided
   and the evidence. Label waiting multi-ticket backlog issues `needs-plan-review`
   so automatic patrol holds them until Loop 1 returns `PASS`.
2. **Iterative independent Ticket-Plan Review Loop (Loop 1).** Dispatch the
   full plan to an independent reviewer (the configured reviewer bot or the
   `fresh-eye` subagent) before any code edits or builder worker starts, and
   loop until `PASS`. When sending the plan to a reviewer bot, read its address
   from the `reviewer_bot` key in `~/.orca/space-cleanup/config.local.json`
   (saved as UTF-8 with no byte order mark so
   `skills/space-cleanup/live_limit.py` can read it):

   ```bash
   python3 -c "import json,pathlib,sys; p=pathlib.Path.home()/'.orca/space-cleanup/config.local.json'; m='STOP: the reviewer bot is not set. Set the key reviewer_bot in '+str(p)+'. Do not guess an address.'; sys.excepthook=lambda *a: print(m, file=sys.stderr); v=json.loads(p.read_text(encoding='utf-8-sig')).get('reviewer_bot'); print(v) if isinstance(v,str) and v.strip() else sys.exit(m)"
   ```

   Use the address it prints. If this command exits non-zero, stop at this
   step: do not guess an address and do not pick another reviewer. This stop
   applies only to the step that sends work to a reviewer bot. Setups with no
   reviewer bot keep the `fresh-eye` subagent path. Every
   round checks this mandatory 5-point checklist, mapped into the 5 fatal
   defect classes below:
   - **Root-cause soundness (class b):** Fixes the underlying cause with zero
     piecemeal patching.
   - **Modularity (class c):** Clear single-responsibility boundaries per
     ticket.
   - **Non-conflicting file boundaries (class c):** Disjoint file boundaries
     across tickets slated for parallel waves, with shared files explicitly
     sequenced.
   - **Architecture compliance (class b):** Follows the repo's documented
     architecture rules and coding standards.
   - **Traceability and verification (class e):** Concrete acceptance criteria
     and runnable verification commands on every ticket.
   Loop 1 may `BLOCK` **only** on these 5 fatal defect classes:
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
     mandatory 3-check **AUTOMATIC BLOCK** gate below (any failure returns
     `BLOCK` before builders launch):
     - **1. Single-concern atomicity:** Each ticket targets one clear concern
       and touches `<= 4` non-test source files, unless the plan records an
       explicit split-exemption rationale or a pure mechanical deletion/rename
       rationale.
     - **2. Isolated TDD attribution:** Each concern specifies a
       failing-then-passing verification test whose failure proves that
       specific concern broke.
     - **3. Parallelism:** Independent concerns are split into separate
       tickets/PRs with minimal shared-file overlap so workers can run in
       parallel.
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
   The Double Loop is enforced in 3 layers, so a builder cannot start by habit:
   - **Verdict:** `tools/loop1_verdict.py <issue> -R <owner/repo>` exits 0 only
     when the ticket lacks `needs-plan-review` and its newest plan verdict is a
     `PASS` from the Reviewer app. Any API error fails closed.
   - **Shell hook:** `hooks/loop1-plan-guard.py` blocks `gh issue develop`, a
     ticket-numbered branch or worktree, and a large PR on a ticket without that
     `PASS`.
   - **Launchers:** `orca/loop/start.sh` (ticket starts) and
     `skills/space-cleanup/start_worker.py` (`--ticket` with `--repo`) run the
     verdict before any lock or placement. Reviewer, PR-fix and grill starts are
     exempt. `SKIP_LOOP1_GATE=1` is the owner's escape and prints a notice.
   - **Round cap:** Before dispatching each Loop 1 review round, run
     `python3 ${CLAUDE_PLUGIN_ROOT}/tools/loop1_rounds.py check-dispatch <owner/repo> <issue_number>`
     (or `python3 tools/loop1_rounds.py check-dispatch <owner/repo> <issue_number>`
     inside this repo). Exit `0` permits dispatch; exit `2` forbids dispatch
     (including any GitHub API error, which fails closed). It also exits `2` when
     the ticket has no PASS yet and no `## Language` heading with text below it:
     load `yw-workflow:language-fit`, add the part, and run it again. That
     refusal counts as no round. Caps are tiered:
     `2` rounds for `loop1:routine`, and `4` rounds by default for `complex`.
     `complex` is the default; apply `loop1:routine` only to routine UI, copy,
     and small fixes with no hook, guard, data, or spend effect (when in doubt,
     omit the label). Change direction if the blocking count fails to fall across
     3 consecutive rounds, and post `LOOP1_PIVOT` as the whole first line of an
     issue comment after a change of direction (this resets only the 3-round
     streak, never the cap). At the cap, split the plan or ask the owner through
     `/yw-workflow:need-me`, and post `LOOP1_OWNER_RESOLVED` as the whole first
     line of an issue comment ONLY to record an owner answer (which permits one
     verification round).
3. **Owner sign-off.** Pause for owner approval via `/yw-workflow:need-me`
   whenever scope, budget, or policy trade-offs exist.
4. **Worker Build and PR Review Loop (Loop 2).** Remove `needs-plan-review`,
   then dispatch non-conflicting tickets in parallel waves and dependent or
   shared-file tickets sequentially, each running through single-ticket
   `ship-loop` (independent PR review and CI until clean).

## 1. Ticket

Every unit of work starts as a written ticket, agent-ready, so it can feed a
test-first loop without a conversation. It has five parts, each a heading in
this plugin's issue template, `.github/ISSUE_TEMPLATE/ticket.md` in the
yw-workflow repo:

- **ELI5.** Always first. Two or three plain sentences a five-year-old could
  follow: what this is and why it matters. No file names and no jargon, e.g.
  "The robot forgets what it did yesterday. So it does the same work twice.
  This makes it remember."
- **Problem.** What is wrong, with a real example, and the function or
  behavior that changes.
- **Reproduction.** The literal commands and the observed wrong output.
- **Acceptance criteria.** Checkable boxes, each objectively true or false, so
  a criterion reads like "exit code 0 on N rows" rather than "improve X".
- **Verification.** The commands, literally, to paste.

In the Problem part, name the function or behavior it changes, e.g.
"`_log` takes the singular object name from a map". Give a file path there
only as a hint, e.g. "(in `scripts/save_step.py` when this was filed)". The
Reproduction and Verification commands keep their literal paths. A file can
move or be cut up before the work starts. In a project repo, ticket 521 named the
behavior, but its Reproduction said only "Read `scripts/save_step.py`". PR
630 then cut that file into three and moved `_log` out of it, so the worker
lost time to find the code.

A ticket that skips step 0 and adds a new file with code also gets a
`## Language` part, after the Problem part. Load `yw-workflow:language-fit` for
its three lines. A small ticket with no new code file needs no such part.

In any repo, write the ticket with these five parts, each as a `## ` heading.
The plugin's own check, `tools/check-repo.py` in the yw-workflow repo, fails
when these bullets and the template headings name different parts.

When the repo has a goal tracker (`tools/tracker_sync.py`), give each ticket
its `slice:` label when you file it: `gh issue create ... --label
slice:<part>`. Pick `<part>` from the keys of the map file the sync reads:
the file its `--config` names, e.g. `.github/tracker-mvp.yml`, else
`.github/tracker-layers.yml` (`grep -h '^  "slice:' <map file>`). When no key
fits, file the ticket with no `slice:` label and name it in your report.
Each sync lists the open issues with none (`goal-tracker` step 9).

If a draft ticket comes from `mattpocock-skills:to-tickets`, its template has
acceptance criteria only, and it leaves out paths and code on purpose. Before
work starts, add the ELI5 on top, the problem, the reproduction, and the
verification commands. Tell `to-tickets` to leave off its `ready-for-agent`
label and its `**Status:** ready-for-agent` line until the five parts are in.

A ticket without an acceptance criterion is a wish. Write the demand down when
it is given, then build it. Doing it in the other order is how a set of demands
gets built and never recorded, and then quietly cancelled by a later one.

## 2. Branch

Short-lived branch off trunk, `<type>/<ticket>-<slug>` or `<type>/<slug>`
(3 to 6 lowercase kebab-case words, max 50 chars, per `hooks/branch_names.json`).
Never commit to `main`/`master`, even solo, even for one line.

When the branch starts, read the open housekeeping tickets (step 7), even if this
ticket is older than they are. A repo with no GitHub tracker reads its own
tracker, or skips this if it has none:

    gh issue list --label housekeeping --state open

If one lists this ticket, or this work fits its pattern, that housekeeping
ticket goes first (step 7, "Moving it to the front"). The branch that runs the
housekeeping ticket itself skips this check.

If another agent or session might be working the repo, **load `/yw-workflow:git-worktrees`**
and take a worktree. Check first with `git status --short` and
`git branch --show-current`: uncommitted changes, or a branch you did not
create, mean someone else is in there. This applies to you, not only to agents
you dispatch. File ownership does not help, because `checkout` and `pull` move
the whole tree.

## 3. Implement, test first

**Name the role.** When you hand this step to a subagent, start it with
`subagent_type: "yw-workflow:builder"`. A helper started without a type shows
as `general-purpose`, and the owner cannot tell a builder from a reviewer.
Fixes after a review go to `yw-workflow:fixer`. Every fixer brief says: check
the whole contract each time, in one assert. The fixer prompt gives the
example. Docs, READMEs and handoff notes go to `yw-workflow:documenter`. If
the install predates these types, the Agent tool errors on them: start a
`general-purpose` helper with `model: "sonnet"` and put the role first in its
description (e.g.
"Build: ticket 41").

**End the brief with the commit line.** Every builder, fixer or documenter brief ends
with "commit your work on your own branch before you return (on a detached
HEAD, `git switch -c chore/wip-<folder>-save` first, 3 to 6 lowercase words),
as a WIP commit if it is unfinished, and report the branch and SHA".
`/yw-workflow:git-worktrees` says why.

**UI or on-screen copy: get the owner's calls before you build.** An owner's
call is one of three things: a claim the sources do not settle, a design or
layout choice, or a tradeoff. A reviewer would label it `REVIEW` (see
`fresh-eye`). A sentence with a source, no stronger than its quote, needs no
call, because the next rule covers it. Skip a call that has a conventional
default, one the brand or house style already settles, and one already made
(in the repo's plan, a grilling, or `docs/HANDOFF.md`). Show the rest to the
owner as something cheap: a screenshot of a rough build or a mockup, or the
sentences with their sources. Batch them through AskUserQuestion, up to four per
call, each with a recommended option (the `need-me` format). Build after the
answer. In an unattended run, build what the calls do not touch and queue the
calls for the owner. A call that arrives after the build costs a review round
(e.g. a logo, a layout band, who owes a report, a chart axis).

**Source first, then sentence.** Any sentence that makes a factual claim to a
reader (site copy, a report, a README claim) starts as its source line: the
exact quote (or, for a number or a behavior claim, the command that measures
it), where it lives, and its date. Write the sentence after it, and
never stronger than the quote. Keep the source line beside the sentence (a
comment, a sources file, or the PR body), so the review becomes a diff of
sentence against quote. A fix to copy can make a new defect, as in
edsim_funder_impact #92.

**The seams under test come from the ticket.** They are the seams that the
ticket's Verification commands and acceptance boxes exercise. Name them in the
builder brief, and they count as confirmed for `tdd`. A ticket whose
Verification names no runnable seam goes back to step 1.

Write the failing probe before the fix, or you will ship something that never
runs. Then the smallest change that passes, at the root cause: grep every caller
of the function you touch and fix the shared function once. When the repo or its
`projects.json` `review_rules` disables local self-checks, `_demo` loops, or
local evals, follow that rule: add the failing behavior test for CI, and run
only the few tests near the change locally.

A new check that takes its input as an argument ships with its negative test
cases: bad inputs, each with the problem text it must contain, run by the
suite, and by CI. `fresh-eye` gives the shape and says when a gap blocks.

Two failure modes to watch, both of which produce a commit message that claims a
fix that did not happen:

- **A scripted edit whose anchor matched nothing is a silent no-op.** Assert the
  anchor before every scripted replace.
- **A check that greps for a string proves the code exists, not that it works.**
  Measure behavior.

### Optional external implementers (`implement` and `implement-spec`)

If using `mattpocock-skills:implement` or `mattpocock-skills:implement-spec` for
this step, their own `code-review` run is a self-check, so step 4 still
dispatches `fresh-eye`.

`implement-spec` runs in the coordinating session, because a builder has no
Agent tool. Start each implementer subagent as `yw-workflow:builder` ("Name
the role"). End each brief with the commit line. Concurrency follows the
project `worker_cap` from `projects.json` (`orca/loop/projects.py get
<project> worker_cap`, default `4` when unconfigured;
`/yw-workflow:git-worktrees`).

Refuse the branch it merges every ticket into, its merger subagent, its draft
PR and its step 7. Each ticket ships through this loop on its own.

Each implementer branch starts from trunk. A ticket blocked by another starts
after its blocker merges. Each branch runs steps 4 to 6 and merges like any
other ticket. Several reviewed branches may share one PR with one commit each,
as `~/CLAUDE.md` section 3 says.

## 4. Review (not by you)

Dispatch `fresh-eye`. An agent reviewing its own work is a self-check. Passing CI
is not a review either: it proves the tests pass, not that the change matches
what its ticket asked for.

Run the review on the FIX for the previous review too. That is where the next
defect usually is: each fix to a check tends to open a different hole in it.

Name the tier in the brief (`fresh-eye`, "Name the tier"). The reviewer runs
only the tests near the change (or follows the repo's `CLAUDE.md` or
`projects.json` `review_rules` when it disables local self-checks and `_demo`
loops in favor of CI and cloud preview checks). After a fix, it reviews only
the fix's diff and what the fix touches.

- **File size in a pull request:** Joined lines or removed comments whose only effect is a shorter file are a `BLOCK`. When the repo has no CI size check, the reviewer runs it: `python3 <plugin root>/tools/check_module_size.py --repo-root <review tree> --base <merge base>`. A refusal is a finding.
- Size exemption: when the pull request text has a `size-exemption:` line, accept it only for a small repair with a true reason. To accept, copy the line exactly into your `PASS` review, directly below the verdict row. Put all accepted lines there, before other text. To reject, use `BLOCK`, or do not copy the line. Do not put the line on a row of its own, also not below a quote or a list. Say why in the report. The size check refuses until a PASS review with the line is posted, and this alone is no finding. With no CI size check, state "accepted" or "rejected" for the line in your report.

## 5. Triage the findings, and record all of them

Every finding gets exactly one of three outcomes, and all three are written down:

| Outcome | Where it goes |
|---|---|
| Blocking | Fixed in this branch. The fix is the record. |
| Real but out of scope | A new ticket, agent-ready, before the branch merges. |
| Considered and rejected | Written down WITH the reason, in the record. |

The third is the one people skip. "Considered and rejected" and "never noticed"
look identical later, and only one of them is fine. If a reviewer asks for
something and you measured it and it cost too much, say so with the number.

Relay review findings to the fixer as the reviewer's evidence (source path plus
exact quote). The fixer re-reads the cited source before editing, and any
coordinator claim in a fix brief carries its source line too.

A finding that asks for a guard on work that belongs to a later ticket goes
into that ticket's acceptance criteria. A guard protects only behavior that
exists today. Written ahead of the code, it has nothing to fail against, and it
still costs a round. This ticket's own failing probe still comes first.

If a finding fits the pattern of an open housekeeping ticket (step 7), the
pattern came back before its general fix. That housekeeping ticket goes first
(step 7, "Moving it to the front").

Then post the verdict where the change lives, including what you did not fix.

When filing deferred review nits as tickets, label them with `P3`, `type:nit`, and `area:<name>` (splitting review nits out of legacy `housekeeping`). Automatic patrol skips `P3` so nits wait cleanly in the backlog while `P0` through `P2` work ships. Give a `P3` ticket no tracker parent and no row in a tracker body: a tracker never holds P3 work (skill `goal-tracker`).

## 6. Loop

Go back to step 4 with the new state. If a round changes code, the next round
is mandatory: you have just changed the code, and the change is unreviewed.
A round after a fix reviews only what the fix changed and what it touches.

While a review round runs, the coordinator keeps the other `parallel` tasks
running, each in its own worktree. `parallel` is a mark on a `## Next` item
(see skill `handoff`). A review wait is the most common idle time.

Stop on a clean round. A round is clean when it returns `PASS`. A `REVIEW`
counts as clean only when the owner's answer needs no code change. Then
post a new `PASS` at the same commit, with a link to the answer. If the
answer changes code, that change gets another round. Nothing changes after a
`PASS`: the reviewed commit merges, and its nits become tickets or are
rejected in writing (step 5).

Three rounds whose blocking count does not fall means change direction. "Does
not fall" means the third of three consecutive rounds has a blocking count no
lower than the first of them. So 3, 1, 3 fires and 3, 2, 1 does not. The count
restarts after a change of direction.

When it fires, say in one line what changed and why, and carry on. Ask the
owner only if the new direction departs from what a grilling settled. This
differs from the rule under "Running it unattended": that one is one finding
surviving a fix, so the diagnosis is wrong. This one is the total holding
steady, so the approach is wrong.

A loop stops at four rounds. A change of direction does not restart this
count. If round 4 still has blocking findings, do not start round 5. Ship the
part that passed and put the rest, with its open findings, into a new ticket.
The ticket names the round-4 sha, or the branch if you keep it, so the removed
work can still be found after a squash merge deletes the branch. Include a
`Parent PR: #<n>` line (e.g. `Parent PR: #123`) in the follow-up ticket body so
later worker starts inherit the four-round escalation. E.g. a branch
with a hook fix and a README section merges the part whose findings are fixed.
The split makes a new commit, so it gets one review of the split's diff
(`git diff <round-4-sha>..<split-sha>`), outside the count. That review checks
only that the split removed the unfinished part and broke nothing left. A
`PASS` from it is the clean round that ends the loop. If it does not return
`PASS`, or the change cannot be split, ask the owner (`/yw-workflow:need-me`).

Record every round in the PR body on one line: its verdict, its blocking count,
and the reviewer's token count (the Agent tool's `subagent_tokens` for that
review). Take the count from the usage block of the task notification that
says the review finished, and post the round only after it arrives. Never
estimate it, and never ask the reviewer for it. An Orca worker reports no
token count, so its round carries the verdict and the blocking count alone
(skill `pm`). The coordinating session writes the line after round 1 and
updates it after each round. The line starts exactly `Rounds:`, with no
bullet, bold, backticks, placeholders or annotations. Rounds are separated by
` · `, and a `REVIEW` carries its blocking count like a `BLOCK`. A blocking
finding makes the verdict `BLOCK`, so a `REVIEW` from one reviewer always
carries 0:

    Rounds: BLOCK 3 (95k) · REVIEW 0 (90k) · PASS (88k)

The review of a split after round 4 is the last entry, with the word `split`
before its verdict:

    Rounds: BLOCK 3 (95k) · BLOCK 2 (80k) · BLOCK 2 (70k) · BLOCK 1 (60k) · split PASS (40k)

That makes the three-round rule checkable at a glance. The averages are one
command, which reads the first `Rounds:` line of each PR:

    gh pr list --state merged --limit 100 --json body \
      --jq '.[] | [.body | splits("\r?\n") | select(startswith("Rounds:"))][0] // empty' |
      awk '{ sub(/^Rounds:[ \t]*/, "") } $0 != "" {
             n++; r += gsub(/·/, "&") + 1
             while (match($0, /\([0-9.]+k\)/)) {
               tk += substr($0, RSTART + 1, RLENGTH - 3); tr++
               $0 = substr($0, RSTART + RLENGTH) } }
           END { if (n) printf "%d PRs, %.1f rounds each\n", n, r / n
                 if (tr) printf "%.0fk tokens per round, over %d rounds\n", tk / tr, tr }'

For a backlog, run steps 1 to 5 per ticket and batch the review across a related
group rather than one review per one-line fix.

Every PR body opens with `## ELI5`: two or three plain sentences a
five-year-old could follow, saying what the change is and why it matters. The
rest follows the PR template, `.github/pull_request_template.md` in the
yw-workflow repo: what changed (before and after), why, the ticket it closes,
testing, risk and how to back it out.

Each branch writes what the next session needs in a `## Handoff notes` section
of its PR body, and never edits `docs/HANDOFF.md`. The session that merges the
PRs runs the handoff pass before it stops: one `docs/handoff-*` branch
where each note goes to its home. `/yw-workflow:handoff` has the steps.

If `mattpocock-skills:pr` shapes the PR body, keep its sections and add
`## ELI5` above them, and `## Handoff notes` and the `Rounds:` line, which its
template lacks.

## 7. Housekeeping after a long loop

A ticket that needed three or more fix rounds before its clean round found a
pattern, and the pattern is rarely in one ticket only. A fix round is a round
that returned `BLOCK`, or a `REVIEW` whose answer changed the work. Count every
fix round of the ticket. A change of direction (step 6) does not restart this
count. Before the branch merges:

1. Name the pattern in one general line. E.g. "a write-up states a claim wider
   than the run that measured it", not "line 104 of the 0.3a write-up".
2. Search the tracker for open tickets that can meet it. Search by the kind of
   work, e.g. every ticket that writes up a measurement.
3. File one ticket with `type:feature` or `type:bug` (and `P1` + `area:<name>`, or legacy `housekeeping` where not yet migrated). It holds the pattern, the
   general fix, the similar tickets, and the PR that found it. Make the general
   fix a mechanism where one can exist, in the order of `~/CLAUDE.md` section
   3: a hook that blocks it, CI that fails on it, a config setting that forbids
   it. Below those, a rule in a ticket template or reviewer prompt, then prose.

Keep deferred review nits separate with `P3`, `type:nit`, and `area:<name>`. Ensure the standard labels exist via `tools/label_sync.py --repo <owner/repo> --apply` (or, for legacy `housekeeping` repos, create the label once with `--force`):

    gh label create housekeeping --force --description "General fix for a pattern a long review loop found"

### Moving it to the front

The housekeeping ticket waits in the queue as ordinary work. It moves to the
front at two points: when a branch starts on work it lists or that fits its
pattern (step 2), and when a review finding fits its pattern (step 5). Do not
wait for a batch, because each recurrence costs a full review loop.

1. Freeze the branch: commit its work. Never put the general fix into that
   branch.
2. Run the housekeeping ticket through this loop, in a new worktree
   (`git-worktrees`) on a branch from trunk. Put `Closes #N` in its PR body, so the
   ticket closes on merge and the check at branch start stops finding it. Merge
   it.
3. Rebase the branch on trunk and continue. The rebase changes the work, so the
   next review round is mandatory (step 6).

Two branches can start the same housekeeping ticket at the same time. This step
has no guard against that, because a rare duplicate costs less than the guard.

If the general fix needs an owner call, queue the call for the owner and
continue other branches.

### A finding from `retro`

A retro finding (e.g. from `mattpocock-skills:retro` if installed) that a
mechanism can fix goes to a housekeeping ticket. A finding that is a habit goes
to `LESSONS.md`, beside `~/CLAUDE.md`. Add to `CODING_STANDARDS.md` only in a
repo that already has one.

## Running it unattended

If asked to keep looping without check-ins:

- **Interval work** (waiting on CI, a deploy, a queue): use `/loop` with a delay
  matched to how fast that state actually changes. One check every eight minutes
  for an eight-minute CI run, not eight checks a minute apart.
- **Report once per turn**, a digest, not one message per agent finishing.
- **Rediagnose** if two consecutive rounds fail on the same finding. That means
  the diagnosis is wrong, and more loops will not fix a wrong diagnosis. Ask the
  owner only if the new diagnosis departs from what a grilling settled.
- **Never fabricate a pending result.** If a review is still running, say so.

## Definition of done

Goal met. Diff reviewed by someone who did not write it. Behavior verified by
running something, with the output (when the repo or its `projects.json`
`review_rules` disables local self-checks, follow that rule and verify with
near-change tests, CI behavior tests, or cloud preview output). No orphaned
code your change created. Every finding fixed, ticketed, or rejected in
writing. A review round that came back clean, as step 6 defines it, or a review
of a split after round 4 that returned `PASS` (step 6). A `Rounds:` line in the
PR body. A housekeeping ticket, if the loop took three or more fix rounds
(step 7).

## Suggested skills

- `fresh-eye` for step 4. It carries the reviewer prompt skeleton and the
  blocking rules.
- Test-first delivery (write a failing test before each slice of code; or
  `mattpocock-skills:tdd` if installed) for step 3 when the change is
  behavioral.
- Reproduce with one failing command first (or `mattpocock-skills:diagnosing-bugs`
  if installed) for step 3 when the change fixes a bug.
- `security-review` in addition to `fresh-eye` for anything touching auth, input
  handling, secrets, or outbound calls.
- `/loop` for unattended interval running.

## Hands off to

- The backlog is too big to grind ticket by ticket, or the tickets are decisions
  rather than work: `/yw-workflow:wayfinder` charts it first. This skill builds what is
  already decided.
- A ticket is not agent-ready, or the goal is ambiguous: `/yw-workflow:grill` before step 1.
- The backlog serves one goal with a target date and more than one part:
  `/yw-workflow:goal-tracker` sets up a pinned issue whose progress bars
  update with no hand edits.
- Anyone else may be in the repo: `/yw-workflow:git-worktrees` for step 2. It is the
  deep version of the rule stated there.
- Step 4 is `/yw-workflow:fresh-eye`, always, and again on the fix. A round that
  found something is the middle of the loop.
- A decision is genuinely the owner's (a step 3 call, or a new direction or
  diagnosis that departs from a grilling): `/yw-workflow:need-me`, which is the
  format for that escalation.
- The repo has no CI or branch protection for step 6 to merge into: `/yw-workflow:harden`.
- The change needs explaining to someone who will not read the diff:
  `/yw-workflow:eli5` for a page they keep, `/yw-workflow:eli5-text` in passing.
