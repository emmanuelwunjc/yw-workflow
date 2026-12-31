---
name: needs-you
description: Put an item on Needs you only after checking that no agent and no bot can do the owner step, and that a spend ask reads live budget limits first. Use for every `orca bot item set <n> --status needs-you`.
origin: authored
tags: [orca, bots, escalation, needs-you]
version: 1.0.0
---

# Needs you

**In one line:** Guards `orca bot item set --status needs-you` so the owner only clicks prompts or picks options, and spend asks read live budget limits first.

Paths: `<skill>` below is the folder that holds this file. `<bot-home>` is the bot's home folder, e.g. `~/.orca/bots/<bot>`.

## 0. One decision per question

Ask one atomic decision per `--ask` flag on a `Needs you` card. A card may carry several separate `--ask` flags (each with its own `--option` and `--recommended`).

- Keep each `--ask` flag to one decision and one question mark (ASCII `?` or full-width U+FF1F).
- Never bundle numbered or bulleted sub-questions (`1)/2)`, `(1)/(2)`, full-width numbered forms, ordinal items, or multiple section tags) or multi-decision phrases inside a single `--ask`.
- Context lists and bullets in `--comment` and `--comment-file` are allowed. Keep extra unquoted questions out of `--comment` alongside `--ask`, and when `--ask` is omitted keep `--comment` and `--comment-file` to at most one question.
- When passing `--comment-file <path>`, write the file in its own separate tool call before calling `ask.sh` or `orca bot item set`; rewriting an existing path in the same command makes PreToolUse inspect the prior file.
- Both `hooks/needs-you-atomicity-guard.py` and `ask.sh` check this before `orca bot item set` runs (and warn and allow if the check itself errors).

## 1. Owner steps are clicks

Before naming a step for the owner, ask: can an agent or this bot do this step, so the owner only clicks a prompt or picks an option? For example, an agent starts the setup script so the owner only clicks the system prompt, and the bot runs the local health check itself.

Set `Needs you` with the wrapper instead of calling `orca bot item set` directly:

```bash
bash <skill>/ask.sh <item> <same args as orca bot item set>
```

On `--status needs-you`, `ask.sh` refuses (exit 1) when `--comment`, `--comment-file`, or `--ask` text names a manual owner step (`run`, `open`, `terminal`, `secpol`, `command`, `admin`, `powershell`, `pid`). Pass `--agent-cannot "<reason>"` only when no agent and no bot can do the step, and state why. Calls with any other status pass straight through.

`ask.sh` also refuses when another open `Needs you` item, of any bot, names the same GitHub issue or PR (a URL or `owner/repo#N`). It searches this item's title, description and links plus the new title, description, comment and ask text. Reuse or update the item it names. Pass `--allow-duplicate` only when yours asks a different question. If a read fails, it warns and lets the call through.

## 2. Spend asks read live limits first

Before a card asks about money, read the live limits and the owner's budget decisions in `<bot-home>/memory/`:

```bash
grep -rniE 'budget|\bcap\b|USD' <bot-home>/memory/
```

Also check `<bot-home>/MEMORY.md` and the newest `memory/handoff-*.md` for updated project caps or standing pre-approvals. When you open a spend card, state the limit you read and when you read it. A step under a standing limit the owner already approved runs without a card.

## Self-test

Run offline with a fake `orca` on `PATH` (nothing is written to Orca):

```bash
bash <skill>/ask.sh --selftest
python3 <skill>/test_ask.py
python3 <skill>/test_dedup.py
```

CI runs it through `hooks/tests/needs-you-selftest.py`.
