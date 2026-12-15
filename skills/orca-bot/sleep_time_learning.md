# Sleep-time learning: a weekly memory cleanup runbook

A bot's `MEMORY.md` grows with every session. Orca puts only its first 200
lines into the prompt. This runbook trims it and moves lasting rules into
checks that run by themselves. Run it once a week, per bot.

## Graduation ladder

A rule climbs these steps. It leaves memory only at the last one.

1. **Capture.** A correction or lesson lands in `MEMORY.md` as a bullet.
2. **Sleep-time audit.** This runbook reads the file and sorts each line.
3. **Graduate.** A lasting rule becomes a hook, a CI check or a config
   setting. A mechanism holds where a sentence is forgotten.
4. **Receipt-backed retire.** The line is removed, and the ledger says why.

## What the gate protects

`memory_diff_gate.py` decides from the text of each line:

| Line | Needs a receipt |
|---|---|
| Holds `Rule:`, `Rule (` or `HARD`, dated or undated | yes |
| Dated bullet, `- 2026-01-05 ...` | no |
| Starts with `[FACT]`, `[TEMP:YYYY-MM-DD]` or `[STAGED->repo#N]` | no |
| Stale `memory/handoff*.md` pointer | no |
| `- Current Home Chat handover: memory/HANDOFF.md` | no |
| Any other undated bullet (an owner rule) | yes |

One receipt covers one batch. Facts that need different receipts go in
separate calls.

| Receipt | Use it when | Accepted value |
|---|---|---|
| `--graduated-to` | A mechanism now enforces the rule | `owner/repo#N`, a GitHub PR URL, or a regular file |
| `--superseded-by` | A newer line in memory replaces it | A line that stays after this batch |
| `--owner-approved` | The owner said to drop it | An item number, `7` or `item:7` |

The gate is offline. It checks the shape of a receipt. You check that it is
true: the PR merged, the file enforces the rule, the owner answered.

## Before you start

Commands run from the plugin's root folder. Replace each `<...>` value.
The bot home is `~/.orca/bots/<bot-name>`.

```bash
python3 skills/orca-bot/memory_hygiene.py --dry-run --json --bot <bot-name>
python3 skills/orca-bot/memory_diff_gate.py --bot-home ~/.orca/bots/<bot-name> --snapshot
```

The first command only reads. The second copies `MEMORY.md` into
`memory/archive/`, and never overwrites an older copy.

For a silent weekly trigger, run the precheck. It only reads.

```bash
python3 skills/orca-bot/memory_hygiene.py --precheck --bot <bot-name>
```

| Exit | Meaning |
|---|---|
| 0 | Healthy. Nothing is printed. Stop here. |
| 1 | Findings, one line per bot. Go on with this runbook. |
| 2 | The check could not run: bad flags, unreadable home or symlink. |

It reports line and byte size, near-duplicate bullets, expired `[TEMP]` notes,
`[STAGED->...]` bullets, bullets with no date or source, broken `memory/*.md`
links, old handover pointers and files, and work-state lines. Add `--json` for
the details.

## Removing lines

For a removal by hand, always record first, then forget. The gate matches a fact against the lines
that are still in the file.

```bash
python3 skills/orca-bot/memory_diff_gate.py --bot-home ~/.orca/bots/<bot-name> \
  --record --fact "<fact text>"
orca bot memory forget --bot <bot-name> --fact "<fact text>" --json
```

`<fact text>` is the line without its leading dash, date and `· from:` tail.

Run the second command only when the first one exits 0. Exit 1 means the
removal is refused: keep the line, or add the receipt that is true.

`--record` writes a snapshot and one ledger line per fact in
`memory/archive/hygiene-ledger.jsonl`. Use `--check` in place of `--record` to
test a removal and write nothing.

Never edit `MEMORY.md` on disk. Orca restores lines deleted that way.

## Auto-clean lane

These carry no rule, so they need no receipt and no judgment:

- **Old handover pointers and files** (`memory/handoff-*.md`). This applies the
  cleanup. It forgets stale pointers and moves old files into the archive.
  `--apply` runs the gate itself, snapshots `MEMORY.md` and writes the ledger,
  so do not record first. It changes nothing when the gate refuses any line:
  that pointer line holds a rule, so add the receipt that is true. Apply to
  your own bot. Another bot's memory goes through the owner (rule 3 in
  `SKILL.md`).

  ```bash
  python3 skills/orca-bot/memory_hygiene.py --apply --bot <bot-name>
  ```

- **Expired `[TEMP:YYYY-MM-DD]` bullets.** The date in the tag has passed.
- **`[STAGED->repo#N]` bullets** whose PR merged and reached the installed
  plugin. Check both before you remove the line.

A line that also holds `Rule:`, `Rule (` or `HARD` leaves this lane. The gate
refuses it without a receipt.

## Learning and graduation lane

Everything else needs a decision. Read each line and pick one:

| The line is | Do this |
|---|---|
| A rule a machine can check | Open a ticket and a PR for the hook, CI check or setting. Retire with `--graduated-to` after it merges. |
| A rule that a newer line restates | Retire with `--superseded-by "<the newer line>"`. |
| A rule that may be obsolete | Ask the owner on one item. Retire with `--owner-approved <item-id>`. |
| A rule that only judgment can apply | Keep it. |
| A plain dated fact that is stale | Retire it, no receipt. |
| Detail too long for one line | Move the detail to `memory/<topic>.md`. Retire the long line with `--superseded-by` and the short line that stays. |

Example: a bot holds `- Rule: never force-push main`. A hook that blocks it
merges in `owner/repo#12`. Then:

```bash
python3 skills/orca-bot/memory_diff_gate.py --bot-home ~/.orca/bots/<bot-name> \
  --record --fact "Rule: never force-push main" --graduated-to owner/repo#12
```

## Finish

1. Run the dry run again and compare the line count.
2. Report what left, what graduated and what waits on the owner.

## Recovery

A wrong removal is in the last snapshot, `memory/archive/MEMORY-<time>.md`, and
in the ledger. Give the line back to the bot as a new instruction in its Home
Chat, so Orca records it.
