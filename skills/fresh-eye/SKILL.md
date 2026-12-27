---
name: fresh-eye
description: Dispatch an independent adversarial reviewer that did not write the code, in an isolated git worktree, to try to break a change rather than agree with it. Use before merging anything non-trivial, when asked for "a fresh eye", "a second opinion", "review this properly", "try to break this", or when you have just finished work and are about to call it done. Also use on the FIX for a previous review, because that is where the next defect usually is.
origin: authored
tags: [review, quality, adversarial, worktree]
version: 1.16.1
---

# Fresh eye

**In one line:** Sends someone who did not write the code to try to break it.

Say that line back when you start, so whoever invoked this knows
what they got.

An agent reviewing its own work is a self-check. It is not a review. This skill
dispatches someone else.

## When to use it

- Before merging any change that is not a typo.
- On the FIX for a previous review. Each fix to a check tends to open a different
  hole in it, and the second review routinely finds defects the first one's fix
  introduced. So a fix always gets its own round.
- When a change alters a global property (a layout invariant, a timeout, an
  auth boundary). Requirements written under the old assumption rot silently.

Passing CI is not a review. CI proves the tests pass. It does not prove the change
matches what its issue asked for, and it does not catch a bad design decision.

## A repo that keeps its review reports local

The user setting file (`~/.handrail.toml` or `.json`) can list a repo under
`[local_review]`. For a listed repo, nothing about the review goes to GitHub.
That means no PR review, no plan verdict, no comment, no `Rounds:` line, no
finding in a PR body or its `## Handoff notes`, and no ticket made or edited
for a finding. Small remarks stay in the report. This section wins over every
other part of this skill.

Before you post anything, run this with the base repo of the pull request, the
`origin` remote and the parent of a fork:

    python3 ${CLAUDE_PLUGIN_ROOT}/tools/local_review.py listed <base owner/repo> "$(git remote get-url origin)" "$(gh repo view --json parent --jq '.parent | select(.) | .owner.login + "/" + .name')"

- **`not listed` with exit 1:** go on with the rest of this skill. Go on only
  with both, because a command that cannot load also exits 1.
- **Exit 0:** the repo is listed, and the command prints the report folder.
- **Every other result** (e.g. exit 2 for a damaged setting): stop, post nothing
  and tell the owner.

A plan review has no pull request. Run `listed` with the ticket repo and
`origin`, and give the verdict in your reply to your caller.

On exit 0, a PR reviewer writes the report. The writer is the reviewer who did
not write the change:

    python3 ${CLAUDE_PLUGIN_ROOT}/tools/local_review.py write <owner/repo> --sha <full commit ID> --ticket <ticket> --verdict <PASS or "BLOCK n"> --file <body file>

The body file holds the findings. It starts with a plain sentence, with no empty
line and no heading before it. A call that only the owner can make is a `BLOCK`,
with the question in the body. When `write` fails, stop and post nothing.

`orca/loop/merge.sh` and the merge hook refuse each merge of a listed repo: it
is merged only with its own tool. The plan guard wants a plan verdict for a
branch with a ticket number, and this flow posts none. So a builder uses a
branch name with no ticket number. When the guard blocks `gh pr create`, stop
and ask the owner, who can use `SKIP_LOOP1_GATE=1`.

## How to run it

**Name the role.** Start the reviewer with `subagent_type: "yw-workflow:reviewer"`,
so it shows as a reviewer and not as `general-purpose`. That type has no
Write or Edit tool. It keeps Bash to run tests, so the isolated worktree below is
what protects the code. If the install predates the type, the Agent tool errors
on it: start a `general-purpose` helper with `model: "sonnet"` and put the role
first in its description (e.g. "Review: PR 12"). The role type runs on Sonnet
by its own file, so pass it no other model (owner, 2026-12-02).

**Isolate.** Give the reviewer `isolation: "worktree"`. Never point two agents at
one working directory: file ownership stops two agents editing the same file and
does nothing about `checkout`/`pull`, which move the whole tree.

**Name the base correctly.** Say which branch the work is based on. Stacked
branches are common and a reviewer diffing against `main` reviews the wrong
change. Give the exact command:

    git fetch origin && git diff origin/<base>...origin/<branch>

**Tell it to break things, not to summarize.** The prompt should say: you did not
write this, do not take the author's word for anything, find what is wrong.

**Give it the project's known disease.** Every codebase has a recurring failure
mode. Name it and say "assume it is present until you prove otherwise". Examples
that have paid off: checks that grep for a string instead of measuring behavior;
scripted edits whose anchor silently matched nothing; features that shipped
without ever rendering.

**Name the tier.** The coordinator names one tier in the brief. It sets
when a finding blocks and which extra failure-mode checks to run. A brief with
no tier means tier 1.

- **Tier 1:** any check whose silent failure lets wrong output through, on CI
  or local. E.g. a sources check, a fact check, or a local guard such as
  `hooks/require-code-review.py`. When that guard fails silently, an
  unreviewed merge goes through. Verify behavioral test coverage, check edge
  cases and real-world failure modes, and ask the read and stub questions in
  step 3 of the prompt below. Any defect or behavioral test gap that lets a
  silent failure through blocks.
- **Tier 2:** a tool whose failure shows in its output, e.g. a figure tool or
  the hook that renders a report after a merge. Run the tests near the change,
  read the code, and try real-world cases. A finding blocks only when wrong
  output can ship with no sign. A failure a person sees at once (e.g. a crash,
  a stale output) is a nit with a ticket.

**Name the repo's own rule for what blocks.** A repo can write its own rule,
e.g. a project repo's `NORTH-STAR.md` rule 10: a finding blocks only for data loss, a
wrong write, overspend or a missed alert. Name that file in the brief, or
write "none". When the repo rule and the tier differ, the repo rule wins.

**Name the harm of each finding.** Each finding names the harm it causes
under the repo's rule, e.g. "lost record" or "wrong write", or "none".
A finding with a named harm blocks. A finding with no harm is a nit. When
the harm depends on how a person reads the rule, the finding is a `REVIEW`
with the question written out, e.g. "does an undo entry that names the
first run's source count as wrong data?". On each of three twenty PRs, two
reviewers saw one defect and only one of them marked it blocking
(`docs/DECISIONS.md`, 2026-11-23).

**Run only the tests near the change.** The reviewer never runs the full suite
or the full render, because CI does that. One exception: the change is to the
render itself and no CI run exists at that commit.

**Judge only what this branch changed.** Round 1 reviews the branch's diff
against its base. A later round reviews the fix's diff (e.g.
`git diff <reviewed-sha>..origin/<branch>`) and what the fix touches. A defect
in text or code that this branch did not change is a nit with a ticket, never
blocking. One exception: the branch makes the old text wrong, e.g. it renames
a flag and an old README line still names the old flag. Then the old line is
part of the change and can block.

**A wording finding blocks only when a reader acts wrongly.** It blocks when
a reader who follows the sentence does the wrong thing, e.g. "run X" where X
fails, or "merge needs no review" where it does. A sentence that is only
stronger than its source, or has no source line, is a nit.

**Ask the premise once.** Round 1 asks whether the premise is sound and
whether the change should exist at all, about the whole change. Round 1 also
asks, at both tiers, whether each self-check the change adds or touches can
fail (when the repo or its `projects.json` `review_rules` disables local
self-checks, follow that rule and inspect the CI behavior test instead). A later
round checks house style on the fix's diff only. The premise does not change
between fix rounds.

**Test negative inputs beside the check.** When a check takes its input as an
argument (a string, a row, a dict), the author records each bad input as an
ordinary test case beside it, e.g. a tag with a typo or a malformed header. A
case holds the input and the problem text it must contain. Add one valid input
that must give no problem. Give each branch its own problem text, so a case
shows which branch fired. The tests near the check run them each round, and CI
runs them all.

During review, check whether the tests cover the real failure modes and edge
cases of the change. At tier 1, a missing test or unhandled bad input that lets
a silent failure through blocks, and becomes a new test case (or a ticket when
that test is out of scope). At tier 2, a finding follows the tier 2 rule above,
and a nit's ticket holds the case.

**Ask what a bound excludes.** If the change narrows a promise ("works above
1024 wide"), ask directly: is that bound justified by the physics of the problem,
or was it chosen to put the failing cases outside the promise? Goalpost-moving is
easy to do accidentally and invisible in a diff.

**Ask what the inputs never reach.** A check that finds nothing may be correct
and never exercised. Ask which regions of the input space no test renders.

**Diff every claim against its source.** When the change writes a sentence that
makes a factual claim to a reader (site copy, a report, a README claim), the
author wrote its source line first: the exact quote (or the command that
measures a number or a behavior), where it lives, its date.
The reviewer compares sentence to quote, and marks each finding by the
wording rule above. Before a PR exists, the source lines are in
the diff (a comment or a sources file) or in the author's report. Paste the
report's lines into the review prompt. The reviewer runs the author's commands
and judges whether each command measures what its sentence claims. Where a
command does not measure its sentence, or a line is missing, the reviewer
writes its own. E.g. a `grep -c case` that also counts comment lines does not
measure "52 cases".

**Forbid fixing.** "Do not fix anything. Do not commit." A reviewer that fixes
things stops reviewing.

**Verify tests fail first.**
Breaking a change finds defects. It does not check the change against the
repo's written standards or against what its ticket asked for, and it cannot
tell a check that was written to fail first from one written after the code.

- The author builds test-first, one failing test before each slice of code
  (using `mattpocock-skills:tdd` if installed). A bug fix starts by finding one
  command that already fails on this bug (or `mattpocock-skills:diagnosing-bugs`
  if installed) before theorizing.
- The reviewer checks that with something it can run. Revert the non-test part
  of the diff and show the new test fails. For a bug fix, show the reproduction
  command fails on the base and passes on the branch. A test that passes with the
  code reverted is a finding. When the repo or its `projects.json` `review_rules`
  disables local self-checks, `_demo` loops, or local evals, follow that rule
  (verify via CI behavior tests and cloud preview output, or run only an
  allowed near-change test).
- Each round has one adversarial reviewer. The owner retired the separate
  `mattpocock-skills:code-review` reviewer on 2026-11-25. A reviewer that has
  the Skill tool may run a standards review itself as part of its own review.
  Its prompt names the ticket under `Read first`, so the one reviewer also
  checks the change against what the ticket asked for.

### Loop 1 Ticket-Plan Review

On every Loop 1 plan review (before code edits or Loop 2 builders start),
evaluate the plan against the 5-point plan checklist (`ship-loop` step 0),
mapped into the 5 fatal defect classes below (root-cause soundness and
architecture compliance under `(b)`; modularity and non-conflicting file
boundaries under `(c)`; traceability and verification under `(e)`). Loop 1 may
`BLOCK` **only** on these 5 fatal defect classes:

- **(a) Misunderstood goal or owner requirement.**
- **(b) Architecture or hard-rule violation:** Project invariants, hardcoding,
  contract breakage, dark mode, piecemeal patches / root-cause soundness, and a
  missing `## ELI5` or skipped `.github/ISSUE_TEMPLATE/` section (**AUTOMATIC
  BLOCK**).
  - **Language (`yw-workflow:language-fit`):** New code with no `## Language`
    part, or with no evidence in it, blocks. A change inside an existing file
    needs only the one line that the skill gives. The number of languages in a
    repo never blocks, and no language is the default. Judge the evidence: a
    script checks only that the part is there.
- **(c) Scope, split, or size violation:** Scope creep, file conflicts with
  active PRs, unsplit modules exceeding the repo limit from
  `hooks/module_size_lib.py` (never hardcode a line count), and the mandatory
  3-check **AUTOMATIC BLOCK** gate below (any failure returns `BLOCK`):
  1. **Single-concern atomicity:** Each ticket covers one clear concern and
     touches `<= 4` non-test source files unless the plan states an explicit
     split-exemption or pure mechanical deletion/rename rationale.
  2. **Isolated TDD attribution:** Each concern has a failing-then-passing
     verification test whose failure proves that specific concern broke.
  3. **Parallelism:** Independent concerns split into separate tickets/PRs with
     minimal shared-file overlap so workers can run in parallel.
  - **File layout (`yw-workflow:split-first`):** ONLY for new project skeletons
    or new multi-section features, packing multiple independent sections into
    one shared file is a Loop 1 blocker per `yw-workflow:split-first`.
    One-off scripts, small non-expanding single-concern tools, and
    everyday/routine single-point edits are explicitly exempt.
- **(d) Data-integrity, security, privacy/PII, irreversible-write, or unapproved
  spend (`>= $5`, per owner decision) risk.**
- **(e) Missing verifiable acceptance criteria.**

Every other finding (issue prose wording, test variable names, doc line
numbers, minor formatting) MUST be recorded as a non-blocking nit for Loop 2
and never blocks Loop 1.

Your verdict is the first line of an issue comment: `PASS`, `BLOCK <n>` or
`REVIEW <n>`. Launchers read it mechanically through `tools/loop1_verdict.py`
(`orca/loop/start.sh` and `skills/space-cleanup/start_worker.py` refuse a
builder start without a `PASS` from the Reviewer app), so post exactly that
first line and put the reasoning below it.

## In Orca

In Orca, the coordinator starts the reviewer as an Orca worker.
`subagent_type` and `isolation` have no Orca form, so:

- **Role:** the worker's spec starts with the role, e.g. "Review: PR 12",
  then holds the prompt skeleton below, filled in.
- **Worktree:** start the worker in a new worktree with a conforming `--branch`,
  e.g. `orca worktree create --name <name> --branch chore/12-review-pr-worktree --no-parent --agent claude --model sonnet --surface terminal --json`,
  then `orca orchestration worker-start --terminal <term_ handle> --task-title "[Review] <what it checks>"`
  plus the spec (title: **Plain titles** in skill `orca-bot`). Never the author's tree. The reviewer keeps a detached HEAD at the
  commit under review (`git switch --detach <commit>`).
- **Model:** a reviewer is a worker, so its terminal names `--model sonnet`
  (owner, 2026-12-02).
- **Report:** the reviewer writes its verdict, in the shape under "Closing
  the loop", to a file outside the repo. It sends that path as the
  `worker_done` `--report-path`, with one line as the subject:
  `review done: PR <n> <decision>`, e.g. `review done: PR 585 BLOCK 1`. The
  coordinator acts on that line and opens the file only for the findings.
- **Post:** the coordinator posts the verdict as a review pinned to the
  commit the reviewer read, with the command under "Closing the loop". The
  reviewer does not post to GitHub. Before the PR exists, the verdict goes
  on the `Rounds:` line.
- **One exception:** the loop brief, `orca/loop/reviewer-adversarial.txt`. A
  reviewer on that brief posts its own verdict with `gh api`. Then it sends the
  `review done:` line that the brief gives. The **Report** and **Post** rules
  above do not apply to it.

## Reading the result

Believe measurements. Do not automatically believe conclusions: reviewers are
confidently wrong too. Two things to check before acting:

- Did it verify by running something, or by reading code and reasoning? Reasoned
  findings need reproducing before you change anything.
- Does its measurement method have an artifact? Ask how it measured. A reviewer
  measuring the wrong thing carefully still reports a defect that is not there.

When a finding lands, reproduce it yourself, then fix the ROOT cause. Grep every
caller of the function you are about to touch: one guard in the shared function
is a smaller diff than a guard in every caller, and patching only the path the
report names leaves every sibling caller broken.

## Closing the loop

**A review that finds something is not finished until that something is written
down.** Blocking findings get fixed in the branch, and the fix is the record.
Everything else becomes a ticket, written agent-ready in the five parts of
`ship-loop` step 1: an ELI5 first, then the problem, reproduction, acceptance
criteria as checkable boxes, and literal verification commands. The author files
these tickets, from the nit list in the reviewer's comment. The reviewer files
none. A nit that lives only in a review comment dies when the branch merges.
A P3 ticket gets no tracker parent and no row in a tracker body: a tracker
never holds P3 work.

If a finding is deliberately not acted on, say so with the reason. "Considered
and rejected" and "never noticed" look identical six months later, and only one
of them is acceptable.

Then post the verdict where the change lives, including what you did NOT fix and
why. Post it as a comment review pinned to the commit the reviewer read:

    gh api repos/<owner>/<repo>/pulls/<n>/reviews -f commit_id=<reviewed sha> \
      -f event=COMMENT -F body=@<file>

The merge hook reads the body of this review. A `REVIEW` needs a new `PASS`
before a merge. When the owner's answer needs no code change, post a `PASS`
at the same commit, with a link to the answer.

A project can turn on the stricter merge check: `"review_check": true` in its
entry of the Orca loop's `projects.json`. Then `orca/loop/merge.sh` runs
`tools/review_verdict.py`. It merges only on a `PASS` that the Reviewer bot
posted itself, as its GitHub App login. An author session never posts as
that app and never uses its token. See `ship-loop` for running this
repeatedly until the feedback is clean.

**Every round's posted review has a fixed shape**, whether it's the first round
or the fifth fix-and-re-review cycle:

    <ONE OR TWO WORD DECISION>

    <only with accepted size-exemption lines: each one copied exactly, on its own row>

    ## Executive TL;DR
    <2-4 sentences, framed around the use / the case, not the implementation.
    Say what a person trying to do a real thing would have experienced, not
    which variable or line misbehaved. "A user who saved a recent change
    still got flagged as stale" beats "effective_value returns the wrong
    value when updatedAt post-dates the newest event". A reader who never
    opens the diff should still know what almost went wrong and for whom.>

    ## Agent-facing specifics
    <the existing detailed format: file:line, BLOCKING or nit, the concrete
    failure scenario (inputs -> wrong output), and how it was verified (ran
    vs. reasoned). This is for the next agent that picks up the fix.>

    Reviewer: <who, e.g. orca worker <session id> or bot:reviewer>

The decision line is the first thing on the page and is exactly one or two
words: `PASS`, `BLOCK n`, or `REVIEW n`, where n is the number of blocking
findings. `REVIEW` is a call only a person can make, e.g. a deliberate
tradeoff the reviewer cannot approve or reject on its own. Use the first word
that applies: `BLOCK` when there is a blocking finding, else `REVIEW` when a
call only a person can make is open, else `PASS`. Never bury the verdict in
prose the reader has to extract themselves. The last line names the
reviewer. It is a record for a person, and the merge check does not read it.
A `REVIEW` that could have been
asked before the build cost a round. `ship-loop` step 3 asks those calls
first.

A `BLOCK n` round can also hold a call only a person can make. The decision
line does not show that call. So write it in the Executive TL;DR, and send it
to `/yw-workflow:need-me` in the same round. The owner can then answer it
while the fix is made.

A round is clean when it returns `PASS`. A `REVIEW` counts as clean only when
the owner's answer needs no code change.

Each round goes on the PR body's `Rounds:` line, in the format `ship-loop`
step 6 gives.

The TL;DR sits at a different altitude from the specifics section. It
describes the user-facing scenario the finding would have caused, leaving the
mechanism to the section below. If a TL;DR sentence names a variable,
function, or line number, it belongs in Agent-facing specifics instead.

## Prompt skeleton

    You are an independent adversarial reviewer. You did NOT write this change.
    Your job is to find what is wrong with it, not to agree with it.

    Base: <branch>, based on <base branch>, NOT main.
      git fetch origin && git diff origin/<base>...origin/<branch>

    Read first: <the requirements or spec files>.

    The change claims: <claims, one line each>.

    This project's recurring failure mode is <disease>. Assume it is present
    until you prove otherwise.

    Round: <1, or n after a fix>. Review only: <round 1: the diff above;
    later: git diff <reviewed-sha>..origin/<branch> and what it touches>.
    A defect in text or code this branch did not change is a nit with a
    ticket, unless this branch makes it wrong.

    Tier: <1 or 2>. <That tier's rule, pasted from "Name the tier".>
    The repo's own rule for what blocks: <file or none>. Where it differs
    from the tier, the repo rule wins.

    1. Run <the repo's own check command>. It must exit 0.
       Then run the tests near the change: <the test files>. Never run the full
       suite or the full render. CI runs those. Exception 1: the change is
       to the render, and no CI run exists at that commit. Exception 2: when the
       repo's `CLAUDE.md` or `projects.json` `review_rules` disables local
       self-checks, `_demo` loops, and local evals in favor of CI behavior
       tests and cloud preview checks (e.g. a project repo), follow that rule: skip
       local self-check and demo runs, and check the CI run and cloud preview
       output instead. NOTE: a check reports failures on stderr and signals with
       its exit code; do not grep stdout.
    2. Read the code and run real-world and edge cases, e.g. <cases>.
       Tier 1: verify that the recorded negative test cases cover each failure
       mode and branch of the change. Report any defect or behavioral test gap
       that lets a silent failure through as BLOCKING.
       Tier 2: mark each finding by the tier 2 rule above.
    3. Tier 1 only: answer two failure-mode questions. What does this check
       read that CI may not have (a commit on a deleted branch, a shallow
       clone, a remote file)? What does it do when that read fails? A failed
       read must fail the check with its own message, never count as empty or
       absent. Which side effects of the real tool does the test stub leave
       out (files it erases or makes, run time, signals)? Would the code fail
       if they happened?
    4. Is the promised bound justified by the problem, or chosen to exclude
       failures?
    5. What part of the input space does nothing exercise?
    6. Anything orphaned, dead, scope creep, or a comment claiming something the
       code does not do?
    7. Both tiers, because it is cheap and checks the fix itself. If this
       change builds or fixes code: revert the non-test part of the
       diff and show the new test fails (for a fix, show the reproduction fails
       on the base and passes on the branch). When the repo or its
       `projects.json` `review_rules` disables local self-checks or `_demo`
       loops, follow that rule instead.
    8. For every sentence that makes a factual claim to a reader, find its
       source line (exact quote or the command that measures it, where it
       lives, date). The author's source lines: <pasted in, or "none">.
       Run each command and compare its output with the line. Judge whether
       the command measures what the sentence claims (e.g. a count that also
       counts comment lines does not). Where it does not, or where a line is
       missing, write your own command. Diff the sentence against
       the quote. BLOCKING only when a reader who follows the sentence
       does the wrong thing. Only stronger than the quote, or no source
       line: nit.
    9. Does the changed text match house style (the repo's CLAUDE.md,
       README, or style guide)? Round 1 only: is the premise sound? Should
       this exist at all? Can each self-check this change adds or touches
       fail (when the repo or its `projects.json` `review_rules` disables local
       self-checks, follow that rule and check the CI behavior test instead)?
    10. Does each command in the change or its smoke test that changes state
        outside the repo (such as a registry, cloud resource, or app config)
        name its undo command, and was the undo run once? A missing undo is
        BLOCKING.
    11. A tracker never holds P3 work. Does the change, or a command or ticket
        plan in it, put a P3 issue under a tracker, as a sub-issue at any depth
        or as a body row? That is BLOCKING. A nit ticket is P3: it gets no
        tracker parent.
    12. Whenever the change creates or modifies GCP resources, deploy scripts,
        Terraform/IaC, or bucket layouts, verify committed plain-English
        self-documentation in the repo covering: (a) what the resource stores
        or does and which code or workflows read or write it, (b) layout,
        naming rules (including hashed or opaque filenames), and data format,
        (c) copy-pasteable commands to inspect, read, redeploy, or tear down,
        and (d) where the source doc lives in git. For GCS buckets, check both
        the committed repo doc and an upload/re-upload step for
        `gs://<bucket>/README.md` at the bucket root on creation and on every
        layout or behavior change. For non-bucket GCP resources (Cloud Run
        services/jobs, Cloud Scheduler, Pub/Sub, Artifact Registry, etc.), check
        both the committed repo doc and a description or label pointer to it,
        updated on every change. Missing or stale GCP self-documentation is
        BLOCKING.
    13. For UI, page, visualization, and HTML artifact diffs, enforce light mode
        only by default: flag unsolicited dark mode, dark theme tokens,
        `prefers-color-scheme: dark` media queries, dark theme toggles,
        chart-library dark themes (`plotly_dark`, `dark_background`, dark
        ECharts or Altair themes), and dark-mode screenshots as BLOCKING unless
        the issue or owner explicitly requested dark mode. Verify WCAG AA
        contrast on light backgrounds (`4.5:1` for normal text, `3:1` for large
        text and UI controls). Allowed non-blocking cases: decorative elements
        with both a hardcoded dark background and contrasting light text inside
        a light page (e.g. a navy banner with white text), `color-scheme: light`,
        `@media (forced-colors: active)`, and `prefers-contrast`.
    14. For UI, page, visualization, and HTML artifact diffs, enforce softcoded
        UI and chart sizing: flag hardcoded pixel widths or heights on UI
        modules, sections, cards, panels, or charts (including inline `style`
        `width` or `height` in `px`, D3 `.attr("width"|"height", <number>)`,
        SVG `width` or `height` without `viewBox`, fixed `px` chart margin
        objects outside centralized sizing config tokens, and
        `window.innerWidth` breakpoints in JS) as BLOCKING. Require fluid
        responsive layouts, centralized CSS variables or sizing config tokens,
        and container-driven chart sizing (e.g. `ResizeObserver` or responsive
        containers). Allowed non-blocking exceptions: CSS `@media` and
        `@container` query breakpoints (prefer centralizing in one breakpoints
        file or block), `1px` borders and hairlines, and fixed sizes on inline
        SVG icons.
    15. For frontend and web UI diffs (HTML, CSS, client-side JS/TS, web
        components, and web pages), enforce `GoogleChrome/modern-web-guidance`
        (`https://github.com/GoogleChrome/modern-web-guidance`): prefer modern
        native web platform APIs, CSS layout, accessibility, and performance
        patterns over legacy JS/CSS patterns. When auditing or modernizing
        frontend code, verify with `npx -y modern-web-guidance@latest search`,
        `retrieve`, and `legacy-scan`. If outbound network access is blocked,
        use `npx --offline` when the package is cached, or review against a
        static checklist of modern web platform rules. Flag avoidable legacy
        JS/CSS patterns, where a clean modern web platform alternative exists
        in the guides, as BLOCKING. Backend, Python, CLI, and infrastructure
        diffs are exempt. Items 13. and 14. take precedence if any generic
        `modern-web-guidance` guide (e.g. a dark-mode guide) conflicts.
    16. Compare each new code file with the `## Language` part of the ticket
        (`yw-workflow:language-fit`). It is BLOCKING when no line of that part
        covers the file, or when its language is different. A line covers a
        file when it names the file's path or folder, covers existing code
        moved into the file, or states one language for all new code in the
        ticket. A new test file is exempt. A plan that got its PASS before
        this rule (plugin version 1.41.0, merged 2026-12-24 in #920) and has
        no language part is exempt.

    - **File size in a pull request:** Joined lines or removed comments whose only effect is a shorter file are a `BLOCK`. When the repo has no CI size check, the reviewer runs it: `python3 <plugin root>/tools/check_module_size.py --repo-root <review tree> --base <merge base>`. A refusal is a finding.
    - Size exemption: when the pull request text has a `size-exemption:` line, accept it only for a small repair with a true reason. To accept, copy the line exactly into your `PASS` review, directly below the verdict row. Put all accepted lines there, before other text. To reject, use `BLOCK`, or do not copy the line. Do not put the line on a row of its own, also not below a quote or a list. Say why in the report. The size check refuses until a PASS review with the line is posted, and this alone is no finding. With no CI size check, state "accepted" or "rejected" for the line in your report.

    Start with one decision line: BLOCK n if you found a blocking finding,
    else REVIEW n if a call only a person can make is open, else PASS.
    n is the number of blocking findings.
    Then report each finding with file:line, BLOCKING or nit, the harm it
    causes under the repo's rule (or none), the concrete failure scenario
    (inputs -> wrong output), and how you verified it.
    Do not fix anything. Do not commit.

## Hands off to

- Always run in its own worktree: `/yw-workflow:git-worktrees` covers that, and a reviewer never
  works in the author's tree.
- Findings come back: `/yw-workflow:ship-loop` step 5 triages them, and the fix gets its own
  review round. The fix is where the next defect usually is.
- A finding is a product or design call rather than a defect: `/yw-workflow:need-me`, because
  the reviewer cannot settle it and neither can the author.
