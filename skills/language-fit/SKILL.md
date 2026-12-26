---
name: language-fit
description: Picks the programming language of new code from ten ordered questions, and writes the language part of a ticket plan with its evidence. Use when a plan, a ticket or a new repo adds a new code file, when someone asks which language a new piece should use, and when a plan review checks the language part.
origin: authored
tags: [planning, languages, review, tickets]
version: 1.0.0
---

# Language fit

**In one line:** Picks the language of each new piece of code from ordered questions, and writes the choice with its evidence in the plan.

Say that line back when you start, so whoever invoked this knows what they got.

No language is the default. One repo may hold several languages, and a review never blocks for their number. Models pick Python too often, mostly out of habit, so an agent never picks without these questions (sources: `references/sources.md`).

## The questions

Ask in this order. The first question that decides ends the search.

1. **Existing part:** does the code go into a part that exists? Keep its language. Never write the same logic in two languages.
2. **Host or library:** does the place where it runs, or a library that it must have, force the language?
3. **Install:** who runs it, and what must they install first?
4. **Measured limit:** does a measured start time, memory use or load break a limit? With no number, this question does not decide.
5. **Check:** how is the work checked? It needs fast tests, and a compiler or type checker helps.
6. **Later changes and modularity:** can this part be changed and tested alone? Count the files that a typical change touches in this repo.
7. **Agents:** do agents write it well, with tools that stay stable? Give a source or a result from this repo.
8. **Real bugs:** which kind of bug really occurred here? Memory bugs can justify Rust. Mistakes in the logic do not justify a new language.
9. **Reviewer:** who can read it? When no person can, the tests and the independent review must be stronger.
10. **Default:** still open? Use the usual choice for this kind of work in `references/sources.md`.

## The language part of a plan

Each ticket plan has the heading `## Language`. New code (a new file with code) needs three lines:

- `Language:` the choice.
- `Decided by:` the number and name of the question.
- `Evidence:` a link, a measured number, or a fact in the repo that the reviewer can check. "Agents write it well" or "it is fast" with nothing behind it does not pass.

Add `Cost:` when the language is new in the repo: its tools, its builds, and the boundary between the two languages. It is a cost to write down, and it never blocks.

| Case | What the plan needs |
|---|---|
| A new file with code | The three lines |
| A change inside an existing file, or existing code that moves to a new file | `Stays in <language>, because it changes existing code.` |
| A new test file | Nothing more. It follows the code that it tests. |
| No code (in a ticket with a plan review) | `No code.` |
| A small ticket with no plan review and no new code file | Needs no `## Language` part (same rule as step 1 of `ship-loop`). |

A real example, the OpenAI Codex command line tool (source in `references/sources.md`):

```
Language: Rust.
Decided by: question 3, Install.
Evidence: "currently Node v22+ is required, which is frustrating or a blocker for some users" (github.com/openai/codex/discussions/1174).
```

## What counts as code

A file counts as code when a person or agent writes and maintains executable logic, scripts, or database queries in it (e.g. `.py`, `.go`, `.ts`, `.sh`, `.sql`). Plain prose and static config data (e.g. `.md`, `.json`, `.toml`) do not count as code.

- **A workflow file with shell lines (e.g. `.github/workflows/*.yml`):** does not count as code when its `run:` lines only wire build or test commands for the host (YAML is fixed by the host). A new standalone script file that the workflow calls (e.g. `.sh` or `.py`) counts as code.
- **A SQL file (`.sql`):** counts as code. SQL is in `references/sources.md`, so a new `.sql` file needs the three lines (or the existing-code line when it only moves existing queries).
- **A generated file (e.g. a lockfile, compiled output, or generated client):** does not count as code. Apply this skill to the hand-written source or generator that produces it.

## What is not known

- There is no evidence about long-term maintenance by language. So question 6 uses a check in the repo.
- No source gives a number that tells when to change a language. A speed reason needs your own measurement.
