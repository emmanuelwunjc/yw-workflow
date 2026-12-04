---
name: orca-bot
description: The general rules every Orca bot follows (which language goes where, how to hand work to workers, when an item is Needs you or Waiting, the boss-bot convention, how a bot home is laid out), plus a setup step that points a bot's home at them. Use when a bot loads it at the start of a session, when the owner says "set up the bot", "orca-bot setup <name>", or "add the bot rules", or right after `orca bot create`.
origin: authored
tags: [orca, bots, setup, language, workers]
version: 1.3.0
---

# Orca bot

**In one line:** Holds the rules every Orca bot follows, and a setup step that points a new bot's home at them.

Say that line back when you start, so whoever invoked this knows what they got.

The rules live here, in the plugin, so one `claude plugin update yw-workflow`
reaches every bot. A copy in each bot home drifts: on 2026-11-24 two bots
held hand copies of the same two memory files, and the copies differed. A
rule that is specific to one bot (its purpose, its project, its own skills)
stays in that bot's SOUL.md and MEMORY.md.

## Setup

Run it once per bot, after `orca bot create`:

```bash
python3 <this skill's folder>/setup.py <bot name>
```

It writes to `~/.orca/bots/<bot name>/` and nowhere else:

- It appends a short marked block to `SOUL.md` that tells the bot to load
  this skill. When `SOUL.md` already holds the marker, it appends nothing.
- It writes `memory/feedback-delegate-fixes.md` and
  `memory/feedback-tell-agent-not-owner.md`, each only when the bot has no file
  of that name. A file the bot already has stays as it is.
- It never writes `AGENTS.md`, `CLAUDE.md`, `bot.json` or `MEMORY.md`.

A second run changes nothing. It stops with one line, and writes nothing, when
`orca` is not on PATH, the bot home has no `SOUL.md`, `SOUL.md` is a symlink
(dangling or pointing to a file), or its `memory` is a symlink or a plain file.
A memory file name that is a symlink, also a dangling one, counts as present, so
setup never writes through it. The texts it writes are in `templates/`. Its
self-test is `test_setup.py`, which CI runs through
`hooks/orca-bot-selftest.py`.

The two memory files are not listed in `MEMORY.md`, because only
`orca bot memory` changes that file. The `SOUL.md` block names them.

## The rules

### 1. Language: an allow-list

The owner's own language goes in one place only: the bot's reply to the owner
in the Orca Home Chat. Everything else is English: Slack, GitHub and Linear
threads (also ones the owner started), mail to agents and bots, worker specs,
item text, code, commits, PRs, issues, handoffs and every file.

Before you write, ask: "is this my Home Chat reply to the owner?" Yes: the
owner's language. Anything else: English.

The owner's language is a setting: the `disallowed` scripts of the hook. An
owner who writes English everywhere has nothing to do. For Slack, the plugin hook
`slack-language.py` blocks an `orca slack post` in a disallowed script. It is
off by default. Turn it on, and set the scripts, in `~/.handrail.toml`
(`[rules] slack_language = true`, `[slack_language] disallowed`). See
`docs/HOOKS.md` in this plugin for its known misses.

Source: owner decision 2026-11-24, after a bot replied in a Slack thread in
the wrong language on 2026-11-23.

### 2. Workers

- **Send every edit to a worker.** That includes a small edit in the bot's own
  `skills/` folder. The bot does reads, status and digests itself. Its context
  is for coordinating. Source: owner, 2026-11-23.
- **Start each worker and reviewer from the active model preset, in a CLI terminal.**
  Run `yw-models flags worker` (or `yw-models flags reviewer`) first as its own
  step. Make the terminal next: pass the printed literal `--agent`, `--model`,
  optional `--effort`, and `--surface` flags directly to `orca worktree create`
  or `orca agent launch` (shell command substitution is checked before expansion
  and fails `model-rule.py`). Then run
  `orca orchestration worker-start --terminal <term_ handle>`. Bots and their
  automations follow the `bot` and `automation` roles in the active preset.
  Close the terminal after the worker's `worker_done`. The hook `model-rule.py`
  holds these role settings. Source: owner, 2026-12-02, 2026-12-03, and
  2026-12-04.
- **Close a worker's terminal after its `worker_done`.** A finished worker
  still uses compute. Never close one that still waits for an answer.
  Source: owner, 2026-11-24.
- **Tell the agent, not the owner.** A note, caveat or instruction that only
  an agent acts on goes to that agent (`orca orchestration send`) or on its
  item. The Home Chat reply holds the outcome, what changed, and what waits on
  the owner. Source: owner, 2026-11-24: "Don't tell me, tell the agent."
- **One digest per turn.** The owner gets one report of overall progress, and
  hears when an agent needs them. Never one message per worker that finishes.
  Source: owner, 2026-11-23.

### 3. Boss bot (an option)

Use this when an owner has more than one bot and names one of them the boss.

- A child bot names its boss in its purpose (`orca bot create --purpose`).
- The boss gives a child work with
  `orca orchestration send --to bot:<name> --type handoff|question|status`.
- The boss never edits a child's `SOUL.md` or `MEMORY.md` without the owner.
  A child that asks for setup gets an answer by mail, and the owner does the
  copying (or runs the setup step above).
- The owner stays above every bot. The owner's word wins over the boss's.
- **Never bypass a project's PM bot.** A boss or status bot never opens repo
  tickets, dispatches repo workers, or runs PR review, fix, or merge loops
  directly in a repo owned by a PM bot. It hands priorities, scope changes, and
  owner decisions to the owning PM bot via
  `orca orchestration send --to bot:<pm-bot> --type handoff`. When a boss bot
  already started work in a PM-owned repo by mistake, it hands coordination
  back to the owning PM bot without spawning duplicate workers. Source: owner,
  2026-12-03.

Orca has no org field, and every bot runs as the owner, so this is a
convention that nothing enforces. Source: owner decision 2026-11-24.

### 4. How a bot home is laid out

A bot's home is `~/.orca/bots/<name>/`. Read on 2026-11-24 from Orca 1.4.273.

| File | Who writes it |
|---|---|
| `AGENTS.md`, `CLAUDE.md`, `bot.json` | Orca. It replaces any edit to them. `CLAUDE.md` holds only `@AGENTS.md`. |
| `SOUL.md` | Starts with the `--purpose` line. Says who the bot is and how it works. Change it only when the owner asks. |
| `MEMORY.md` | The bot's memory: one dated line per fact. A line taken out by hand comes back. Remove one with `orca bot memory forget --fact "<its words>"`. |
| `memory/<topic>.md` | The details behind a `MEMORY.md` line. The bot writes them. |

`orca bot create --template` takes only Orca's built-in template ids, so a
custom template folder cannot do this setup at create time yet. That is why
setup is a separate step.

### 5. Item status: Needs you and Waiting

- **Needs you is for anything only the owner can do or decide.** That
  includes a physical act, e.g. running commands on the owner's machine or a
  step in a web console. Set `Needs you` through
  [skills/needs-you/ask.sh](../needs-you/ask.sh), which checks manual
  owner-step keywords, and follow
  [skills/needs-you/SKILL.md](../needs-you/SKILL.md), which holds the live
  spend-limit procedure. Waiting is only for waits outside the bot, workers,
  and owner, e.g. CI or another team. A reminder adds a comment to the item
  and never changes its status. Source: owner, 2026-11-24: a daily reminder
  moved 5 owner-blocked items from Needs you to Waiting, and the owner had to
  ask where they were.
- **Mark a finished item done in the same turn.** A PR merged or a ticket
  closed makes its item done at once. Never set it to Waiting to stop the
  "nothing is running" line. Source: owner, 2026-11-24.
- **Ask the owner once.** In a live chat, use the chat question. If the owner
  leaves without an answer, move the item to Needs you so it stays on a list.
  Put Needs you on an item right away only when the owner is away. Source:
  owner, 2026-11-24.
- **Single-source-of-truth items across bots.** A single-project task gets an
  item only on its owning PM bot. When a boss or status bot hands off
  single-project work to a PM bot, it creates no duplicate shadow `Waiting`
  item on itself. The boss bot's item list holds only cross-project or global
  work, owner-only to-dos, and external-channel actions that the boss bot owns
  directly. Source: owner, 2026-12-03.

### 6. Handover near the context limit

A Home Chat hands over by itself: it writes a handoff file, then runs
`orca bot new-chat`. Only its own Home Chat can run that command. The plugin
hook `bot-handover.py` gives the notice each turn, so the bot does not have to
watch its own context:

1. Near the limit, and the chat is at least 4 hours old: write
   `memory/handoff-<date>.md` (the date first, e.g.
   `memory/handoff-2026-11-25.md`) and a dated `MEMORY.md` line that names it.
2. With that file and line in place: finish the turn, then run
   `orca bot new-chat` as its last step.
3. At or past the limit, the 4-hour guard does not apply. The limit wins.

The limit is the line where `context-handoff.py` gives its wind-down notice.
In a Home Chat, this handover is how you follow that notice. The lines and
the guard are settings: see `bot-handover.py` in `docs/HOOKS.md` of this
plugin. Source: issue #336, after the Twenty bot waited at its limit on
2026-11-25 because its note said "at most once every 4 hours".
