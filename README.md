# yw-workflow

[![CI](https://github.com/emmanuelwunjc/yw-workflow/actions/workflows/ci.yml/badge.svg)](https://github.com/emmanuelwunjc/yw-workflow/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

An engineering workflow and multi-agent orchestration platform for Claude Code, Antigravity CLI (`agy`), and Orca. It replaces prompt-based reminders with deterministic hooks, worktree-isolated delivery loops, cross-tool config sync, and autonomous GitHub issue patrols.

**Quick links:** [Install](#install) | [Architecture](#architecture) | [Subsystems](#subsystems) | [Skills](#skills) | [Hooks](#hooks) | [Model Presets & Role Agents](#model-presets--role-agents) | [Verification](#verification) | [Orca Loop](orca/README.md) | [Agy Sync](agy/README.md)

## Why yw-workflow

- **Deterministic guardrails:** 31 runtime hooks (`hooks/hooks.json`) and a reusable GitHub Actions composite check (`.github/actions/guards/`) enforce git branch safety, branch naming, module size limits, light mode only, PR review checks, secret and PII scanning, prose style, and context handover.
- **Autonomous multi-agent loop:** `orca/loop/` drives scheduled and event-based issue triage, merge-trial clash checks, parallel worktree dispatch, PR review routing, and terminal and workspace cleanup.
- **Unified model and tool control:** `tools/yw-models` switches role-based agent, model, and effort presets across Claude Code, `agy`, and Orca; `agy/sync.py` keeps rules, skills, MCP servers, and bots aligned.
- **Four-axis GitHub tracking and cap tuning:** `tools/label_sync.py` standardizes priority (`P0`..`P3`), type, area, and status labels across repositories; `tools/yw-caps` tunes worker, PR, agent, and terminal caps safely.

## Install

Pick one install mode (both read the default `main` branch; installing both creates duplicate skills):

```bash
# Full platform: 21 skills, 31 hooks, and 4 role agents (recommended)
claude plugin marketplace add emmanuelwunjc/yw-workflow
claude plugin install yw-workflow@yw-workflow

# Skills only (global scope; -g avoids writing into the current folder)
npx skills add emmanuelwunjc/yw-workflow -g --skill '*' -y
```

Restart Claude Code after installing. `npx skills add` installs the 21 skills alone and skips the 31 hooks; `skills/orca-bot`, `skills/orca-loop`, `skills/space-cleanup`, and `skills/needs-you` also expect an Orca runtime.

The hooks, tools and self-tests need Python 3.9 or later.

Optional CLI and cross-tool sync setup:

```bash
ln -sf "$PWD/tools/yw-models" ~/.local/bin/yw-models
ln -sf "$PWD/tools/yw-caps" ~/.local/bin/yw-caps
python3 agy/sync.py --check --scope all
```

When editing this repository locally, bump `.claude-plugin/plugin.json` above `main` and run `claude plugin update yw-workflow` after merging because updates key off the version number.

## Architecture

```mermaid
flowchart LR
    subgraph Plan ["1. Plan & Track"]
        direction TB
        idea(["Idea / Bug"]):::node
        grill["grill"]:::yw
        way["wayfinder"]:::yw
        planrev["Ticket-Plan Review (Loop 1)"]:::yw
        goal["goal-tracker"]:::yw
        labels["label_sync.py"]:::tool
    end

    subgraph Ship ["2. Build & Review (Loop 2)"]
        direction TB
        wt["git-worktrees"]:::yw
        loop["ship-loop"]:::yw
        rev["fresh-eye"]:::yw
        guards["31 Runtime Hooks + CI Guards"]:::guard
    end

    subgraph Scale ["3. Orchestrate & Sync"]
        direction TB
        pm["pm"]:::yw
        orca["orca-loop / orca-bot"]:::yw
        models["yw-models & yw-caps"]:::tool
        agy["agy/sync.py"]:::tool
    end

    subgraph Keep ["4. Continuity"]
        direction TB
        hand["handoff"]:::yw
        bh["bot-handover / context-handoff"]:::guard
    end

    idea --> grill --> way --> planrev
    planrev -->|blocking| grill
    planrev -->|PASS| goal
    labels -. labels .-> goal
    goal --> wt --> loop --> rev
    rev -->|blocking| loop
    rev -->|clean| hand
    guards -. enforces .-> loop
    goal -. batches .-> pm
    pm --> orca
    models -. configures .-> orca
    agy -. syncs .-> pm
    orca -. handover .-> bh
    hand --> bh

    classDef yw fill:#1f4e79,stroke:#1f4e79,color:#ffffff
    classDef guard fill:#2d6a4f,stroke:#2d6a4f,color:#ffffff
    classDef tool fill:#4a5568,stroke:#4a5568,color:#ffffff
    classDef node fill:#e8e8e8,stroke:#888888,color:#111111
```

1. **Plan & Track:** `grill` resolves decisions one checkbox at a time, and `wayfinder` maps multi-session scope on GitHub Issues. Multi-ticket and non-trivial work enters `Ticket-Plan Review (Loop 1)` (`ship-loop` section 0) under `needs-plan-review` until independent review returns `PASS` and any owner sign-off completes, alongside `goal-tracker` and `tools/label_sync.py` four-axis labels.
2. **Build & Review (Loop 2):** `git-worktrees` isolates concurrent work in disjoint parallel waves under `.worktrees/`. `ship-loop` drives test-first implementation through independent `fresh-eye` PR review rounds, backed by 31 hooks locally and `.github/actions/guards/` in CI.
3. **Orchestrate & Sync:** `pm` coordinates single-session batches through Orca workers or fallback subagents. `orca-loop` and `orca-bot` automate multi-repo patrols, while `tools/yw-models`, `tools/yw-caps`, and `agy/sync.py` manage presets, caps, and Claude Code / `agy` parity.
4. **Continuity:** `handoff` keeps `docs/HANDOFF.md` current without merge conflicts (`## Handoff notes` in PR bodies, rewritten in place on handoff branches), reinforced by `handoff-freshness.py`, `context-handoff.py`, and `bot-handover.py`.

## Subsystems

| Subsystem | Entry point | Purpose | Guide |
|---|---|---|---|
| **Skills & Role Agents** | `skills/*/SKILL.md`, `agents/*.md` | 21 workflow skills and 4 specialized subagent roles (`builder`, `reviewer`, `fixer`, `documenter`) | [Skills](#skills) |
| **Runtime & CI Guards** | `hooks/hooks.json`, `.github/actions/guards/` | 31 Claude Code / `agy` hooks (plus `no-close-needs-owner.py`) and reusable GitHub Actions PR guards | [`docs/HOOKS.md`](docs/HOOKS.md) |
| **Orca Autonomous Loop** | `orca/loop/`, `skills/orca-bot/` | Free-ticket ranking, merge-trial clash check, patrol precheck, cap tuning, terminal watcher, and cleanup | [`orca/README.md`](orca/README.md) |
| **Agy Cross-Tool Sync** | `agy/sync.py`, `agy/harness.json` | Bidirectional sync across global configs, Orca bots, agent scripts, and local repos | [`agy/README.md`](agy/README.md) |
| **Model, Cap & Label Tools** | `tools/yw-models`, `tools/yw-caps`, `tools/label_sync.py` | Preset-driven model routing, loop cap presets, and 4-axis GitHub label taxonomy enforcement | [`docs/agents/issue-tracker.md`](docs/agents/issue-tracker.md) |

## Skills

Each row carries the skill's `**In one line:**` summary. Invoke any skill namespaced, e.g. `/yw-workflow:grill`.

| | |
|---|---|
| **grill** | Asks you one decision at a time, in checkboxes, until nothing is left to guess. |
| **wayfinder** | Turns work too big for one session into a map of decisions on GitHub Issues. |
| **git-worktrees** | Gives every concurrent agent its own worktree so they cannot corrupt each other. |
| **git-lanes** | Sends you to skill `git-worktrees`, the new name of this skill. |
| **ship-loop** | Runs work as a loop that closes: ticket, branch, test first, review, fix, repeat. |
| **fresh-eye** | Sends someone who did not write the code to try to break it. |
| **need-me** | Shows only what is waiting on you, answerable in one word. |
| **needs-you** | Guards `orca bot item set --status needs-you` so the owner only clicks prompts or picks options, and spend asks read live budget limits first. |
| **harden** | Gives a repo the CI and branch protection that make its review gate real. |
| **handoff** | Keeps `docs/HANDOFF.md` in the shape that lets a fresh session start from it and the open tickets alone. |
| **goal-tracker** | One pinned issue says in plain words what the goal is and when it is due, and a script keeps the tickets under it in order. |
| **eli5** | Explains a topic to someone with zero background, as a page of big pictures and few words. |
| **eli5-text** | Explains a topic to someone with zero background, in the conversation, with nothing to open. |
| **pm** | Gives you one chat that reports status and runs builder and reviewer agents, through Orca when it is installed and subagents when not. |
| **orca-bot** | Holds the rules every Orca bot follows, and a setup step that points a new bot's home at them. |
| **orca-loop** | Lets an Orca bot run the work loop for any repo in `projects.json`: free work check, sweep, open PR check, cleanup. It lives in `orca/`, mapped in `orca/README.md`. |
| **space-cleanup** | Closes finished Orca terminals, stops leftover agent processes and removes old clean worktrees, for every project and bot on the machine, as a dry run unless `--apply`. |
| **gcp-cost-audit** | Finds the GCP resources of one app that lack the deploy labels, shows what the app spends, and prints the fix commands without running them. |
| **restate** | Restates a requirement in plain words so the owner can check your understanding in 15 seconds before you write tickets or code. |
| **split-first** | Splits a new project or multi-section feature into independent section files and a thin entry layer before code is written. |
| **language-fit** | Picks the language of each new piece of code from ordered questions, and writes the choice with its evidence in the plan. |

## Hooks

Each hook exists because a rule broke and prose was not enough. The 31 hooks wired in `hooks/hooks.json` ship with the plugin install; full rules, CI checks, and `.handrail.toml` settings live in [`docs/HOOKS.md`](docs/HOOKS.md).

| | | |
|---|---|---|
| **git-safety-guard.sh** | PreToolUse, `git` | Blocks commits straight to `main`, hook bypasses, and each push that changes trunk, and warns on tree moves in a dirty working tree. |
| **branch-name-guard.py** | PreToolUse | Blocks non-conforming branch names in `git checkout -b`, `git switch -c`, `git branch`, `git worktree add -b`, new `git push`, `gh issue develop`, and `orca worktree create` using `hooks/branch_names.json`. |
| **require-code-review.py** | PreToolUse | Blocks `gh pr merge <number>` when a PR changes 25+ lines outside [prose](#prose-and-pull-request-size), or a file that has no line number (e.g. a binary file, or a rename with no edit), and has no review. Override: `export SKIP_REVIEW_GATE=1;` in front of the command. |
| **loop1-plan-guard.py** | PreToolUse | Blocks starting a build on a ticket whose newest plan verdict is not a `PASS` from the Reviewer app, e.g. `gh issue develop 7` or `git checkout -b feat/7-add-new-thing`. Also blocks `gh pr create` that closes no passing ticket when the PR changes 25+ lines outside [prose](#prose-and-pull-request-size), or a file that has no line number. Docs and plan branches are exempt. Override: `export SKIP_LOOP1_GATE=1;` in front of the command. Switch: `[rules] loop1_plan_guard`. |
| **no-email-send.py** | PreToolUse, `Bash` and connector tools | Blocks mail sends from connector tools and Bash, and lets drafts pass. |
| **no-ai-attribution.py** | PreToolUse | Keeps AI-generation footers, session URLs, and triage AI disclaimers out of published text and commit messages. Also blocks `@anthropic.com` co-author trailers and reads message files named after git/gh flags. CI also scans published text: see [CI guards](docs/HOOKS.md#ci-guards). |
| **run-length-guard.py** | PreToolUse, `Bash` | Refuses a local loop over seeds, an endless or counted fuzz loop, and a fuzz run with no time limit or a limit above 60 seconds. |
| **chrome-keychain-guard.py** | PreToolUse | Refuses a headless Chrome start with no `--use-mock-keychain` in a Bash command, a script that the command runs, or a written code file. Also the `guards` action. |
| **zsh-trap-guard.py** | PreToolUse | Blocks two zsh traps in Bash commands, e.g. `$s:refs` (write `${s}:refs`) and unquoted `for v in $VAR`. |
| **tmp-body-guard.py** | PreToolUse | Blocks a `gh` or `git commit` body file at a fixed shared temp path, e.g. `/tmp/pr.md`. Use `mktemp`. |
| **issue-template-guard.py** | PreToolUse | Blocks `gh issue create\|new` and `gh api` issue creation missing `## ELI5` or required `.github/ISSUE_TEMPLATE/` sections. |
| **pr-template-guard.py** | PreToolUse | Blocks `gh pr create`, `gh pr edit` body updates, and `gh api` PR create/patch writes missing `## ELI5` or required repository PR template sections. |
| **slack-language.py** | PreToolUse | Off by default. When on, blocks an `orca slack post` with text in a disallowed script, e.g. Chinese. |
| **model-rule.py** | PreToolUse, `Bash` and `Agent` | Enforces the agent, model, effort, and surface of each role from the active preset in `~/.yw-models.json` (switched with `yw-models`). |
| **pii-env-guard.py** | PreToolUse, `Write`, `Edit`, `MultiEdit`, `NotebookEdit`, `Bash` | Blocks real email addresses, GCP billing IDs, concrete GCP service accounts, private key headers, raw API tokens, and hardcoded sensitive env assignments before writes or commits. |
| **module-size.py** | PostToolUse, `Write`, `Edit`, `MultiEdit`, `NotebookEdit` (plus `agy` `post`) | After a code file is saved with more than `split_trigger` lines (default `350`, hard ceiling `400`), gives the model one fixed notice that says what to do. Refuses nothing: plan review, pull request review and CI can refuse. Honors `.handrail.toml` `[module_size]` and `CLAUDE.md`/`AGENTS.md`. |
| **light-mode-only.py** | PreToolUse, `Write`, `Edit`, `MultiEdit`, `NotebookEdit` | Blocks unsolicited dark-mode CSS, Tailwind `dark:` utilities, theme toggles, dark chart themes, and dark-mode screenshots unless the repo opts in via `.handrail.toml` `[light_mode_only]`. |
| **claude-md-guard.py** | UserPromptSubmit, Stop | Blocks em-dashes, negation-then-correction, and prose questions where checkboxes are required. |
| **handoff-freshness.py** | SessionStart (`startup`, `clear`), Stop | At session start, checks the handoff file shape (`docs/HANDOFF.md` by default). On a branch with real changes, reminds to write PR `## Handoff notes` and warns on direct handoff edits. On trunk or `docs/handoff-*`, warns when work piles up against an untouched handoff. Settings: `[rules] handoff_freshness`, `[rules] handoff_shape`, and `[handoff] path`, `stray_allowlist`. Override: `SKIP_HANDOFF_CHECK=1`. |
| **context-handoff.py** | PostToolBatch, UserPromptSubmit, Stop | Winds a session down past 30% of its model's context window (300k tokens on 1M, 60k on 200k), and requires a handoff before stopping. |
| **bot-handover.py** | SessionStart (`startup`, `clear`), UserPromptSubmit, PostToolBatch, PreToolUse (`Bash`) | In an Orca bot Home Chat only: injects `memory/HANDOFF.md` on `SessionStart`, requests archiving and rewrite near the context limit, and guards `orca bot new-chat` until owed owner replies go out. |
| **bot-delegation-guard.py** | PreToolUse (`*`), UserPromptSubmit | In an Orca bot main session only (subagents and CLI terminal workers run unrestricted): blocks direct writes and git writes targeting `~/code/*`, caps direct `~/code/*` reads at 2 per turn, and caps non-allowlisted tool calls at 4 per turn. |
| **memory-write-guard.py** | PreToolUse, `Write`, `Edit`, `MultiEdit`, `NotebookEdit` | Keeps an Orca bot's `MEMORY.md` short and trustworthy: saved bullets stay, and new bullets need an allowed prefix, a length limit, and no work state. |
| **bot-needs-you-guard.py** | Stop | In an Orca bot main session only: blocks a turn that asks the owner to decide something in chat only, or a boss bot turn that mails a peer while its matching `Needs you` item stays open. |
| **bot-relay-sync-guard.py** | PreToolUse (`Bash`) | In the boss bot home only: blocks `orca orchestration send --to bot:<peer>` that names none of that peer's open `Needs you` items. |
| **needs-you-atomicity-guard.py** | PreToolUse (`Bash`, `PowerShell`) | Allows separate `--ask` flags on one card; refuses multiple decisions packed into a single `--ask` question, extra unquoted comment questions, or multi-question `--comment` payloads when `--ask` is omitted. |
| **unpushed-branches.py** | SessionStart (`startup`, `clear`) | Lists local branches with commits that no remote and no open or merged PR has. |
| **plugin-lag.py** | SessionStart (`startup`, `clear`) | Prints one line with the update command when the installed plugin is older than its marketplace. Silent when current. |
| **no-write-repos.py** | SessionStart (`startup`, `clear`, `resume`, `compact`) | In a bot home or an Orca terminal, adds the no-write rule for public repos and the repo names from `[no_write]` in the user setting file. This hook blocks nothing. |
| **no-write-guard.py** | PreToolUse, `Bash` and `PowerShell` | Refuses a `gh` or `git push` write to a repo in `[no_write]`, unless the owning bot has the owner's yes. |
| **agy-repo-bridge.py** | SessionStart (`startup`, `clear`) | Injects repo `AGENTS.md`, `GEMINI.md`, `.agents/rules/*.md`, and unmirrored `.agents/skills/` into Claude Code when `CLAUDE.md` does not already mirror them, and warns on global `cc`/`agy` drift. |

`agy` starts `no-email-send.py` through `agy/hook.py`. One companion guard script sits alongside these hooks in `hooks/` for non-plugin callers: `no-close-needs-owner.py` (invoked by `.github/actions/guards/` to block PR auto-closing keywords targeting `needs-owner`, `wayfinder:grilling` or `needs-plan-review` issues).

Wire these hooks in one place only. Wiring a hook here and in `~/.claude/settings.json` fires it twice.

### Prose and pull request size

The review check and the plan check count each changed file except prose. Prose is a `.md` file that is not an agent instruction file. Three lists in `tools/pr_files.py` name the instruction files:

- `INSTRUCTION_FILES`: `skill.md`, `claude.md`, `agents.md`, in any folder.
- `INSTRUCTION_ROOT_DIRS`: `agents`, at the root of the repo only (`agents/builder.md` counts, `docs/agents/issue-tracker.md` is prose).
- `INSTRUCTION_DOT_DIRS`: `.claude`, `.agents`, at any depth.

A repo that pins `.github/actions/guards` to a tag or an older SHA keeps the prior rule in CI until its pin moves. Full rule: [`docs/HOOKS.md`](docs/HOOKS.md#the-size-of-a-pull-request).

## Model Presets & Role Agents

[`tools/models.json`](tools/models.json) maps nine roles (`cli`, `orchestrator`, `bot`, `plan`, `grill`, `worker`, `reviewer`, `subagent`, `automation`) to `agent`, `model`, `effort`, and `surface` (with a `QUOTA` column in `yw-models show`) under named presets (`claude`, `agy-claude`, `agy-week`, `agy-3tier`). Every preset sets `worker` to `medium` effort. `pinned_roles` overrides all presets for `worker` (`claude/sonnet/medium/terminal`), while `reviewer` auto-pairs to the opposite model family from `worker` via `reviewer_pairing` unless an explicit override, `role_pools.reviewer`, or a `worker` failover override is active (which stays until `yw-models reset reviewer`). User state lives in `~/.yw-models.json`. [`orca/loop/cap_presets.json`](orca/loop/cap_presets.json) defines loop cap presets (`quiet`, `normal`, `sprint`) and safe ceilings tuned via `tools/yw-caps`.

```bash
./tools/yw-models show
./tools/yw-models use agy-claude --dry-run
./tools/yw-models use agy-week --until YYYY-MM-DD --dry-run
./tools/yw-models use claude --dry-run
./tools/yw-models set worker claude sonnet medium terminal
./tools/yw-models tier orchestrator high
./tools/yw-models reset
python3 tools/yw_caps.py show --all
python3 tools/yw_caps.py set --project <project> --preset sprint --dry-run
```

Four named subagent roles in `agents/*.md` pin `model: sonnet` and enforce role-scoped tool allow-lists checked by `tools/check-repo.py`:

| Type | Job |
|---|---|
| `yw-workflow:builder` | Builds one ticket, test first. |
| `yw-workflow:reviewer` | Reviews a change it did not write. Has no Write or Edit tool, and keeps Bash to run tests. |
| `yw-workflow:fixer` | Fixes the blocking findings from a review. |
| `yw-workflow:documenter` | Writes docs and handoff notes from the code. |

## Verification

```bash
(for t in ./hooks/tests/*-selftest.*; do "$t" || exit 1; done)
bash orca/loop/selftest.sh
./tools/check-repo.py
python3 agy/sync.py --check --scope all
```

The first three checks run in GitHub Actions (`.github/workflows/ci.yml`) on every pull request and push to `main`, and `.github/workflows/guards.yml` runs `.github/actions/guards/` on every pull request and review. `claude-md-guard.py` is deliberately partial so it blocks a turn only on high-confidence matches; its known misses and false positives are documented in `hooks/tests/claude-md-guard-selftest.py`.

### CI gate

The reusable PR check (`.github/actions/guards/`) fetches all pages of the pull request files API and tracks the unfiltered file count separately from non-removed paths (`status != "removed"`). An empty API response (`0` unfiltered files) fails the step with an error stating that the API returned no files, so a broken lookup cannot pass silently. A deletion-only PR (`> 0` unfiltered files, all removed) succeeds, prints an explicit log message explaining that every changed file was a deletion, and writes an empty changed-files list so prose and attribution file scans skip cleanly. See [`docs/HOOKS.md#ci-guards`](docs/HOOKS.md#ci-guards) for all server-side rules.

## Layout

```text
yw-workflow/
├── .claude-plugin/       # Plugin and marketplace manifests
├── .github/actions/      # Reusable CI composite guard action
├── agents/               # Role definitions (builder, reviewer, fixer, documenter)
├── agy/                  # Bidirectional Claude Code and Antigravity CLI sync
├── docs/                 # Hook manual, handoff state, ADRs, and frozen decisions
├── hooks/                # 29 wired hooks, helpers, hooks.json, and tests/
├── orca/loop/            # Autonomous Orca work-loop scripts and tests/
├── skills/               # 21 workflow skills (including orca-loop symlink)
└── tools/                # check-repo.py, yw-models, yw-caps, label_sync.py, ticket_parts.py
```

## Credit

`grill` and `wayfinder` originated as adaptations of [Matt Pocock's skills](https://github.com/mattpocock/skills) (MIT) and evolved into standalone workflows for GitHub Issues and checkbox decision interviews. Full copyright and permission text is preserved in [`NOTICE`](NOTICE), with per-skill provenance notes in [`skills/grill/SKILL.md`](skills/grill/SKILL.md) and [`skills/wayfinder/SKILL.md`](skills/wayfinder/SKILL.md).
