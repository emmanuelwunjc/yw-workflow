# Issue tracker: GitHub

Issues and specs for this repo live as GitHub issues. Use the `gh` CLI for all operations.

To read a ticket: `gh issue view <n>`.

## Ticket format

Write every ticket in the format of step 1 of the yw-workflow plugin's ship-loop skill (`/yw-workflow:ship-loop`). It has five parts, each a heading: ELI5, Problem, Reproduction, Acceptance criteria, Verification. ELI5 is always first: two or three plain sentences a five-year-old could follow, saying what the ticket is and why it matters. A ticket from `to-tickets` puts `## ELI5` above its own sections.

The plugin keeps the same five headings in its own issue template, `.github/ISSUE_TEMPLATE/ticket.md` in the yw-workflow repo. The plugin's check, `tools/check-repo.py` in that repo, fails when the template and step 1 differ. Other repos hold no copy of the template, so put the five headings in the body yourself. `gh issue create --body` applies no template in any repo. Run each command in the ticket in the terminal where the work will run, and paste its output.

## Conventions

- **Create an issue**: `gh issue create --title "..." --body "..."`. Use a heredoc for multi-line bodies. The body starts with `## ELI5`.
- **Open a PR**: the body starts with `## ELI5`, then the sections of the PR template (`.github/pull_request_template.md` in the yw-workflow repo).
- **Read an issue**: `gh issue view <number> --comments`, filtering comments by `jq` and also fetching labels.
- **List issues**: `gh issue list --state open --limit 100 --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'` with appropriate `--label` and `--state` filters.
- **Make an issue a sub-issue of a parent**: `gh issue create --parent <parent> ...`, or `gh issue edit <parent> --add-sub-issue <child>` afterwards (`gh` 2.94+). Older `gh`: `gh api --method POST repos/<owner>/<repo>/issues/<parent>/sub_issues -F sub_issue_id=<child-db-id>` (database id, as in **Blocking** below). Without sub-issues, put `Part of #<parent>` at the top of the child body.
- **Comment on an issue**: `gh issue comment <number> --body "..."`
- **Apply / remove labels**: `gh issue edit <number> --add-label "..."` / `--remove-label "..."`
- **Close**: `gh issue close <number> --comment "..."`

Infer the repo from `git remote -v`; `gh` does this automatically when run inside a clone.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

When set to `yes`, PRs run through the same labels and states as issues, using the `gh pr` equivalents:

- **Read a PR**: `gh pr view <number> --comments` and `gh pr diff <number>` for the diff.
- **List external PRs for triage**: `gh api --paginate 'repos/{owner}/{repo}/pulls?state=open' --jq '.[] | select(.author_association | IN("OWNER","MEMBER","COLLABORATOR") | not) | {number, title, author: .user.login, author_association, labels: [.labels[].name]}'`.
- **Comment / label / close**: `gh pr comment`, `gh pr edit --add-label`/`--remove-label`, `gh pr close`.

GitHub shares one number space across issues and PRs, so a bare `#42` may be either: resolve with `gh pr view 42` and fall back to `gh issue view 42`.

## When a skill says "publish to the issue tracker"

Create a GitHub issue.

## When a skill says "fetch the relevant ticket"

Run `gh issue view <number> --comments`.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single issue with **child** issues as tickets.

- **Map**: a single issue labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body. `gh issue create --label wayfinder:map`.
- **Child ticket**: an issue linked to the map as a GitHub sub-issue (see **Make an issue a sub-issue of a parent**). Where sub-issues aren't enabled, add the child to a task list in the map body and put `Part of #<map>` at the top of the child body. Labels: `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`). Once claimed, the ticket is assigned to the driving dev.
- **Blocking**: GitHub's **native issue dependencies**, the canonical, UI-visible representation. Add an edge with `gh api --method POST repos/<owner>/<repo>/issues/<child>/dependencies/blocked_by -F issue_id=<blocker-db-id>`, where `<blocker-db-id>` is the blocker's numeric **database id** (`gh api repos/<owner>/<repo>/issues/<n> --jq .id`, _not_ the `#number` or `node_id`). GitHub reports `issue_dependencies_summary.blocked_by` (open blockers only, the live gate). Where dependencies aren't available, fall back to a `Blocked by: #<n>, #<n>` line at the top of the child body. A ticket is unblocked when every blocker is closed.
- **Frontier query**: list the map's open children (`gh issue list --state open`, scoped to the map's sub-issues / task list), drop any with an open blocker (`issue_dependencies_summary.blocked_by > 0`, or an open issue in the `Blocked by` line) or an assignee; first in map order wins.
- **Claim**: `gh issue edit <n> --add-assignee @me`, the session's first write.
- **Resolve**: `gh issue comment <n> --body "<answer>"`, then `gh issue close <n>`, then append a context pointer (gist + link) to the map's Decisions-so-far.

## Label taxonomy (4-axis)

Use one shared four-axis label system across repositories (canonical data in `tools/label_taxonomy.json`). Every open ticket carries one Priority, one Type, one Area (when areas are defined), and any active status guardrails.

| Axis | Labels | Purpose |
|---|---|---|
| Priority (single) | `P0`, `P1`, `P2`, `P3` | `P0`: blocking incident or regression, handle immediately. `P1`: high-leverage priority work for this week. `P2`: normal priority backlog work. `P3`: low-priority, nits, or deferred (skipped by automatic patrol). |
| Type (single) | `type:bug`, `type:feature`, `type:nit`, `type:docs`, `type:planning` | `type:bug`: defect or broken check. `type:feature`: new capability or behavior change. `type:nit`: review nit, small cleanup, or test hardening. `type:docs`: docs or skill wording. `type:planning`: design or research (skipped by automatic patrol). |
| Area (single) | `area:<name>` | Repo-specific component or domain area (`1D76DB`). |
| Status guardrails | `needs-owner`, `tracker`, `blocked` | `needs-owner`: waits on owner yes or choice. `tracker`: parent tracking issue. `blocked`: waits on an external dependency or prerequisite. |

**P3 and trackers** (owner rule 2026-12-08, every repo). A tracker never holds P3 work. No P3 issue is a sub-issue of a tracker, a layer under a tracker, or a row in a tracker body, at any depth. P3 issues stay open with their `P3` label and no tracker parent. This also holds for an issue that gets `P3` after it joined a tree. The goal-tracker sync enforces it (`skills/goal-tracker/tracker_p3.py`):

```bash
GITHUB_REPOSITORY=<owner/repo> python3 skills/goal-tracker/tracker_sync.py --p3 --tracker <n>          # dry run
GITHUB_REPOSITORY=<owner/repo> python3 skills/goal-tracker/tracker_sync.py --p3 --tracker <n> --apply  # unlink, then read back
```

Retired GitHub defaults: `accessibility`, `good first issue`, `help wanted`, `lane`. Legacy type labels (`bug`, `enhancement`, `documentation`, `housekeeping`) are retired once migrated to `type:*` (`type:nit` splits deferred review nits out of legacy `housekeeping`).

Patrol and sweep order:

- Pick free tickets in `P0 > P1 > P2` order, then unprioritized tickets, then ticket number ascending.
- Skip `P3`, `type:planning`, `blocked`, `needs-owner`, `tracker`, `on-hold`, and `deferred` automatically.

Sync and audit labels with `tools/label_sync.py`:

```bash
python3 tools/label_sync.py --repo <owner/repo> --areas <csv> --prune-retired
python3 tools/label_sync.py --repo <owner/repo> --areas <csv> --prune-retired --apply
python3 tools/label_sync.py --repo <owner/repo> --audit --strict
```

Default mode is `--dry-run`. Pass `--project <name>` to read `repo` and optional `labels.areas` from `projects.json`, `--areas-file <json>` to read areas from JSON, and `--retire-legacy` to remove legacy type labels after migration.
