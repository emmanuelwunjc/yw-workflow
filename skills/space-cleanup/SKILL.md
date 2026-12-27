---
name: space-cleanup
description: One cleanup for every Orca project and bot on a machine, to keep memory, terminals and ports down. It closes the terminals of finished quiet workspaces, nudges a stuck agent once, stops agent processes that nothing holds, removes old clean worktrees, and reports automations that pile up idle chats. Use when an Orca bot runs a space cleanup, when the machine is slow or swapping, when a start path must choose between this machine and a remote host for the next worker, or when the owner asks to "clean up Orca", "free memory" or "close finished terminals".
---

# Space cleanup

**In one line:** Closes finished Orca terminals, stops leftover agent processes and removes old clean worktrees, for every project and bot on the machine, as a dry run unless `--apply`.

## ELI5

Agents leave their windows open when they finish. The windows eat memory. This tidies them up. It never closes a window where somebody still works.

## Run it

```bash
python3 <this folder>/cleanup.py             # dry run: shows the plan, changes nothing
python3 <this folder>/cleanup.py --apply     # does it
python3 <this folder>/cleanup.py --precheck  # exit 0 when a run is worth starting
```

Each line starts with `CLOSE`, `NUDGE`, `STOP`, `REMOVE`, `REPORT` or `STORM`. The last line is `SUMMARY` with the counts.

| Exit of `--apply` | Meaning |
|---|---|
| 0 | Each action worked, and there is no new storm alarm |
| 1 | An action failed. A storm alarm in the same run does not change this code |
| 3 | Another apply runs |
| 4 | Nothing failed, and there is a new storm alarm |

A dry run also prints each storm alarm of this moment. It records nothing and does not use exit 4.

## What it does

| Action | When | Never when |
|---|---|---|
| Close all terminals of a workspace | It has an agent, every agent is done and it is quiet for `idle_close_hours` (default 30 minutes). Or it has no agent, it is quiet for the same time, and it is a git worktree with a folder name in `finished_workspace_patterns` (e.g. `review-12`) | No agent in a workspace with another name (a user shell or a dev server). Bot home. An agent works or waits. A commit exists only on this machine |
| Nudge an agent once | Not done, not waiting, quiet for `stuck_nudge_hours` (default 72 hours) | It never closes the agent |
| Stop a process | Orca started it, no terminal or chat holds it, idle for `orphan_idle_hours` (default 30 minutes). TERM first, KILL if it still runs | It, a parent or a child has a tty or a live chat lease. The leases cannot be read |
| Stop a child process that outlived its agent | Its name is in `orphan_child_names`, it is `orphan_child_hours` old (default 3), and it passes each check of the row above. It runs in a workspace or in a folder below `scratch_folder_name` | Bot home. A workspace where an agent works |
| Remove a worktree (`orca worktree rm`, no `--force`) | No terminal, clean, every commit pushed, PR merged or no PR. A finished worktree: quiet for `finished_remove_minutes` (default 30). Each other worktree: quiet for `remove_after_days` (default 2) | Main worktree. Bot home. An ignored file that is not in `disposable_ignored`. A nested worktree in `.claude/worktrees` |
| Report an automation | It repeats, starts a new chat each run and has no precheck | It only reports. No `orca` command closes a bot chat |
| Give a storm alarm | The 1-minute load is above `storm_load_per_core` times the CPU cores, or one agent process has more than `storm_tree_processes` child processes | It stops no process. The same alarm comes again only after `storm_repeat_minutes` |

A worktree is finished when it has an agent and every agent is done, when its folder name is in `finished_workspace_patterns`, or when its PR is merged.

"Quiet" counts the workspace times and the agent state times. When every agent is done, it ignores terminal output, because a finished screen keeps redrawing. In every other workspace, output counts too.

Untracked or changed files do not keep a terminal open, because a close deletes no file. An open dispatch and a missing `worker_done` do not keep it open either.

"A commit exists only on this machine" means: ahead of the upstream branch. With no upstream, it means not on the default branch. A detached HEAD can also be on any remote branch. A commit that is the head of a merged PR counts as pushed. On a detached HEAD, the head of an open or closed PR counts too, because GitHub keeps that commit.

A live chat lease is a record in `agent-session-domain.db` (the Orca data folder) with a claim status other than `released`.

## Place the next worker

Start each worker through the helper. It runs the check and then one of your two commands.

```bash
python3 <this folder>/start_worker.py [--read-only] \
  --remote <your start command with --on remote-a> \
  --local <your start command for this machine>
```

`remote-a` is the Orca name of your remote host. `--mac` is another name for `--local`. For more than one remote host, see "A pool of remote hosts".

When the remote host is offline, or its start fails or takes more than `remote_start_timeout_seconds`, the helper checks once more for a late worker. It then starts the worker on this machine and logs a line. It does not wait for the remote host, but see "The wait queue" for a busy machine.

With `--ticket` or `--lock-key`, the helper first runs `orca/loop/live_clash.py`. Exit 10 (a live worker) or 11 (a list that cannot be read or trusted) starts nothing. A computer that does not answer is passed with a `WARNING` line. When it is the `--on` computer, the helper does not run that command: it logs the computer and the ticket or lock key, and starts on this machine under the same limit. A live worker on the silent computer is not seen, so look there.

An antigravity worker starts only after the agy self-check passes on its computer. Every writing antigravity worker defaults to no GitHub login: pass `--read-only` to set `YW_AGY_READ_ONLY=1` for read-only jobs, and leave it off to clear `YW_AGY_READ_ONLY` in child commands. For a writing `--remote` command with `--agent antigravity` that is outside `orca/loop/start.sh`, the helper skips it, logs the remote skip, and goes to `--local`. A `--remote` command that exits 16 (`start.sh` refusing a remote no-GitHub-login antigravity start) logs a separate skip note and falls back to `--local` under local limits. For a writing `--local` command with `--agent antigravity` outside `orca/loop/start.sh`, the helper exits 2 and points to `orca/loop/start.sh`, `agy/no_gh_launch.py`, or `--read-only`. A read-only `--local` command with `--agent antigravity` first runs the self-check here (`agy/probe.py`), and a failed check starts nothing. A read-only `--remote` command with `--agent antigravity` first runs it there (`agy/probe_remote.py`). After a failed check the helper does not run that command, and it treats a `--remote` command that exits 15 (`start.sh`, which runs the check itself) the same way: it logs the skip and goes to the `--local` command. A `start.sh` command gets the time of the check on top of `remote_start_timeout_seconds`.

The second check uses `--ticket`, and `--lock-key` or else the `--name` of the `--remote` command. With none of the three, there is no second check.

A start that takes too long gets `TERM` on its process group, and `KILL` after `kill_grace_seconds`.

Example with the start script of skill orca-loop. Give both commands one workspace name:

```bash
export BOT_HOME=~/.orca/bots/<bot>
LOOP=<yw-workflow>/orca/loop
NAME=loop-652-$(date +%s)
python3 <this folder>/start_worker.py --ticket 652 --repo <owner/name> \
  --remote bash "$LOOP/start.sh" --project <p> --on remote-a --name "$NAME" <item> <spec-file> 652 652 \
  --local bash "$LOOP/start.sh" --project <p> --name "$NAME" <item> <spec-file> 652 652
```

The second check stops the local start when it finds a late remote worker. These late workers are still possible:

- A request that arrives after the second check.
- A remote host that cannot be read.
- A late workspace that has no agent and no terminal yet.

So look on the remote host after a `remote-a start failed` line. Exit 10 after a failed remote start means that a worker runs, so do not delete the linked branch.

The check can take up to 2 minutes when `lsof` is slow.

For heavy work (e.g. a worker that runs test suites), add `--heavy` before `--remote`. The helper then tries the remote host first, also when this machine has room. A failed remote start goes to this machine under the same limit. The caller decides that the work is heavy. Nothing detects it.

The model rule applies to both commands. A refused command starts nothing (exit 2).

## A pool of remote hosts

List your hosts in `~/.orca/space-cleanup/config.local.json`. `config.json` ships `remote_hosts` as `[]`.

```json
{"remote_hosts": [{"name": "remote-a", "priority": 10, "max_live_agents": 4},
                  {"name": "remote-b", "start_timeout_seconds": 180},
                  {"name": "remote-c", "enabled": false}]}
```

| Key | Default | Meaning |
|---|---|---|
| `name` | required | The Orca name of the host (letters, digits, `.`, `_`, `-`) |
| `priority` | 100 | A lower number is tried first |
| `enabled` | true | `false`: no start from the pool. The clash check still reads the host |
| `max_live_agents` | 0 (no limit) | The host is full when this many agents are in work there |
| `start_timeout_seconds` | `remote_start_timeout_seconds` | The time limit of a start there |
| `max_load_per_core` | `remote_max_load_per_core` (2) | The host is busy when its 1-minute load for each core is above this |
| `max_memory_percent` | `remote_max_memory_percent` (85) | The host is busy when more of its memory is in use than this |

A bad entry, a bad limit, or a `config.local.json` that cannot be read, starts nothing through the helper (exit 2).

A busy host gets no start, also when it is below its `max_live_agents`. The helper reads the load and the memory with one `orca diagnostics memory --environment <host> --json` call, directly before a start there. `config.local.json` can change the two `remote_max_*` keys. A limit of 0 is off. With both limits off, there is no call.

A value that cannot be read gives one `WARNING` line with the host name and does not stop the start. The other value still counts. A Windows host can report a load of 0, so give it a `max_live_agents` too.

How you call the helper picks the hosts:

| You pass | Hosts that can get the worker |
|---|---|
| One `--remote <command with --on h>` | `h` only. Its load and memory are read, and its agents are not counted |
| `--remote` two or more times, each with its own `--on` | The named hosts, ranked. A named host is used also with `enabled: false` |
| `--remote-template <command>` | The enabled hosts of `remote_hosts`, ranked. With an empty list, `queue_remote_environment` |
| Both forms, neither form, or one host two times | None (exit 2) |

In a template, `{host}` in an argument becomes the host name. With no `{host}`, the helper appends `--on <host>`. With no enabled host, the helper prints a warning and starts on this machine.

```bash
python3 <this folder>/start_worker.py --ticket 652 --repo <owner/name> \
  --remote-template bash "$LOOP/start.sh" --project <p> --name "$NAME" <item> <spec-file> 652 652 \
  --local bash "$LOOP/start.sh" --project <p> --name "$NAME" <item> <spec-file> 652 652
```

The order of a start:

1. The model rule and the Loop 1 plan guard check each remote command and the local command.
2. With `--ticket` or `--lock-key`, the clash check reads this machine, each host in `remote_hosts`, `queue_remote_environment` and each `--on` host. A target host that does not answer gets no start, also when it answers later.
3. With two or more `--remote`, or a template, the helper counts the agents on each target host. It drops full and silent hosts. It sorts the others by `priority`, then agent count, then name. A list that cannot be trusted stops the start (exit 11).
4. Directly before each start, the helper reads the load and the memory of that host. A busy host gets a log line with each value above its limit, and the next host gets its turn.
5. After a failed start, the helper reads all the hosts again. A late worker stops the start (exit 10). A list that cannot be trusted ends the remote tries. Else the next host gets the worker.
6. When no host takes it, the worker starts on this machine.

A host that the antigravity rules skip (exit 15 or 16, or a writing command outside `start.sh`) is not a failed host. `YW_REMOTE_FAILED=1` is set only when each target host failed, did not answer, was busy or was full.

## The wait queue

`config.json` ships `queue_remote_environment` as `""`. Put the Orca name of your remote host in `~/.orca/space-cleanup/config.local.json`. With no name and no enabled host in `remote_hosts`, `start_queue.py` prints one `WARNING` line and the start continues. The one exception is a start after a failed remote start, which can still wait.

Moving from a version that set the name in `config.json`: write the name **before** you run `claude plugin update yw-workflow`. Also write it before a `git pull` of a checkout that a bot runs scripts from. Replace `remote-a` with your name. The command keeps the other keys of the file.

```bash
python3 -c 'import json,pathlib,sys; p=pathlib.Path.home()/".orca/space-cleanup/config.local.json"; p.parent.mkdir(parents=True,exist_ok=True); d=json.loads(p.read_text()) if p.exists() else {}; d["queue_remote_environment"]=sys.argv[1]; p.write_text(json.dumps(d,indent=2))' remote-a
```

The old host-specific flag of `start_worker.py` is gone and has no alias. A caller that still passes it gets exit 2, and nothing starts. Change it to `--remote`.

A new agent waits when no enabled remote host can take it and this computer is busy. The enabled hosts are those of `remote_hosts`, else `queue_remote_environment`. `start_queue.py` holds the logic. The owner rule of 2026-12-24 replaces the earlier "start at once" rule for this case only.

A start on this computer waits when all of these are so, in this order:

1. The project is not in `exempt_projects`.
2. Space cleanup is alive: its last precheck is newer than `queue_drain_max_age_minutes`. Else there is a warning and the start continues.
3. The 5-minute load for each core is above `queue_load_per_core` (0 turns the queue off).
4. Each enabled remote host is full, is busy, does not answer, or gives a list that cannot be trusted. Or the helper's remote starts all failed (`YW_REMOTE_FAILED=1`).
5. The start has a key: a PR with its spec file, a ticket with its repo, or a lock key. Else there is a warning.

The start then exits 13, and no worker starts. It keeps a note in `<state_dir>/queue/`. The note holds no command. Space cleanup sends the bot one `Room now` message for each run. It goes to the note with the highest-ranked label in `queue_priority_labels` first, then to the oldest. A PR note uses the best label of the tickets it closes. A note with no ticket and no PR, no repo, no label from the list, or a failed read goes behind the ranked notes. A note whose message failed goes behind the others, and only that note does not start a run for `queue_resend_hours`. Failed notes go by failure time, with no priority. The bot does its normal start. A caller that is not a bot (no `bot.json`) gets `REFUSED` and must start again later.

- Give the helper `--ticket` with `--repo`, or `--lock-key`. With no key, a command that is not `start.sh` never waits.
- Give a review or fix start through the helper a lock key of its own. A note with a ticket key goes away when any worker is live on that ticket.
- A helper note with a ticket stays with an open PR, and a lock key that nobody uses stays too. Each gets a message every `queue_resend_hours` until you drop it.
- A PR note goes away after a good start, a closed PR or `drop`.

```bash
python3 <this folder>/start_queue.py list
python3 <this folder>/start_queue.py drop '<key>'
```

To run the check alone:

```bash
python3 <this folder>/cleanup.py --placement
```

| Exit | Meaning | The helper starts the worker |
|---|---|---|
| 0 | There is room | On this machine |
| 1 | Memory pressure is high, or live terminals reach `live_terminals_max`, or agent ports reach `agent_ports_max`, or the 1-minute load is above `placement_max_load` | On the remote host, else on this machine |
| 2 | A count failed. The reason is on stderr | On the remote host, else on this machine |

It prints the reason and all four readings. It counts only this machine. Memory pressure is the same test as in the precheck (`swap_used_percent`, `compressor_percent`). Agent ports are the listening TCP ports of `port_process_names`.

`placement_max_load` is 20, and 0 turns it off. The helper gives no load limit to a project in `exempt_projects`, so that project is not sent away for the load. With no known repo and a list that is not empty, the project counts as exempt. The other limits still apply to it. The helper reads `placement_max_load` and `exempt_projects` from `config.local.json` too. `cleanup.py --placement` alone reads only `config.json`.

## The limit on agents in work

`live_limit.py` holds one limit for all projects on this computer: `live_agents_max` in `config.json` (20). Zero or a missing key turns it off.

```bash
python3 <this folder>/live_limit.py --repo <owner/name>
```

It prints one line, e.g. `LOAD per core 9.0 / 6.5 / 6.8 (1, 5, 15 min), free memory 73%, agents in work 12/20`. A value that cannot be read shows `unknown`. Load and memory never change the exit code.

- An agent counts when it is not `done`, `idle` or another finished state (`live_clash.FINISHED_STATES`). Agents of other hosts do not count.
- Exit 0: the start may continue. Exit 12: the count is at or above the limit, and the project is not exempt.
- `start.sh` without `--on`, and `start_worker.py` before its `--local` command, run this check. A remote start has no check.
- A failed, slow or truncated `orca worktree ps`, or a bad config file, prints a `WARNING` line and exits 0. The `orca` call gets `agent_count_timeout_seconds` (30, also when the key is missing).
- `exempt_projects` is a list of `owner/name` that the limit never refuses. Their agents still count. Put your list in `config.local.json` in `state_dir` (`~/.orca/space-cleanup`), which is read over `config.json`. When no repo is known and the list is not empty, the start continues with a warning. Pass `--repo`.
- Two starts at the same time can both pass. Other start paths (`start-grill.sh`, a direct `worker-start`, subagents) have no check.
- `live_agent_cap` in `projects.json` is shown by `yw-caps` and is not enforced.

## Schedule it

Run this once per machine. Replace `<bot>` with the bot that owns the job.

```bash
SC="$HOME/.claude/plugins/marketplaces/yw-workflow/skills/space-cleanup/cleanup.py"
orca automations create --name "Space cleanup" --bot <bot> \
  --trigger "*/15 * * * *" \
  --precheck "python3 '$SC' --precheck" --precheck-timeout 300 \
  --runs-in chat \
  --prompt "Run: python3 '$SC' --apply. It takes some minutes, so give the command a long time limit. If its exit code is 0, reply only NO_REPLY. Otherwise report each FAILED line and each STORM line. Do not act by hand on anything it kept."
```

The precheck costs no tokens. It exits 0 only when there is something to do, and either the last apply is `min_gap_minutes` old or memory is short (`swap_used_percent`, `compressor_percent`). A new storm alarm starts a run at once, also inside `min_gap_minutes`. A report alone does not start a run.

An automation from before the storm alarm has the old prompt, which reports only `FAILED` lines. Put the new prompt in it on each computer.

## Settings and records

- Every number and list is in `config.json` beside this file. To keep your own values through plugin updates, copy it and set `SPACE_CLEANUP_CONFIG` to the copy. The copy must hold each key of `config.json`, so add the new keys after an update.
- The value 0 turns off `orphan_child_hours`, `storm_load_per_core` or `storm_tree_processes`.
- The ledger is `~/.orca/space-cleanup/ledger.tsv`: time, action, target, `ok`, `failed` or `alarm`, note. One old file is kept.
- `storms.json` beside the ledger holds the time of each storm alarm. To get an alarm again now, delete the file.
- To nudge an agent again, delete its line in `nudged.txt` beside the ledger.
- One apply removes at most `max_removes_per_apply` worktrees. The next run takes more. A removal that fails waits `failed_retry_hours` before its next try.
- macOS and Linux only. Orca on this machine only, so run it on each machine.

## Beside skill orca-loop

`orca/loop/cleanup.sh` is the per-project cleanup of the work loop, with item holds and sidebar status. This skill needs no `projects.json`. Schedule one of the two for terminals, so that two rules do not act on one workspace.

## Test

```bash
python3 <this folder>/test_cleanup.py
```
