# How to read these rules in agy

These are the owner's rules, written for Claude Code and synced to Antigravity
CLI (`agy`). Keep both tools aligned by running `python3 agy/sync.py --apply` in
the yw-workflow repo.

- Where a rule says Claude Code or CLAUDE.md, it applies to you too.
- `AskUserQuestion` is your `ask_question` tool. A subagent is `invoke_subagent`.
- The Claude-only `claude-mem` Memory rule is omitted on purpose in this copy.
- The `yw-harness` SessionStart hook injects the current repo's `CLAUDE.md` and
  `.claude/rules/*.md`. If a repo `CLAUDE.md` was skipped or missing from
  startup context, read the `CLAUDE.md` at the repo root and follow it. It wins
  over these rules on conflict.
- Active guards in `agy` through `yw-harness`: `english-only`,
  `no-ai-attribution`, `git-safety-guard`, `branch-name-guard`, `no-email-send`,
  `require-code-review`, `slack-language`, `github-pause`, `zsh-trap-guard`,
  `model-rule` and `pii-env-guard` when present, repo `.claude/settings.json`
  hooks, `context-handoff`, `bot-handover`, `bot-delegation-guard`, and Stop guards (`claude-md-guard`,
  `orca-final-language`, `issue-first-guard`, `handoff-freshness`, and
  `ste-guard` when active). Follow any other rule yourself.
