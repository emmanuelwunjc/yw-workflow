---
name: restate
description: Restate a requirement in plain everyday words with short test cases to confirm shared understanding before writing tickets or code. Use when the owner asks you to say a rule in your own words, repeat it back, confirm you understood, or when a requirement changes direction before work starts.
---

# Restate (TDD-Friendly Confirmation)

**In one line:** Restates a requirement in plain words so the owner can check your understanding in 15 seconds before you write tickets or code.

## When to use

- The owner asks you to say a rule or requirement in your own words (in any language).
- A requirement or rule just changed direction and a wrong reading would waste work.
- Skip this skill for small tasks with one clear step.

## Output shape

Reply in the language the owner uses. Keep the whole reply short enough to read in 15 seconds. Use only these three parts, with no tables and no long intro.

### 1. My understanding

Write 2 to 4 short sentences in fresh everyday words.
State only what this request changes and why.
Copy no phrasing from the owner.
Omit unchanged background rules.

### 2. Checks for tests

Write 2 to 5 numbered one-line test cases.
Each line gives the input, what must happen, and what must stay out.
Cover only the behavior this request changes.
Skip unchanged existing guards.

### 3. Open question

Optional. Keep this part only when you filled a real gap or assumption.
Ask at most 1 or 2 short yes-or-no questions.
Omit this part when nothing is unclear.

## Style rules

- Follow ASD-STE100 Issue 9 in English: short sentences (20 words max in lists, 25 words max elsewhere), plain approved words, no contractions, no semicolons.
- In another language (such as Chinese), use natural spoken phrasing with short sentences and zero literal translation style.
- Use everyday words only. Use zero jargon and zero obscure terms.
- Use no em-dashes and no negation-then-correction phrasing.
- Never repeat rules that did not change.

## Workflow

1. Send the short restatement and wait for the owner's reply before writing code or tickets.
2. If the owner corrects a point or cuts an extra line, rewrite cleanly until they approve.
3. Turn the approved test lines directly into TDD test cases and ticket acceptance criteria.

## Example (approved style)

### My understanding
The allowlist picks mail only when we read your personal mailbox. It keeps private mail out.
People already picked the mail in a teammate's export and the group inbox. Everyone in those files is allowed by default.
After mail enters the import step, we stop blocking people with the allowlist. We add any new contact we do not have yet.

### Checks for tests
1. Read your personal mailbox: pull only people and orgs already on the list. Keep private mail out.
2. Read a teammate's export or the group inbox: save any new org or contact to the database. Block none of them.
3. Receive a new export file later: run the same import path with no manual list edit and no code edit.

### Open question
If an email from your personal mailbox copies a new person not in the database, do we add that person too?
