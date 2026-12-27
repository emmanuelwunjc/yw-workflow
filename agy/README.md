# agy harness and bidirectional sync

This folder keeps Claude Code and Antigravity CLI (`agy`) aligned in both
directions across global config, local Orca bots, agent scripts and automations,
and active local repos.

## Commands

Requires Python 3.9+ stdlib only (`hooks/handrail_config.py` includes a shared
stdlib TOML fallback when `tomllib` is absent on Python 3.9 and 3.10, used by
both `agy/sync.py` and runtime hooks).
Installing the plugin records the active interpreter path (`sys.executable`) in
`hooks.json` so hooks run with the same Python binary on macOS and Linux. On
Windows it is recorded in `hook.cmd` (see [Windows](#windows)).

Check drift or conflicts across all four scopes without writing anything:

```bash
python3 agy/sync.py --check --scope all
```

Preview planned changes:

```bash
python3 agy/sync.py --dry-run --scope all
```

Apply safe one-sided fast-forward changes (`cc -> agy` or `agy -> cc`):

```bash
python3 agy/sync.py --apply --scope all
```

Resolve a two-sided conflict explicitly (backs up the overwritten file once per
day to `<file>.bak-YYYY-MM-DD`):

```bash
python3 agy/sync.py --apply --scope global --resolve prefer-cc
python3 agy/sync.py --apply --scope global --resolve prefer-agy
```

Flags:

| Flag | Values | Meaning |
|---|---|---|
| `--check` | (default) | Read-only check. Exits `0` in sync, `1` on drift, `2` on conflict, `3` on validation error. |
| `--dry-run` | | Print planned actions without writing files. |
| `--apply` | | Apply safe changes and update `~/.gemini/yw-harness-state/sync-state.json`. |
| `--profile` | `core-bot`, `dev-loop` | Select the Core Bot Kit profile or full Dev Loop profile (default `dev-loop`). |
| `--preset` | `claude`, `agy-claude`, `agy-week`, `agy-3tier` | Select a model preset from `tools/models.json` (defaults to `agy-3tier` under `core-bot`). |
| `--skills` | comma-separated names | Override starter skill selection (defaults to `orca-bot,needs-you,eli5,need-me,handoff,grill` under `core-bot`). |
| `--bot` | `<name>` | Target one local Orca bot under `~/.orca/bots/` by name or id. |
| `--bot-home` | `<path>` | Wire one bot home directory non-destructively without touching `SOUL.md` or `MEMORY.md`. |
| `--scope` | `global`, `bots`, `agents`, `repos`, `all` | Choose one scope or all four (default `all`). |
| `--resolve` | `abort`, `prefer-cc`, `prefer-agy` | Conflict policy (default `abort`, refuses silent overwrites with exit `2`). |
| `--fast-forward-only` | | With `--apply`, apply safe one-sided changes and skip conflicts (exits `2` if any remain). |
| `--config PATH` | default `agy/harness.json` | Override the declarative config file. |
| `--json` | | Emit machine-readable JSON (never prints secret values). |

`--apply` refuses two kinds of copy, because agy runs the guards from the folder
that installed it: a copy under `~/.claude/plugins/cache` (also when `~/.claude`
is a link) and a linked worktree. It also refuses a folder whose `.git` file
cannot be read. A refused run exits `3`, writes nothing and prints the command
for your primary clone (read from the installed `paths.json` `sync_script`).
Without such a clone it says to run it from your primary clone. `--check` and
`--dry-run` run anywhere, and compare agy against the folder they run from.

The marketplace clone under `~/.claude/plugins/marketplaces` is allowed. Its path
stays, but a plugin update changes its content, and agy then runs the new content.

A Python 3 already named in the installed `hooks.json` is kept while it starts,
so a sync by another `python3` is no drift. To change it on purpose, edit the
path in each command of that file. On Windows, edit `hook.cmd` instead.

At each Claude Code session start, `hooks/agy-repo-bridge.py` warns when the
installed `hook.py`, `yw_shell.py`, `tool_calls.py`, `repo_root.py`, `repo_hooks.py`, `pre_dispatch.py`, `context_hook.py`, `hooks.json` or `hook.cmd` differs from the
running plugin, or the named Python does not start (it must be an absolute path or a bare name). It
changes nothing. A missing agy install gives no warning. When the files match
your clone, it says to update the plugin, or to pull a clone that is behind.
Else it prints `--apply --scope global --resolve prefer-cc` for the clone. That
installs the plugin also over a hand edit, and overwrites other conflicts, such
as rules or MCP servers.

Compatibility wrappers:

- `python3 agy/install.py` runs `python3 agy/sync.py --apply --scope global`.
- `python3 agy/rules.py` regenerates `~/.gemini/config/rules/yw-owner-*.md` alone.

Remove: delete `~/.gemini/config/plugins/yw-harness`,
`~/.gemini/config/rules/yw-owner-*.md`, and
`~/.gemini/yw-harness-state/sync-state.json`, then restore
`~/.gemini/config/skills.json` and `~/.gemini/antigravity-cli/settings.json`
from their `.bak-<date>` copies.

## Windows

`--apply` writes `hook.cmd` beside `hook.py`, and each command in `hooks.json`
is `.\hook.cmd <mode>`. The file names the interpreter:

```bat
@echo off
setlocal DisableDelayedExpansion
"C:\path to\python.exe" "%~dp0hook.py" %*
if %errorlevel% equ 0 exit /b 0
if not "%~1"=="pre" exit /b %errorlevel%
echo {"decision": "deny", "reason": "the agy guard adapter gave no answer: run agy/probe.py"}
exit /b 0
```

To use another Python, change the quoted path in that line. Write each `%` of
the path as `%%`, and save the file as UTF-8. The next `--apply` keeps the path.

The `.sh` guards and the repo hooks run in the `bash` and `sh` of Git for
Windows, found from the place of `git.exe`. With no Git Bash, a tool call that
needs one is denied.

## The fixed answer

In mode `pre`, the installed command prints one JSON object and exits 0. When
`hook.py` does not end with status 0, the command itself prints this answer:

```json
{"decision": "deny", "reason": "the agy guard adapter gave no answer: run agy/probe.py"}
```

The `PreToolUse` command in `hooks.json` ends with `|| echo` and this answer.
On Windows, `hook.cmd` prints it too. The commands of the other modes have no
fixed answer.

## The time limit of mode `pre`

Mode `pre` answers before the `PreToolUse` timeout of `hooks.json` runs out.
`TOTAL_SECONDS` in `yw_shell.py` holds its total limit. The time counts from
the start of `hook.py`. At the limit, the adapter writes this kind of answer,
ends each running guard, and exits 0. It ends the process group of each running
guard on Linux and macOS, and each process in the job object on Windows:

```json
{"decision": "deny", "reason": "BLOCKED: the agy guard adapter reached its time limit of 45 s. Do not repeat the call more than one time, then stop and report it."}
```

One guard also has its own limit, and at that limit the adapter denies the call:

- Linux and macOS: each guard with its own process has its own process group, and
  the worker of the Python guards has one. The adapter ends that group only.
- Windows: the adapter and its guards are in one job object. The answer can
  wait until the total limit. After the answer, the adapter ends all processes
  of the job. When it cannot make the job object, it denies each tool call.

On Linux and macOS, a SIGTERM, SIGINT or SIGHUP to the adapter also ends the
process group of each running guard. The adapter then ends by that signal. A
signal that the adapter ignores stays ignored.

A call that ends in time leaves each process alone. In mode `pre`, printed text
goes to stderr, so that stdout holds the one answer.

The self-test is `./hooks/tests/agy-time-limit-selftest.py`.

## One worker for the Python guards

Mode `pre` runs the Python guards of the `hooks` folder one after another in one
worker process (`pre_dispatch.py`). A new Python process for each guard took most
of the time of a call. Each guard file runs unchanged, and its answer is the same.

- The worker runs only the guards in `IN_PROCESS_GUARDS`, and only when the
  `hooks` folder holds `hook_io.py`. `git-safety-guard.sh`, the files of
  `claude_hooks_dir`, `english_only` and the repo hooks keep their own process.
- After each guard, the worker puts back the environment, the folder, the
  arguments, the import path and the standard streams.
- A worker that ends early or sends a bad answer gives a deny.
- The worker and all programs that its guards started are in one process group.
  The limit of one guard, the total limit and a signal end that group.

`YW_AGY_SUBPROCESS_GUARDS=1` in the environment of `agy` turns the worker off.
Use it to compare the two ways when a guard gives an odd answer. The self-test is
`./hooks/tests/agy-pre-dispatch-selftest.py`.

## Self-check

```bash
python3 agy/probe.py [--plugin-dir <folder>] [--token <text>]
```

It asks the installed setup one test question. It runs the `PreToolUse` command
of the installed `hooks.json` with one shell call, `echo yw-probe`, on a scratch
git repo outside the home folder, using an isolated temporary `HOME` and
`USERPROFILE` whose `settings.json` trusts that scratch repo without touching
the user's real `~/.gemini/antigravity-cli/settings.json`. The one hook of that repo denies it with the
reason `yw-probe`. Nothing runs the call. It then runs the same command in a
scratch copy of the plugin folder, with a `hook.py` that ends with status 1, and
needs the [fixed answer](#the-fixed-answer). Exit `0` means that both answers
came back. Else it exits `1` and prints what it got, also when a run does not
end within 30 seconds. The default folder is `plugin_dir` of `harness.json`.

The check runs at two places:

- `--apply` of the `global` scope (also with `--scope all`) runs it after all
  files and the sync state are written. A failed check exits `4`, "applied, but
  the self-check failed", and the written files stay. Conflicts give exit `2`,
  also when the self-check does not pass. `--check`, `--dry-run`, a refused run
  (`3`) and a run that a conflict stops (`2`) run no check.
- A worker start with agent `antigravity` runs it first (`orca/loop/start.sh`,
  `skills/space-cleanup/start_worker.py`). A failed check starts nothing.
- A start of such a worker on another computer runs it there in place of here:
  `python3 agy/probe_remote.py --on <environment>`.

The remote run needs one clone of this repo on that computer, known to its Orca.
It opens a terminal in that clone and runs `probe.py --token <random>`, which
adds the line `yw-probe-result <passed or failed> <version> <sha256 of the
token>`. It reads that line, closes the terminal, and keeps no record. It exits
`1` with the reason when the check failed, no line came within 90 seconds, the
hash is incorrect, the clone is older than the first version with `--token`, the
computer does not answer, or it has no clone or more than one.

## What each file does

| File | Does |
|---|---|
| `harness.json` | Declarative paths, skill discovery rules, hook defaults, and safe settings |
| `preamble.md` | Header added above synced rules explaining `agy` tool mapping and active guards |
| `rules.py` | Fence-aware rule splitter, idempotent writer, and `agy -> cc` reassembler |
| `hook.py` | Global `agy` lifecycle adapter (`SessionStart`, `PreInvocation`, `PostInvocation`, `PreToolUse`, `PostToolUse`, `Stop`) plus dynamic repo `.claude/settings.json` dispatch |
| `sync.py` | Unified bidirectional CLI entrypoint |
| `installed.py` | Which copies of the repo may apply, the clone command, the hook spec, and the installed files |
| `yw_shell.py` | Installed before `hook.py`, beside it: which shell to start, and how to read the answer of a guard. When it does not load, `hook.py` denies each tool call and names the file |
| `tool_calls.py` | Installed beside `hook.py`: turns one `agy` tool call into the payloads for the guards. When it does not load, `hook.py` denies each tool call and names the file |
| `repo_root.py` | Installed beside `hook.py`: finds the folder whose repo hooks apply to a call and enforces `trustedWorkspaces` trust and two-way worktree checks. When it does not load, `hook.py` denies each tool call and names the file |
| `repo_hooks.py` | Installed beside `hook.py`: selects trusted repo `.claude/settings.json` hooks, formats skipped-hook notices, validates and expands `command` + `args` argv lists, and runs repo hook commands. When it does not load, `hook.py` denies each tool call and names the file |
| `pre_dispatch.py` | Installed beside `hook.py`: runs the Python guards of mode `pre` in one worker process. When it does not load, `hook.py` denies each tool call and names the file |
| `context_hook.py` | Installed beside `hook.py`: the call of one hook whose text goes to the model. The PreInvocation and PostInvocation modes call it for the context hooks, and `post` for the file size notice |
| `probe.py` | The self-check of the installed setup |
| `probe_remote.py` | Runs `probe.py` on a paired computer and reads its result |
| `sync_state.py` | 3-way hash classification, strict JSON pre-validation, atomic writes, daily backups |
| `sync_global.py` | Scope 1 (`global`): rules, dynamic skill discovery, plugin install, MCP, safe settings |
| `sync_optional.py` | Optional user-local file handling (`english_only`, optional rule sources, drop ownership, marker protection, `harness.local.json`) |
| `sync_scopes.py` | Scopes 2, 3, and 4 (`bots`, `agents`, `repos`) |
| `install.py` | Thin compatibility wrapper calling `sync.py --apply --scope global` |

Self-tests:

```bash
./hooks/tests/agy-harness-selftest.py
./hooks/tests/agy-repo-hook-trust-selftest.py
./hooks/tests/agy-repo-args-hook-selftest.py
./hooks/tests/agy-sync-selftest.py
./hooks/tests/agy-junction-selftest.py
./hooks/tests/agy-sync-optional-selftest.py
./hooks/tests/agy-install-guard-selftest.py
./hooks/tests/agy-probe-selftest.py
./hooks/tests/agy-windows-start-selftest.py
./hooks/tests/agy-pre-dispatch-selftest.py
```

## Repo hook workspace trust

`agy/hook.py` executes repository `.claude/settings.json` hooks (`PreToolUse`,
`PostToolUse`, `PostToolUseFailure`, `Stop`) only for trusted workspaces.
String-form handlers (when `"args"` is absent or `null`) run through `sh -c`
with `CLAUDE_PROJECT_DIR` passed solely through the subprocess environment, so
shell metacharacters in a repository path stay inert inside quoted
`"${CLAUDE_PROJECT_DIR}/..."` hooks. Handlers with a non-null `"args"` list
(including `[]`) expand `${CLAUDE_PROJECT_DIR}` and `$CLAUDE_PROJECT_DIR` (at
identifier boundaries) once per argv element and execute directly through
`yw_shell.decided` with the same `cwd`, `CLAUDE_PROJECT_DIR`, and `timeout=20`
(with process-group termination in `PreToolUse`, matching the string form;
`PostToolUse` and `Stop` use the same `timeout=20` without a process group),
skipping `sh -c`. Missing or empty `"command"` with `"args"` present, non-list
`"args"`, or non-string items in `"args"` fail closed on `PreToolUse` and warn
on `stderr` and skip on `PostToolUse` and `Stop`. On Windows, explicit `.bat`
and `.cmd` targets are rejected in `args`-form hooks; `CreateProcessW` appends
`.exe` only for bare command names without an extension, so `.bat` and `.cmd`
shims fail to start without a shell (`deny` on `PreToolUse`, `stderr` warning on
`PostToolUse` and `Stop`).

- **Trust source and exact match:** `agy/repo_root.py` reads trust solely from
  top-level `trustedWorkspaces` in `~/.gemini/antigravity-cli/settings.json`.
  Repo files (such as `.handrail.toml` or `.claude/settings.json`), current
  working directory files, and hook stdin payloads never grant trust. Symlinks
  are resolved on both sides (`Path.resolve()`, plus `os.path.normcase` on
  Windows), and non-string, empty, or relative entries are ignored. Matching is
  exact on the resolved workspace top level (no prefix match). Missing,
  unreadable, malformed, non-object, or non-list settings treat all workspaces
  as untrusted and emit a concise `stderr` warning when the file exists.
- **Linked worktrees (two-way check from trusted witnesses):** When `root` has
  no direct entry in `trustedWorkspaces`, `root/.git` is inspected solely as an
  untrusted hint to locate existing trusted witnesses (main worktree, bare
  common dir, or registered worktrees found by scanning all
  `common/worktrees/*/gitdir` entries; `git` calls are capped at 3 witnesses,
  while the directory scan is uncapped). Each witness runs
  `git -C <witness> worktree list --porcelain` and
  `git -C <witness> rev-parse --git-common-dir` with `GIT_*` stripped and a
  bounded timeout. Trust requires `root.resolve()` in the resolved worktree
  list, `(root / ".git").is_symlink() == False` checked before `resolve()`
  (and `(root / ".git").resolve() == root.resolve() / ".git"`, covering
  Windows junctions too), and a two-way match against the witness's `<common>`:
  a linked worktree's `root/.git` file must point to `<common>/worktrees/<id>`
  whose `gitdir` file resolves back to `root/.git`, or the main worktree's
  `root/.git` directory must equal `<common>`.
- **Witness failure or timeout:** On a failed or timed-out witness `git` call,
  the next candidate witness is tried (up to 3). When all candidate witnesses
  fail or time out, the adapter fails closed to untrusted: a trusted worktree
  then skips its own `PreToolUse` guard with only a fixed `stderr` warning,
  while global guards continue normally.
- **Explicit limits:**
  - A forged `.git` file placed at a stale unpruned worktree path that names
    that exact stale `<id>` still passes (the same limit as placing untrusted
    content directly inside a trusted path).
  - A checkout whose own `.git` is a symlink requires its own direct entry in
    `trustedWorkspaces` (direct entries are checked first).
  - A linked worktree of a `--separate-git-dir` clone is undiscovered via
    `root/.git` when only the main clone is trusted (a trusted sibling worktree
    can still witness it); add it directly to `trustedWorkspaces` otherwise.
  - Because matching is exact on the workspace top level, trusting a subfolder
    leaves the repo top untrusted, and a nested git clone inside a trusted
    directory stays untrusted.
  - Workspace trust is per repository or worktree. Checking out an outside
    branch inside an already-trusted worktree runs that branch's
    `.claude/settings.json` hooks; inspect external branches in a separate
    untrusted clone.
- **Skipped-hook visibility:** `PreToolUse`, `PostToolUse`, and `Stop` never
  execute untrusted repo hooks and write a fixed one-line warning to `stderr`
  without quoting untrusted file text. `SessionStart` injects a fixed
  `systemMessage` via `injectSteps` when an untrusted workspace defines hooks
  in `.claude/settings.json`. `PostToolUse` appends a fixed notice via
  `overwriteResult` when `data.get("result")` is a string (combining with
  `module-size.py`'s notice when both apply) and falls back to `stderr`
  otherwise. Because `agy`'s documented `PostToolUse` hook input omits the
  original `result` string, targeting an untrusted repo from another starting
  directory reaches `stderr` only when `result` is absent.

## Optional user-local files on secondary hosts

In `dev-loop`, `agy/harness.json` marks `~/.claude/hooks/english-only.py`
(`paths.english_only.optional_when_uninstalled`) and user-local rule sources
(`~/CLAUDE.md`, `~/.claude/CLAUDE.md` in `rules.optional_sources`) as optional
on fresh secondary hosts:

- If installed `paths.json` does not yet record a non-null `english_only` path
  and `~/.claude/hooks/english-only.py` is absent, global sync skips it with a
  visible warning (`WARNING: optional english_only guard absent, skipped`) in
  both `--check` and `--apply`. Once `paths.json` points to `english_only`, a
  missing file fails with exit `3`.
- Missing required repository hooks under `hooks/` always fail with exit `3`.
- Drops in `rules.drop` are mapped to their source in `rules.drop_sources`.
  An unmatched drop is skipped only when its own optional source is absent;
  stale drops for present sources or unowned drops still fail with exit `3`.
- Before skipping an absent optional rule source, sync checks existing
  `yw-owner-*.md` files for a `yw-sync:source` marker for that source. If
  found, sync exits `3` so rule text and `agy`-side edits are never silently
  discarded.

### A host with its own drop list

A host can have a `~/CLAUDE.md` that never held the shipped drop line. There,
the bare command exits `3`. Put the list for that host in
`~/.config/yw-workflow/harness.local.json`:

```json
{"rules": {"drop": []}}
```

- `rules.drop` is the only permitted key. Its list replaces the shipped list on
  that host. An empty list means that the host has no lines to drop.
- Each entry is one line of text, and must match the start of a line in a rule
  source that exists. A stale entry exits `3`, also when `~/CLAUDE.md` is absent.
- Any other key, a wrong type, or malformed JSON exits `3` before any write.
- The path can be a link to a regular file, e.g. in a dotfiles repo. A broken
  link, or a path that is not a regular file, exits `3`.
- Sync reads the file only with the shipped `agy/harness.json`. A custom
  `--config` is used as it is, and the local file does not change it.
- When the file is in use, the report of the `global` scope has the line
  `global:local_config - rules.drop from <path>`.

To move a host from `--config` to the local file:

1. Write the local file. If the custom config also changes other keys, keep
   `--config`, because the local file cannot hold them.
2. Run `python3 agy/sync.py --check --scope global`. It exits `1`, because the
   installed `paths.json` still names the custom config.
3. Run `python3 agy/sync.py --apply --scope global` one time.
4. Run the check again. It exits `0`.

## Profiles

- **`dev-loop`** (default): full bidirectional Claude Code and `agy` sync across
  global rules, skills, plugin hooks, MCP, settings, bots, agents, and repos.
- **`core-bot`**: non-coding Orca bot kit. Runs cleanly with no `~/.claude/`
  directory and no `~/CLAUDE.md`. Manages only `~/.gemini/`, `~/.handrail.toml`,
  `~/.yw-models.json`, and the target bot home. Preserves `SOUL.md`,
  `MEMORY.md`, user `skills.json` entries, `useG1Credits`, and Vertex AI / GCP
  auth keys. Enables core guards (`no_email_send`, `pii_env_guard`,
  `model_rule`, `context_handoff`, `bot_handover`, `bot_delegation_guard`, `branch_name_guard`, `run_length_guard`) in `~/.handrail.toml` while
  disabling coding, PR-review, handoff, and prose hooks (`em_dash`,
  `negation`, `git_safety`, `require_review`, `ai_attribution`, `zsh_traps`,
  `issue_first_guard`, `handoff_freshness`, `handoff_shape`, `ste_guard`, `english_only`,
  `slack_language`). Defaults `--preset` to `agy-3tier` and `--skills` to
  `orca-bot,needs-you,eli5,need-me,handoff,grill`, skipping any skill absent
  on disk. `core-bot` does not install `language-fit`. Pass
  `--skills orca-bot,needs-you,eli5,need-me,handoff,grill,language-fit` to add
  it.

## Four scopes

1. **Global**: bidirectional owner rules (`~/CLAUDE.md`, `~/.claude/CLAUDE.md`
   and `~/.gemini/config/rules/yw-owner-*.md`) plus custom rules, dynamic skill
   discovery (preserving user `skills.json` entries and `inherits`, honoring
   `skillOverrides: "off"`, and linking new `agy` skills back to
   `~/.claude/skills/`), plugin install into `~/.gemini/config/plugins/yw-harness/`
   (leaving Orca's `~/.gemini/config/hooks.json` untouched), per-server MCP sync
   with SHA-256 hashing and zero secret storage, and safe settings merge
   preserving billing keys (`useG1Credits`).
2. **Bots**: discovers local Orca bots via `orca bot list --json` (or
   `~/.orca/bots/*/bot.json` fallback), manages `.agents/rules/agy-notes.md`,
   audits and repairs skill symlink parity, retires uncustomized legacy copies
   of `.agents/bot_hook.py` once `yw-harness` is active while preserving
   customized copies, and reports Claude-only references without editing
   `SOUL.md` or `MEMORY.md`.
3. **Agents**: loads `tools/yw_models.py` when present, checks start scripts
   for hardcoded `--agent claude` or model flags, and audits Orca automations.
4. **Repos**: discovers repos via `orca repo list --json`, separates active
   repos from `_archive` and `_vendor`, confirms global `SessionStart` and
   dynamic `.claude/settings.json` hook dispatch cover repo rules and hooks
   with clean `git status`, reports unbridged `.claude/skills/` and
   broken symlinks, and tracks `CLAUDE.md` and `AGENTS.md` divergence.

## Freshness triggers

- `agy/hook.py session-start` checks watched global files against
  `sync-state.json` on every `agy` startup. By default it warns once when drift
  appears. Setting `"auto_sync_fast_forward": true` in `harness.json` enables
  automatic fast-forward sync while still stopping on conflicts.
- `agy/hook.py session-start` does not inject repo `CLAUDE.md`: `agy` reads
  `AGENTS.md` itself. It warns, with the repo path and the fix, when a repo has
  no `AGENTS.md`, or when `AGENTS.md` is a symlink or holds only a file path. It
  still injects
  `.claude/rules/*.md` and lists unbridged `.claude/skills/`.
- `hooks/agy-repo-bridge.py` runs on Claude Code `SessionStart` (`startup|clear`)
  to inject repo `AGENTS.md`, `GEMINI.md`, `.agents/rules/*.md`, and unmirrored
  `.agents/skills/` and run the same fast drift check.
- `agy/hook.py` runs `context-handoff.py` and `bot-handover.py` on `PreInvocation`,
  `PostInvocation`, and `Stop`, plus `bot-handover.py` on `SessionStart` and
  `PreToolUse` (`Bash`), reading `agy` `PLANNER_RESPONSE` token counts,
  resolving model context windows from `tools/models.json` and
  `agy/harness.json`, storing `agy` state under `~/.gemini/yw-harness-state/`,
  and failing open on missing or malformed transcripts.

## Limits (checked on agy 1.5.23)

- `--dangerously-skip-permissions` removes the sandbox and ignores `ask` rules.
  `deny` rules and hooks still apply.
- `english-only` skips files under `/tmp` and `~/obsidian`, the same as in
  Claude Code.
- The Claude-only `claude-mem` Memory rule is omitted from generated `agy`
  rules on purpose and restored automatically on `agy -> cc` sync.

## Repo rules: one file and its copy

`CLAUDE.md` is the one file you edit. `AGENTS.md` is a committed,
byte-identical copy of it, so Claude Code and `agy` read the same text. It is a
copy and not a symlink because git with `core.symlinks=false` (seen on Windows)
checks out a symlink as a text file that holds only `CLAUDE.md`.

To adopt this in another repo, run these at the repo root on a new branch.

If the repo has `CLAUDE.md` and no `AGENTS.md`:

```bash
cp CLAUDE.md AGENTS.md
git add CLAUDE.md AGENTS.md
```

If `AGENTS.md` holds the rules and `CLAUDE.md` is only `@AGENTS.md` (or is
absent):

```bash
git mv -f AGENTS.md CLAUDE.md
cp CLAUDE.md AGENTS.md
git add CLAUDE.md AGENTS.md
```

If both files hold rules, first move the text of `AGENTS.md` into `CLAUDE.md`
by hand. Then run the first block.

If `AGENTS.md` is a symlink:

```bash
git rm -f AGENTS.md
cp CLAUDE.md AGENTS.md
git add AGENTS.md
```

Then add this check to the repo's existing pre-commit hook and CI test run:

```bash
cmp -s CLAUDE.md AGENTS.md || { echo "AGENTS.md differs from CLAUDE.md: run cp CLAUDE.md AGENTS.md"; exit 1; }
```

## Where agy reads (checked on agy 1.5.23)

Sources: <https://antigravity.google/docs/rules.md>, `/skills.md`, `/hooks.md`,
`/permissions.md`, `/sandbox.md`, `/cli/reference.md`, and the bundled guides
under `~/.gemini/antigravity-cli/builtin/skills/agy-customizations/docs/`.

| What | Path |
|---|---|
| Global rules | `~/.gemini/AGENTS.md`, `~/.gemini/GEMINI.md`, `~/.gemini/config/AGENTS.md`, `~/.gemini/config/GEMINI.md`, `~/.gemini/config/rules/*.md` |
| Repo rules | `AGENTS.md`, `GEMINI.md`, `.agents/rules/*.md`, from the start folder up to the repo root |
| Settings | `~/.gemini/antigravity-cli/settings.json` |
| Skills | `.agents/skills/`, `~/.gemini/config/skills/`, `~/.gemini/config/skills.json` |
| MCP | `~/.gemini/config/mcp_config.json`, or a plugin's `mcp_config.json` |
| Hooks | `.agents/hooks.json`, `~/.gemini/config/hooks.json`, a plugin's `hooks.json` |
| Plugins | `~/.gemini/config/plugins/<name>/` |
