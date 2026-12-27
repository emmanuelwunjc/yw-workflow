---
name: harden
description: Set up CI, pre-commit hooks, a PR template, and GitHub branch protection for a repo, so its review gate holds where the work runs rather than only on one laptop. Use when the user asks to "set up CI", "add branch protection", "bootstrap this repo", "add git hygiene", "harden this repo's git workflow", or when starting real work in a repo that has none of this yet.
origin: authored
tags: [git, ci, github-actions, pre-commit, branch-protection, bootstrap]
version: 1.0.5
---

# Harden

**In one line:** Gives a repo the CI and branch protection that make its review gate real.

Say that line back when you start, so whoever invoked this knows
what they got.

Stamps a repo up to one bar: every rule the team relies on is enforced by
something the repo carries, so it holds for a cloud routine, a remote agent and
a teammate's checkout, rather than only where a local hook happens to be
installed. Built from doing
this by hand for `synthweave` (2026-07-31, PR #25). The steps below encode
what actually went wrong that time so it doesn't get rediscovered.

**What's already global and does NOT need repeating per repo:**
- this plugin's `hooks/git-safety-guard.sh`, wired by its own
  `hooks/hooks.json` under `${CLAUDE_PLUGIN_ROOT}` and active wherever the
  plugin is enabled. Blocks direct commits to main/master,
  `--no-verify`/`--no-gpg-sign`, each agent push that changes main/master, and
  flags destructive commands without a prior `git status`.

  It protects one machine only. A cloud routine, a remote agent, or a
  teammate's checkout never loads it, which is the whole reason the per-repo CI
  gate below exists.
- Whatever git-workflow rules your own setup already enforces globally.

**What's inherently per-repo** (CI/pre-commit/branch-protection can only
live inside each repo, so there is no global equivalent):

## Kickoff layout (`yw-workflow:split-first`)

Before writing the first source files in a new repo, load `yw-workflow:split-first` and create a File-Ownership Map. Splitting independent sections, shared contracts, and a thin entry layer from Day 1 prevents parallel worker collisions and oversized single-file bottlenecks. Pick the language with `yw-workflow:language-fit` before you write the first file.

## Step 1: Detect the stack

Look for the dependency manifest to decide what CI should install/run:
- `pyproject.toml` → Python. Check `[project.optional-dependencies].dev`
  (or equivalent) for what's actually listed. Don't assume test/lint tools
  are there just because a command in `CLAUDE.md` references them.
- `package.json` → Node. Use the `scripts` block for the real commands
  (`test`, `lint`, `build`) instead of guessing.
- Other stacks: find the repo's own documented commands first (its
  `CLAUDE.md`, README, or Makefile) and mirror those exactly in CI, because CI
  should run precisely what's already been decided as "the commands", not a
  fresh policy.

## Step 2: Write CI (GitHub Actions)

Mirror the real dev commands. For a Python project via `pyproject.toml` and
a `dev` extras group:

```yaml
name: CI

on:
  push:
    branches: [main]
  pull_request:

jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ["3.11"]   # start with ONE version, see Step 4
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: ${{ matrix.python-version }}
          cache: "pip"
      - run: pip install -e ".[dev]"
      - run: <the repo's real test command>
      - run: <the repo's real lint command, made conditional if it
               references a directory that might not exist yet, e.g.
               `$([ -d examples ] && echo examples/)` (see Step 4)>
```

Adapt the install/run lines to the detected stack (npm/pnpm/yarn install +
scripts for Node, etc.). Put it at `.github/workflows/ci.yml`.

### Guards job (`emmanuelwunjc/yw-workflow/.github/actions/guards`)

Ask the owner before adding a new workflow file to a repo, because a new
workflow spends GitHub Actions minutes. Once approved, wire the shared guards
composite action into its own file, `.github/workflows/guards.yml`, so
`claude-md`, `no-ai-attribution`, `no-close-needs-owner`, `loop1-gate` and
`review-gate` run server-side on every PR and again on every review:

```yaml
name: guards

on:
  pull_request:
    types: [opened, synchronize, reopened, edited]
  pull_request_review:
    types: [submitted, edited, dismissed]

permissions:
  contents: read
  pull-requests: read
  issues: read

concurrency:
  group: guards-${{ github.event.pull_request.number }}
  cancel-in-progress: true

jobs:
  guards:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: emmanuelwunjc/yw-workflow/.github/actions/guards@main
```

**Do not add `pull_request_review` to a workflow that skips a required test job
on review events.** GitHub counts a skipped job as a passing check, so a review
can replace a failed test run with a skipped one and open the merge. Keep the
test workflow on `push` and `pull_request` only.

Pin a release tag in place of `@main` when the repo wants immutable check
behavior. Keep `edited` in both `types` lists so an edited PR body or review is
checked again. Add `"guards"` to `required_status_checks.contexts` in Step 5 so
the `guards` check blocks merges on GitHub.

### PR CI speed standard

Every PR workflow you write or edit meets these rules. Multi-minute PR CI is
unacceptable.

1. **Finish in `<= 30s`** of wall-clock time, from the first job start to the
   last required check. Time it on a real run in Step 4.
2. **Run tests in parallel on all available CPU cores**, e.g.
   `pytest -n auto` with `pytest-xdist` in the `dev` extras.
3. **Zero uncached dependency installs on PR runs.** Turn on the setup
   action's cache (`cache: "pip"`, `cache: "npm"`).
4. **Delete dead, duplicate, and retired checks** instead of accumulating
   them. When a deleted job is a required check, remove its name from branch
   protection in the same change.
5. **Flag and fix each test that takes `> 1s`.** Have the runner report the
   slowest 5 on every run, e.g. `pytest --durations=5`.
6. **Path-scope heavy checks without breaking branch protection.** Never put a
   `paths:` or `if:` skip directly on a required status check job. GitHub
   counts a job skipped by `if:` as passing, and a workflow skipped by `paths:`
   leaves its required check pending forever. A tiny path-filter job decides
   what runs, and an always-run aggregator job is the required check:

```yaml
jobs:
  changes:
    runs-on: ubuntu-latest
    outputs:
      code: ${{ steps.diff.outputs.code }}
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - id: diff
        env:
          BASE: ${{ github.event.pull_request.base.sha || github.event.before }}
        run: |
          files="$(git diff --name-only --no-renames "$BASE" HEAD)"
          # List only paths that no test or lint command reads.
          if grep -qvE '^docs/' <<<"$files"; then code=true; else code=false; fi
          echo "code=$code" >> "$GITHUB_OUTPUT"

  test:
    needs: changes
    if: needs.changes.outputs.code == 'true'
    runs-on: ubuntu-latest
    steps:
      - run: <checkout, cached install and tests, as above>

  ci:
    needs: [changes, test]
    if: always()   # must report on every run
    runs-on: ubuntu-latest
    steps:
      - env:
          FILTER: ${{ needs.changes.result }}
          CODE: ${{ needs.changes.outputs.code }}
          TEST: ${{ needs.test.result }}
        run: |
          [ "$FILTER" = success ] || exit 1
          if [ "$CODE" = true ]; then [ "$TEST" = success ]; else [ "$TEST" = skipped ]; fi
```

Require `ci` and `guards` in Step 5. Keep `guards` in its own
`.github/workflows/guards.yml` with no path filter and no `if:`, and keep
branch protection on.

## Step 3: Write pre-commit config

Local, fast feedback. Never treat this as the enforcement mechanism by
itself; it's bypassable with `--no-verify` (which the global hook also
blocks you specifically from using, but a human or another tool isn't
bound by that hook).

```yaml
repos:
  - repo: https://github.com/pre-commit/pre-commit-hooks
    rev: v6.0.0   # verify this is a real tag before using it (see Step 4)
    hooks:
      - id: trailing-whitespace
      - id: end-of-file-fixer
      - id: check-yaml
      - id: check-added-large-files
```

For the repo's own linter, prefer a `repo: local` hook that shells out to
the exact command already documented for the repo, rather than guessing at
a third-party pre-commit mirror repo. Several expected mirrors (e.g. a
`PyCQA/pyflakes` pre-commit hook, `pre-commit/mirrors-pyflakes`) don't
actually exist. Example:

```yaml
  - repo: local
    hooks:
      - id: <linter-name>
        name: <linter-name>
        entry: <the repo's real lint command>
        language: system
        files: ^(src|tests)/
        types: [python]
```

Put it at `.pre-commit-config.yaml`.

## Step 4: Verify before trusting either file. Every one of these bit me once

1. **Confirm every tool CI/pre-commit invokes is actually installed by the
   install step.** A command being documented in the repo's `CLAUDE.md` does
   not mean it's in `pyproject.toml`'s `dev` extras (or `package.json`
   `devDependencies`). Check the manifest directly; add the tool if it's
   missing rather than assuming.
2. **Confirm every directory a command references actually exists in the
   branch CI runs against** (usually `main`, which may lag behind whatever
   feature branch you were just working in). A directory that exists on a
   feature branch but not yet on `main` will hard-fail CI with "No such file
   or directory". Make the reference conditional or drop it until merged.
3. **Confirm any pinned tool version (a pre-commit `rev:`, an action
   version) actually exists**. Run `curl -s https://api.github.com/repos/<org>/<repo>/tags`
   or `.../releases/latest`, don't guess a version number from memory.
4. **Run it for real before enabling branch protection.** Push a branch,
   open a PR, and
   watch the actual CI run (`gh run watch <id> --exit-status`) rather than
   trusting the YAML looks right. A version-skew failure (CI's fresh
   `pip install` grabbing a newer major version of a core dependency than
   what's pinned/installed locally, e.g. pandas 2.x locally vs pandas 3.x in
   CI) is a realistic first-run failure, not a hypothetical. When it
   happens, that's a genuine finding worth logging to the repo's own issue
   tracker, not something to silently patch inside an unrelated infra PR.
   Narrow the CI matrix to what's known-good and log the incompatibility as
   a follow-up instead.
5. Only after CI is actually green on a real run, add the PR template
   (`.github/pull_request_template.md`, a short checklist of what CI already
   checks. Don't reference tooling that isn't tracked/public if the repo
   deliberately keeps some directories private, e.g. via `.gitignore`).
   Give it a `## Handoff notes` section too, the one `/yw-workflow:handoff`
   carries, so each branch's notes reach the handoff pass without the branch
   editing `docs/HANDOFF.md`.

## Step 5: Branch protection

`gh api` is picky about types. Booleans passed via `-f` get sent as the
string `"true"` and rejected. Use a JSON payload file with `--input`
instead of `-f`/`-F` flags:

```bash
cat > /tmp/branch-protection.json <<'JSON'
{
  "required_status_checks": { "strict": true, "contexts": ["<exact CI job name from the run you just watched>"] },
  "enforce_admins": false,
  "required_pull_request_reviews": null,
  "restrictions": null,
  "allow_force_pushes": false,
  "allow_deletions": false
}
JSON
gh api repos/<owner>/<repo>/branches/main/protection -X PUT \
  -H "Accept: application/vnd.github+json" --input /tmp/branch-protection.json
```

The `contexts` value must exactly match the job name GitHub shows in the
Checks tab (e.g. `test (3.11)` for a matrixed job named `test`), not the
workflow name.

Note what `"enforce_admins": false` leaves open: it lets a repository admin
push past required checks (with the remote printing "Bypassed rule
violations" even though the API shows branch protection as configured). Set
`"enforce_admins": true` when you want the gate to bind admins too. Keep
`false` only as a deliberate, visible exception.

End this step with a probe push to the protected branch. **A person runs it,
in a normal terminal.** The git guard refuses an agent's push to `main`, so an
agent gives these commands to the person and waits for the result. Use your real
git identity, because a throwaway address once resolved to a stranger's GitHub
account and credited them with the commit.

```bash
PRE_PROBE=$(git rev-parse origin/main)
git switch -c chore/probe-branch-protection-rules origin/main
git commit --allow-empty -m "chore: probe branch protection"
git push origin HEAD:main
```

Confirm the remote refuses the push. When refused, clean up the local
throwaway branch and commit:

```bash
git switch - && git branch -D chore/probe-branch-protection-rules
```

If the push is unexpectedly accepted, fix the protection payload first (for
example, set `"enforce_admins": true` and re-apply it), delete the accepted
probe commit from `main` (temporarily setting `"allow_force_pushes": true`
if GitHub blocks the reset, then restoring `false`), and remove the local
probe branch:

```bash
git push --force-with-lease origin "$PRE_PROBE:main"
git switch - && git branch -D chore/probe-branch-protection-rules
```

If rewriting `main` is off the table for a non-empty probe commit, run
`git revert --no-edit <probe-sha>` on a new branch and merge it through a PR.

## Step 6: Sync issue labels

Run `tools/label_sync.py` from the yw-workflow plugin to bootstrap the standard four-axis label taxonomy (`P0`..`P3`, `type:*`, `needs-owner`, `tracker`, `blocked`, plus repo `area:<name>` labels) and prune retired GitHub defaults (`accessibility`, `good first issue`, `help wanted`, `lane`):

```bash
python3 tools/label_sync.py --repo <owner/repo> --areas <csv> --prune-retired
python3 tools/label_sync.py --repo <owner/repo> --areas <csv> --prune-retired --apply
```

Add `--retire-legacy` once existing `bug`, `enhancement`, `documentation`, and `housekeeping` issues are migrated to `type:*`, and run `--audit --strict` to verify open issues each carry one Priority, one Type, and one Area.

### Project board sync

When the repo's issues are on an organization project board, ask the owner whether to install the sync workflow. It updates the board's Status column when an issue or a pull request changes. Copy `references/project-sync.yml` and follow `references/project-sync.md` for the config file, the token and the limits.

## Step 7: Scope discipline

If the repo already has an open, unrelated PR in flight, put this hygiene
work on its own short-lived branch off `main` rather than bundling it into
whatever feature branch happens to be checked out. It's a distinct,
single-purpose concern, one self-contained change per PR, and it needs to
land on `main` before branch protection can reference a check that's ever
actually run there.

## Deploy checklist

When a repo ships a deployed service (container image, cloud function, or server binary), pair a shipped-layout CI test with a deploy-script live smoke test:

- **Shipped-layout CI test.** Add a CI test that runs the service entry point in the same file layout and working directory as the shipped image (for example, inside the built container or an isolated layout outside the repo root). Tests that run only from a repo checkout miss repo-relative paths that break once packaged.
- **Live smoke test.** End every deploy script with a live smoke test of the running service that fails loudly (exits nonzero) and prints the rollback command.
- **Done report.** Report the deploy as done only after the live smoke test answers one real request, as `/yw-workflow:pm` requires.

## Hands off to

- The repo is hardened: `/yw-workflow:ship-loop` is what merges through the gate you just
  built.
- `git-safety-guard.sh` protects one laptop only. A cloud routine never touches
  it, so the review gate belongs in CI as a required status check. That is why
  this skill exists rather than trusting the hook.
- Adding a git wrapper (`wt`, lazygit, a Makefile target) means adding its
  command names to the hook in the same commit. See `docs/DECISIONS.md` in this plugin.
- The team needs to know why the gate exists before they resent it:
  `/yw-workflow:eli5` makes the case in one page.
- Release tags follow the `x.y.zz` versioning standard (`tools/release_version.py`): see `references/versioning.md`.
