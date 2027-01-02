# Hooks, CI guards, and config

The detail behind the hooks table in [`README.md`](../README.md).

## Model rule

The presets for `model-rule.py` live in `tools/models.json`, and the active user
choice lives in `~/.yw-models.json`. A repo config cannot change them. Manage
them with `yw-models`:

```bash
yw-models show
yw-models use claude
yw-models use agy-week --until 2026-12-07
yw-models use agy-week --dry-run
yw-models set worker claude sonnet medium terminal
yw-models tier orchestrator high
yw-models reset worker
yw-models reset
yw-models trial start builder-ab
yw-models trial status
yw-models trial stop
```

Each preset maps nine roles (`cli`, `orchestrator`, `bot`, `plan`, `grill`,
`worker`, `reviewer`, `subagent`, `automation`) to `agent`, `model`, `effort`
and `surface`, and `yw-models show` prints a `QUOTA` column (`agy` or
`anthropic`) from `agent_quotas` in `tools/models.json`.

`pinned_roles` in that file overrides every preset for `worker`
(`claude/sonnet/medium/terminal`). `reviewer` auto-pairs to the opposite model
family from `worker` via `reviewer_pairing`: Claude-family workers (including
third-party Claude on Antigravity) pair to
`antigravity/gemini-4-hydrogen/medium/terminal`, and non-Claude workers pair to
`claude/sonnet/medium/terminal`. An explicit `reviewer` override, a scoped
`reviewer` override, or `role_pools.reviewer` wins over automatic pairing. When
a `worker` failover would auto-pair `reviewer` onto the exhausted quota,
`apply_failover` also writes a non-exhausted `reviewer` override that stays
until `yw-models reset reviewer` (or `yw-models reset`). The `worker` and
`reviewer` entries of a preset are the specs that a failover moves to. The presets:

- `claude`: real Claude Code using the Anthropic subscription. Bots run on Opus
  chat, `cli`, `orchestrator`, `plan` and `grill` run on Opus terminal,
  `worker` runs on Sonnet at `medium` effort in terminal, `reviewer` and
  `subagent` run on Sonnet terminal, and bot automations follow their bot
  (`--agent bot`).
- `agy-claude`: Claude models inside Antigravity using `agy` quota. `bot` and
  `automation` run Antigravity `claude-opus-5-5-high` in chat (bot automations
  follow their bot), `cli`, `orchestrator`, `plan`, `grill` (and `Plan`
  subagents) run Antigravity `claude-opus-5-5-high` in terminal, `worker` runs
  Antigravity `claude-sonnet-5-5-high` at `medium` effort in terminal, and
  `reviewer` and `subagent` run Antigravity `claude-sonnet-5-5-high` in
  terminal. Syncs `~/.gemini/antigravity-cli/settings.json` to
  `Claude Opus 5.5 (High)`.
- `agy-week`: `bot` and `automation` run Antigravity
  `gemini-pro-orchestrator-neon` in chat (bot automations follow their bot),
  `worker` and `reviewer` run Antigravity `gemini-4-hydrogen` at `medium`
  effort in terminal, `subagent` runs Antigravity `gemini-4-hydrogen` at `high`
  effort in terminal, and `cli`, `orchestrator`, `plan`, `grill`, and `Plan`
  subagents run Antigravity `gemini-4-neon` at `high` effort in terminal.
  Because `subagent` and `Plan` use Gemini, `hooks/model-rule.py` lets
  lingering Claude Code `Agent` calls pass without rewriting `model` to a
  Gemini ID. Per-bot exceptions can also be configured under `bots` in
  `tools/models.json`.
- `agy-3tier`: 3-tier Antigravity preset. Tier 1 (`bot`, `automation`) runs
  Antigravity `gemini-pro-orchestrator-neon` in chat (`automations_follow_bot: true`).
  Tier 2 (`plan`, `grill`, `orchestrator`, and `Plan` subagents) runs
  Antigravity `gemini-4-neon` at `high` effort in terminal. Tier 3 (`cli`
  and `subagent`) runs Antigravity `gemini-4-hydrogen` at `high` effort
  in terminal (`worker` and `reviewer` run at `medium` effort), syncing
  `~/.gemini/antigravity-cli/settings.json` to `Gemini 4 Hydrogen (High)`.

`yw-models` also syncs the `cli` role to `~/.claude/settings.json` or
`~/.gemini/antigravity-cli/settings.json` (using display model mappings from
`tools/models.json`), validates target JSON before writing, creates at most one
`<file>.bak-YYYY-MM-DD` backup per day, preserves unrelated keys (including
billing flags), and skips unchanged writes. `use`, `set`, `tier`, `reset`, `trial start`, and `trial stop` all accept `--dry-run`. `yw-models trial start builder-ab` runs a 10-start alternating `worker` trial for `twenty`, logs each trial or failover start to `$BOT_HOME/logs/builder-ab.log` (e.g. `~/.orca/bots/yw-workflow/logs/builder-ab.log`), and returns to the active preset after 10 starts. Trial arms alternate strictly by start order regardless of ticket kind, so compare ticket kinds from the log afterwards.

Workspace names map to roles: `orchestrator-...`, `orch-...`, `coordinator-...`
and `coord-...` are `orchestrator`, `cli-...` is `cli`, `plan-...` is `plan`,
`grill-...` is `grill`, `review-...` is `reviewer`, `loop-...` accepts `worker`
or `reviewer`, and every other workspace is `worker`. A model alias (e.g.
`sonnet`) also accepts a full id of its family (`claude-sonnet-...`). The hook
accepts both Claude Code payloads (`Bash`, `Monitor`, `Agent`) and agy payloads
(`run_command`, `manage_task` with `Action="send_input"`, `send_command_input`,
`invoke_subagent`), supports `--agy` JSON output, and exports `evaluate()` and
`check_agy()` for `agy/hook.py`. When `--until YYYY-MM-DD` is set, the hook and
start scripts fall back to the earlier preset on that date; run `yw-models use
<preset>` then to update CLI defaults, Orca automations and bot settings.
Switch the hook off with `[rules] model_rule = false` in `~/.handrail.toml`.
A worker steps up as its PR collects non-`PASS` review verdicts. The `escalations` map in `tools/models.json` sets the ladder for each model. At `rounds >= 2` the effort goes to `high`. At `rounds >= 4`, or when the blocking count fails to fall across 3 consecutive rounds, the worker moves to the frontier model. The `antigravity:claude-sonnet-5-5-high` ladder has only the model step. To allow an escalated worker, prefix the command with `YW_ESCALATE=<owner/repo>#<pr-number>`. `hooks/model-rule.py` checks that the PR repo matches the target workspace repo, recounts trusted reviewer verdicts with `gh` (failing closed on errors), and allows only the exact step that the history has earned. A `PASS` does not reset the round count: work that used 4 rounds keeps escalating. The prefix is for a start that you type. `orca/loop/start.sh` escalates by itself: `yw-models flags worker --pr <n>` or `--ticket <n>` with `--repo <owner/repo>` counts the same rounds (of the PR, or of the `Parent PR: #<n>` line of the ticket). An escalated start takes no trial slot. A failover override wins over every step.

### Scoped overrides

User state in `~/.yw-models.json` accepts an optional top-level `"scoped_overrides"` list (repo-local `.yw-models.json` stays ignored) to grant role exceptions for a specific repository, directory prefix, worktree prefix, or project while keeping global defaults strict elsewhere:

```json
{
  "scoped_overrides": [
    {
      "id": "sample-web-sonnet",
      "note": "Use Sonnet workers in example-org/sample-web",
      "until": "2026-12-31",
      "match": {
        "repo": "example-org/sample-web",
        "cwd_prefix": "~/.orca/bots/sample-bot"
      },
      "roles": {
        "worker": {
          "agent": "claude",
          "model": "sonnet",
          "effort": "high",
          "surface": "terminal"
        }
      }
    }
  ]
}
```

- **Schema:** Each rule requires `"match"` (non-empty keys from `repo`, `cwd_prefix`, `worktree_prefix`, `project`; string or non-empty list for OR matching within a key, AND across keys) and `"roles"` (non-empty keys from `cli`, `orchestrator`, `plan`, `grill`, `worker`, `reviewer`, mapping to a 4-field spec or non-empty list of specs), plus optional `"id"`, `"note"`, and `"until"` (`YYYY-MM-DD`).
- **Precedence:** Failover overrides win over `"scoped_overrides"`. Otherwise, the first active matching rule that defines the requested role wins over global overrides, pinned roles, active trials (which stay skipped and unadvanced), role pools, and presets. `yw-models flags <role> --repo <owner/repo>` applies the stepped ladder to the winning scoped spec (`rounds >= 2` -> `high`; `rounds >= 4` or a 3-round non-falling streak -> frontier model). The hook checks the exact earned step.
- **Expiration and preservation:** Rules with `today >= until` drop out of active `"scoped_overrides"`, while active rules still apply even when top-level `"until"` expires. `yw-models use`, `set`, `tier`, and `reset` preserve `"scoped_overrides"`.
- **Fail-closed behavior:** Malformed entries, unsupported roles, invalid `repo` matchers (such as `example-org/.git`), or broad prefixes (such as `/`, `/tmp`, `/var`, `~`, `$HOME`, or `$HOME` parents) raise `ValueError` in `yw_models.resolve()`, causing `load_effective(strict=False)` to fall back to catalog defaults. Unresolvable runtime scopes (ambiguous bare `--repo` names, remote `worktree_prefix`, `--pairing-code`-only remote lookups, or dynamic `cd $DIR` / `cd -` / `pushd` / `popd` commands) fail closed.

## Hooks

Each exists because a rule broke and prose was not enough. They come with the
plugin path only.

| | | |
|---|---|---|
| **git-safety-guard.sh** | PreToolUse, each Bash command (it ends early when no letter case of `git` is left after quote marks, `\` and `$` are removed), and `PowerShell(*git*)` | Blocks commits straight to `main`, hook bypasses (`git commit -n`, a command-line setting of `core.hooksPath` and a false `commit.gpgsign` are three), a commit whose repository a `GIT_` variable picks (use `git -C <folder>`), and each push that changes `main` or `master` ([The push rule](#the-push-rule)), and warns on tree moves in a dirty working tree. A shell with no script argument that gets git text from a here-string or a pipe is checked on the raw text. A command with a `$'...'` quote that holds no backslash is also read with no `$` on that quote, and either reading can refuse it. A command that takes too long to check is refused. `-n` is not seen inside `bash -c`, `eval`, a here-string or piped text, or in a git alias. |
| **no-write-guard.py** | PreToolUse, `Bash` and `PowerShell` | Issue #922. In a bot home or an Orca terminal, refuses a `gh` or `git push` write to a repo in `[no_write]`, and a write whose target it cannot read. The owning bot writes only with the owner's yes. See [No-write list](#no-write-list) for the rules and [What it cannot stop](#what-it-cannot-stop). |
| **branch-name-guard.py** | PreToolUse | Blocks non-conforming branch names in `git checkout -b`/`-B`/`--orphan`, `git switch -c`/`-C`/`--create`/`--force-create`/`--orphan`, `git branch` create/move/copy, `git worktree add -b`/`-B`/`--orphan`, `git push` of a new branch with no upstream on the remote (existing remote branches stay allowed), `gh issue develop`, and `orca worktree create` without a conforming `--branch`. Pattern and exceptions live solely in `hooks/branch_names.json` (`<type>/<ticket>-<slug>` or `<type>/<slug>`, 3-6 word lowercase kebab-case slug up to 50 chars; exceptions: `main`, `master`, `docs/handoff-*`, `archive/*`, `dependabot/*`, `release-please--*`, `release-please/*`, `gh-readonly-queue/*`). A branch already on the remote keeps its old name in a command that starts it from `<remote>/<same name>` and in `orca worktree create`. Known misses: branches created by external scripts, git aliases or wrappers (`wt`, `lazygit`), or subprocess calls inside `python3 -c` / `ssh`. Switch: `[rules] branch_name_guard`. |
| **require-code-review.py** | PreToolUse | Blocks `gh pr merge <number>` on a large PR whose head diff has no strict review (see `review-gate`). Large means 25+ changed lines outside prose, or a changed file that has no line number (see [The size of a pull request](#the-size-of-a-pull-request)). The PR is looked up in the repo the command targets (`cd`, `-R`, a PR URL, `GH_REPO`) rather than the folder the session started in. A merge it finds and cannot tie to a literal PR and repo is blocked with a request for `-R owner/repo`. It reads the merge from the command text, so a command that only mentions one with a number is judged as a merge, and a merge with no number is invisible to it (#17). Override: `export SKIP_REVIEW_GATE=1;` in front of the command, announced on stderr when honored. A repo in `[local_review]` is refused each merge, see [Local review reports](#local-review-reports). |
| **loop1-plan-guard.py** | PreToolUse | Blocks starting work on a ticket that has not passed Loop 1 plan review, as `tools/loop1_verdict.py` decides: the ticket must be open, must not carry `needs-plan-review`, and its newest verdict comment must be a `PASS` from the Reviewer app. It checks `gh issue develop <n>` (`-R`/`--repo` also counts before the subcommand), branch or worktree creation (each branch-making `git` form that `branch-name-guard.py` reads, through the shared `hooks/branch_cmd_reader.py`, and `orca worktree create`) whose name carries a ticket number, and `gh pr create` or a `gh api` POST to `repos/<owner>/<repo>/pulls` with 25+ changed lines outside prose, or with a changed file that has no line number, which must close a passing ticket in the repo of the pull request or in another repo of the same owner, e.g. `Closes myorg/workspace#5` in `myorg/service` (see [The size of a pull request](#the-size-of-a-pull-request)). Text in an HTML comment closes no ticket. A second pull request for a ticket that the first one closed needs that ticket open again, or a new ticket. Docs and plan branches (`docs/handoff-*`, `chore/*-plan*`, `plan-*`, `grill-*` and similar) are exempt. With `--branch`, only the branch name can make `orca worktree create` exempt. A `gh api` pull request whose `head` cannot be read must close a passing ticket. With `--input`, `body`, `head`, and `base` come from that file only, because `gh` sends `-f`/`-F` fields in the URL query string. Any GitHub error or odd data fails closed. `loop1-plan-guard.py check-pr <pr> [-R owner/repo]` runs the pull request rule in CI. Override: `export SKIP_LOOP1_GATE=1;` in front of the command, never honored in CI. Switch: `[rules] loop1_plan_guard`, off only from `~/.handrail.toml`; a repo `.handrail.toml` cannot turn it off. Wired into `agy` through `agy/hook.py` and the `core-bot` profile. |
| **no-email-send.py** | PreToolUse, `Bash` and connector tools (`mcp__*`) (plus `agy` `pre`) | Blocks mail sends and lets drafts pass. See [The mail check](#the-mail-check). |
| **no-ai-attribution.py** | PreToolUse | Keeps AI-generation footers, session URLs and the triage skill's AI disclaimer out of anything people read, commit messages included. Also blocks a co-author trailer at an anthropic.com address. A co-author trailer that names a person passes. It also reads the message file of a git or gh command. The file must be named after its own flag (`-F path`, `--file`, `--body-file`, `--notes-file`, `--input`, or `flag=path`). For gh, it also reads `key=@path`. When such a flag reads `-`, it reads a `<` or `<>` file. It does not read piped input. The hook must also find the file. It reads the file as it is before the command runs, even when the same command writes or changes it. This is a best-effort check. CI also scans some published text: see [CI guards](#ci-guards) below. |
| **run-length-guard.py** | PreToolUse, `Bash` | Issue #1123. Refuses a command that loops over seeds, a fuzz loop, and a fuzz run with no short time limit. See [Run length](#run-length). Switch: `[rules] run_length_guard`. |
| **chrome-keychain-guard.py** | PreToolUse, guards action | A headless Chrome start with no `--use-mock-keychain` can open a macOS keychain window. Refuses such a start in a Bash command, in a script file that the command runs, and in a written or edited code file. Refuses a library option that removes the switch. Details: "Chrome keychain guard" below. Switch: `[rules] chrome_keychain`. |
| **zsh-trap-guard.py** | PreToolUse | The Bash tool runs commands under zsh. Blocks an unbraced `$name:` before a letter zsh reads as a modifier (`$s:refs` applies `:r`, so write `${s}:refs`), and `for v in $VAR`, which zsh does not split into words. Ignores single-quoted text and quoted heredocs. Switch: `[rules] zsh_traps`. |
| **tmp-body-guard.py** | PreToolUse | Every session shares `/tmp`. Blocks `gh pr create\|edit\|comment\|review`, `gh issue create\|edit\|comment` and `git commit` when the `--body-file`, `-F` or `--file` path sits directly under `/tmp`, `/private/tmp` or `$TMPDIR` with no random part, e.g. `/tmp/pr.md`. Allows a `mktemp` name, an unresolved variable, a path under `/private/tmp/claude-*/`, a path outside the temp dirs, and inline text. The docstring lists what it misses. Switch: `[rules] tmp_body_path`. |
| **issue-template-guard.py** | PreToolUse | Blocks `gh issue create\|new` and `gh api` POST `repos/.../issues` calls missing `## ELI5` or required `.github/ISSUE_TEMPLATE/` sections (`.md` headings, bold-key templates, and `.yml`/`.yaml` Issue Forms, rejecting untouched default/placeholder text). Resolves local checkouts first (`cwd`, `origin`, `projects.json`) and falls back to one bounded `gh api graphql` lookup with a 1-hour cache. Built-in exempt labels (`tracker`, `wayfinder:map`, `wayfinder:grilling`, `wayfinder:ticket`) skip template-specific sections while keeping `ELI5` mandatory. When a body includes a `## Files` or `### Files` section (outside code fences and HTML comments), also blocks issues listing more than 4 deduplicated non-test source files matching `module_size_lib.CODE_SUFFIXES` (excluding `tests/`, `test_*.py`, `*_test.py`, `*-selftest.*`, `*.test.*`, `*.spec.*`, and directories ending in `/`) unless a structured exemption (`Split exemption:`, `Cannot be split:`, `Mechanical rename:`, or `Mechanical deletion:` followed by at least 15 non-whitespace characters of rationale) is present outside fences and comments; atomicity checks skip `tracker`, `layer`, `type:tracker`, `type:layer`, `wayfinder:*`, repo `exempt_labels`, and titles starting with `Tracker:`, `Layer:`, or `Map:`. Known misses: `gh api graphql` `createIssue`, `gh issue edit --body`, scripts/aliases, `--recover`, and remote-only `.handrail.toml` settings when no local checkout exists. Settings: `[rules] issue_template_guard` and `[issue_template_guard] exempt_labels`, `label_templates`, `default_template`. |
| **pr-template-guard.py** | PreToolUse | Blocks `gh pr create` (including `--fill*` without `--body`/`--body-file` and `--draft`), `gh pr edit` when `--body`/`--body-file` is passed, `gh api` POST `repos/.../pulls`, and `gh api` PATCH `repos/.../pulls/<n>` when a `body` field is passed, whenever `## ELI5` or required repository PR template sections (`.github/`, repo root, or `docs/`, single file or `pull_request_template/*.md`) are missing, empty after comment stripping, heading-only without prose, bare placeholders, or exact untouched boilerplate. Resolves local checkouts first (`cwd`, `origin`, `projects.json`) and falls back to one bounded `gh api graphql` lookup with a 1-hour cache. Checklist-only sections require the heading to be present with content while keeping unchecked `- [ ]` boxes valid. Sections marked `(optional)` / `[optional]` or listed in `[pr_template_guard] optional_sections` are skipped; `exempt_labels` skips repo template sections while keeping `## ELI5` mandatory. Known misses and limits: `gh api -X PATCH repos/<owner>/<repo>/issues/<n>`, `gh api graphql` `createPullRequest`/`updatePullRequest`, interactive `--web`/`--editor` without `--body`/`--body-file`, scripts/aliases, remote-only repos skipping remote `.handrail.toml`, `default_text` checking exact-section match while partially filled template lines pass, and `tools/pr_eli5.py` requiring `## ELI5` as the first heading in CI while the global hook accepts `ELI5` at any position. Settings: `[rules] pr_template_guard` and `[pr_template_guard] exempt_labels`, `optional_sections`, `default_template`. |
| **slack-language.py** | PreToolUse | Off by default. When on, blocks an `orca slack post` in command position whose arguments, or the file `--text-file` names, hold a character in a disallowed script (default: the CJK set). Follows `cd`, `pushd`, and `popd` in the command for relative `--text-file` paths, caps file reads at 40,000 characters, ignores non-shell heredoc bodies and non-command mentions, and blocks `--text-file -`, `/dev/stdin`, and `/dev/fd/0`, because a hook cannot read stdin. Known misses: the final message of a Slack-woken turn is not a tool call, so this hook never sees it, and `orca-final-language.py` covers it only on the owner's machine. It also misses text the shell makes at run time (`$VAR`, `$(cat file)`), `sh -c`, and `orca bot reply`. Settings: `[rules] slack_language` and `[slack_language] disallowed` (a non-empty map of script names to non-empty `[first, last]` code point ranges. Empty or inverted ranges fall back to the default). |
| **model-rule.py** | PreToolUse, `Bash` and `Agent` | Holds the agent, model, effort and surface of each role. The presets and `~/.yw-models.json` are in [Model rule](#model-rule). Blocks `orca orchestration worker-start` without `--terminal` (unless the role surface is chat, or `--on`/`--environment` targets a remote server, and its flags match), `orca orchestration send --chat new` (case-insensitive `--chat` / `--chat=` before `--`, directing callers to CLI terminal workers or Home Chat while allowing `--chat home`, UUIDs, `--help`/`-h` in option position, and `--chat new` in non-option text), an `orca worktree create --agent` or `orca agent launch` whose `--agent`, `--model`, `--effort` or `--surface` disagrees with its role, a bot automation edit or create that disagrees with the active preset (passing `--agent bot` or edits with no agent/model/effort flags), and a `fork` subagent. Sets the `model` of every other Agent call with `updatedInput`. In auto mode Claude Code can deny a changed call once, and the same call sent again passes. It reads a start where the shell runs it (skipping leading global flags `--json`, `--full`, `--environment`, and `--pairing-code`), and treats comments, quoted text and non-shell heredocs as data. A bot with a `[orca_bot.worker_models.<bot>]` table in the user config may also start workers with exactly that agent, model and effort, through `worker-start` without `--terminal`, `worktree create` and `agent launch`, with `--surface terminal` or no `--surface`. The folder where the session started names the bot (`CLAUDE_PROJECT_DIR` in Claude Code, the payload `cwd` in `agy`), so a `cd` changes nothing. Workspaces with another role, e.g. `review-...`, keep their rule. A wrong entry prints one line, and the normal rule applies. Known misses: a command inside a script file, a start that another program runs (e.g. `python3 -c`, `ssh`), a shell alias, `orca terminal create --command ...`, a project automation, and Workflow tool agents. Switch: `[rules] model_rule`, in the user config only. |
| **pii-env-guard.py** | PreToolUse, `Write`, `Edit`, `MultiEdit`, `NotebookEdit`, `Bash` | Issue #406. Blocks newly added real email addresses, GCP billing account IDs, concrete GCP service account addresses, private key headers, raw API token prefixes, and hardcoded concrete assignments to sensitive env keys (such as `GCP_PROJECT`, `BILLING_ACCOUNT`, `SERVICE_ACCOUNT`, `API_KEY`, `SECRET_KEY`, `AUTH_TOKEN`, `PASSWORD`). Diff-aware on `Edit` and `MultiEdit` (each edit on its own) so leaving or removing existing lines passes. Allows placeholder domains (`example.com`, `example.edu`, `example.org`, `example.net`, `localhost`, `invalid`, `test`), standard noreply addresses, `000000-000000-000000`, template variables (`${VAR}` / `$VAR`), and `.env.example` placeholders. Skips `/tmp/` scratch files and untracked `.env` / `.env.local` files for direct writes (a `.env` link counts only when the file it leads to is also an untracked local env file), while blocking `git add` or `git commit` of `.env` / `.env.local`. Scans `git` and `gh` write commands, their message files (`-F`, `--body-file`, `--file`, `--notes-file`, `--input`), and Bash file redirects or heredocs. Reads wrapper programs (e.g. `env`, `timeout`, `command`) and runs the same check on the script of an `sh`, `bash` or `zsh` `-c` call and of `eval`. Returns PreToolUse `permissionDecision: "deny"` JSON naming only matched categories and never echoing raw matched values. Known misses: writes inside scripts or interpreter calls with no shell redirect, `cp`/`mv` copies, message file paths held in shell variables, and a command inside a double-quoted string (e.g. `echo "$(git add .env)"`). Settings: `[rules] pii_env_guard` (default on; only `~/.handrail.toml` may switch it off) and `[pii_env_guard] allow_patterns` (optional regex list for verified non-sensitive constants). |
| **module-size.py** | PostToolUse, `Write`, `Edit`, `MultiEdit`, `NotebookEdit` (plus `agy` `post`) | Issues #654 and #1015. The file size notice. It runs after the file is saved and counts its lines (`len(text.splitlines())`). For a code file with more lines than `split_trigger` (default `350`) it gives one fixed notice to the model in `additionalContext`: the path, the line count, both limits, keep the change, split the file only when the task creates it or changes the structure of the code, and do not join lines, remove comments or blank lines, or write the file in another form. It refuses nothing and always exits 0. A configuration error is reported in `additionalContext`. In `agy`, `post` runs it for each edit call that succeeded and puts the notice after a text result in `overwriteResult`. With no text result it answers `{}`, prints the notice on stderr, and the model gets no notice. Plan review, pull request review and CI can refuse. A repository with no CI size check gets the size check from the pull request reviewer. Reads `.handrail.toml` `[module_size]` (`split_trigger`, `hard_ceiling`) and `Module size limit: N lines` from root `CLAUDE.md` and `AGENTS.md`. Switch: `[rules] module_size` (default on; disabled in `core-bot` profile). |
| **light-mode-only.py** | PreToolUse, `Write`, `Edit`, `MultiEdit`, `NotebookEdit` | Issue #693. Enforces light mode only on UI, web, styling, script, Python chart, and Jupyter notebook writes (`Write`, diff-aware `Edit`/`MultiEdit` including batched `edits`, and `NotebookEdit`/`.ipynb`). Blocks `@media (prefers-color-scheme: dark)`, dark theme selectors and attributes (`data-theme="dark"`, `data-color-scheme="dark"`, `.dark-theme`, `.dark-mode`, `.theme-dark`, `html.dark`, `:root.dark`), `color-scheme` values and `<meta name="color-scheme">` tags containing `dark`, strict boundary-checked Tailwind `dark:` utilities, `darkMode`, and `@custom-variant dark`, `matchMedia('(prefers-color-scheme: dark)')`, Playwright/Puppeteer `colorScheme: 'dark'`, theme toggle identifiers, page-inversion `invert(...)` + `hue-rotate(180deg)` or root-scoped `invert(...)` filter hacks, and dark chart themes (Plotly `plotly_dark`, Matplotlib `dark_background`, ECharts `echarts.init(..., 'dark')`, Vega-Embed `vegaEmbed(..., { theme: 'dark' })`, Altair `themes.enable('dark')`). Exempts light-mode CSS tokens, decorative dark banners with white logo filters, compact JS theme maps and ternaries, accessibility media queries, non-UI files, vendored/built directories, Python test/lint files, and `light-mode-only.py` itself. Settings: `[rules] light_mode_only` (on by default; only `~/.handrail.toml` may switch it off) and `[light_mode_only] allow_dark_mode`, `allow_paths` (validated repo-relative POSIX paths or globs against the target repo `.handrail.toml`). |
| **claude-md-guard.py** | UserPromptSubmit, Stop | Blocks em-dashes, negation-then-correction, and prose questions where checkboxes are required. |
| **handoff-freshness.py** | SessionStart (`startup`, `clear`), Stop | On a work branch whose net diff from trunk changes real files, reminds it to write the PR body's `## Handoff notes` section, and warns any work branch (a detached HEAD included) whose net diff changes the handoff file (`docs/HANDOFF.md` by default). On trunk (`main`, `master`, or what `origin/HEAD` names) or a `docs/handoff-*` branch, catches work piling up against an untouched handoff file. Also catches a handoff file that lacks the `## Start here` block, has a block that does not open with the current block in skill `handoff` (naming the first line that differs), still opens with an "end of a session" preamble, or has a handoff-named `.md` tracked outside `docs/` (unless it matches `[handoff] stray_allowlist` or is the configured `[handoff] path`). It also warns on an empty block. When it cannot read the plugin's copy, it says the check did not run. At SessionStart it runs only this shape check, and on a real shape problem tells the session to look for an open PR that changes the handoff file and, with none, to migrate the file as its first task, before it takes a ticket. A "check did not run" warning on its own omits the reshape help and first-task step. A resumed or compacted session is left alone. Where each warning appears: at SessionStart, `HANDOFF SHAPE` goes into the session's context as `additionalContext`. At Stop, `HANDOFF SHAPE`, `HANDOFF NOTES` and `HANDOFF STALE` go out as Stop `additionalContext` JSON on stdout, once per session per warning variant. The full rule is in [DECISIONS.md](DECISIONS.md), 2026-11-16 (#125). Settings: `[rules] handoff_freshness` (branch and stale checks), `[rules] handoff_shape` (shape, stray-file, and dead-path checks; only `~/.handrail.toml` may switch either off), `[handoff] path`, and `[handoff] stray_allowlist`. Override: `SKIP_HANDOFF_CHECK=1`. A repo in `[local_review]` gets no check, see [Local review reports](#local-review-reports). |
| **context-handoff.py** | PostToolBatch, UserPromptSubmit, Stop (plus `agy` `PreInvocation`, `PostInvocation`, `Stop`) | Winds a session down when its context passes 30% of its model's context window, the owner's setting, and again at every 10% of the window past that: 300k, then every 100k, on a 1M window, and 60k, then every 20k, on a 200k window. The window comes from the model id on the last assistant or `agy` `PLANNER_RESPONSE` message, looked up in config and `tools/models.json` (with `agy/harness.json` `antigravity_default_window`). Opus (except Opus 4.5), Sonnet, Fable, Mythos 5, Haiku 5, and Gemini / Antigravity models get 1M. Opus 4.5, earlier Haiku models, and any unlisted model get 200k. The notice tells the model to start no new work, spawn no subagents, let running ones finish for at most 15 minutes, then write the handoff and tell the user to start a fresh session. After the 15 minutes, with no handoff written, a second notice says to save what each running subagent has, stop it, and write the handoff now. Blocks one Stop per notice while `docs/HANDOFF.md` is untouched since the notice, on any branch or worktree. Inside the 15 minutes, a Stop with a subagent or workflow still running is let through. No other background task counts, e.g. the notice's own `sleep` timer, a monitor or a teammate. Known limits: it cannot see a branch's notes in a PR body, or anything in a folder that is not a git repo, so there the deadline notice and the one block always arrive. The hook instructs and the model acts: it stops no subagent itself. Reads the size from the last assistant message's usage (or `agy` `PLANNER_RESPONSE` token fields) in the transcript. Main thread only. Settings: `[rules] context_handoff` and `[context_handoff] first_percent`, `step_percent`, `grace_minutes`, `windows`, `default_window` in `.handrail.toml`. |
| **bot-handover.py** | SessionStart (`startup`, `clear`), UserPromptSubmit, PostToolBatch, PreToolUse (`Bash`) (plus `agy` `session-start`, `PreInvocation`, `PostInvocation`, `pre`) | Issues #336 and #458. Acts only in an Orca bot Home Chat: a main-thread session whose folder is `~/.orca/bots/<name>/` with `bot.json`, and that `orca bot chats --all --json` marks `self` and `home`. Workers, the owner's own sessions and the bot's other chats (e.g. automation runs) get nothing. On `SessionStart` in a bot home containing `bot.json` and `SOUL.md`, gives a three-line `Needs you` contract (issue #756: the boss bot, a bot under a boss, or no boss (none set, or the bot is on `independent_bots`), from the user-level `[orca_bot] boss_bot` / `boss_bot_names` / `independent_bots` or `YW_BOSS_BOT`; a bot or repo config is never read for it), and injects non-empty `memory/HANDOFF.md` (regular non-symlink file inside `memory/`, capped at 16 KB with untrusted-note framing), skipping non-Home-Chat sessions when distinguishable and failing open on CLI timeouts. The handover limit is the wind-down line of `context-handoff.py`: `[context_handoff] first_percent` (30) of the model's context window, 300k tokens on a 1M window. From `near_percent` (80) of it, and only when the chat is at least `min_hours` (4) old, the next turn gets a notice; at or past the limit the notice comes whatever the chat's age. Until a fresh non-symlink non-empty handoff (`handoff_glob`, default `memory/HANDOFF.md`) newer than the chat's start exists and `MEMORY.md` names it, the notice asks to archive any prior snapshot into `memory/archive/handoff-<YYYY-MM-DD-HHMMSS>.md`, rewrite `memory/HANDOFF.md` in place, and keep at most one undated pointer line in `MEMORY.md` (`- Current Home Chat handover: memory/HANDOFF.md`), without naming `orca bot new-chat`. After that, it asks to deliver any owed owner reply first, then run `orca bot new-chat` when no owner reply is owed (also once on PostToolBatch). On PreToolUse (`Bash`), calling `orca bot new-chat` is guarded once per turn against missing handoffs or pending owner replies. A reply-first block is owed for the newest prompt that asks for an answer, until a reply or send goes out after it. Orca notes, Stop-hook feedback, task notifications, skill bodies, compaction summaries, and `status`, `worker_done` and `merge_ready` mail add no reply duty and remove none. A reply behind a pipe or `;` counts only with Orca's success line, and a failure line in the same output cancels it. When the 2 MB transcript read is cut and holds only notes, it blocks once. The reply-first block fails open: when the hook cannot write its state file, `new-chat` passes, because a block it cannot remember would repeat on every retry. After `new-chat`, Orca marks the old chat closed, so the hook says nothing more there. When `orca bot chats` fails, the notice still comes with a line saying how the bot can check. Settings: `[rules] bot_handover` and `[bot_handover] near_percent`, `min_hours`, `handoff_glob`. |
| **bot-delegation-guard.py** | PreToolUse (`*`), UserPromptSubmit (plus `agy` `pre`, `PreInvocation`) | Issue #499. Enforces the 3-tier bot delegation rule in a Bot main session (`cwd` under `~/.orca/bots/<bot>/` with `bot.json`, overridable via `YW_ORCA_BOTS_DIR` or `ORCA_BOTS_DIR`). Excludes subagents (`agent_id`, `parentConversationId`, `parent_conversation_id`) and CLI terminal workers (non-bot `cwd`, `term_*` in `ORCA_TERMINAL_ID`, or `ORCA_TASK_ID`). Rule 1 blocks `Write`, `Edit`, `NotebookEdit`, `agy` edit/write tools, and mutating or git-writing shell commands (`git commit`, `push`, `add`, `checkout`, `switch`, `merge`, `rebase`, `cherry-pick`, `reset`, `clean`, `apply`, `stash`, `rm`, `mv`, `pull`, `tag`, `branch -d/-D/-m`, `rm`, `mv`, `cp`, `mkdir`, `touch`, `chmod`, `tee`, `sed -i`, `perl -i`, and `>`/`>>` redirects) targeting `~/code/*` (resolving `~`, `$HOME`, relative paths, and symlinks), while allowing read-only script invocations (`python3 ~/code/yw-workflow/tools/yw_models.py ...`, `bash ~/code/yw-workflow/orca/loop/start.sh ...`, `python3 ~/code/yw-workflow/agy/sync.py ...`). Rule 2 caps direct `~/code/*` reads (`Read`/`Grep`/`Glob`, `read_file`/`grep_search`/`find_by_name`/`list_dir`, and shell read commands) at 2 per turn and denies the 3rd, directing the bot to `invoke_subagent` with `TypeName="research"`. Rule 3 caps non-allowlisted tool calls at 4 per turn and denies the 5th. Both per-turn counters reset on `UserPromptSubmit` or a new transcript user turn, stored under `YW_HARNESS_STATE_DIR` or `~/.claude/state/bot-delegation-guard/`. Allow-listed and excluded from the 4-call cap: `orca bot *`, `orca orchestration *`, `orca worktree ps`/`create`/`set`/`rm` (including `"${ORCA_CLI_COMMAND:-orca}"`), `skills/slack-post/post.sh`, `skills/needs-you/ask.sh`, the bot's own `memory/*` and `MEMORY.md`, conversation scratch directories (`~/.gemini/antigravity-cli/brain/*/scratch/*` and `.../orca/chat-scratch/*`), and delegation/meta tools (`Agent`, `invoke_subagent`, `AskUserQuestion`, `ask_question`, `update_steps`, `exit_plan_mode`, `enter_plan_mode`, `send_message`). Off-switch: `~/.claude/.bot-delegation-guard-off` or `[rules] bot_delegation_guard = false` in `~/.handrail.toml`. |
| **memory-write-guard.py** | PreToolUse, `Write`, `Edit`, `MultiEdit`, `NotebookEdit` (plus `agy` `pre`) | Issue #759. On `MEMORY.md` in a bot home: every saved bullet must survive the write, and every new bullet (`-`, `*`, `+`), and every new plain line that reads as a rule or work state, must pass length, work-state, prefix and provenance checks. A prompt that holds Orca mail, an Orca notice or a harness notice never counts as the owner confirmation. Only the boss bot writes `Rule (global):`. `Bash` is out of scope. Switch: `[rules] memory_write_guard`. |
| **bot-needs-you-guard.py** | Stop (plus `agy` `Stop`) | Issue #766. In a bot main session only (subagents and workers pass): blocks a turn that asks the owner to decide something in chat only, and a boss bot turn that mails a peer while its matching `Needs you` item stays open (mail to a bot on `independent_bots` does not count). Blocks at most twice per turn. Switch: `[rules] bot_needs_you_guard`. |
| **bot-relay-sync-guard.py** | PreToolUse, `Bash` (plus `agy` `pre`) | Issue #764. In the boss bot home only: blocks `orca orchestration send --to bot:<peer>` that names none of that peer's open `Needs you` items. Pass `--item <n>`, or write `item:<n>` in the body. `--type status` passes, and so does mail to a bot on `[orca_bot] independent_bots`. Switch: `[rules] bot_relay_sync_guard`. |
| **needs-you-atomicity-guard.py** | PreToolUse, `Bash` and `PowerShell` (plus `agy` `pre`) | Checks `orca bot item set` (`--status needs-you`, `--status needs_you`, or `--ask` without `--status`) and `needs-you/ask.sh` (including the basename of `$ORCA_CLI_COMMAND`, `$env:ORCA_CLI_COMMAND`, `$(...)` captures, and PowerShell `$var = ...`). Allows multiple separate `--ask` flags on one card. Refuses multiple questions (ASCII `?` or full-width U+FF1F), sequential list items, or multi-decision bundlers packed inside a single `--ask`, any unquoted question mark in `--comment`/`--comment-file` alongside `--ask`, or two or more unquoted question marks in `--comment`/`--comment-file` when `--ask` is omitted. In `--comment` and `--comment-file`, questions inside code, quotes, blockquotes, or example parentheticals are skipped; in `--ask`, only code, URLs, one leading badge, and example parentheticals are skipped (quoted questions inside `--ask`, such as `--ask 'The log says "Retry?" every minute. Disable that job?'`, are refused). `ask.sh` runs the full check on file content at runtime; for a direct `orca` call, non-heredoc/non-redirect stdin (`--comment-file -`), `/dev/stdin <<EOF`, and files written in the same command (same-command writes detected for `>`/`>>` redirects only, including unrelated `true >> file`) are never checked at `PreToolUse` time, while `--comment-file - < file` and symlinked `--comment-file` targets are read. Bundles in `--ask` or `--comment` with at most one `?` and no recognized list marker or bundler pass. Comment context lists, `--option` labels, and `--multi` pass. Warns and allows on unexpected error. Switch: `[rules] needs_you_atomicity_guard`. |
| **unpushed-branches.py** | SessionStart (`startup`, `clear`) | Lists each local branch that has commits no remote has, with its ahead count and last commit subject, so reviewed work left unpushed is seen. Newest first, at most 10, then a count of the rest. Leaves out `main`, `master`, the branch `origin/HEAD` names, a branch whose tip is the head of an open or merged PR or an ancestor of it, and a branch whose tip another unpushed branch contains (of two branches on one tip, the first stays). Prints nothing in a repo with no remote on GitHub. When a git read fails, prints one line that says the check could not run and why. One `gh pr list` call. When `gh` is missing, fails, or takes over 3 seconds, no branch is left out for a PR, the other rules and the cap still apply, and each line is marked "PR unknown". The 3-second limit is for `gh` only, so a hung GitHub can add about 3 seconds to session start. Each git call has its own 15-second limit. |
| **plugin-lag.py** | SessionStart (`startup`, `clear`) | Prints one line when the installed copy of the plugin is older than its marketplace, with the two versions and the update command: `claude plugin marketplace update <marketplace> && claude plugin update <plugin>@<marketplace>`, then a restart. "Latest" is the higher of the marketplace clone's work tree and its `origin/HEAD`. The hook also starts a detached `git fetch` in the clone and does not wait for it, so a new release shows one session later. Silent when current or newer, outside a `plugins/cache` folder (e.g. `--plugin-dir`), and when a file it reads is missing or broken. Always exits 0. Added after the installed copy fell 16 versions behind on 2026-11-24. |
| **no-write-repos.py** | SessionStart (`startup`, `clear`, `resume`, `compact`) (plus `agy` `session-start`) | Issue #893. In a bot home (`~/.orca/bots/<name>/`) or an Orca terminal (`ORCA_TERMINAL_HANDLE` is set), adds the no-write rule and the listed repos to the session. This hook only shows the rule. `no-write-guard.py` refuses the write. See [No-write list](#no-write-list). |
| **agy-repo-bridge.py** | SessionStart (`startup`, `clear`) | Bridges repository `AGENTS.md`, `GEMINI.md`, `.agents/rules/*.md`, and unmirrored `.agents/skills/` into Claude Code when `CLAUDE.md` does not already import or mirror them (capping each file at 24 KB), and compares `~/.gemini/yw-harness-state/sync-state.json` hashes to report global Claude Code / `agy` drift. The drift notice names the installed `sync_script` of the primary clone, or says to run it from your primary clone. It warns at each session start while the installed agy `hook.py` or `hooks.json` differs from the plugin, or the Python that `hooks.json` names does not start. Always fails open. |

One companion guard script lives in `hooks/` for non-plugin callers rather than `hooks/hooks.json`:

- **no-close-needs-owner.py** (`.github/actions/guards/`): blocks PR bodies that use GitHub auto-closing keywords (`close`, `fix`, `resolve`) against tickets carrying `needs-owner`, `wayfinder:grilling` or `needs-plan-review`.

## The mail check

- **no-email-send.py** (Claude Code PreToolUse on `Bash` and `mcp__*` through `hooks/hooks.json`, and `agy` PreToolUse via `agy/hook.py` and `agy/sync_global.py`): blocks MCP mail send tools, Gmail SMTP hosts, and Gmail send commands in Bash (`gws gmail +reply`, `messages/send`) while allowing drafts, searches, and reads. Honors `[rules] no_email_send` in `.handrail.toml` (only `~/.handrail.toml` can switch it off). A call that it cannot read is refused.
  - Issue #1088. A command can mention a mail send only when the full Bash call is simple, and each program in it is known. `hooks/shell_text.py` is the allowlist for simple text: plain words, quotes, `$NAME`, separators, `2>&1`, `>/dev/null`, and `$(...)` outside quotes to a depth of 5. The known programs are `grep`, `rg`, `ls`, the git commands in `GIT_PROSE`, the `orca` commands in `ORCA_PROSE`, and the helpers in `HARMLESS`. A `git`, `rg` or `sort` command keeps its exemption only when no argument can name a program to run: the flags in `RUNS_PROGRAM`, a `$NAME`, or a `$(...)`.
  - The mail send commands of the `orca` CLI are the data in `ORCA_MAIL_SEND`. `orca gmail draft` (also with `--reply-to` or `--forward`), `search`, `read` and message text stay allowed. An unknown flag before the subcommand, a flag that lacks its value, or a flag value that the shell expands ends the exemption. So does an assignment such as `FOO=/orca` in the place of the program.
  - All other text is one piece with no exemption, e.g. another redirect, a brace, a backslash, a comment, a `$'...'` quote or an unclosed quote. The guard checks it as written, with its `$'...'` escapes decoded and each such string cut at its first zero byte, and with no quotes. A coded character in a `$'...'` quote denies a call that names Gmail or a send word. Use two calls, or put the text in a file. If one of the two modules is missing, each Bash call is denied.
  - A message heredoc can mention a mail send, e.g. `git commit -F - <<'EOF'` or `git commit -m "$(cat <<'EOF' ... )"`. It must be the full call: one `git commit` with only the flags in `COMMIT_FLAGS`, or one `orca` command in `ORCA_PROSE`. The end word must be quoted, stand last on its line, and close the body alone on its own line. Text after the `$(cat ...)` form must stay on the line that closes it. In that form each `)` in the body needs its `(` on the same line with no quote between them, because bash 3.2 can end the substitution there. The SMTP host rule still reads the body.

## The push rule

`git-safety-guard.sh` refuses each agent push that changes or deletes `main` or
`master` on a remote. The destination branch and the push address decide. A
force flag is not needed. `hooks/git_push_rule.py` finds the parts of a command
that push. `hooks/git_push_text.py` reads their options and operands.
`hooks/git_push_target.py` decides what each push changes.

- The guard reads branch names, full refs, `HEAD`, deletions, several names,
  `--all`, `--mirror`, `--branches`, the push settings, git aliases, and text in
  `bash -c`, `sh -c`, `eval` and `$(...)`.
- With `-c`, the script of a shell is its first operand, after each option and
  its value, e.g. `bash -c -o pipefail '<script>'`. When a variable can hold
  options, e.g. `bash $OPTS '<script>'`, the guard reads each later word as a
  script.
- `git send-pack` and `git subtree push` follow the same destination rule.
  Name the branch: with no branch name, or with `--stdin`, they are refused.
  Put each variable in quotes, e.g. `-P "$DIR"` and `"$SHA:refs/heads/x"`:
  without quotes it can make more than one word, so the push is refused.
  A `git subtree` command that does not push is permitted.
- When the guard cannot tell the destination branch, it refuses, e.g.
  `git push origin "$BRANCH"`. Give the branch name.
- A push of a work branch is permitted, and so is
  `git push --delete origin <work branch>`.
- A push that changes `main` is permitted only when each real push address is a
  repository inside a temp folder of the computer, after each link is followed.
  Tests use this. The temp folders are the temp folder of the user and `/tmp`.
  On Windows it is the temp folder of the user (`%TEMP%`).
- That permit is for a push that is a command on its own: `git`, `-C`, `-c`,
  `push`, and `2>&1`. It is not for `send-pack` and `subtree push`. A force
  push to `main` stays refused.
- The address is an absolute path, or `file:///` with no host and no `%`.
- A temp folder does not count when it is the root of a disk, or when the home
  folder is that folder or is inside it.
- On Windows, give the address as `C:/...`. A `/tmp/...` or `/c/...` address is
  refused.
- `git --git-dir`, `--work-tree`, `--namespace`, `--config-env`, `--repo` and a
  `GIT_DIR` or `GIT_CONFIG*` variable refuse a push. Use `git -C <folder>`.

The rule is a hook of Claude Code and `agy`. Also turn on branch protection for
`main` on GitHub.

## A guard that gives no answer

Seven guards have a time limit and a failure rule on each `PreToolUse` entry in
`hooks/hooks.json`: `"timeout"` and `"onFailure": "block"`. When one of them
gives no answer, Claude Code refuses the call.

| Guard | Time limit |
|---|---|
| `git-safety-guard.sh` | 60 seconds |
| `loop1-plan-guard.py` | 120 seconds (one GitHub read can take 60 seconds) |
| `model-rule.py` | 45 seconds |
| `no-email-send.py` | 60 seconds |
| `no-write-guard.py` | 60 seconds |
| `pii-env-guard.py` | 60 seconds |
| `require-code-review.py` | 120 seconds (one step can take 90 seconds) |

A guard decides with exit code 0 or 2. Each of these is a failure:

- The guard cannot start (e.g. its file or `python3` is not there).
- The guard ends with another exit code (e.g. a crash).
- The guard passes its time limit.
- The guard prints JSON that Claude Code cannot read.

Limits:

- The setting needs Claude Code 2.1.295 or later. Check with `claude --version`.
- It covers these seven guards only. The other hooks do not change.
- A guard with an `if` filter starts only for a command that matches the filter.
- A merge command, or a command that starts work on a ticket, can pass its time
  limit when GitHub is slow. It is then refused.
- agy does not read these two values. agy keeps its own limits.

### Each call is refused

A guard that cannot run refuses each call that starts it:

| Guard | Calls that are refused |
|---|---|
| `git-safety-guard.sh` | each `Bash` call, and each `PowerShell` call whose text holds `git` |
| `loop1-plan-guard.py` | each `Bash` call |
| `model-rule.py` | each `Bash`, `PowerShell` and `Agent` call |
| `no-email-send.py` | each `Bash` call and each connector tool call |
| `no-write-guard.py` | each `Bash` and `PowerShell` call |
| `pii-env-guard.py` | each `Bash` and `PowerShell` call, and each file edit |
| `require-code-review.py` | each `Bash` and `PowerShell` call |

`SKIP_LOOP1_GATE=1` does not help when `loop1-plan-guard.py` cannot start, or
crashes while it reads the command. Do the repair in a terminal, not in Claude
Code.

1. Turn the plugin off. No guard of this plugin runs until step 4.

   ```bash
   claude plugin disable yw-workflow@yw-workflow
   ```

2. Find the cause. These two programs must answer:

   ```bash
   python3 --version
   jq --version
   ```

3. Get the newest plugin:

   ```bash
   claude plugin marketplace update yw-workflow
   claude plugin update yw-workflow@yw-workflow
   ```

   When the version is the same and a file is damaged, install it again:

   ```bash
   claude plugin uninstall yw-workflow@yw-workflow
   claude plugin install yw-workflow@yw-workflow
   ```

4. Turn the plugin on, then start new sessions.

   ```bash
   claude plugin enable yw-workflow@yw-workflow
   ```

### A session that is older than an update

An update can remove the plugin folder that an older session uses. The guards of
that session then cannot start, so each call they check is refused. Start a new
session.

## Windows

This section covers `git-safety-guard.sh` under Git Bash and the four blocking
Python guards. The next section covers the PowerShell tool.

The Python guards are `require-code-review.py`, `no-ai-attribution.py`,
`model-rule.py` and `pii-env-guard.py`:

- On every OS, they read `gh.exe`, `git.exe`, `orca.exe` and `orca.cmd` as
  `gh`, `git` and `orca`, and read the call as UTF-8, with or without a byte
  order mark.
- On every OS, they read a quoted full path to `gh`, `git` or `orca` as the bare
  name where a command starts. A path that is an argument stays as it is.
- On Windows, the letter case of `GH.EXE`, `GIT.EXE`, `ORCA.EXE` and
  `ORCA.CMD` does not count.
- On every OS, a guard that crashes on a call that it checks blocks the call.
- On Windows, they open a `/c/...` or `/tmp/...` path as the folder it names.
- On Windows, the temp folder is scratch for `pii-env-guard.py`, as `/tmp` is.
  `Write`, `Edit` and `NotebookEdit` into it pass.
- `loop1-plan-guard.py` uses the same runner. The program names, the quoted
  paths, the UTF-8 reading and the crash rule above apply to it too.
- For these guards, Windows means that Python runs on Windows, or that
  `YW_HOOK_WINDOWS=1` is set.

The shell guard:

- The guard needs Git for Windows, `jq` and `python3` on `PATH`. Check in Git
  Bash with `jq --version && python3 --version`.
- When `jq` cannot read the call, or on Windows `python3` cannot, it blocks a
  command that says `git ... commit` or `git ... push`. A git alias such as
  `git cm` passes then.
- On every OS, `git.exe` counts as `git`.
- On Windows, a Git Bash path such as `/c/code/x` or `/tmp/x` is read as the
  Windows folder it names. The agent still runs the original command.
- Windows means `OSTYPE` is `msys` or `cygwin`. `YW_HOOK_WINDOWS=1` turns the
  same reading on for tests. It cannot turn it off.
- `.gitattributes` keeps LF line ends where `core.autocrlf` is true. In an older
  clone, a file that did not change keeps CRLF. Clone again to fix it.

## PowerShell

The same five guards also run for the `PowerShell` tool. `hook_io.py` reads the
call as a Bash command before a guard sees it. The agent still runs the
original command.

It reads these forms: `Set-Location`, `sl`, `chdir`, `Push-Location` and
`Pop-Location`, `-Path` and `-LiteralPath` after them, backslash paths, the call
operator `&`, the braces of `if ($?) { ... }`, a backtick at the end of a line,
`` `n ``, `` `t `` and `` `r ``, here-strings and comments.

Under `agy` on Windows, a shell call has the tool name `Bash`, and its text is
PowerShell. The adapter marks the call with `command_shell: powershell`, also
for `model-rule.py --agy`. `hook_io.py` then reads the text in the same way, one
time, and the five guards and `loop1-plan-guard.py` see it. A workflow script is
marked `command_shell: python`, and its text stays as written. The other guards
read the text of a marked call as written.

Limits:

- It does not parse PowerShell. A brace ends a command, but it does not follow
  variables, script blocks or your own aliases.
- `SKIP_REVIEW_GATE=1` in the command text does nothing from PowerShell, also
  under `agy` on Windows. Set the variable in the environment that starts Claude
  Code or `agy`.
- The git guard starts for each command whose text holds `git`. A PowerShell
  variable in a push destination refuses the push.
- In Claude Code, the other blocking hooks do not run for the `PowerShell` tool
  (#843).

## Self-tests

Run every hook self-test locally (and in CI via `.github/workflows/ci.yml`):

```bash
(for t in ./hooks/tests/*-selftest.*; do "$t" || exit 1; done)
```

Individual tests (including `./hooks/tests/no-email-send-selftest.py` and `./hooks/tests/no-close-needs-owner-selftest.py`) live in `hooks/tests/`.

Wire them in one place only. Wiring the same hook here and in
`~/.claude/settings.json` fires it twice and halves its block budget.

Retire any legacy `~/.claude/settings.json` `PostToolUse` entry for
`~/.claude/hooks/module-size.py` once `hooks/module-size.py` is active through
the plugin, because `hooks/hooks.json` runs the file size notice at
`PostToolUse`, and `agy` runs it in `post`.

`git-safety-guard.sh` matches the literal string `git `. A wrapper (`wt`,
lazygit, a Makefile target) runs git as a subprocess and every rule stops
applying, so adding one means adding its command names to the hook in the same
commit.


## CI guards

A hook protects one machine. Anyone who skips the install, sets
`TEAMAI_HOOKS_DISABLED=1`, or clones on a fresh laptop is unguarded, and nothing
says so. The same rules run server-side as a composite action, so a team gets
them as a required status check:

```yaml
# .github/workflows/guards.yml in any repo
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

Keep this in its own file. Do not add `pull_request_review` to a workflow that
skips a required test job on review events: GitHub counts a skipped job as a
passing check. The action accepts `pull_request` and `pull_request_review`, and
fails on every other event, `pull_request_target` included.

Pin a release tag in place of `@main` so a change here cannot alter what a
consumer's required check enforces.

Then name `guards` as a required context in branch protection, or the check is
advisory and a failing run merges anyway.

The action takes no inputs, so no rule can be switched off. A selector gated on
a substring match turns one typo into a job that skips every step and reports
success, which is what the first two versions of this action did. Each rule
still scopes itself to what it reads, so a PR touching only `.py` files scans no
prose and the review check carries the run.

Changed-file collection tracks the unfiltered PR file count separately from
non-removed paths (`status != "removed"`). An empty API response (`0` unfiltered
files) fails the step with an error naming the empty response. A deletion-only
PR (`> 0` unfiltered files, all removed) passes with an explicit log message
stating that every changed file was a deletion, leaving `yw-changed.txt` empty
so prose and attribution file scans skip cleanly.

The action assumes a Linux runner. `xargs -a`, `xargs -d` and process
substitution are what the steps are built on. Its scratch files go in
`$RUNNER_TEMP`, which is job-scoped, so two jobs on one self-hosted runner do
not overwrite each other's file lists.

| Rule | What it reads | What fails the job |
|---|---|---|
| `claude-md` | changed `.md` and `.txt` files | an em-dash or a negation-then-correction in prose, with code fences exempt |
| `no-ai-attribution` | the PR body, changed prose files, and the messages git wrote on the PR's commits (from the API, at most 250) | a generation footer, a session URL (which includes a `Claude-Session:` trailer), the triage skill's AI disclaimer, or a co-author trailer at an anthropic.com address |
| `no-close-needs-owner` | the PR body (outside fenced code blocks and inline code) and each closed ticket's labels via the GitHub API | a GitHub auto-closing keyword (`close`, `closes`, `closed`, `fix`, `fixes`, `fixed`, `resolve`, `resolves`, `resolved`) targeting `#n`, `owner/repo#n`, or an issue URL whose ticket carries `needs-owner`, `wayfinder:grilling` or `needs-plan-review` (write `Refs #n` instead), or a failed issue lookup |
| `loop1-gate` | the PR body, the PR's changed files, and each closed ticket's state, labels and comments, via `hooks/loop1-plan-guard.py check-pr` | a large PR (see [The size of a pull request](#the-size-of-a-pull-request)) that closes no ticket in the same repo, or in another repo of the same owner, outside HTML comments, or closes a ticket that is not open, that carries `needs-plan-review` or whose newest plan verdict is not `PASS` from `yiming-reviewer[bot]`, or an unreadable answer. The step reads tickets with `github.token`, so a ticket in another repo must be readable with that token. |
| `review-gate` | the PR's changed files (paginated `gh api`) and `tools/review_verdict.py` | a large PR (see [The size of a pull request](#the-size-of-a-pull-request)) with no `COMMENTED` review whose first line is `PASS` from `yiming-reviewer[bot]` on the current PR head diff. An approval, `CHANGES_REQUESTED`, `BLOCK`, `REVIEW`, a PASS from the author, a stale head diff or a base branch change at or after the PASS fails. So does an unreadable answer (`unknown`), which the local hook only warns about |
| `chrome-keychain` | changed code files (`chrome-keychain-guard.py scan`) | a headless Chrome start with no `--use-mock-keychain`, or a library option that removes the switch (see [Chrome keychain guard](#chrome-keychain-guard)) |
| `module-size` | changed code files and policy files (`.handrail.toml`, `.handrail.json`, `CLAUDE.md`, `AGENTS.md`) read from the PR `--base` commit via `git ls-tree` and `git show` in `tools/check_module_size.py`, plus strict validation of `HEAD` policy files (with NUL-delimited rename detection and shallow-clone base fetch) | a new code file above the `--base` `hard_ceiling`, a non-exempt edit pushing above or staying neutral/growing above `hard_ceiling`, a `legacy_exempt` file growing above `hard_ceiling`, invalid or conflicting `HEAD` policy files, a symlinked or non-regular `HEAD` policy path (including directories and `160000` submodules), or a missing base commit or git read failure. When `--base` policy is invalid (malformed, conflicting, or non-regular mode `120000`/`040000`/`160000`, never a git error) and `HEAD` policy is valid, CI warns and falls back to built-in default limits so a repair PR can merge. A reviewer can lift some size refusals: see "Size exemption" below |

#### The size of a pull request

The merge check, `review-gate`, the plan check of `gh pr create` and
`loop1-gate` use one rule, in `tools/pr_files.py`. A pull request is large when
one of these is true:

- It changes 25 or more lines in files that are not prose.
- A file that is not prose has no changed line number, whatever the total is.
  Examples: an added, changed or deleted binary file, a rename or copy with no
  edit, a mode change, and a new empty file.

Prose is Markdown (`.md`) that is not an agent instruction file. An agent
instruction file changes what an agent does, so it counts as code does. Three
lists at the top of `tools/pr_files.py` name these files:

| List | Values | A `.md` file counts when |
|---|---|---|
| `INSTRUCTION_FILES` | `skill.md`, `claude.md`, `agents.md` | it has one of these names, in any folder |
| `INSTRUCTION_ROOT_DIRS` | `agents` | its path starts with this folder, e.g. `agents/builder.md` |
| `INSTRUCTION_DOT_DIRS` | `.claude`, `.agents` | any folder of its path is one of these, e.g. `pkg/.claude/rules/a.md` |

`README.md`, `docs/HANDOFF.md`, `docs/agents/issue-tracker.md` and
`src/agents/a.md` are prose. A folder or name must match as a whole, so
`docs/my.claude/a.md` is prose too. Letter case does not matter. Before the
match, `\` is read as `/`, and `.` and empty path parts are dropped. A file named
only `.md` counts.

A renamed or copied file is prose only when both of its names are. No other file
has an exemption: lock files, JSON, CSV, notebooks and `.txt` files all count,
and so does a file with an unknown ending or with none.

A repository that uses the action with `@main` gets this rule at the merge. One
that pins `.github/actions/guards` to a tag or an older SHA keeps the prior rule
in CI until its pin moves. The local hooks follow the installed plugin version.

The merge check, `review-gate` and `loop1-gate` compare the length of GitHub's
file list with the `changed_files` number of the pull request. A list of
another length is not complete.

The merge check and `review-gate` also treat a file list that is not complete
(3000 files, another length than `changed_files`, or no answer in time) as
large. When the list or that number cannot be read, the local merge check warns
and `review-gate` fails.

When `tools/pr_files.py` cannot be loaded or used, each check refuses what it
measures. The merge check refuses each merge, the plan check refuses
`gh pr create`, and both CI modes fail. The `human_bypass` label does not clear
this failure. `gh issue develop` and branch names keep working.

For a local `gh pr create`, the plan check matches `-R`, `--repo`, or `GH_REPO`
against every fetch remote of the checkout. It measures against that remote's
base branch first. When `--base` is omitted and the matched remote has no `HEAD`
ref, it checks the default branch of `origin`. It uses that branch when the
matched remote has it, else `main`. When `--head` or `-H` is set, it checks both
the remote branch and the local branch when both exist. It resolves
`<owner>:<branch>` through a checkout remote owned by `<owner>`, and checks the
local branch only when `origin` matches `<owner>`. Simple `$VAR` values from the
same command expand for `-R`, `--repo`, `GH_REPO`, `--base`, and `--head`. When
a `--head` value ends with `$`, the check measures `HEAD`. When the checkout has
remotes and no remote matches the target, the check runs the ticket rule
directly. It does the same when a non-origin base is missing or `--head` is
unresolved. A reviewed ticket then passes. Outside a git work tree,
`gh pr create` requires `-R`, `--repo`, or `GH_REPO` and a reviewed ticket. An
unreadable `-R`, `--repo`, or `GH_REPO` value in a parsed `gh pr create` command
refuses the call.

#### Size exemption

A small repair in a file that is already too long can pass `module-size`.

1. The writer adds this line to the pull request text: `size-exemption: <path> | <reason>`. One line covers one file.
2. The reviewer accepts it: they copy the same line into their `PASS` review, directly below the verdict row. All accepted lines go there, before other text. To reject it, the reviewer uses `BLOCK`, or does not copy the line. They do not put the line on a row of its own, also not below a quote or a list, and they say why in the report.
3. The `PASS` review with the line starts a new `guards` run, and `tools/size_exemption.py` reads the two texts.

The line counts when all of these are true:

- The newest verdict is a `PASS` from the Reviewer app (`yiming-reviewer[bot]`) at the head commit. A newer `BLOCK` or `REVIEW` ends it, and so does a new push.
- The pull request head is the head of the event that started the run.
- The two lines are identical. CRLF and LF are equal. The path is an exact name, with no pattern match.
- In the review, the line is one of the exemption rows directly below the verdict row. Blank rows between them are permitted. The first other row ends the list, and the same line at a later place accepts nothing. An existing `PASS` review with the line below other text no longer passes the check.
- The line is outside code fences and HTML comments.
- The file is a code file that had more lines than the limit on the base commit of the pull request event. A new file and a file that crosses the limit in this pull request cannot get an exemption.

An accepted file prints `size exemption accepted: <path> | <reason>`. Each other refused file still fails the step. A GitHub call that fails or cannot be read accepts nothing and prints the cause. The step calls GitHub only when a refusal is for a file that can use an exemption.

The workflow needs `pull_request` with the `edited` type, `pull_request_review`, and `pull-requests: read`, as `guards.yml` above has them. With no Reviewer app, no exemption is valid. A pull request with an exemption line needs a review by the Reviewer app, also when it changes fewer than 25 lines. A repository that uses the action with `@main` gets this rule at the merge; with a pinned tag, it gets it when the tag moves.

#### Owner bypass of Loop 1

The PR label `human_bypass` (exact name) skips the `loop1-gate` rule on that PR. It never skips `review-gate`: Loop 2 still needs a `PASS` on the exact head commit. The label counts only when the account named by the action input `human-bypass-owner` applied it. `guards.yml` feeds that input from the repo or org variable `HUMAN_BYPASS_OWNER`, so a consumer repo sets that variable (Settings, Secrets and variables, Actions, Variables) and passes `with: human-bypass-owner: ${{ vars.HUMAN_BYPASS_OWNER }}` to the action. `loop1-plan-guard.py check-pr` reads the PR's label events, takes the newest `human_bypass` event, and ignores it when that event is `unlabeled` or when its actor is another account. The check prints which of the two happened, and who applied the label. An empty owner means no bypass for anyone, and an unreadable events answer means no bypass. The workflow also runs on `labeled` and `unlabeled`, so adding the label re-runs the check. The bypass is not tied to a head commit: a push after the owner applies the label keeps it. Loop 2 still needs a `PASS` on the exact head commit. The events are read across all pages, and the newest `human_bypass` event decides.

When it runs: on each PR and review event in the `types` lists above. A push to
the PR runs it, and so does an edit to the PR body or title, or a submitted,
edited or dismissed review. The `edited` type is
what makes CI read a body changed after the last push. Without it, the
default types leave that body unscanned.

On each push to `main`, the `check` job in this repo's
`.github/workflows/ci.yml` scans the head commit message with
`hooks/no-ai-attribution.py scan`. That catches a squash-merge body set at
merge time (`gh pr merge --body`, `--body-file`, or the web UI), which the
PR checks ran too early to see. The scan runs after the text is on `main`,
so it cannot block the merge. The step prints the size and path of the
message file, and fails when the file holds no text. Three limits:

- GitHub runs no push workflow when the head commit message holds a skip
  marker (`[skip ci]`, `[ci skip]`, `[no ci]`, `[skip actions]` or
  `[actions skip]`) or a `skip-checks: true` trailer. Such a message gets
  no scan.
- A push made with a workflow's `GITHUB_TOKEN` starts no workflow run, so
  it gets no scan.
- A failed run shows in the repo's Actions tab. GitHub sends a notice only
  to an account that turned on Actions notifications for runs it started.
  Look at the Actions tab after a merge.

Before the merge, the hook `no-ai-attribution.py` reads `--body` text, and
reads `--body-file` when it finds the file.

What CI never reads, by decision (see [DECISIONS.md](DECISIONS.md),
2026-11-17):

- Issue comments and release notes. The hook checks only the forms it can read.

Three differences from the hook path, each deliberate:

- **It fails closed.** A guard that crashes, or an API lookup that comes back
  empty, fails the job. The hooks do the opposite, because a broken guard must
  never wedge a live session. A required check that passes when it could not run
  is a rubber stamp.
- **`review-gate` skips the all-checks-passing check the hook runs first.** In CI
  this check is one of those checks, so asking whether every check passes
  would always find this one in progress.
- **Attribution scanning stops at prose.** A guard, a test, or a script that
  quotes the banned footer on purpose is source. This repo's own hooks are that
  case, and scanning every changed file reports the rule's documentation as a
  violation of itself.

There is no author filter on that verdict comment, which is how this repo's own
flow satisfies the check: a review runs, its verdict is posted, the check passes.
Requiring a second GitHub account would make it unsatisfiable for a solo
maintainer. Branch protection is where "somebody else must approve" belongs.

`SKIP_REVIEW_GATE=1` has no effect here. Bypassing a server-side check is a
branch-protection decision, and it belongs with the people who own the branch.


## Local review reports

A repo can keep its review reports in a local folder. The table is in the user
setting file only (`~/.handrail.toml` or `~/.handrail.json`). A repo config file
is never read for it, so a pull request cannot list its own repo.

```toml
[local_review]
"acme-org/lantern-kiln" = "~/review-reports/lantern-kiln"
```

The folder is an absolute path or starts with `~/`. `tools/local_review.py` holds
the logic. For a listed repo:

- `require-code-review.py` and `orca/loop/merge.sh` refuse each merge, with no
  override.
- `agy` runs the review hook for this check, also with `require_review` off.
- `handoff-freshness.py` is silent.
- `orca/loop/start.sh` starts no worker, and `review-spec.sh` writes no spec.
- The reviewer writes its report with `tools/local_review.py write`, and posts
  nothing. See skill `fresh-eye`.

A damaged setting never causes a post. A caller of `named` or `listed` goes on
only on the answer `not listed` with exit 1. A table that cannot be read refuses each
merge in each repo. The hook reads only the command that an agent types, so it
does not stop a script, `gh api`, an alias or the button on GitHub.

## Run length

One worker can start hundreds of test processes with one command, and several
workers at once then overload a shared computer. `run-length-guard.py` reads each
`Bash` command before it runs. It exits 2 with the reason and one command that is
allowed.

It refuses:

- A loop that gives a program a new seed in each round: `for`, `while`, `xargs`,
  `parallel`, and inline Python that starts a process for each seed.
- One command with more than `max_seeds` different seeds, e.g. `--seed 1` and then
  `--seed 2`, or `--seeds 200`.
- A counted or endless loop that starts a fuzz run.
- A fuzz run of `go`, `cargo fuzz`, `afl-fuzz` or `honggfuzz` with no time flag.
- A time flag above `max_seconds`, and a value that sets no limit: zero, a negative
  value, text that is not a time, a shell variable, and a Go count of rounds such as
  `-fuzztime=1000x`.

A `timeout` of at most `max_seconds` in front of a fuzz run or a fuzz loop is also a
time limit. It does not make a seed loop pass.

The limits, the flags and the program names are data in
`hooks/run_length_rules.json`. When that file cannot be read, the guard prints a
warning and refuses nothing.

| Switch | Effect |
|---|---|
| `run_length_guard = false` under `[rules]` in `~/.handrail.toml` | The guard is off. A repo file cannot turn it off. |
| `YW_ALLOW_LONG_RUN=1` in the environment of the session | The owner's escape. The guard does not read it from the command text, because a worker could write it there. |

What it does not see:

- A loop inside a script file or a shell function, e.g. `python3 stress.py`.
- An alias, zsh `repeat`, and inline code in a language other than Python.
- A fuzz program with no time flag that runs one time, e.g. `./fuzz_target`.
- An ordinary test that takes more than 60 seconds.
- A command that the shell reader cannot follow. It passes, because this guard
  protects speed and is no security check.

The rule line in `orca/loop/worker-rules.txt`, `orca/loop/worker-rules-no-gh.txt`
and `orca/loop/reviewer-adversarial.txt` covers these cases.

## No-write list

Public repos where no bot writes are in the user setting file only
(`~/.handrail.toml` or `~/.handrail.json`). A repo config file is never read for
it.

```toml
[no_write]
repos = ["example-org/public-tool"]
```

The TOML file wins. If the JSON file is also there and holds `no_write`, the
list cannot be read.

Two hooks use the list. `no-write-repos.py` shows the rule and the names to a
session. `no-write-guard.py` refuses the write. Only Claude Code and `agy` run
them. The words of the rule are in rule 7 of skill `orca-bot`.

### What the session sees

| Setting | Session text |
|---|---|
| One or more good names | The words, then the names |
| `repos = []` | Nothing |
| No file, no table, no `repos` key, a file that cannot be parsed, or a JSON file with `no_write` beside the TOML file | The words, then `The no-write list cannot be read.` and a request to ask the owner |
| A wrong entry or a wrong type | The words, the good names, then the same line |

A good entry is `owner/repo`. A bot compares names in any letter case and takes
`owner/repo` from a full URL. A fork or a renamed repo matches only under a name
on the list.

`[no_write]` and `[local_review]` are two lists, so add a repo to both. In
`[no_write]` only, no tool keeps the report or refuses a merge. In
`[local_review]` only, no bot gets this text.

On another computer, update the plugin first (an old plugin has no hook), then
add the table to its setting file.

### What the guard refuses

`no-write-guard.py` reads each `Bash` and `PowerShell` command before it runs.
It acts in an Orca terminal, or when the session start folder or the command
folder is in a bot home. It reads git config and never runs `gh`.

- A write is each `gh` command that is not a known read, and `git push`,
  `git send-pack` and `git subtree push`. The known reads are data in
  `hooks/no_write_data.json`, so a new `gh` subcommand is a write.
- A `gh api` call is a read only with method `GET`, no field flag, and no
  unknown or bundled flag. So each `gh api graphql -f query=...` call is
  refused, a query too.
- A write can reach a repo that the command names (`-R`, `GH_REPO`, a GitHub
  URL, a `gh api` path, a `gh repo` argument). When the command does not name
  its target, each remote of its folder also counts.
- A target that the guard cannot read is refused. E.g. `-R "$REPO"`,
  `cd "$DIR" && git push`, `gh api repositories/<id>`, a `gh api` path with
  `..`, a flag before the `gh` subcommand, a push right after
  `git remote set-url` or `git checkout`.
- Each `gh` and `git push` word must be one that the guard can follow. E.g.
  `xargs`, `eval` of built text, `bash <<EOF`, `stdbuf -oL gh ...`,
  `find -exec sh -c 'gh ...'` and an unknown option of `env` or `sudo` are
  refused, also for a read or an unlisted repo. Run the two parts as two
  commands. A `gh` in a quoted sentence, a comment or a heredoc body is text.
- A program name counts in any letter case, e.g. `GH`. A lone single quote
  inside `"${...}"` is refused, because bash and zsh read it in different ways.

The guard treats no file, no `[no_write]` table and `repos = []` alike: nothing
is refused. That differs from the session text, which warns when the table is
missing. It is on purpose, so a computer with no list keeps working.

| Setting | Guard |
|---|---|
| No file, no `[no_write]` table, or `repos = []` | Nothing is refused |
| A file that cannot be read, a broken file that names `no_write`, `no_write` in both files, a `no_write` that is not a table, or `repos` that is missing, not a list, or without one good name | Each `gh` or `git push` write is refused, and the message names the file. Reads pass |
| One wrong entry in `repos` | The good names are refused, and the message notes the damaged entry |
| `owning_bot` is not a table, or a value is not one plain folder name | No owner yes. The listed repos stay refused |

### The owning bot, with a yes from the owner

```toml
[no_write]
repos = ["example-org/public-tool"]

[no_write.owning_bot]
"example-org/public-tool" = "sample-bot"
```

A write to a listed repo goes through only when all of these hold:

1. The session started in `~/.orca/bots/sample-bot/` or below it. Claude Code
   gives this as `CLAUDE_PROJECT_DIR`, and `agy` as the `cwd` of its payload. A
   `cd` does not change either.
2. `NO_WRITE_OWNER_YES=1` is the first word of that one command. `export`, an
   inherited variable and a second chained write do not count.
3. The guard can read the whole target.

PowerShell never gets the owner yes. The guard prints one line each time it lets
such a write through.

Measured with `agy` 1.6.4: the payload `cwd` stayed at the workspace folder
after an earlier command ran `cd`. Its `run_command` tool has no `Cwd` argument,
so a command cannot name another folder there.

### What it cannot stop

- A write from a script file, a Python program (including a workflow script),
  `curl`, a `gh` alias or extension, or a git alias.
- A command name built from a variable or a substitution.
- Command text run by a program that the guard does not know as a runner, e.g.
  `tmux send-keys` or `python3 -c`.
- A `gh issue` or `gh pr` target that a variable holds as a plain argument,
  e.g. `gh pr comment "$URL"` in an unlisted folder.
- A `GH_REPO` or `GIT_DIR` that an earlier call left in a shell that keeps
  state.
- A write in the browser or through an MCP tool.
- Another agent tool, a scheduled job, or CI.
- A computer with no list, or with an older plugin.
- A mention in another repo that links to an issue of a listed repo.
- A fork or a renamed repo that is not on the list, and a clone of an unlisted
  fork with no remote or `gh-resolved` entry for its listed parent.
- A bot that writes `NO_WRITE_OWNER_YES=1` without the owner's yes in the owning
  bot's home, or starts a new session there. The command stays in the chat.

## Loop 1 round caps

Before dispatching a Loop 1 plan review round, dispatchers run `python3 tools/loop1_rounds.py check-dispatch <owner/repo> <issue_number>` (or via `${CLAUDE_PLUGIN_ROOT}`). Exit `0` permits dispatch; exit `2` forbids dispatch (including GitHub API errors, which fail closed). It also exits `2` for a ticket with no PASS yet and no `## Language` heading with text below it, and names skill `yw-workflow:language-fit`. Round caps are defined in `tools/loop1_tiers.json`: `2` rounds for `loop1:routine` (applied only to routine UI, copy, and small fixes with no hook, guard, data, or spend effect) and `4` rounds by default for `complex`. Posting `LOOP1_PIVOT` as the whole first line of an issue comment after a change of direction resets only the 3-round non-falling streak, never the round cap. At the cap, the dispatcher splits the plan or asks the owner through `/yw-workflow:need-me`, and posts `LOOP1_OWNER_RESOLVED` as the whole first line ONLY to record an owner answer (permitting one verification round). A `fresh-eye` Loop 1 round posts no Reviewer-app (`yiming-reviewer[bot]`) comment, so `tools/loop1_rounds.py` does not count it.

## Antigravity workflow scripts

Before `agy` runs a `run_workflow` call, `agy/tool_calls.py` reads the Python
script and gives each program that it starts to the guards of `run_command`.
The script comes from `Script`, or from the file in `ScriptPath` (a regular
UTF-8 file of at most 1 MiB). A program start is refused when its command or
folder is not literal text, e.g. `subprocess.run(cmd)`. Start that program with
`run_command` instead. A script that does not parse is refused too. The names of
the calls are in `PROCESS_CALLS`. This is a check of plain program starts and no
sandbox: it does not follow `exec`, `getattr`, a second name for a module (`m = os`)
or an imported file.

A hook refuses a call with exit code 2, or with exit code 0 and a top-level
`"decision"` of `block` or `deny`, or with `permissionDecision` `deny`. An answer
that is not a JSON object refuses the call.

## Antigravity repo hook trust

`agy/hook.py` dispatches repository `.claude/settings.json` hooks (`PreToolUse`,
`PostToolUse`, `PostToolUseFailure`, and `Stop`) only when `agy/repo_root.py`
verifies workspace trust, using `agy/repo_hooks.py` to select, validate, and run
handlers. String-form handlers (when `"args"` is absent or `null`) run via
`sh -c` with `CLAUDE_PROJECT_DIR` in the process environment. Object handlers
with a non-null `"args"` list (including `[]`) expand `${CLAUDE_PROJECT_DIR}`
and `$CLAUDE_PROJECT_DIR` (at identifier boundaries) in a single pass per argv
element and run directly through `yw_shell.decided` with `cwd=str(root)`,
`CLAUDE_PROJECT_DIR=str(root)`, and `timeout=20` (with process-group termination
in `PreToolUse`, matching the string form; `PostToolUse` and `Stop` use the same
`timeout=20` without a process group) with no `sh -c` shell evaluation. When
`"args"` is present and not `null`, missing or empty `"command"`, non-list
`"args"`, or non-string items in `"args"` fail closed with a deny reason on
`PreToolUse` and log a `stderr` warning and skip on `PostToolUse` and `Stop`.
On Windows, explicit `.bat` and `.cmd` targets are rejected in `args`-form
hooks; `CreateProcessW` appends `.exe` only for bare command names without an
extension, so `.bat` and `.cmd` shims fail to start without a shell (`deny` on
`PreToolUse`, `stderr` warning on `PostToolUse` and `Stop`).

- **Trust source:** Top-level `trustedWorkspaces` in
  `~/.gemini/antigravity-cli/settings.json` only. Repository files
  (`.handrail.toml`, `.claude/settings.json`), current-directory files, and
  hook payloads never grant trust. Paths resolve symlinks on both sides
  (`Path.resolve()`, plus `os.path.normcase` on Windows), ignore non-string,
  empty, or relative entries, and require an exact top-level match (no prefix
  match). Missing, unreadable, malformed, non-object, or non-list settings
  treat every workspace as untrusted and emit a concise `stderr` warning when
  the file exists.
- **Two-way linked-worktree verification:** When `root` has no direct entry in
  `trustedWorkspaces`, `root/.git` acts only as an untrusted hint to find
  existing trusted witnesses (main worktree, bare common dir, or registered
  worktrees found by scanning all `common/worktrees/*/gitdir` entries; `git`
  calls cap at 3 witnesses, with no scan cap). Each witness runs
  `git -C <witness> worktree list --porcelain` and
  `git -C <witness> rev-parse --git-common-dir` (with `GIT_*` stripped and a
  bounded timeout). Trust requires `root.resolve()` in the resolved worktree
  list, `(root / ".git").is_symlink() == False` checked before `resolve()`
  (plus `(root / ".git").resolve() == root.resolve() / ".git"` for Windows
  junctions), and a two-way match against the witness's `<common>`: linked
  `root/.git` file -> `<common>/worktrees/<id>` -> `gitdir` -> `root/.git`, or
  main `root/.git` directory == `<common>`.
- **Witness timeout or failure:** A failed or timed-out witness `git` call
  falls through to the next candidate witness (up to 3). When every candidate
  witness fails or times out, the workspace fails closed to untrusted: a
  trusted worktree then skips its own `PreToolUse` guard with only a fixed
  `stderr` line, while global guards continue.
- **Explicit limits:**
  - A forged `.git` file at a stale unpruned worktree path naming that exact
    stale `<id>` still passes.
  - A checkout whose own `.git` is a symlink needs its own direct entry in
    `trustedWorkspaces` (direct entries are checked first).
  - A linked worktree of a `--separate-git-dir` clone is undiscovered via
    `root/.git` when only the main clone is trusted (a trusted sibling worktree
    can still witness it); add it directly to `trustedWorkspaces` otherwise.
  - A trusted subfolder leaves the repo top untrusted, and a nested git clone
    inside a trusted directory stays untrusted.
  - Checking out an outside branch inside an already-trusted worktree runs that
    branch's `.claude/settings.json` hooks; inspect external branches in a
    separate untrusted clone.
- **Skipped-hook visibility:** `PreToolUse`, `PostToolUse`, and `Stop` never
  execute untrusted repo hooks and emit a fixed one-line `stderr` warning
  without quoting untrusted file text. `SessionStart` injects a fixed
  `systemMessage` via `injectSteps` when an untrusted workspace defines hooks
  in `.claude/settings.json`. `PostToolUse` appends a fixed notice via
  `overwriteResult` when `data.get("result")` is a string (combining with
  `module-size.py`'s `overwriteResult` when both apply) and falls back to
  `stderr` otherwise; because `agy`'s documented `PostToolUse` payload omits
  the original `result` string, targeting an untrusted repo from another
  starting directory reaches `stderr` only when `result` is absent.


## Config

**Read this first: in Claude Code, `claude-md-guard.py`, `no-ai-attribution.py`,
`handoff-freshness.py`, `context-handoff.py`, `bot-handover.py`, `bot-delegation-guard.py`,
`zsh-trap-guard.py`, `tmp-body-guard.py`, `issue-template-guard.py`, `pr-template-guard.py`, `slack-language.py`, `model-rule.py`, `pii-env-guard.py`, `module-size.py`, `light-mode-only.py`,
`branch-name-guard.py`, and `no-email-send.py` consult `.handrail.toml` directly; under `agy/hook.py`,
all global pre, stop, and session-start guards (`em_dash`, `negation`,
`ask_user_question`, `git_safety`, `branch_name_guard`, `require_review`, `ai_attribution`,
`handoff_freshness`, `handoff_shape`, `issue_first_guard`, `ste_guard`, `english_only`,
`no_email_send`, `zsh_traps`, `tmp_body_path`, `issue_template_guard`, `pr_template_guard`, `slack_language`, `pii_env_guard`, `module_size`, `light_mode_only`,
`context_handoff`, `bot_handover`, `bot_delegation_guard`, `model_rule`,
`memory_write_guard`, `bot_needs_you_guard`, `bot_relay_sync_guard`, `needs_you_atomicity_guard`) honor
their `[rules]` switches.** The `[rules]` switches and `policy_doc` work for
`claude-md-guard.py`, `no-ai-attribution.py`, `bot-delegation-guard.py`, and
`no-email-send.py`,
`handoff-freshness.py` reads `[rules] handoff_freshness` and `handoff_shape`
separately alongside `[handoff] path` and `stray_allowlist`,
`context-handoff.py` reads its switch and its `[context_handoff]` values,
`bot-handover.py` reads its switch, its `[bot_handover]` values and
the `[context_handoff]` values that set its limit,
`zsh-trap-guard.py`, `tmp-body-guard.py` and `branch-name-guard.py` read only their switches, `issue-template-guard.py` reads its switch and `[issue_template_guard]` values, `pr-template-guard.py` reads its switch and `[pr_template_guard]` values, `slack-language.py` reads its
switch and its `[slack_language]` values, and `pii-env-guard.py` reads its
switch, `policy_doc`, and `[pii_env_guard] allow_patterns`.
`memory-write-guard.py`, `bot-needs-you-guard.py`, `bot-relay-sync-guard.py`, and `needs-you-atomicity-guard.py`
read their switches, and take the boss bot from `[orca_bot]` in your user config
or the env `YW_BOSS_BOT`. A repo config never names the boss or an independent
bot. A bot on `[orca_bot] independent_bots` asks the owner itself: it gets the
no-boss contract, and the boss mails it as plain mail.
The other value keys below are parsed and are not yet read by any guard, so
`trivial_lines` and `protected` change nothing until the unit that wires them
lands. `git-safety-guard.sh` still hardcodes `main` and `master`, and
`require-code-review.py` still hardcodes 25 lines. When run directly in Claude
Code, `git-safety-guard.sh` and `require-code-review.py` do not read `[rules]`
switches yet. The CI half is not wired either: the action runs the guards'
`scan` entry points, which never read a config.

Every rule is on by default except two. Negation-then-correction is the one
heuristic with known false positives. `slack_language` is off because a team
that writes Slack in more than one language would be blocked on every post. To
change that, write `.handrail.toml` in a repo, or `~/.handrail.toml` for your
machine.

The `[orca_bot]` table in the example below holds two groups of keys.
`boss_bot`, `boss_bot_names` and `independent_bots` come from your
`~/.handrail.toml` or `~/.handrail.json`. Optional hooks in your own folder,
e.g. an English-only check, read `allow_bot_item_cjk`, `cjk_bots` and
`cjk_repos`. No hook in this repo reads these three keys.

- Those hooks read the three keys from your own `~/.handrail.toml` only, and
  only when it is a regular file. A repo config, a file in a bot home and
  `~/.handrail.json` have no effect.
- `handrail_config.py` registers the keys to stop the `unknown key` warning. A
  caller of one of these keys reads the file directly (`os.lstat`, then
  `stat.S_ISREG`, so a symlink does not count). It must not use
  `handrail_config.load()`, because `load()` also merges the repo config.
- An absent key, or a value of the wrong type, changes nothing.
- `cjk_repos` takes the folder name of a repo's main checkout. A linked
  worktree of that repo counts under the same name, whatever its own folder is
  called.

```toml
policy_doc = "ENGINEERING.md"     # cited in block messages when the file exists

[rules]
negation = true                   # off by default
em_dash = false                   # only your user config may switch one off
slack_language = true             # off by default
memory_write_guard = true         # on by default; only your user config may switch it off
bot_needs_you_guard = true        # on by default
bot_relay_sync_guard = true       # on by default
needs_you_atomicity_guard = true  # on by default

[orca_bot]                        # read from your user config only
boss_bot = "<bot name>"           # folder name or bot.json name, any letter case
boss_bot_names = []               # other names the same boss goes by
independent_bots = []             # folder names under ~/.orca/bots, any letter case
allow_bot_item_cjk = false        # your own hook: boss bot item text in your language
cjk_bots = []                     # folder names under ~/.orca/bots, any letter case
cjk_repos = []                    # folder names of git repos, any letter case

[orca_bot.worker_models.demo-bot] # folder name under ~/.orca/bots, any letter case
agent = "antigravity"             # read from your user config only
model = "gemini-4-neon"
effort = "high"                   # leave it out for a start with no --effort

[git_safety]
protected = ["main", "trunk"]

[require_review]
trivial_lines = 10

[context_handoff]
first_percent = 30                # % of the window; the first wind-down notice
step_percent = 10                 # % of the window; the notice repeats per step
grace_minutes = 15                # how long running subagents may finish
default_window = 200000           # tokens; for a model `windows` does not name
windows = { "claude-sonnet" = 200000 }    # a Sonnet without the 1M window; adds to the defaults

[bot_handover]
near_percent = 80                 # % of the wind-down line, first_percent
min_hours = 4                     # below the limit, at most one handover per this
handoff_glob = "memory/HANDOFF.md"       # canonical Home Chat handover file

[slack_language]
disallowed = { cjk = [[0x3000, 0x303F], [0x4E00, 0x9FFF]] }   # name = ranges

[pii_env_guard]
allow_patterns = []               # regexes for verified non-sensitive constants

[module_size]
split_trigger = 350               # warning threshold in lines
hard_ceiling = 400                # blocking threshold in lines
legacy_exempt = []                # existing oversized repo-relative paths allowed to stay neutral or shrink

[light_mode_only]
allow_dark_mode = false           # set true in repo .handrail.toml only with explicit owner approval
allow_paths = []                  # repo-relative POSIX paths or globs exempt from light mode only

[pr_template_guard]
exempt_labels = []                # labels that skip repo PR template sections (ELI5 stays mandatory)
optional_sections = []            # heading names treated as optional across templates
default_template = ""             # fallback template filename or relative path when multiple exist

[handoff]
path = "docs/HANDOFF.md"          # relative path to the repo's handoff file
stray_allowlist = []              # paths, dir prefixes, or globs allowed outside docs/
```

A repo config may switch a rule **on**. Only your user config may switch one
**off**, so a repo you clone can make you stricter and never laxer. One
exception, and it is inherent: if your home directory is itself a git checkout,
as the dotfiles-in-a-bare-repo pattern does, then that repo's `.handrail.toml`
is your user config and can switch rules off. When a repo config fails to load
in a live session, `handrail_config.py` warns and ignores the repo file so the
user config and defaults stay in effect, keeping user-enabled opt-in rules on.
In CI, a broken repo config still fails.

The repo config is looked for between the current directory and the repository
root, and the root comes from `git rev-parse --show-toplevel`. A root that is
neither the current directory nor one of its parents is refused, because
`GIT_DIR` and `GIT_WORK_TREE` can point git at a tree the current directory has
nothing to do with. A
config above that boundary is ignored, so a `.handrail.toml` in a shared parent,
a world-writable one included, cannot govern a checkout below it. Outside a
repository only the current directory is trusted. Linked worktrees, submodules and bare
checkouts behave the way git says they do, subject to that ancestry rule.
Thresholds
sit outside that ratchet: a repo sets them freely, because a monorepo full of
generated files has a real reason to move the review threshold. So the guarantee
is that a repo cannot switch a guard off, rather than that a repo cannot weaken
your guards.

Block messages explain their rule on their own terms and append `See
<policy_doc>.` only when that file is configured and present. A citation
pointing at a file the reader does not have is worse than none.

On Python 3.9 and 3.10 (where `tomllib` is absent), `handrail_config.py` parses
`.handrail.toml` using a shared stdlib-only TOML fallback, and `.handrail.json`
remains supported. With both files present a session reads the TOML and warns.
The CI half of that rule, which fails the job instead, is written and not yet
wired.

Repo-controlled text is kept out of block messages, because a guard's stderr is
handed to the model as the reason it was blocked and anything in it reads as an
instruction. A `policy_doc` is refused unless it is a plain relative path of
letters, digits, dots, dashes, underscores and slashes, under 100 characters. A
path printed in a warning has every other character replaced with `?`. A
parser's error contributes its type and never its message, since a TOML key is
arbitrary text and quoting the file back is how the file gets to speak.

## Chrome keychain guard

`hooks/chrome_keychain.py` holds the rule. `hooks/chrome-keychain-guard.py` is the hook and the `scan <files>` check.

Playwright, Puppeteer, ChromeDriver (Selenium), chrome-launcher and agent-browser add `--use-mock-keychain` by themselves. So only two things are faults:

- A direct start: the file or command names the browser program, has `--headless`, and has no `--use-mock-keychain`.
- A library option that removes the switch, e.g. `ignoreDefaultArgs: true`.

For a false match, put the comment `chrome-keychain: allow <reason>` on the line. `package.json` takes no comment, so add the switch there.

The guard does not cover:

- A start by a person in a terminal, by a scheduled job, or by another agent tool.
- A script that an agent runs indirectly (`pytest`, `npm test`, `make`).
- A program name or flag that comes from a variable set elsewhere, or from a config file.
- A file with two starts where only one has the switch.
- A command that writes a script and then runs it.
- A command in backticks, `find -exec`, and a script that a shell gets from a pipe (`cat x.sh | bash`).
- An opt-out list that a variable holds.
- `agent-browser --profile <name>`, which uses the real keychain on purpose.
- Edge, Brave and other Chromium-based browsers.
- Files that a person writes by hand in a repo that does not run the `guards` action.

A Playwright Test config with `args` in a `launchOptions` object is refused, although the library adds the switch.
