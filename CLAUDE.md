# yw-workflow

Rules for this repo. Edit this file, then run `cp CLAUDE.md AGENTS.md`.
`AGENTS.md` is a committed copy, and `tools/check-repo.py` fails when the two
differ.

## Start

Read the `## Start here` block of `docs/HANDOFF.md` before anything else.

## Checks

```bash
./tools/check-repo.py
python3 tools/test_review_verdict.py
```

Hook self-tests are in `hooks/tests/`. Run the ones near your change, e.g.
`./hooks/tests/agy-harness-selftest.py`. CI (`.github/workflows/ci.yml`) runs all
of them and the Orca loop self-tests. Mutation testing is retired.

## Plugin version

Each branch sets the version in `.claude-plugin/plugin.json` above the version
on `main`. `tools/check-repo.py` fails if it does not. After the merge, run
`claude plugin update yw-workflow`.

## Branch names

`<type>/<ticket>-<slug>` or `<type>/<slug>`. The types and the slug limits are
in `hooks/branch_names.json`.

## Pull requests

- Use `.github/pull_request_template.md`. CI fails a body that does not start
  with an `## ELI5` section that holds text.
- Only a handoff branch (`docs/handoff-*`) edits `docs/HANDOFF.md`. Other
  branches write `## Handoff notes` in the PR body.
