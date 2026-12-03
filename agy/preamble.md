# How to read these rules in agy

These are the owner's rules, written for Claude Code. This copy is generated. Do
not edit it: change the source files and run `python3 agy/rules.py` in the
yw-workflow repo.

- Where a rule says Claude Code or CLAUDE.md, it applies to you too.
- `AskUserQuestion` is your `ask_question` tool. A subagent is `invoke_subagent`.
- agy does not load a repo's `CLAUDE.md` by itself. Before work in a repo, read
  the `CLAUDE.md` at its root and follow it. It wins over these rules on conflict.
- Only these guards run in agy: english-only, no-ai-attribution,
  git-safety-guard, and the em-dash and negation checks of claude-md-guard.
  Every other hook or gate that the rules name does not run here. Follow those
  rules yourself.
