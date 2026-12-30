# How to read these rules in agy

These are the owner's rules, written for Claude Code and synced to Antigravity
CLI (`agy`). Keep both aligned: run `python3 agy/sync.py --apply` in
the yw-workflow repo.

- Where a rule says Claude Code or CLAUDE.md, it applies to you too.
- `AskUserQuestion` is your `ask_question` tool. A subagent is `invoke_subagent`.
- The Claude-only `claude-mem` Memory rule is omitted on purpose here.
- Repo rules come from the repo's committed `AGENTS.md`, a copy of its
  `CLAUDE.md`. The `yw-harness` SessionStart hook injects only
  `.claude/rules/*.md`. It warns when `AGENTS.md` is missing, is a symlink, or
  holds only a file path. Then read the `CLAUDE.md` at the repo root and follow
  it. Repo rules win over these rules on conflict.
- Active guards in `agy` through `yw-harness`: `english-only`,
  `no-ai-attribution`, `git-safety-guard`, `branch-name-guard`, `no-email-send`,
  `require-code-review`, `loop1-plan-guard`, `slack-language`, `github-pause`, `zsh-trap-guard`,
  `tmp-body-guard`, `run-length-guard`, `issue-template-guard`, `pr-template-guard`,
  `model-rule`, `pii-env-guard`, and `light-mode-only` when present, the `module-size` notice after a save, repo `.claude/settings.json`
  hooks, `context-handoff`, `bot-handover`, `bot-delegation-guard`, `memory-write-guard`,
  `bot-relay-sync-guard`, `needs-you-atomicity-guard`, and Stop guards (`bot-needs-you-guard`, `claude-md-guard`,
  `orca-final-language`, `issue-first-guard`, `handoff-freshness`, and
  `ste-guard` when active). Follow any other rule yourself.
