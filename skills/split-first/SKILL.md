---
name: split-first
description: Pre-build kickoff checklist and File-Ownership Map for splitting a new project skeleton or multi-section feature into parallel-safe files before writing code. Use before starting a new project, a multi-section feature, or any multi-agent build. Skip for one-off scripts, small non-expanding single-concern tools, and routine single-point edits.
origin: authored
tags: [architecture, concurrency, modularity, planning, multi-agent]
version: 1.0.0
---

# Split first

**In one line:** Splits a new project or multi-section feature into independent section files and a thin entry layer before code is written.

Say that line back when you start, so whoever invoked this knows what they got.

## Architectural rule (Loop 1)

On a new project skeleton or a new multi-section feature, packing independent sections into one shared file is a Loop 1 architectural blocker. Routine single-point edits are exempt.

Do not add an extra test asking whether the shared file blocks parallel agents right now. Packing multiple independent sections into one shared file on a new skeleton or multi-section feature is itself the blocker.

`split-first` governs file layout inside one feature or project. For disjoint file ownership across concurrent tickets, see `ship-loop` (step 0), `pm`, and `fresh-eye`.

## Exemptions (aligned with `ponytail`)

Skip this split when the work is one of:

- **One-off scripts:** throwaway checks, single-run migrations, or quick data probes.
- **Small single-concern tools:** focused utilities with one job that will not expand into multiple sections.
- **Routine single-point edits:** bug fixes, flag additions, or small helper updates inside an existing module.

When an exempt file grows into a second concern or approaches the `module-size.py` split warning (`350` lines), split it along its natural boundaries.

## Pre-build kickoff checklist

Complete this **File-Ownership Map** before writing code so parallel lanes never collide on the same file:

1. **List each independent unit:** give every section, domain module, or external adapter its own file.
2. **Isolate shared contracts:** put schemas, types, constants, and config in a dedicated shared file so section files stay decoupled.
3. **Keep the entry layer thin:** restrict `index.html`/`main.js`, `cli.py`, or `app.py` to imports, routing, and wiring, with zero section business logic.
4. **Assign one owner per file:** map each lane or ticket to disjoint files before work starts.

| Unit | File(s) | Responsibility | Entry-layer touch |
|---|---|---|---|
| Section A | `sections/a.*` | Independent section or domain logic | Imported once |
| Section B | `sections/b.*` | Independent section or domain logic | Imported once |
| Adapter / I/O | `adapters/*` or `io/*` | External APIs, storage, or file I/O | Imported once |
| Shared contracts | `config.*` / `schema.*` | Settings, types, and constants | Imported by units |
| Entry / Assembly | `main.*` / `cli.py` / `app.py` | Wiring, routing, and startup only | Thin glue only |

## Minimal skeleton templates

### 1. Multi-section static or web frontend

```text
app/
├── index.html          # Thin shell: layout slots and module entry
├── styles/
│   ├── tokens.css      # Shared light-mode CSS variables and spacing
│   └── sections.css    # Shared section layout primitives
└── src/
    ├── main.js         # Thin assembly: mounts sections and wires state
    ├── state.js        # Shared store and data shapes
    └── sections/
        ├── overview.js # Independent section 1
        ├── metrics.js  # Independent section 2
        └── filters.js  # Independent section 3
```

### 2. Python data or CLI pipeline

```text
pipeline/
├── __init__.py
├── cli.py              # Thin entry: argument parsing and stage wiring
├── config.py           # Shared settings, paths, and data schemas
├── io/
│   ├── loaders.py      # Input adapters (CSV, JSON, API)
│   └── writers.py      # Output writers (deliverables/, stdout)
└── stages/
    ├── clean.py        # Independent transform stage 1
    ├── enrich.py       # Independent transform stage 2
    └── summarize.py    # Independent transform stage 3
```

### 3. Service or bot modules

```text
service/
├── app.py              # Thin entry: server or bot startup and router registration
├── config.py           # Env loading and shared constants
├── adapters/
│   ├── store.py        # Persistence or database adapter
│   └── client.py       # External API or messaging adapter
└── handlers/
    ├── commands.py     # Command handlers
    ├── webhooks.py     # Webhook or event handlers
    └── jobs.py         # Scheduled or background tasks
```
