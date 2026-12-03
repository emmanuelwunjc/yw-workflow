# agy harness

This folder gives Antigravity CLI (`agy`) the owner's rules, safe settings,
shared skills and the cheap guard hooks.

Install or refresh (safe to re-run):

    python3 agy/install.py

Rules only, after `~/CLAUDE.md` or `~/.claude/CLAUDE.md` changes:

    python3 agy/rules.py

Remove: delete `~/.gemini/config/plugins/yw-harness`,
`~/.gemini/config/rules/yw-owner-*.md` and `~/.gemini/config/skills.json`, then
restore `~/.gemini/antigravity-cli/settings.json` from its `.bak-<date>` copy.

| File | Does |
|---|---|
| `harness.json` | All paths and settings (data) |
| `preamble.md` | Text put above the owner's rules |
| `rules.py` | Generates the global rules files |
| `hook.py` | Translates agy hook events to the Claude guard hooks |
| `install.py` | Writes everything under `~/.gemini` |

Self-test: `./hooks/agy-harness-selftest.py`

## Limits (checked on agy 1.5.23)

- `--dangerously-skip-permissions` removes the sandbox and ignores `ask` rules.
  A `rm` outside the workspace then runs. `deny` rules and the guard hooks
  still apply. Orca's default arguments for `antigravity` hold this flag.
- Without the flag, a headless run (`-p`) refuses every action that needs a
  prompt.
- english-only does not check files under `/tmp` or `~/obsidian`, the same as
  in Claude Code.
- agy does not load a repo's `CLAUDE.md`. The preamble tells it to read it.

## Where agy reads (checked on agy 1.5.23)

Sources: <https://antigravity.google/docs/rules.md>, `/skills.md`, `/hooks.md`,
`/settings.md`, `/cli/reference.md`, and the same guides that agy ships in
`~/.gemini/antigravity-cli/builtin/skills/agy-customizations/docs/`.

| What | Path |
|---|---|
| Global rules | `~/.gemini/AGENTS.md`, `~/.gemini/GEMINI.md`, `~/.gemini/config/AGENTS.md`, `~/.gemini/config/GEMINI.md`, `~/.gemini/config/rules/*.md` |
| Repo rules | `AGENTS.md`, `GEMINI.md`, `.agents/rules/*.md`, from the start folder up to the repo root |
| Settings | `~/.gemini/antigravity-cli/settings.json` |
| Skills | `.agents/skills/`, `~/.gemini/config/skills/`, `~/.gemini/config/skills.json` |
| MCP | `~/.gemini/config/mcp_config.json`, or a plugin's `mcp_config.json` |
| Hooks | `.agents/hooks.json`, `~/.gemini/config/hooks.json`, a plugin's `hooks.json` |
| Plugins | `~/.gemini/config/plugins/<name>/` |

Why the rules are generated: one rule file is cut at 24,000 bytes, and Claude
Code does not read `AGENTS.md` unless a source file imports it.
