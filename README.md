# yw-workflow

Seventeen skills and fifteen hooks for Claude Code that make an engineering workflow
mechanical instead of remembered. Everything except `orca-bot`, `orca-loop`, and
`needs-you` works in plain Claude Code. Inside Orca, `pm` runs its agents as
Orca workers, `orca-bot` sets up new Orca bots, `orca-loop` runs a bot's work
loop, and `needs-you` guards bot escalations.

## Install

Pick one. Both serve the same seventeen skills, and installing both leaves
duplicates that drift apart.

```bash
# skills only
npx skills add emmanuelwunjc/yw-workflow -g --skill '*' -y

# skills and the fifteen hooks. Use this on your own machine.
claude plugin marketplace add emmanuelwunjc/yw-workflow
claude plugin install yw-workflow@yw-workflow
```

Then restart Claude Code.

Both read the **default branch**, so a change is installable only once it
reaches `main`. The `-g` above is load-bearing: the skills CLI defaults to
project level and would write into whatever directory you are standing in.

A few skills mention "your CLAUDE.md". They read fine without one, and better
with the rules in it.

## Claude Code + Orca

yw-workflow is made for Claude Code, and it works inside Orca too.

**Claude Code alone.** Every hook and every skill except `orca-bot`, `orca-loop`,
and `needs-you` works. Skills that start agents, such as `pm` and `fresh-eye`,
use Claude Code subagents in their own git worktrees.

**With Orca.** When the `orca` command is installed, the Orca runtime is
reachable (`runtimeReachable: true` in `orca status`), the `orchestration`
skill is installed (`orca skills list`), and the chat runs in an Orca terminal
at the repo's primary checkout (see [`skills/pm/SKILL.md`](skills/pm/SKILL.md),
"1. Pick the path, and say it"), `pm` starts builders and reviewers as Orca
workers instead. Each worker is a full Claude Code session, so it gets your
hooks too.

**Orca bots.** Run `/yw-workflow:orca-bot setup <bot name>` (with the plugin
install) once after `orca bot create`. With `npx skills add`, the skill is
`/orca-bot`, and the Slack hook is not installed. Setup appends a pointer block
to the bot's `SOUL.md` and adds two memory files, so the bot loads the general
rules (which language goes where, and how to hand work to workers). Orca still
writes the bot's `AGENTS.md`, `CLAUDE.md` and `bot.json`, and the setup step
does not touch them. With the plugin install, `slack-language.py` checks the
language of an `orca slack post`. It is off until you turn it on (see
[`docs/HOOKS.md`](docs/HOOKS.md)).

Without Orca, `pm` uses subagents, the Slack hook has no `orca slack post` to
check, the `orca-bot` setup step stops with one line, and `orca-loop` and
`needs-you` have no Orca bots or items to drive.


## Workflow

yw-workflow is made to sit beside [Matt Pocock's
skills](https://github.com/mattpocock/skills). yw-workflow's skills plan the work,
isolate it, review it, merge it, and carry it to the next session. Blue boxes
are yw-workflow skills. Brown boxes are mattpocock-skills, called as
`/mattpocock-skills:<name>`. Grey
boxes are inputs, steps and agents. Every arrow is a hand-off that a skill
names today.

```mermaid
flowchart LR
    subgraph S1 [1 Start]
        direction TB
        idea([idea]):::start
        bug([bug]):::start
    end
    subgraph S2 [2 Plan]
        direction TB
        grill[grill]:::yw
        way[wayfinder]:::yw
        dm[domain-modeling]:::matt
        tt[to-tickets]:::matt
    end
    subgraph S3 [3 Ship one ticket: ship-loop]
        direction TB
        ticket([ticket]):::start
        wt[git-worktrees]:::yw
        build[tdd<br/>diagnosing-bugs for a bug<br/>implement, implement-spec]:::matt
        review[fresh-eye]:::yw
        fixer([fixer agent]):::start
        merge([PR and merge]):::start
        ticket -->|repo shared| wt --> build --> review
        ticket --> build
        review -->|blocking| fixer --> review
        review -->|clean| merge
    end
    subgraph S4 [4 After merge]
        direction TB
        handoff[handoff]:::yw
    end
    idea --> grill
    grill -->|too big for one session| way
    grill -->|domain term| dm
    grill -->|one session| ticket
    way -->|map done| ticket
    tt -->|draft| ticket
    bug --> ticket
    merge --> handoff
    handoff -->|next session| wt

    classDef yw fill:#1f4e79,stroke:#1f4e79,color:#ffffff
    classDef matt fill:#8a4500,stroke:#8a4500,color:#ffffff
    classDef start fill:#e8e8e8,stroke:#888888,color:#111111
```

How to read it, one stage at a time:

1. **Start.** Work arrives as an idea or a bug.
2. **Plan.** An idea goes to `grill`, one decision at a time. Work sized for
   one session goes straight to `ship-loop`. Work too big for one session goes
   to `wayfinder`, which maps it as decision tickets and hands the finished map
   to `ship-loop`. A domain term goes to `domain-modeling`, which writes it to
   `GLOSSARY.md`. A ticket from `to-tickets` is a draft, and `ship-loop`
   step 1 adds the parts it lacks. Decisions stay in the handoff notes or
   `docs/DECISIONS.md`. The model cannot call
   the yw `wayfinder`, so type `/yw-workflow:wayfinder`. Open ticket
   [#45](https://github.com/emmanuelwunjc/yw-workflow/issues/45) will replace
   it with Matt's copy.
3. **Ship one ticket.** `ship-loop` runs each ticket around one loop.
   `git-worktrees` gives the agent its own worktree when others may share the repo.
   A change to behavior is written test first with `tdd`. A bug starts with
   `diagnosing-bugs`, which finds one command that fails first. `implement`
   and `implement-spec` may write the code, but their own review is a
   self-check. `fresh-eye`
   sends one reviewer who did not write the change, each round. A loop
   stops at four rounds.
   Blocking findings go to a `fixer` agent, and the fix gets a new review.
   After a clean review, the branch merges (`git-worktrees`). Its PR body records
   each review (`ship-loop` step 6).
4. **After merge.** `handoff` writes what the next session needs, and the next
   session starts from it.

Skills for any stage:

| Skill | Set | Use it when |
|---|---|---|
| `harden` | yw | A repo has no CI or branch protection yet. |
| `need-me` | yw | You want only what waits on you. |
| `triage` | matt | A repo's issues and PRs need sorting into agent-ready briefs. |
| `wizard` | matt | A human step has many values to enter, e.g. CI secrets. |
| `pm` | yw | You want status, or one chat that runs the agents. |
| `goal-tracker` | yw | A goal with a date and several parts needs one progress page. |
| `gcp-cost-audit` | yw | A GCP deploy needs its labels and spend checked. |
| `eli5`, `eli5-text` | yw | A topic needs the plain version. |
| `wait-what` | matt | The last message did not land. |
| `domain-modeling` | matt | A term needs one meaning in `GLOSSARY.md`. |
| `prototype` | matt | A question needs code to answer it. |
| `retro` | matt | A session needs a look back. `ship-loop` step 7 says where each finding goes. |

## Skills

Each one carries a one-line summary at the top.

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
| **gcp-cost-audit** | Finds the GCP resources of one app that lack the deploy labels, shows what the app spends, and prints the fix commands without running them. |

Invoke them namespaced: `/yw-workflow:grill`.

## Hooks

Each exists because a rule broke and prose was not enough. They come with the
plugin path only. The full rules, the CI gate and the config are in
[`docs/HOOKS.md`](docs/HOOKS.md).

| | | |
|---|---|---|
| **git-safety-guard.sh** | PreToolUse, `git *` | Blocks commits straight to `main`, hook bypasses, and force-pushes to trunk, and warns on tree moves in a dirty working tree. |
| **require-code-review.py** | PreToolUse | Blocks `gh pr merge <number>` when a PR changes 25+ lines of code files (e.g. `.py`, `.sh`, `.yml`) and has no review. Override: `export SKIP_REVIEW_GATE=1;` in front of the command. |
| **no-ai-attribution.py** | PreToolUse | Keeps AI-generation footers, session URLs and the triage skill's AI disclaimer out of anything people read, commit messages included. Also blocks a co-author trailer at an anthropic.com address. A co-author trailer that names a person passes. It also reads the message file of a git or gh command. The file must be named after its own flag (`-F path`, `--file`, `--body-file`, `--notes-file`, or `flag=path`). The hook must also find it. It reads the file as it is before the command runs, even when the same command writes or changes it. This is a best-effort check. CI also scans some published text: see [CI gate](docs/HOOKS.md#ci-gate) in `docs/HOOKS.md`. |
| **zsh-trap-guard.py** | PreToolUse | Blocks two zsh traps in Bash commands, e.g. `$s:refs` (write `${s}:refs`). |
| **slack-language.py** | PreToolUse | Off by default. When on, blocks an `orca slack post` with text in a disallowed script, e.g. Chinese. |
| **model-rule.py** | PreToolUse, `Bash` and `Agent` | Holds the agent, model, effort and surface of each role from the active preset in `~/.yw-models.json` (switched with `yw-models`). |
| **pii-env-guard.py** | PreToolUse, `Write`, `Edit`, `NotebookEdit`, `Bash` | Blocks real email addresses, GCP billing IDs, concrete GCP service accounts, private key headers, raw API tokens, and hardcoded sensitive env assignments before writes or commits. |
| **claude-md-guard.py** | UserPromptSubmit, Stop | Blocks em-dashes, negation-then-correction, and prose questions where checkboxes are required. |
| **handoff-freshness.py** | SessionStart (`startup`, `clear`), Stop | At session start, tells the session to fix a `docs/HANDOFF.md` with an old Start here block before any other work. On a branch that changes real files, reminds it to write the PR body's `## Handoff notes`, and warns if the branch changes `docs/HANDOFF.md`. On trunk or a `docs/handoff-*` branch, warns when work piles up against an untouched `docs/HANDOFF.md`. Override: `SKIP_HANDOFF_CHECK=1`. |
| **context-handoff.py** | PostToolBatch, UserPromptSubmit, Stop | Winds a session down past 30% of its model's context window (300k tokens on 1M, 60k on 200k), and has it write the handoff. |
| **bot-handover.py** | SessionStart (`startup`, `clear`), UserPromptSubmit, PostToolBatch, PreToolUse (`Bash`) | In an Orca bot Home Chat only (asked of `orca bot chats`): injects `memory/HANDOFF.md` on `SessionStart` for fresh Home Chats, near the context limit tells the bot to archive any prior snapshot and rewrite `memory/HANDOFF.md` with one undated `MEMORY.md` pointer, and guards `orca bot new-chat` so owed owner replies go out first. |
| **bot-delegation-guard.py** | PreToolUse (`*`), UserPromptSubmit | In an Orca bot main session only (subagents and CLI terminal workers run unrestricted): blocks direct writes and git-writes targeting `~/code/*`, caps direct `~/code/*` reads at 2 per turn, and caps non-allowlisted tool calls at 4 per turn. |
| **unpushed-branches.py** | SessionStart (`startup`, `clear`) | Lists local branches with commits that no remote and no open or merged PR has. |
| **plugin-lag.py** | SessionStart (`startup`, `clear`) | Prints one line with the update command when the installed plugin is older than its marketplace. Silent when current. |
| **agy-repo-bridge.py** | SessionStart (`startup`, `clear`) | Injects repo `AGENTS.md`, `GEMINI.md`, `.agents/rules/*.md`, and unmirrored `.agents/skills/` into Claude Code when `CLAUDE.md` does not already mirror them, and warns when global Claude Code and `agy` files drift apart. |

Wire them in one place only. Wiring a hook here and in
`~/.claude/settings.json` fires it twice.

## Model presets

One config file ([`tools/models.json`](tools/models.json)) maps each role (`cli`,
`orchestrator`, `bot`, `plan`, `grill`, `worker`, `reviewer`, `subagent`,
`automation`) to its `agent`, `model`, `effort` and `surface`, under named
presets (`claude` and `agy-week`), plus allowed effort tiers and interactive
CLI target mappings. User state lives in `~/.yw-models.json`.

Use `tools/yw-models` (symlink it to `~/.local/bin/yw-models` to put it on
`PATH`):

```bash
yw-models show
yw-models use agy-week --until 2026-12-07
yw-models use claude --dry-run
yw-models set worker claude sonnet - terminal
yw-models tier orchestrator high
yw-models reset worker
yw-models reset
```

`yw-models use` writes `~/.yw-models.json`, syncs the `cli` role to
`~/.claude/settings.json` or `~/.gemini/antigravity-cli/settings.json` (with
JSON validation, at most one `.bak-YYYY-MM-DD` backup per day, and unrelated
keys preserved), updates Orca bot automations that run in a new chat, and
prints the manual Orca UI steps for bot settings (`orca bot` has no edit CLI).
`use`, `set`, `tier` and `reset` all support `--dry-run`.
`hooks/model-rule.py` (for both Claude Code and agy payloads) and the loop
start scripts (`orca/loop/start.sh`, `orca/loop/start-grill.sh`) read the same
module (`tools/yw_models.py`).

## Cap tuning

[`orca/loop/cap_presets.json`](orca/loop/cap_presets.json) holds named loop cap
presets (`quiet`, `normal`, `sprint`) and safe ceilings for `worker_cap`,
`pr_cap`, `live_agent_cap`, and `live_terminal_max`. Use `tools/yw-caps`
(`tools/yw_caps.py`) or `orca/loop/projects.py` (`show` and `set`) to inspect
and tune caps across `orca/loop/projects.json` and `~/.orca/bots/*/projects.json`:

```bash
python3 tools/yw_caps.py show --all
python3 tools/yw_caps.py set --project twenty --preset sprint --dry-run
python3 tools/yw_caps.py set --project twenty --workers 12 --prs 10 --live-agent-cap 16 --live-terminal-max 48
```

`set` validates integers against safe ceilings, preserves unexpanded `~/`
paths and unrelated keys via atomic writes, warns when `pr_cap` exceeds
`worker_cap`, and scans bot skills, docs, and `orca automations list --json`
for hardcoded cap numbers to review.

## Checks

```bash
(for t in ./hooks/*-selftest.*; do "$t" || exit 1; done)
./tools/check-repo.py
```

Both run in CI on every pull request and on push to `main`, and `main` is
protected, so a red check blocks the merge for the repo owner too.

`claude-md-guard.py` is deliberately partial. It blocks a turn, so it fires only
when it is sure, and its known misses and known false positives are both listed
in its self-test.


## Role agents

A helper started without an agent type shows as `general-purpose` in Claude
Code, whatever it does. The plugin ships four named types, so the label tells
you the job. Each type runs on Sonnet, whatever model the session uses.

| Type | Job |
|---|---|
| `yw-workflow:builder` | Builds one ticket, test first. |
| `yw-workflow:reviewer` | Reviews a change it did not write. It has no Write or Edit tool, and it keeps Bash to run tests. |
| `yw-workflow:fixer` | Fixes the blocking findings from a review. |
| `yw-workflow:documenter` | Writes docs and handoff notes from the code. |

`ship-loop` and `fresh-eye` name these types when they dispatch. The types ship
in the plugin install. Whether the `npx skills add` route carries them is not
verified. `tools/check-repo.py` fails when no skill mentions an agent's type,
when an agent lists a tool its role does not allow, and when a skill names a
type with no file. It matches text, so it cannot tell a real dispatch from a
mention in a comment.


## Credit

`grill` and `wayfinder` are adapted from
[Matt Pocock's skills](https://github.com/mattpocock/skills) (MIT). `wayfinder`
in particular is his design: the map issue, decision tickets sized to one
session, the fog of war, one ticket per session. Each skill's own Credit
section says what changed and why, and `NOTICE` reproduces his copyright and
permission notice in full, which is what MIT actually requires.


## Layout

- `agents/` one file per role agent.
- `agy/` bidirectional Claude Code and Antigravity CLI (`agy`) sync (`python3 agy/sync.py --check --scope all`, `--dry-run`, `--apply`, `--scope global|bots|agents|repos|all`, `--resolve prefer-cc|prefer-agy`). See [`agy/README.md`](agy/README.md).
- `skills/` one directory per skill, one `SKILL.md` each.
- `hooks/` the guards, their self-tests, and `hooks.json`.
- `.github/actions/guards/` the composite action that runs the guards in CI.
- `tools/check-repo.py` what the self-tests do not cover.
- `tools/label_sync.py`, `tools/label_taxonomy.json` sync and audit the 4-axis GitHub label taxonomy (`P0`..`P3`, `type:*`, `area:*`, status guardrails). See [`docs/agents/issue-tracker.md`](docs/agents/issue-tracker.md#label-taxonomy-4-axis).
- `tools/yw-models`, `tools/yw_models.py`, `tools/yw_models_cli.py`, `tools/models.json` model presets and the CLI that switches them.
- `tools/yw-caps`, `tools/yw_caps.py`, `orca/loop/caps.py`, `orca/loop/cap_presets.json` loop worker, PR, agent, and terminal cap presets and the CLI that tunes them.
- `docs/HOOKS.md` each hook's full rules, the CI gate, and the config.
- `docs/HANDOFF.md` where the work stands now, and what comes next.
- `docs/adr/` one file per decision, and why it went that way.
- `docs/DECISIONS.md` the dated measurements behind the skills, frozen on 2026-11-24.

Edit here, commit, then `claude plugin update yw-workflow`. A version bump is
required, because the update keys off it.
