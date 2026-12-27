# Project Board Sync Workflow

`project-sync.yml`, next to this file, is a GitHub Actions template. It runs `tools/project_sync.py` when an issue or a pull request changes, so the Status column of an organization project board stays correct.

It works for boards that belong to an organization. `project_sync.py` does not read boards that belong to a user account.

## Install

1. **Ask the owner.** A new workflow spends GitHub Actions minutes. The commented `schedule` block needs its own yes.
2. **Add the config file** `.github/project-sync.json` on the default branch:

   ```json
   {
     "org": "<organization login>",
     "project_number": 1,
     "repo": "<owner>/<name>"
   }
   ```

   Always set `"repo"`. Without it, each `--issue` run stops with exit code `2`. Write it with the same upper and lower case letters as GitHub shows, because the tool compares the exact text.
3. **Add the secret** `PROJECTS_SYNC_TOKEN` (see the next section).
4. **Copy the template** to `.github/workflows/project-sync.yml`.
5. **Merge, then start one full sync** from the Actions tab (`Run workflow`). Read the log, and compare the board with the open issues.

## The token

The workflow's own `GITHUB_TOKEN` [cannot access Projects](https://docs.github.com/en/issues/planning-and-tracking-with-projects/automating-your-project/automating-projects-using-actions). Make a fine-grained personal access token with these rights:

| Setting | Value |
|---|---|
| Resource owner | The organization that owns the board. It must own the repo too, because a fine-grained token has one resource owner |
| Repository access | Only the repo that runs the workflow |
| Organization permission | `Projects`: read and write |
| Repository permissions | `Issues`: read. `Pull requests`: read. Private repo: also `Contents`: read |

**Why `Contents` for a private repo.** The board query reads `linkedBranches` for each issue, and a linked branch points at a git ref. The GitHub documentation does not say which right this field needs, and no test with a private repo was done. If the right is missing and GitHub returns an error, the tool stops, because it accepts no GraphQL error. Grant the read right to prevent this.

Store the token as a repository or organization Actions secret. Do not store a GitHub App installation token: it [ends after 1 hour](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app). Put the end date of the personal token in a calendar, because each sync fails after that date.

## What each event does

| Event | Sync |
|---|---|
| `issues` | That issue |
| `pull_request`, `pull_request_review` | Each issue of this repo that the pull request closes. With none, the run ends with no sync |
| `workflow_dispatch`, `schedule` | The full board |

- **Forks and Dependabot.** Their pull requests [get no secret](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows), so the job skips. Never change the trigger to `pull_request_target` to get around this.
- **Review events are redundant today.** `compute_status` in `tools/project_sync.py` does not read review states, so a review alone never changes a Status. The `pull_request_review` trigger is harmless. Remove that trigger to save minutes, or keep it for a later version that reads reviews.
- **Waiting runs.** One sync runs at a time, and [up to 100 wait](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency). GitHub cancels more than that.

## What the events miss

A full sync repairs each of these. Start one by hand, or turn on the schedule after the owner agrees.

- A new linked branch on an issue.
- A blocker that was added, removed or closed.
- An issue that a pull request no longer closes after an edit of its text.
- A pull request from a fork or from Dependabot.
- A new issue that was not on the board yet when its run started. The tool never adds an issue to the board. The board's own auto-add workflow does that.

## Raise the pinned commit

The template checks out `emmanuelwunjc/yw-workflow` at a full commit SHA, so a change there cannot reach your token before you read it. Release tag `v1.4.0` does not hold `project_sync.py`. To raise the pin:

1. Get the newest commit: `git ls-remote https://github.com/emmanuelwunjc/yw-workflow refs/heads/main`
2. Read what changed in `tools/project_sync.py` and `tools/project_sync_intake.py` since the old commit.
3. Replace the SHA in the `ref:` line, merge, and start one full sync.
