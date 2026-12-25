---
name: orca-loop
description: The Orca work loop for any repo listed in projects.json. A free work check lists the tickets a bot may start, a sweep starts one worker per free ticket inside the worker and PR caps, an open PR check finds PRs that wait on nobody, a stall alarm fires when free work starts nothing, and a cleanup closes the terminals of finished workspaces. Use when an Orca bot runs a check-in, a sweep, a cleanup, or starts a worker or reviewer for a project, or when the owner asks to "add a project to the loop".
---

# orca-loop

**In one line:** Lets an Orca bot run the work loop for any repo in `projects.json`: free work check, sweep, open PR check, cleanup. It lives in `orca/`, mapped in `orca/README.md`.

`<loop>` below is the folder that holds this file. Every script takes `--project <name>`, a key of `projects.json`. With one project in the file the flag is optional. With two or more, a script without it stops and names them. `cleanup.sh`, `status-sync.sh` and `load.sh` also take `--all-projects`.

Every script needs `BOT_HOME`, the bot's home folder (e.g. `~/.orca/bots/twenty`). Start locks and run locks live in `$BOT_HOME/locks`. The cleanup ledger, `starts.log`, `builder-ab.log` (e.g. `~/.orca/bots/yw-workflow/logs/builder-ab.log`, recording one UTC line per trial or failover start), and `escalation.log` (recording one UTC line per 4-round escalation or failover win) live in `$BOT_HOME/logs` (move them with `CLEANUP_LEDGER`, `STARTS_LOG`, `BUILDER_AB_LOG`, and `ESCALATION_LOG`). The projects file is `PROJECTS_JSON`, else `$BOT_HOME/projects.json` when it exists. With neither, a script that reads it exits 2: use no default cap then. `cleanup.sh` with no `--project` runs standalone. `<loop>/projects.json` is an invented sample that shows the keys, and no script reads it.

GitHub holds the state. A ticket waits only on a "blocked by" link or a label. Text such as "after #n" in an issue body holds nothing. Never write state into prose: no claim comments, no lists of who works on what.

## The files

| File | What it does |
|---|---|
| `projects.json`, `projects.py`, `caps.py`, `cap_presets.json`, `project.sh`, `taxonomy.py` | One entry per project (repo, Orca repo id, workspace root, git dir, labels, worker cap, PR cap, optional `pr_idle_hours` defaulting to `3`, shared files, review and worker rules), cap-tuning presets and safe ceilings (`show`/`set`), plus shared four-axis priority ranking (`P0 > P1 > P2`) and automatic patrol skips. No script names a repo. |
| `free_tickets.py`, `free_tickets.sh` | Prints every free ticket, best first, emits `PLAN-WAIT:` for `needs-plan-review` holds, and lists the files busy in open PRs and branches. A file held only by PRs that passed review also gets a `PASSED:` line. It does not cut the list at the worker cap. |
| `clash_trial.py` | Merge trial of a free ticket against open PRs, from the names on the ticket's `Files:` line. Prints `CLASH:`, `TRIAL-CLEAN:` and `UNKNOWN:` lines through `free_tickets.py`. With no trial, the file rule stays. |
| `slots.py`, `slot.sh`, `precheck.sh` | `SLOTS` = worker cap less held tickets less live workers. `slot.sh` re-counts right before a start. `precheck.sh` passes when there is a free ticket and a slot. |
| `patrol_check.py`, `patrol_gh.py`, `patrol_quota.py`, `patrol_precheck.sh` | Read-only patrol precheck for `--precheck` automations. Prints `HEALTHY` and exits `1` when idle, or prints anomaly lines (`QUOTA_LIMIT`, `DEAD_WORKER`, `PR_*`, `REVIEWER_STALLED`, `STALE_WAIT`, `IDLE_QUEUE`) or `PRECHECK ERROR:` and exits `0`. |
| `quota_watchdog.py`, `quota_watchdog_precheck.sh`, `quota_watchdog_failover.py` | Pinned Gemini `Quota watchdog` precheck (exits `1` on `HEALTHY`, `0` on stopped terminals, exhausted Claude bot chats active within `CHAT_RECENCY_MINS` default 60 minutes, or errors) and failover action helper (runs `yw-models failover all` for Anthropic hits or `--quota third-party` on third-party-only hits, recovers stopped workers and reviewers with `failover.py`, and emits one deduped `Needs you` alert via `$BOT_HOME/logs/quota-watchdog-state.json`). |
| `live_clash.py` | Mandatory live-terminal pre-start clash check across local and paired Orca servers (`--limit 100000`, `truncated == false`, `hostScope.omittedHostSelectors`, `--ticket`, `--pr`, `--lock-key`). Exits `0` clean, `10` live clash, `11` verification failure. `--allow-unreachable-remote` passes a paired server that does not answer, with a `WARNING` line. `--require-env <name>` then exits `14` when that server was not read and the rest is clean. Called by `start.sh` and `start_worker.py`. |
| `start-guard.sh`, `branch_name.py`, `start.sh`, `failover.py`, `stall.sh`, `pr_wait.sh`, `start-grill.sh`, `retired_rules.sh` | The sweep: one sweep at a time, ticket branch names from `hooks/branch_names.json` and the hold that marks a ticket taken, a start lock per ticket, in-place failover to the next preset agent on `QUOTA_LIMIT`, the stall alarm, the open PR check, the retired-rule check, and opening an owner-approved grill terminal (`--owner-approved` only). |
| `task_title.py`, `task_titles.json` | The department word at the start of a task title (**Plain titles** in skill `orca-bot`): `start.sh` and `failover.py` write it, and `slots.py`, `patrol_check.py`, `patrol_gh.py`, `patrol_quota.py` and `failover.py` read the reviewer word. |
| `close_done.py` | Closes the terminal of a finished worker, soon after its `worker_done`. Orca keeps a terminal that `worker-start --terminal` got, so `start.sh` records the dispatch and watches it. |
| `review-spec.sh`, `reviewer-*.txt`, `worker-rules.txt`, `merge.sh` | Worker and reviewer specs, and the merge after a pass. |
| `cleanup.sh`, `load.sh`, `status-sync.sh` | Close finished workspaces (dry run unless `--apply`), the load check that starts a cleanup, and the sidebar status. |
| `run-lock.sh` | Sourced by `cleanup.sh`, `status-sync.sh`, `pr_wait.sh` and `retired_rules.sh`: one run per script and project at a time, and a time limit on each `gh` and `orca` call (`LOOP_CALL_SECS`, default 300), except `orca worktree rm`. A second run prints one `BUSY` line and exits 3: act on nothing from it, because the first run goes on. A cut call prints a `TIMEOUT` line and fails the run. |
| `test-*.sh`, `selftest.sh` | The tests. `bash <loop>/selftest.sh` runs them all on fake projects, with no network. |

The head comment of each script says what each output line means. Read it before you act on a line.

## Sweep

1. Run `python3 -I <loop>/slots.py --project <p>`. It prints the free work check, then the slot count. Read the `FREE:`, `PLAN-WAIT:`, `BUSY:`, `CLASH:`, `TRIAL-CLEAN:`, `PASSED:`, `PASS_HOLDER:`, `UNKNOWN:`, `NO SLICE:` and `SLOTS:` lines. `FREE:` lines are ordered `P0 > P1 > P2` then unprioritized (`labels.priority` in `projects.json` overrides this order), and never include `P3`, `type:planning`, `blocked`, `needs-owner`, `needs-plan-review`, `tracker`, `on-hold`, or `deferred`. On a `CAP:` line, do step 2, skip steps 3 and 4 (start nothing), and run step 5 with `--cap`. With no `SLOTS:` line and no `CAP:` line, or with an error line, start nothing and report the error.
   - **Ticket-Plan Review gate and wave dispatch:** Multi-ticket or non-trivial architectural tickets carry `needs-plan-review` while Loop 1 (`ship-loop` section 0) runs independent Ticket-Plan Review until `PASS` (plus any owner sign-off). While labeled, `free_tickets.py` prints `PLAN-WAIT: #<n> (<label>)` and keeps them out of `FREE:`, and `patrol_gh.py` excludes them from `IDLE_QUEUE` and `DEAD_WORKER`. `start.sh` enforces it: a ticket start runs `tools/loop1_verdict.py` first and exits 1 without a Reviewer `PASS` (`--pr <n>` and `pr-<n>` starts are exempt, `SKIP_LOOP1_GATE=1` is the owner's escape). Once Loop 1 returns `PASS` and `needs-plan-review` is removed, disjoint-file tickets enter parallel sweep waves (up to `SLOTS`, respecting step 3 file-clash checks), while dependent or shared-file tickets stay ordered by GitHub `blockedBy` links or `BUSY:`/`CLASH:` gating into sequential waves.
2. Owner waits: each open ticket with the project's `owner_wait` label gets one bot item with one ask. Do the owner-free prep first, so the answer is the only thing left. Owner HARD rule (2026-12-04): never auto-open grill workspaces in sweeps, after research finishes, or when blockers clear. For each open ticket with the project's `labels.grill` (`wayfinder:grilling`) label and no open blocker (`gh issue view <n> -R <repo> --json blockedBy`), only report it in step 7 as ready for grilling and wait for explicit owner go-ahead via Matteo Wu. Run `bash <loop>/start-grill.sh --owner-approved --project <p> <n>` only on that explicit request. When it refuses because a grill for the ticket is open, do nothing. Report any other refusal (e.g. truncated `orca worktree ps`) in step 7.
3. Go down the `FREE:` lines in order. Read each ticket and name the files it changes. Drop it on a `CLASH:` line, on a clash with a `BUSY:` file or a ticket kept before it, when it has a worker, or when it waits on the owner (add the `owner_wait` label). Stop at `SLOTS` kept tickets. A `BUSY:` file with a `TRIAL-CLEAN: #<n> <file>` line is no clash for ticket `<n>` with the PRs on that line. It can still clash with a ticket kept before it. A `BUSY:` file with a `PASSED: <file>` line is no clash for any ticket: each PR that holds it has `PASS` as its latest trusted review verdict. It too can still clash with a ticket kept before it. For each kept ticket that changes such a file, note the PRs on that `PASSED:` line for step 4. Report each `UNKNOWN:` line in step 7. A ticket gets a merge trial only when its `Files:` line names a `.py` file and, in backticks, a function or class in it, e.g. ``Files: scripts/foo.py (`bar`)``.
4. Take the guard: `bash <loop>/start-guard.sh take`. For each kept ticket: `python3 -I <loop>/branch_name.py --take --project <p> --ticket <n>`. It links a conforming branch to the ticket and prints it as `<branch>`. It exits 1 when the ticket is taken: a linked branch, an open PR that closes it, or an old `ticket-<n>` branch. Never name a hold by hand. Then `bash <loop>/slot.sh --project <p> <n>`, write the spec (no branch commands: `start.sh` adds them to the brief), then `bash <loop>/start.sh --project <p> <item|-> <spec> <n> <n>`. For a ticket that changes a `PASSED:` file, add `--over <pr>` once per PR on that line: `start.sh` reads the verdict again, tells the worker to rebase after the PR merges, and prints `PASS_HOLDER: #<n> over PR #<pr>`. On a failed start, delete `<branch>` to free the ticket. Exit 12 (the limit on agents in work, skill space-cleanup) is a failed start: delete the branch, and start no more workers in this run. Release the guard at the end. A take that exits 1 leaves its queue to the sweep that holds the guard, and that run must not release (start 0 workers and pass `--guard-refused` to `stall.sh` in step 5). The holder's release then frees the guard and exits 3 with a `QUEUED:` line: finish the current run's report steps first, then run the sweep again from step 1, through take (yw-workflow #363, #369). A take from the session that holds the guard leaves no queue: that session took it already. A release from another Orca session than the one that took the guard removes nothing and exits 1. `start.sh` exit `13` is a wait (skill space-cleanup, the wait queue): delete the branch as after a failed start, and start no more workers on this computer in this run.
5. Run `bash <loop>/stall.sh --project <p> [--guard-refused] <free> <started> <room> <explained> [<clash n>...]`, with the number of each "clash with <PR or ticket>" drop after the counts. Pass no ticket kept in this run. Pass `--guard-refused` when `start-guard.sh take` exited `1` in step 4: it logs the run with `stalled=0` and never fires `STALL:`. A `FALSE WAIT:` line names a drop on a closed PR or ticket: that ticket is free, so start it. On a `STALL:` line, set the first free ticket's item to Needs you, once. After a `CAP:` line in step 1, run `bash <loop>/stall.sh --project <p> --cap` instead: it prints `CAP:`. The cap is the bot's own work: step 6 moves the open PRs. Never set Needs you for the cap itself (twenty item 846 went to the owner three times on 2026-11-30).
6. Run `python3 -I <loop>/close_done.py pass` (one more look at each unclosed record, e.g. after a restart). Then run `bash <loop>/pr_wait.sh --project <p>`. Act on each `WAIT <pr> <reason>` line: `no-reviewer` and `fix-review` start one adversarial reviewer from `review-spec.sh`, `conflict` starts one conflict worker, `stalled-block` starts one fix worker (start each worker on an open PR with `--pr <pr>`, so `start.sh` can count its review rounds) (the last review is BLOCK, no agent works on the PR, and only merges of main came after it), `idle` sets the item to Needs you. After a `CAP:` line, read the PR's reviews with `gh pr view <pr> -R <repo> --json reviews` (check each review commit `oid` and the first word of the body: `PASS`, `BLOCK n`, `REVIEW`). Set Needs you only when an `idle` PR waits on an owner choice: a `REVIEW` verdict or the `owner_wait` label on its ticket. For any other `idle` PR, merge it with `bash <loop>/merge.sh --project <p> --bg <pr> <item>` when its last review passed, at its head or before only merges of `main`. Otherwise, start one worker on its branch (`bash <loop>/start.sh --project <p> --pr <pr> <item|-> <spec>`) to clear its blocker (after 4 non-PASS review rounds, `start.sh` escalates the worker model automatically and logs to `escalation.log`). A PR whose last review is BLOCK, with no agent on it, gets `stalled-block` and never `idle`, however long it sat. `stalled-block` repeats every sweep until an agent works on the PR (no cap on repeat fix workers yet).
6b. Run `bash <loop>/retired_rules.sh`. It prints nothing when the bot has no retired phrases. On a `RETIRED item <n> <phrase>` line, restart that item's work under the owner's new rule: tell its worker the new rule, or start a new worker. On a `RETIRED report <from> <type> <phrase>` line (unread mail only: mail you read is old and prints nothing), answer that worker under the new rule (or start a new one if it is gone). The check also reads an item's wait text and question. See "Retired rules" below.
7. Print one line per started ticket, one per dropped ticket with its reason, and one per WAIT action. Also print each `PASS_HOLDER:` line that `start.sh` gave.

Comment on an item only when its state changes: a new question, a merge, a blocked or failed worker, or done.

`start.sh --on <env>` starts the worker on a paired server, and `--name <workspace>` names its workspace. `--title <text>` gives the task title. Without it `start.sh` makes one from the issue or the spec. A title never stops a start. Skill space-cleanup shows both with `start_worker.py`, which picks the machine.

**Mandatory live-terminal pre-start check:** Before launching or relaunching any worker or operational job (especially after an Orca server restart notice), verify live terminal state via `orca worktree ps --json --limit 100000` across local and paired servers (`--environment <env>` for any omitted host, enforcing `truncated == false`) or run `live_clash.py` (`--ticket`, `--pr`, or `--lock-key`). A server restart can leave an older PTY terminal worker alive while notifying the coordinator. `start.sh` runs `live_clash.py` automatically across ticket, `--pr`, and `--lock-key` launches on local and `--on <env>` hosts and propagates exit `10` (live clash) or `11` (verification failure: the local list cannot be read, or a list cannot be trusted). A server that does not answer gets a `WARNING` line and the start goes on. When it is the `--on <env>` server, nothing starts there and `start.sh` exits `1`, a failed start.

Start every worker and reviewer in a CLI terminal via `start.sh` (or `orca worktree create --surface terminal` with `orca orchestration worker-start --terminal`). Omit `--chat new` when calling `orca orchestration send` (`hooks/model-rule.py` blocks `--chat new` to prevent spawning extra execution chats).

## Finished worker terminals

`start.sh` runs `close_done.py start <dispatch> <terminal>`. A background watcher closes the terminal about 2 minutes after the dispatch succeeds with its `worker_done`. It never closes a terminal that waits on a prompt or on an answer to its ask, whose agent works again or got a new prompt (a second turn after its first `done` counts, also one that a Stop hook started), that `orca orchestration worker-keep-open` holds, or that it cannot prove belongs to the dispatch. A failed dispatch stays too. Another start path that makes its own terminal for `worker-start --terminal` runs the same `start` command (pass `--bot-home <path>` when `BOT_HOME` is unset). Pass only a terminal you made for that dispatch. The log is `$BOT_HOME/logs/close.log`. `close_done.py` reads Orca directly and runs without `projects.json` or `gh`.

## Retired rules

When the owner replaces a rule (e.g. the 0.50 USD per-build cap became "under 5 USD needs no ask"), work that waits on the old rule must restart under the new one. The bot lists the old phrases in `$BOT_HOME/retired-rules.txt` (e.g. `~/.orca/bots/twenty/retired-rules.txt`), one phrase per line:

```
# retired 2026-12-01: the per-build spend cap
0.50 USD
```

A line that is blank or starts with `#` is skipped. A phrase is plain text, and any case matches. With no file, or no phrase in it, `retired_rules.sh` prints nothing. The file is the bot's, so one run covers every project in `projects.json`. Add a phrase when the owner replaces a rule. Delete it when no open item or unread mail mentions it any more.

## Cleanup

Run `bash <loop>/load.sh --all-projects` and `bash <loop>/cleanup.sh --all-projects` (a dry run). It prints `CLOSE` and `KEEP` lines with reasons, and writes them to the ledger. Close with `--apply`. Remove clean, retired, held workspaces with `--apply --remove`. A worker's `worker_done` carries `kind: pr|report|review`, and the kind decides when its terminal may close. A workspace that an In progress or Needs you item of any bot links by a dispatch never retires or is removed: it gets a `KEEP` line with the item number.

### Standalone cleanup

Bots running outside `projects.json` (plain folder workspaces or local-only git repos with no GitHub remote) run `bash <loop>/cleanup.sh --standalone` (or omit `--project` when `PROJECTS_JSON` is unset and `$BOT_HOME/projects.json` is absent). Pass `--root <dir>` to limit the scan to one folder or root directory, and `--apply` to close finished worker terminals. Plain folders stay on disk even with `--remove`, local-only git repos skip remote and PR checks while still checking `git status`, and workspaces linked to `In progress` or `Needs you` items of any bot stay `KEEP`.

## Patrol precheck

`patrol_precheck.sh` (wrapping `patrol_check.py` with Python 3.9+ stdlib only and `/bin/bash` 3.2+) lets scheduled patrol automations skip idle runs (`HEALTHY`, exit `1`) and wake the patrol agent (exit `0`) only when an actionable anomaly or error occurs.

- **Full Dev Loop mode** (default, reads `projects.json`, `gh`, `orca bot item list`, and `orca worktree ps`): detects `QUOTA_LIMIT`, `DEAD_WORKER`, `PR_READY_TO_MERGE`, `PR_NEEDS_REVIEW`, `PR_FIX_REVIEW`, `PR_STALLED_BLOCK`, `PR_CI_FAILED`, `PR_CONFLICT`, `PR_IDLE` (threshold via optional `pr_idle_hours` in `projects.json`, positive finite number, default `3`), `REVIEWER_STALLED` (threshold via `--review-stall-mins`, default `30`), `STALE_WAIT`, and `IDLE_QUEUE` (inside `worker_cap` and `pr_cap`).
- **Core Bot Kit mode** (`--no-github`): inspects Orca items and `orca worktree ps` (`QUOTA_LIMIT`, `DEAD_WORKER`, `STALE_WAIT`, `IDLE_QUEUE` inside `--worker-cap`, default `4`) with zero `gh` calls and zero `projects.json`.
- **Quota failover (`patrol_quota.py` and `failover.py`)**: `patrol_quota.py` screens non-working `claude` and `antigravity` terminals whose `preview`, `lastAssistantMessage`, or `agentWait` mentions a usage limit (including dict-shaped `agentWait` objects fetched with `--agent-wait`), confirms the Anthropic or Antigravity third-party quota banner via bounded `orca terminal read --screen` (falling back to `--limit 40` when exited or `screen-unavailable`), ignores diffs, code, test output, and quoted text, claims stopped reviewers in `reviewing_prs`, and emits `QUOTA_LIMIT` (with `agent` and `quota`) in `patrol_check.py`, `patrol_gh.py`, and `slots.py` while keeping the branch held. On `QUOTA_LIMIT`, run `python3 -I <loop>/failover.py --worktree <path> [--item <n>] [--role <auto|worker|reviewer>] [--scope <all|role>]`: `--role` defaults to `auto` (`review-*` workspace basename or `patrol_quota.REVIEW_RE`, else `worker`), and `--scope` defaults to `all` (calling `yw_models.py failover all --no-automations` to set overrides on all affected roles while keeping `state["preset"]` intact, or `yw_models.py failover <role> --no-automations` under `--scope role`; undo a full failover with `yw-models reset`). It then saves git state and task context into `$BOT_HOME/failover/<name>.txt` (omitting `worker-rules.txt` and prepending a reviewer resume check for `reviewer`), settles the old dispatch, closes only the old terminal, relaunches in place using `yw_models.py flags <role>`, registers `close_done.py`, retries Enter when needed, and logs UTC and ET timestamps to `$BOT_HOME/logs/failover.log`.
- **Exclusions and fail-open contract**: skips snoozed items, `Needs you` items, parked PRs (`parked_prs` in `projects.json` and repeatable `--exclude-pr <number>`), and issues carrying `P3`, `type:planning`, `blocked`, `needs-owner`, `needs-plan-review`, `tracker`, `on-hold`, `deferred`, or configured `skip` and `owner_wait` labels. `IDLE_QUEUE` lists `free tickets` in `P0 > P1 > P2` order. Any subprocess failure, timeout, missing binary, truncated output, or JSON parse failure prints `PRECHECK ERROR: <reason>` and exits `0` so broken checks wake the run loudly. Pass `--bot-home <path>` when `BOT_HOME` is unset in the automation environment so `patrol_precheck.sh` locates `$BOT_HOME/projects.json` and `$BOT_HOME/bot.json` (or pass `--projects-json <path>` directly).

Wire `--precheck` on a scheduled automation:

```bash
# Full Dev Loop mode
orca automations create --name "Hourly patrol" --trigger hourly --bot <bot-name> \
  --precheck "bash <loop>/patrol_precheck.sh --project <project> --bot <bot-name> --bot-home <bot-home>" \
  --prompt "Inspect the precheck findings and act on each anomaly."

# Core Bot Kit mode (--no-github)
orca automations create --name "Hourly patrol" --trigger hourly --bot <bot-name> \
  --precheck "bash <loop>/patrol_precheck.sh --no-github --bot <bot-name> --bot-home <bot-home>" \
  --prompt "Inspect the precheck findings and act on each anomaly."
```

### Quota watchdog

`"Quota watchdog"` stays pinned to `antigravity / gemini-pro-orchestrator-neon / chat` in `tools/models.json` across `yw-models` preset switches, `hooks/model-rule.py`, and `agy/sync.py --check --scope agents`.

```bash
orca automations create --name "Quota watchdog" --trigger "*/15 * * * *" --bot <bot-name> \
  --agent antigravity --model gemini-pro-orchestrator-neon --runs-in new \
  --precheck "bash <loop>/quota_watchdog_precheck.sh --bot-home <bot-home>" \
  --prompt "Run python3 -I <loop>/quota_watchdog_failover.py --bot-home <bot-home> and report what switched."
```

## Cap tuning

Inspect or tune caps across `projects.json` and `~/.orca/bots/*/projects.json` with `projects.py` or `tools/yw-caps` (`tools/yw_caps.py`):

```bash
python3 <loop>/projects.py show --all
python3 tools/yw-caps set --project twenty --preset sprint --dry-run
python3 tools/yw-caps set --project twenty --workers 12 --prs 10 --live-agent-cap 16 --live-terminal-max 48
```

- Presets and safe ceilings live in `cap_presets.json`: `quiet` (`4`/`4`), `normal` (`8`/`6`), `sprint` (`12`/`10`); ceilings are `worker_cap` `1..24`, `pr_cap` `1..20`, `live_agent_cap` `1..32`, `live_terminal_max` `1..100`.
- Explicit `--workers` and `--prs` override preset values. Setting `pr_cap > worker_cap` prints a warning to stderr and still succeeds (`exit 0`).
- `set` reads raw JSON without expanding `~/` paths, writes atomically via temp file + `fsync` + `os.replace`, and scans bot skills, `SOUL.md`, `MEMORY.md`, `SKILL.md`, `*.txt`, and `orca automations list --json` (skip with `--no-automations`, or target `--scan-root <dir>`) for hardcoded cap references to review.
- Read live cap values dynamically in scripts and prompts with `projects.py get <project> worker_cap`, `projects.py get <project> pr_cap`, `projects.py top live_agent_cap`, and `projects.py top live_terminal_max`. `live_agent_cap` is shown by `yw-caps` and is not enforced. The enforced limit on agents in work is `live_agents_max` of skill space-cleanup.

## Add a project

1. Bootstrap the four-axis label taxonomy (`python3 tools/label_sync.py --repo <repo> --areas <csv> --prune-retired --apply`) or inspect existing labels (`gh label list -R <repo>`). An open ticket with no work label prints as `NO SLICE` and never starts, so count them too: `gh issue list -R <repo> --limit 1000 --json labels --jq 'map(select(.labels == [])) | length'`.
2. Add an entry to the projects file the scripts read (see the top of this file). The scripts need `repo`, `orca_repo_id`, `ws_root`, `git_dir`, `worker_cap`, `pr_cap`, `retire_hold_days`, `review_rules`, `labels.work` and `labels.owner_wait`. Optional `pr_idle_hours` accepts a positive finite number (default `3`) and sets the idle PR threshold for `pr_wait.sh` (`WAIT <pr> idle`) and `patrol_gh.py` (`PR_IDLE`). `labels.work` is one prefix (one project: `part:`) or a list of prefixes (yw-workflow: `["type:", "slice:"]`), and optional `labels.priority` and `labels.areas` configure custom priority order and area names for `tools/label_sync.py --project <p>`. The other keys of the `example` entry may stay out. No loop script reads `labels.grill` or `gcp` yet (the sweep reads `labels.grill` by hand in step 2; `live_agent_cap` is read and tuned via `projects.py`). Optional `orca_repo_ids` maps a paired server name to the repo id on that server, e.g. `{"EG377": "<id from orca repo list --environment EG377>"}`. `start.sh --on <env>` reads it, and without it takes the one repo on that server with the same GitHub repo. Put project rules in the file its `worker_rules` key names, never in `worker-rules.txt`. `review_check` is off when missing. Set it to `true` only when `bot:reviewer` is reachable and reviews the project's PRs: then `merge.sh` merges only on that bot's `PASS` (`tools/review_verdict.py`).
3. Dry run: `bash <loop>/free_tickets.sh --project <p>` and `bash <loop>/cleanup.sh --project <p>` print a list with no error.

## Lessons (2026-11-24)

- List every candidate. Cap only the starts. A list cut at the worker cap held five unstartable tickets, and the sweep started nothing for hours while 32 were free.
- A gh error must never read as a number. `$(gh ... || echo 0)` captures the error JSON and then the `0`.
- Test with the real field formats of `orca worktree ps`: prompts cut to 200 characters, branch as `refs/heads/<name>`.
- A squash-merged branch's old commits exist on no remote, so "is this commit pushed" is the wrong test for a merged branch.
- `timeout` does not exist on macOS.
