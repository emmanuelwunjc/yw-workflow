# How to read these rules in agy

These are the owner's rules, written for Claude Code and synced to Antigravity
CLI (`agy`). Keep both aligned: run `python3 agy/sync.py --apply` in
the yw-workflow repo.

- Where a rule says Claude Code or CLAUDE.md, it applies to you too.
- `AskUserQuestion` is your `ask_question` tool. A subagent is `invoke_subagent`.
- The Claude-only `claude-mem` Memory rule is omitted on purpose here.
- Repo rules live in `AGENTS.md` (a copy of `CLAUDE.md`). SessionStart injects
  `.claude/rules/*.md` and warns if `AGENTS.md` is missing, a symlink, or a path;
  read root `CLAUDE.md` too (repo rules win).
- Active guards in `agy` through `yw-harness`: `english-only`,
  `no-ai-attribution`, `git-safety-guard`, `branch-name-guard`, `no-email-send`,
  `require-code-review`, `loop1-plan-guard`, `slack-language`, `github-pause`, `zsh-trap-guard`,
  `tmp-body-guard`, `run-length-guard`, `issue-template-guard`, `pr-template-guard`,
  `model-rule`, `pii-env-guard`, and `light-mode-only` when present, the `module-size` notice after a save, repo `.claude/settings.json`
  hooks, `context-handoff`, `bot-handover`, `bot-delegation-guard`, `memory-write-guard`,
  `bot-relay-sync-guard`, `needs-you-atomicity-guard`, and Stop guards (`bot-needs-you-guard`, `claude-md-guard`,
  `orca-final-language`, `issue-first-guard`, `handoff-freshness`, and
  `ste-guard` when active). Follow any other rule yourself.
