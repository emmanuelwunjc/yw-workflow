# The Orca workflow

Orca runs Claude Code and Antigravity (`agy`) sessions as workers (routed through `tools/yw_models.py`), and an Orca bot coordinates them. This folder holds the autonomous Orca orchestration layer of the standalone `yw-workflow` platform. Skill `pm` (in `skills/pm/`) runs one batch of tickets through Orca workers. Skill `orca-bot` (in `skills/orca-bot/`) holds the rules every bot follows. Skill `space-cleanup` (in `skills/space-cleanup/`) keeps terminals, processes and old worktrees down on a whole machine. Skill `orca-loop` (`orca/loop/`) lets a bot run a repo's autonomous work loop, patrol precheck, and workspace cleanup without prompting.

## Quickstart

Run an idle-skipping patrol precheck for a scheduled automation:

```bash
# Full Dev Loop mode (reads projects.json, gh, and Orca state; exits 1 when healthy)
bash orca/loop/patrol_precheck.sh --project <project> --bot <bot-name> --bot-home <bot-home>

# Core Bot Kit mode (Orca items and terminals only; zero gh calls)
bash orca/loop/patrol_precheck.sh --no-github --bot <bot-name>
```

Inspect or clean up finished worker terminals and workspaces (dry run unless `--apply`):

```bash
export BOT_HOME=~/.orca/bots/<bot>

# Standalone mode for plain folders or local-only repos without projects.json
bash orca/loop/cleanup.sh --standalone
bash orca/loop/cleanup.sh --standalone --root <dir> --apply

# Project mode across every configured repository
bash orca/loop/cleanup.sh --all-projects
bash orca/loop/cleanup.sh --all-projects --apply --remove
```

## loop: the work loop of a bot

Skill `orca-loop` (`skills/orca-loop` links to `orca/loop`). Start at
[`loop/SKILL.md`](loop/SKILL.md). Each script takes `--project <name>`, a key
of the bot's projects file, and needs `BOT_HOME`. The file is `PROJECTS_JSON`,
else `$BOT_HOME/projects.json`. Run every test with `bash orca/loop/selftest.sh`.

Projects:

- [`loop/projects.json`](loop/projects.json): an invented sample of the projects file, one entry per repo (repo, workspace root, labels, caps, rules). No script reads it.
- [`loop/projects.py`](loop/projects.py): reads it for the Python scripts, and exposes `show` and `set` cap tuning via [`loop/caps.py`](loop/caps.py) and [`loop/cap_presets.json`](loop/cap_presets.json) (wrapped by `tools/yw-caps`).
- [`loop/taxonomy.py`](loop/taxonomy.py): shared 4-axis label priority ordering and patrol-skip helpers.
- [`loop/project.sh`](loop/project.sh): reads it for the shell scripts, and takes `--project` and `--all-projects`.

Free work check:

- [`loop/free_tickets.py`](loop/free_tickets.py) and [`loop/free_tickets.sh`](loop/free_tickets.sh): every free ticket, best first, and the busy files. [`loop/clash_trial.py`](loop/clash_trial.py): the merge trial that can clear a busy file for a ticket. A file held only by PRs whose latest trusted review verdict is `PASS` (read by [`../tools/review_rounds.py`](../tools/review_rounds.py)) blocks no ticket.
- [`loop/slots.py`](loop/slots.py): how many workers the sweep may start now.
- [`loop/slot.sh`](loop/slot.sh): the re-count right before one start.
- [`loop/precheck.sh`](loop/precheck.sh): passes when a free ticket and a slot exist.
- [`loop/patrol_precheck.sh`](loop/patrol_precheck.sh), [`loop/patrol_check.py`](loop/patrol_check.py), [`loop/patrol_gh.py`](loop/patrol_gh.py), [`loop/patrol_needs_you.py`](loop/patrol_needs_you.py), [`loop/patrol_quota.py`](loop/patrol_quota.py): read-only patrol precheck for scheduled automations (Dev Loop and `--no-github` Core Bot Kit modes); exits `1` on `HEALTHY`, `0` on anomalies (`QUOTA_LIMIT`, `DEAD_WORKER`, `PR_*`, `REVIEWER_STALLED`, `STALE_WAIT`, `STALE_NEEDS_YOU`, `IDLE_QUEUE`) or `PRECHECK ERROR`.
- [`loop/quota_watchdog_precheck.sh`](loop/quota_watchdog_precheck.sh), [`loop/quota_watchdog.py`](loop/quota_watchdog.py), [`loop/quota_watchdog_failover.py`](loop/quota_watchdog_failover.py): pinned Antigravity Gemini Quota watchdog precheck (exits `1` when healthy; `0` on stopped terminal worktrees, exhausted Claude bot chats active within `CHAT_RECENCY_MINS` default 60 minutes, or errors) and failover helper (runs `yw-models failover all` or `--quota third-party` on third-party-only hits, runs `failover.py` for stopped workers and reviewers, and deduplicates `Needs you` alerts via `$BOT_HOME/logs/quota-watchdog-state.json`).

Sweep:

- [`loop/atomic-mkdir.sh`](loop/atomic-mkdir.sh): atomic lock directory creation via Python `os.mkdir`.
- [`loop/start_lock.sh`](loop/start_lock.sh): takes a start lock for `start.sh`, and removes an old one only when it is a direct child of the locks folder.
- [`loop/branch_name.py`](loop/branch_name.py): derives a conforming `<type>/<ticket>-<slug>` branch name from an issue's type label and title using `hooks/branch_names.json`. `--take` links that branch to a free ticket, which marks it taken. An old `ticket-<n>` branch also reads as taken.
- [`loop/start-guard.sh`](loop/start-guard.sh): one sweep at a time starts workers.
- [`loop/live_clash.py`](loop/live_clash.py): mandatory pre-start live-terminal clash check across local and paired Orca hosts (`--limit 100000`, `truncated == false`, `hostScope.omittedHostSelectors`, `--ticket`, `--pr`, `--lock-key`); exits `0` clean, `10` live clash, `11` verification failure.
- [`loop/start.sh`](loop/start.sh): starts one worker or reviewer, behind a lock per ticket or PR, the limit on agents in work (exit 12) and the wait queue (exit 13, both in skill space-cleanup), takes `--over <n>` to start a ticket over a PR that passed review (e.g. `--over 60`), routes writing `antigravity` workers through `agy/no_gh_launch.py` with no GitHub login (exiting `16` on `--on`), logs trial or failover starts to `$BOT_HOME/logs/builder-ab.log` (e.g. `~/.orca/bots/yw-workflow/logs/builder-ab.log`), and escalates workers (logging to `$BOT_HOME/logs/escalation.log`) when `--pr <n>` or a ticket's `Parent PR: #<n>` has 4 or more non-PASS review rounds. Trial arms alternate strictly by start order regardless of ticket kind, so compare ticket kinds from the log afterwards. For a new ticket start, `start.sh` links a branch on GitHub. On failure, `fail()` removes the new workspace with `--force`. It deletes a branch only when `start.sh` linked it.
- [`loop/brief_check.sh`](loop/brief_check.sh): checks that the worker's brief left its input box and retries Enter up to `SUBMIT_TRIES` times.
- [`loop/failover.py`](loop/failover.py): moves a workspace whose agent terminal stopped at a usage limit to the failover agent from `tools/yw_models.py` in place, preserving git state and task context.
- [`loop/task_title.py`](loop/task_title.py), [`loop/task_titles.json`](loop/task_titles.json): the department word at the start of a task title. The start scripts write it, and the patrol and slot scripts read it.
- [`loop/close_done.py`](loop/close_done.py): closes the terminal of a finished worker, soon after its `worker_done`.
- [`loop/start-grill.sh`](loop/start-grill.sh): opens a grill on a ticket as a CLI terminal using the active preset from `tools/yw_models.py`, one per ticket, only when `--owner-approved` is passed after explicit owner go-ahead.
- [`loop/stall.sh`](loop/stall.sh): alarms when two sweeps in a row had free work and started nothing.
- [`loop/pr_wait.sh`](loop/pr_wait.sh): one line per open PR that waits on nobody.

Worker and reviewer specs:

- [`loop/worker-rules.txt`](loop/worker-rules.txt): the standing rules for every worker.
- [`loop/worker-rules-no-gh.txt`](loop/worker-rules-no-gh.txt): the standing rules for no-GitHub-login writing `antigravity` workers.
- [`loop/review-spec.sh`](loop/review-spec.sh): writes the reviewer spec for a PR, from [`loop/reviewer-adversarial.txt`](loop/reviewer-adversarial.txt). One adversarial reviewer per round (owner decision 2026-11-25).
- [`loop/merge.sh`](loop/merge.sh): merges a PR after an independent pass. With `review_check` on, it merges only on a Reviewer bot PASS that `tools/review_verdict.py` finds for the change at the head. With it off, a head that moved after the merge started needs the same change or that PASS. With `post_merge_agy_sync` on, after `sync_clone` advances a clean `git_dir` past the merge commit, it runs `agy/sync.py` (`--apply` and `--check` for `global` and `bots`), exiting `10` (`AGY_SYNC_FAILED`) if the clone is not at the merged commit or sync fails (logged in `--bg` mode as `FINAL: merged #<pr>, AGY_SYNC_FAILED (exit 10)`).

Cleanup:

- [`loop/cleanup.sh`](loop/cleanup.sh): closes the terminals of finished workspaces, and with `--remove` removes held ones. Helpers: [`loop/cleanup_collect.sh`](loop/cleanup_collect.sh), [`loop/cleanup_decide.sh`](loop/cleanup_decide.sh), [`loop/cleanup_apply.sh`](loop/cleanup_apply.sh).
- [`loop/load.sh`](loop/load.sh): counts live terminals, to start a cleanup.
- [`loop/status-sync.sh`](loop/status-sync.sh): sets each workspace's sidebar status.
- [`loop/run-lock.sh`](loop/run-lock.sh): one run at a time of `cleanup.sh`, `status-sync.sh` and `pr_wait.sh` per project, and a time limit on each `gh` and `orca` call.

Tests:

- [`loop/selftest.sh`](loop/selftest.sh): runs every test below.
- [`loop/tests/cleanup_test_lib.sh`](loop/tests/cleanup_test_lib.sh), [`loop/tests/cleanup_project_fixtures.sh`](loop/tests/cleanup_project_fixtures.sh), [`loop/tests/test-caps.sh`](loop/tests/test-caps.sh), [`loop/tests/test-cleanup.sh`](loop/tests/test-cleanup.sh), [`loop/tests/test-cleanup-standalone.sh`](loop/tests/test-cleanup-standalone.sh), [`loop/tests/test-cleanup-edges.sh`](loop/tests/test-cleanup-edges.sh), [`loop/tests/test-close.sh`](loop/tests/test-close.sh), [`loop/tests/test-failover.sh`](loop/tests/test-failover.sh), [`loop/tests/test-free.sh`](loop/tests/test-free.sh), [`loop/tests/free_test_lib.sh`](loop/tests/free_test_lib.sh), [`loop/tests/free_cases_core.sh`](loop/tests/free_cases_core.sh), [`loop/tests/free_cases_liveness.sh`](loop/tests/free_cases_liveness.sh), [`loop/tests/free_cases_slots.sh`](loop/tests/free_cases_slots.sh), [`loop/tests/free_cases_trial.sh`](loop/tests/free_cases_trial.sh), [`loop/tests/free_cases_passholder.sh`](loop/tests/free_cases_passholder.sh), [`loop/tests/parallel_lib.sh`](loop/tests/parallel_lib.sh), [`loop/tests/test-live-clash.sh`](loop/tests/test-live-clash.sh), [`loop/tests/test-live-clash-start.sh`](loop/tests/test-live-clash-start.sh), [`loop/tests/fork_script.py`](loop/tests/fork_script.py), [`loop/tests/test-merge.sh`](loop/tests/test-merge.sh), [`loop/tests/test-merge-agy-sync.sh`](loop/tests/test-merge-agy-sync.sh), [`loop/tests/test-model.sh`](loop/tests/test-model.sh), [`loop/tests/patrol_test_lib.sh`](loop/tests/patrol_test_lib.sh), [`loop/tests/test-patrol.sh`](loop/tests/test-patrol.sh), [`loop/tests/test-patrol-core.sh`](loop/tests/test-patrol-core.sh), [`loop/tests/test-patrol-needs-you.sh`](loop/tests/test-patrol-needs-you.sh), [`loop/tests/test-patrol-quota.sh`](loop/tests/test-patrol-quota.sh), [`loop/tests/test-pr-wait.sh`](loop/tests/test-pr-wait.sh), [`loop/tests/test-projects.sh`](loop/tests/test-projects.sh), [`loop/tests/test-quota-watchdog.sh`](loop/tests/test-quota-watchdog.sh), [`loop/tests/quota_watchdog_cases.py`](loop/tests/quota_watchdog_cases.py), [`loop/tests/quota_watchdog_alert_cases.py`](loop/tests/quota_watchdog_alert_cases.py), [`loop/tests/quota_watchdog_harness.py`](loop/tests/quota_watchdog_harness.py), [`loop/tests/test-review-spec.sh`](loop/tests/test-review-spec.sh), [`loop/tests/test-run-lock.sh`](loop/tests/test-run-lock.sh), [`loop/tests/test-stall.sh`](loop/tests/test-stall.sh), [`loop/tests/test-start-guard.sh`](loop/tests/test-start-guard.sh), [`loop/tests/test-start-loop1.sh`](loop/tests/test-start-loop1.sh), [`loop/tests/start_test_lib.sh`](loop/tests/start_test_lib.sh), [`loop/tests/test-start-locks.sh`](loop/tests/test-start-locks.sh), [`loop/tests/test-start-submit.sh`](loop/tests/test-start-submit.sh), [`loop/tests/test-start-models.sh`](loop/tests/test-start-models.sh), [`loop/tests/test-start-errors-branch.sh`](loop/tests/test-start-errors-branch.sh), [`loop/tests/test-start-escalation.sh`](loop/tests/test-start-escalation.sh), [`loop/tests/test-start-remote.sh`](loop/tests/test-start-remote.sh), [`loop/tests/test-start-silent.sh`](loop/tests/test-start-silent.sh), [`loop/tests/test-start-grill.sh`](loop/tests/test-start-grill.sh), [`loop/tests/test-start-limit.sh`](loop/tests/test-start-limit.sh), [`loop/tests/test-start-no-gh.sh`](loop/tests/test-start-no-gh.sh), [`loop/tests/test-start-probe.sh`](loop/tests/test-start-probe.sh), [`loop/tests/test-status.sh`](loop/tests/test-status.sh), [`loop/tests/test-task-title.sh`](loop/tests/test-task-title.sh), [`loop/tests/test-text-utf8.sh`](loop/tests/test-text-utf8.sh), [`loop/tests/test-ticket-branch.sh`](loop/tests/test-ticket-branch.sh): the tests of the scripts, on fake projects, with no network. `test-model.sh` fails when a loop script hardcodes a model or skips `tools/yw_models.py`.
