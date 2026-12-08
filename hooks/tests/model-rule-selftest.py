#!/usr/bin/env python3
"""Self-test for model-rule.py. Run it after any edit to that hook.

A fake `orca` on PATH answers `automations list` and `bot list`, and HOME is a
temp folder, so the defaults apply unless a case writes ~/.yw-models.json or
~/.handrail.toml. Nothing real starts.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = str(ROOT / "hooks" / "model-rule.py")
YW_MODELS = str(ROOT / "tools" / "yw_models.py")
BLOCK, ALLOW = 2, 0
BOTS = {"result": {"bots": [
    {"id": "bot-boss-id", "name": "Boss Bot", "agent": "claude"},
    {"id": "bot-repo-id", "name": "Repo Bot", "agent": "claude"},
]}}
LIST = {"result": {"automations": [
    {"id": "bot-1", "name": "Patrol", "bot": {"botId": "bot-repo-id", "runsIn": "new"}},
    {"id": "boss-1", "name": "Boss patrol", "bot": {"botId": "bot-boss-id", "runsIn": "new"}},
    {"id": "qw-1", "name": "Quota watchdog", "bot": {"botId": "bot-repo-id", "runsIn": "new"}},
    {"id": "proj-1", "name": "Project job"},
]}}
CREATE = "orca worktree create --name %s --agent claude %s"
CREATE_AGY = "orca worktree create --name %s --agent antigravity %s"
OK = "--model sonnet --surface terminal"
PLAN = "--model opus --surface terminal"
AGY = "--model gemini-4-neon --effort high --surface terminal"
AGY_HYDRO = "--model gemini-4-hydrogen --effort high --surface terminal"
AGY_ORCH = "--model gemini-pro-orchestrator-neon"
AGY_CLAUDE_OPUS = "--model claude-opus-5-5-high --surface terminal"
AGY_CLAUDE_SONNET = "--model claude-sonnet-5-5-high --surface terminal"

BASH = [
    # (name, expected exit, command)
    # a. worker-start
    ("worker-start with --agent", BLOCK, "orca orchestration worker-start --agent claude --model sonnet --spec x"),
    ("worker-start in a substitution", BLOCK, 'out=$(orca orchestration worker-start --spec "$S" 2>&1)'),
    ("worker-start in a quoted substitution", BLOCK, 'echo "$(orca orchestration worker-start --spec x)"'),
    ("worker-start, $ORCA_CLI_COMMAND", BLOCK, '"$ORCA_CLI_COMMAND" orchestration worker-start --spec x'),
    ("worker-start, ${ORCA_CLI_COMMAND:-orca}", BLOCK, "${ORCA_CLI_COMMAND:-orca} orchestration worker-start --spec x"),
    ("worker-start, path to orca", BLOCK, "/usr/local/bin/orca orchestration worker-start --spec x"),
    ("worker-start inside bash -c", BLOCK, "bash -c 'orca orchestration worker-start --spec x'"),
    ("worker-start in a bash heredoc", BLOCK, "bash <<'EOF'\norca orchestration worker-start --spec x\nEOF"),
    ("worker-start over two lines", BLOCK, "orca orchestration \\\n  worker-start --spec x"),
    ("worker-start after another command", BLOCK, "cd /tmp && orca orchestration worker-start --spec x"),
    ("--terminal of a later command does not count", BLOCK,
     "orca orchestration worker-start --spec x; orca terminal read --terminal term_1"),
    ("worker-start with --terminal", ALLOW, 'orca orchestration worker-start --terminal term_1 --spec "$S"'),
    ("worker-start --on with matching flags", ALLOW,
     "orca orchestration worker-start --on EG377 --worktree id:repo-1::/path/to/w-1 --agent claude --model sonnet --spec x"),
    ("worker-start --environment with matching flags", ALLOW,
     "orca orchestration worker-start --environment EG377 --agent claude --model sonnet --spec x"),
    ("worker-start --on=server with = flags", ALLOW,
     "orca orchestration worker-start --on=EG377 --agent=claude --model=sonnet --spec=x"),
    ("worker-start --on with wrong model", BLOCK,
     "orca orchestration worker-start --on EG377 --worktree id:repo-1::/path/to/w-1 --agent claude --model opus --spec x"),
    ("worker-start --on with no --agent", BLOCK,
     "orca orchestration worker-start --on EG377 --worktree id:repo-1::/path/to/w-1 --model sonnet --spec x"),
    ("worker-start --environment local without --terminal", BLOCK,
     "orca orchestration worker-start --environment local --agent claude --model sonnet --spec x"),
    ("worker-start --help", ALLOW, "orca orchestration worker-start --help"),
    ("grep for the words", ALLOW, 'grep -r "orca orchestration worker-start" .'),
    ("commit message with the words", ALLOW, 'git commit -m "docs: orca orchestration worker-start"'),
    ("heredoc that only writes the words", ALLOW, "cat > f <<'EOF'\norca orchestration worker-start --spec x\nEOF"),
    ("apostrophe in a comment", ALLOW, "# don't\norca orchestration check"),
    ("trailing comment", ALLOW, "ls # orca worktree create --agent claude"),
    ("comment line", ALLOW, "# orca orchestration worker-start --agent claude\nls"),
    ("grep -c", ALLOW, "grep -c 'orca orchestration worker-start' skills/pm/SKILL.md"),
    ("grep for bare words", ALLOW, "grep -n orca orchestration worker-start skills/pm/SKILL.md"),
    ("python3 -c that prints", ALLOW, "python3 -c 'print(\"orca worktree create --agent claude\")'"),
    ("echo of the words", ALLOW, "echo run orca worktree create --agent claude"),
    ("heredoc to a script", ALLOW, "cat > start.sh <<'EOF'\norca orchestration worker-start --spec x\nEOF"),
    ("heredoc appended to zsh.md", ALLOW, "cat >> docs/zsh.md <<'EOF'\norca worktree create --agent claude\nEOF"),
    ("heredoc through tee", ALLOW, "tee orca/loop/start.sh <<'EOF'\norca worktree create --agent claude\nEOF"),
    ("single-quoted substitution", ALLOW, "git commit -m 'docs: out=$(orca orchestration worker-start --spec x)'"),
    ("bash -c that ends in a quote", ALLOW,
     "bash -c '" + CREATE % ("x", OK) + ' --prompt "do it"' + "'"),
    ("bash -c worker-start that ends in a quote", ALLOW,
     "bash -c 'orca orchestration worker-start --terminal term_1 --spec \"do it\"'"),
    ("sh -c, help then echo", ALLOW, "sh -c 'orca worktree create --help; echo \"done\"'"),
    ("substitution before an apostrophe", ALLOW, 'echo "h: $(' + CREATE % ("x", OK) + ' --json) it\'s up"'),
    ("nested quotes in a quoted substitution", ALLOW,
     'echo "$(orca worktree create --name x --agent claude --prompt "a # b" ' + OK + ')"'),
    ("bad start in bash -c that ends in a quote", BLOCK, "bash -c 'orca orchestration worker-start --spec \"x\"'"),
    ("backticks after =", BLOCK, "h=`orca orchestration worker-start --spec x`"),
    ("backtick in the name before --agent", BLOCK, "orca worktree create --name x-`date +%s` --agent claude"),
    ("backtick in the selector before --agent", BLOCK, "orca agent launch --worktree path:`pwd` --agent claude"),
    ("backtick in the title before --terminal", ALLOW,
     "orca orchestration worker-start --task-title t-`date +%s` --terminal term_1"),
    ("backtick in the name of a good create", ALLOW, CREATE % ("x-`date +%s`", OK)),
    ("backticks inside double quotes", BLOCK, 'echo "`orca orchestration worker-start --spec x`"'),
    ("backticks inside single quotes", ALLOW, "git commit -m 'docs: `orca orchestration worker-start`'"),
    ("bash -ec", BLOCK, "bash -ec 'orca orchestration worker-start --spec x'"),
    ("eval", BLOCK, 'eval "orca orchestration worker-start --spec x"'),
    ("after a wrapper", BLOCK, "FOO=1 timeout -s KILL 60 orca orchestration worker-start --spec x"),
    ("after then", BLOCK, "if true; then orca orchestration worker-start --spec x; fi"),
    ("shell heredoc after cd", BLOCK, "cd /tmp && sh <<EOF\norca orchestration worker-start --spec x\nEOF"),
    ("unreadable quoting around a start", BLOCK, 'orca orchestration worker-start --spec "x'),
    # b. worktree create and agent launch under default claude preset
    ("sonnet terminal", ALLOW, CREATE % ("loop-1", OK)),
    ("full sonnet id", ALLOW, CREATE % ("loop-1", "--model=claude-sonnet-5-5 --surface=terminal")),
    ("sonnet chat", BLOCK, CREATE % ("loop-1", "--model sonnet --surface chat")),
    ("no model", BLOCK, CREATE % ("loop-1", "--surface terminal")),
    ("no surface", BLOCK, CREATE % ("loop-1", "--model sonnet")),
    ("opus worker", BLOCK, CREATE % ("loop-1", PLAN)),
    ("opus grill", ALLOW, CREATE % ('"grill-$t-x"', PLAN)),
    ("opus plan", ALLOW, CREATE % ("plan-x", PLAN)),
    ("opus orchestrator", ALLOW, CREATE % ("orchestrator-1", PLAN)),
    ("opus orch prefix", ALLOW, CREATE % ("orch-release", PLAN)),
    ("opus coordinator prefix", ALLOW, CREATE % ("coordinator-1", PLAN)),
    ("opus coord prefix", ALLOW, CREATE % ("coord-1", PLAN)),
    ("sonnet orchestrator blocked", BLOCK, CREATE % ("orchestrator-1", OK)),
    ("sonnet coord prefix blocked", BLOCK, CREATE % ("coord-1", OK)),
    ("opus cli", ALLOW, CREATE % ("cli-session", PLAN)),
    ("sonnet cli blocked", BLOCK, CREATE % ("cli-session", OK)),
    ("sonnet review", ALLOW, CREATE % ("review-42", OK)),
    ("opus review", BLOCK, CREATE % ("review-42", PLAN)),
    ("sonnet grill", BLOCK, CREATE % ("grill-4", OK)),
    ("chat grill", BLOCK, CREATE % ("grill-4", "--model opus --surface chat")),
    ("no agent", ALLOW, "orca worktree create --name x --json"),
    ("other agent blocked under claude preset", BLOCK, "orca worktree create --name x --agent codex"),
    ("wrong agent with matching model and surface", BLOCK, "orca worktree create --name w-1 --agent codex " + OK),
    ("antigravity blocked under claude preset", BLOCK, CREATE_AGY % ("x", AGY)),
    ("antigravity claude-sonnet-5-5-high blocked under claude preset", BLOCK, CREATE_AGY % ("x", AGY_CLAUDE_SONNET)),
    ("agent in a variable", BLOCK, 'orca worktree create --name x --agent "$A"'),
    ("flags inside the prompt do not count", BLOCK,
     CREATE % ("x", '--prompt "use --model sonnet --surface terminal"')),
    ("launch, sonnet terminal", ALLOW, "orca agent launch --agent claude " + OK),
    ("launch, no model", BLOCK, "orca agent launch --agent claude"),
    ("launch into a grill by path", ALLOW, "orca agent launch --agent claude --worktree path:/w/grill-4 " + PLAN),
    ("launch into a grill, sonnet", BLOCK, "orca agent launch --agent claude --worktree name:grill-4 " + OK),
    ("launch, $ORCA_CLI_COMMAND", BLOCK, "$ORCA_CLI_COMMAND agent launch --agent claude"),
    # c. automations under claude preset
    ("bot create, sonnet", BLOCK, "orca automations create --name n --bot b --model sonnet --prompt p"),
    ("bot create, opus", ALLOW, "orca automations create --name n --bot b --model opus --prompt p"),
    ("bot create, no model", ALLOW, "orca automations create --name n --bot b --prompt p"),
    ("project create, sonnet", ALLOW, "orca automations create --name n --provider claude --model sonnet"),
    ("bot edit, sonnet", BLOCK, "orca automations edit bot-1 --model sonnet"),
    ("bot edit by --id, sonnet", BLOCK, "orca automations edit --id bot-1 --model sonnet"),
    ("bot edit, opus", ALLOW, "orca automations edit bot-1 --model opus"),
    ("bot edit, --agent bot", ALLOW, "orca automations edit bot-1 --agent bot"),
    ("bot edit, --agent bot with --model blocked", BLOCK, "orca automations edit bot-1 --agent bot --model sonnet"),
    ("bot edit, --agent bot with --effort blocked", BLOCK, "orca automations edit bot-1 --agent bot --effort high"),
    ("bot edit, antigravity blocked in claude", BLOCK,
     "orca automations edit bot-1 --agent antigravity --model gemini-4-neon --effort high"),
    ("project edit, sonnet", ALLOW, "orca automations edit proj-1 --model sonnet"),
    ("project edit after flags, sonnet", ALLOW, "orca automations edit --model sonnet proj-1"),
    ("project edit after -- prompt value, sonnet", ALLOW,
     'orca automations edit --model sonnet --prompt "---\nCheck" proj-1'),
    ("project edit after empty flag value, sonnet", ALLOW,
     'orca automations edit --model sonnet --base-branch "" proj-1'),
    ("unknown id, sonnet", BLOCK, "orca automations edit nope --model sonnet"),
    ("edit with no model", ALLOW, "orca automations edit bot-1 --disabled"),
    # d. pinned Quota watchdog automation under claude preset
    ("create Quota watchdog on antigravity orchestrator-neon", ALLOW,
     'orca automations create --name "Quota watchdog" --bot "Repo Bot" --agent antigravity --model gemini-pro-orchestrator-neon --runs-in new --prompt p'),
    ("create Quota watchdog on claude opus blocked", BLOCK,
     'orca automations create --name "Quota watchdog" --bot "Repo Bot" --agent claude --model opus --prompt p'),
    ("create Quota watchdog without agent blocked", BLOCK,
     'orca automations create --name "Quota watchdog" --bot "Repo Bot" --prompt p'),
    ("create Quota watchdog with --agent bot blocked", BLOCK,
     'orca automations create --name "Quota watchdog" --bot "Repo Bot" --agent bot --prompt p'),
    ("create Quota watchdog on wrong agy model blocked", BLOCK,
     'orca automations create --name "Quota watchdog" --bot "Repo Bot" --agent antigravity --model gemini-4-neon --effort high --prompt p'),
    ("edit Quota watchdog to antigravity orchestrator-neon", ALLOW,
     "orca automations edit qw-1 --agent antigravity --model gemini-pro-orchestrator-neon"),
    ("edit Quota watchdog to claude opus blocked", BLOCK,
     "orca automations edit qw-1 --agent claude --model opus"),
    ("edit Quota watchdog with --agent bot blocked", BLOCK,
     "orca automations edit qw-1 --agent bot"),
    ("edit Quota watchdog --disabled allowed", ALLOW,
     "orca automations edit qw-1 --disabled"),
    ("edit other automation spoofing --name Quota watchdog blocked", BLOCK,
     'orca automations edit bot-1 --name "Quota watchdog" --agent antigravity --model gemini-pro-orchestrator-neon'),
]

AGENT = [
    # (name, tool input, expected exit, model after the rewrite or None for no rewrite)
    ("no model", {"prompt": "p"}, ALLOW, "sonnet"),
    ("opus worker", {"prompt": "p", "subagent_type": "yw-workflow:reviewer", "model": "opus"}, ALLOW, "sonnet"),
    ("sonnet worker", {"prompt": "p", "model": "sonnet"}, ALLOW, None),
    ("plan on sonnet", {"prompt": "p", "subagent_type": "Plan", "model": "sonnet"}, ALLOW, "opus"),
    ("plan on opus", {"prompt": "p", "subagent_type": "Plan", "model": "opus"}, ALLOW, None),
    ("fork", {"prompt": "p", "subagent_type": "fork"}, BLOCK, None),
]

AGY_BASH = [
    ("worker on hydrogen", ALLOW, CREATE_AGY % ("w-1", AGY_HYDRO)),
    ("worker on neon blocked in agy-week", BLOCK, CREATE_AGY % ("w-1", AGY)),
    ("worker missing effort", BLOCK, CREATE_AGY % ("w-1", "--model gemini-4-hydrogen --surface terminal")),
    ("worker wrong effort", BLOCK, CREATE_AGY % ("w-1", "--model gemini-4-hydrogen --effort low --surface terminal")),
    ("worker on claude blocked in agy-week", BLOCK, CREATE % ("w-1", OK)),
    ("wrong agent with matching agy flags", BLOCK, "orca worktree create --name w-1 --agent claude " + AGY_HYDRO),
    ("plan on agy", ALLOW, CREATE_AGY % ("plan-1", AGY)),
    ("plan on opus blocked in agy-week", BLOCK, CREATE % ("plan-1", PLAN)),
    ("orchestrator on agy", ALLOW, CREATE_AGY % ("orchestrator-1", AGY)),
    ("orchestrator on opus blocked in agy-week", BLOCK, CREATE % ("orchestrator-1", PLAN)),
    ("coord on agy", ALLOW, CREATE_AGY % ("coord-1", AGY)),
    ("coord on opus blocked in agy-week", BLOCK, CREATE % ("coord-1", PLAN)),
    ("cli on agy", ALLOW, CREATE_AGY % ("cli-1", AGY)),
    ("cli on opus blocked in agy-week", BLOCK, CREATE % ("cli-1", PLAN)),
    ("grill on agy", ALLOW, CREATE_AGY % ("grill-1", AGY)),
    ("review on hydrogen", ALLOW, CREATE_AGY % ("review-1", AGY_HYDRO)),
    ("review on neon blocked in agy-week", BLOCK, CREATE_AGY % ("review-1", AGY)),
    ("loop on hydrogen", ALLOW, CREATE_AGY % ("loop-1", AGY_HYDRO)),
    ("loop on neon blocked in agy-week", BLOCK, CREATE_AGY % ("loop-1", AGY)),
    ("launch worker on hydrogen", ALLOW, "orca agent launch --agent antigravity " + AGY_HYDRO),
    ("launch worker on neon blocked", BLOCK, "orca agent launch --agent antigravity " + AGY),
    ("worker-start without terminal blocked", BLOCK,
     "orca orchestration worker-start --agent antigravity --model gemini-4-hydrogen --spec x"),
    ("worker-start local with matching flags still blocked", BLOCK,
     "orca orchestration worker-start --agent antigravity --model gemini-4-hydrogen --effort high --spec x"),
    ("worker-start --on with matching agy flags", ALLOW,
     "orca orchestration worker-start --on EG377 --worktree id:repo-1::/path/to/w-1 --agent antigravity --model gemini-4-hydrogen --effort high --spec x"),
    ("worker-start --environment with matching agy flags", ALLOW,
     "orca orchestration worker-start --environment EG377 --agent antigravity --model gemini-4-hydrogen --effort high --spec x"),
    ("worker-start --on with wrong agy model", BLOCK,
     "orca orchestration worker-start --on EG377 --worktree id:repo-1::/path/to/w-1 --agent antigravity --model gemini-4-neon --effort high --spec x"),
    ("worker-start --on with no --agent", BLOCK,
     "orca orchestration worker-start --on EG377 --worktree id:repo-1::/path/to/w-1 --model gemini-4-hydrogen --effort high --spec x"),
    ("worker-start --on missing --effort", BLOCK,
     "orca orchestration worker-start --on EG377 --worktree id:repo-1::/path/to/w-1 --agent antigravity --model gemini-4-hydrogen --spec x"),
    ("worker-start --on wrong --effort", BLOCK,
     "orca orchestration worker-start --on EG377 --worktree id:repo-1::/path/to/w-1 --agent antigravity --model gemini-4-hydrogen --effort low --spec x"),
    ("repo automation on orchestrator-neon", ALLOW,
     "orca automations edit bot-1 --agent antigravity " + AGY_ORCH),
    ("repo automation on neon high blocked", BLOCK,
     "orca automations edit bot-1 --agent antigravity --model gemini-4-neon --effort high"),
    ("repo automation on claude blocked", BLOCK,
     "orca automations edit bot-1 --agent claude --model opus"),
    ("repo automation --agent bot allowed", ALLOW,
     "orca automations edit bot-1 --agent bot"),
    ("create repo automation on orchestrator-neon allowed", ALLOW,
     'orca automations create --name n --bot "Repo Bot" --agent antigravity ' + AGY_ORCH),
    ("create repo automation --agent bot allowed", ALLOW,
     'orca automations create --name n --bot "Repo Bot" --agent bot'),
    ("create repo automation on sonnet blocked", BLOCK,
     'orca automations create --name n --bot "Repo Bot" --model sonnet'),
]

AGY_CLAUDE_BASH = [
    ("worker on claude-sonnet-5-5-high", ALLOW, CREATE_AGY % ("w-1", AGY_CLAUDE_SONNET)),
    ("worker on claude-opus-5-5-high blocked", BLOCK, CREATE_AGY % ("w-1", AGY_CLAUDE_OPUS)),
    ("worker on gemini blocked in agy-claude", BLOCK, CREATE_AGY % ("w-1", AGY_HYDRO)),
    ("worker on claude route blocked in agy-claude", BLOCK, CREATE % ("w-1", OK)),
    ("wrong agent with matching agy-claude flags", BLOCK, "orca worktree create --name w-1 --agent claude " + AGY_CLAUDE_SONNET),
    ("plan on claude-opus-5-5-high", ALLOW, CREATE_AGY % ("plan-1", AGY_CLAUDE_OPUS)),
    ("plan on claude-sonnet-5-5-high blocked", BLOCK, CREATE_AGY % ("plan-1", AGY_CLAUDE_SONNET)),
    ("plan on claude route blocked in agy-claude", BLOCK, CREATE % ("plan-1", PLAN)),
    ("orchestrator on claude-opus-5-5-high", ALLOW, CREATE_AGY % ("orchestrator-1", AGY_CLAUDE_OPUS)),
    ("cli on claude-opus-5-5-high", ALLOW, CREATE_AGY % ("cli-1", AGY_CLAUDE_OPUS)),
    ("grill on claude-opus-5-5-high", ALLOW, CREATE_AGY % ("grill-1", AGY_CLAUDE_OPUS)),
    ("review on claude-sonnet-5-5-high", ALLOW, CREATE_AGY % ("review-1", AGY_CLAUDE_SONNET)),
    ("loop on claude-sonnet-5-5-high", ALLOW, CREATE_AGY % ("loop-1", AGY_CLAUDE_SONNET)),
    ("launch worker on claude-sonnet-5-5-high", ALLOW, "orca agent launch --agent antigravity " + AGY_CLAUDE_SONNET),
    ("launch worker on claude route blocked", BLOCK, "orca agent launch --agent claude " + OK),
    ("worker-start without terminal blocked", BLOCK,
     "orca orchestration worker-start --agent antigravity --model claude-sonnet-5-5-high --spec x"),
    ("repo automation on claude-opus-5-5-high allowed", ALLOW,
     "orca automations edit bot-1 --agent antigravity --model claude-opus-5-5-high"),
    ("repo automation --agent bot allowed", ALLOW,
     "orca automations edit bot-1 --agent bot"),
    ("repo automation on claude route blocked", BLOCK,
     "orca automations edit bot-1 --agent claude --model opus"),
    ("create repo automation on claude-opus-5-5-high allowed", ALLOW,
     'orca automations create --name n --bot "Repo Bot" --agent antigravity --model claude-opus-5-5-high'),
    ("create repo automation on sonnet blocked", BLOCK,
     'orca automations create --name n --bot "Repo Bot" --model sonnet'),
]

SYNTHETIC_BOT_EXCEPTION_BASH = [
    ("repo automation on agy", ALLOW,
     "orca automations edit bot-1 --agent antigravity --model gemini-4-neon --effort high"),
    ("repo automation missing agent blocked", BLOCK,
     "orca automations edit bot-1 --model gemini-4-neon --effort high"),
    ("repo automation missing effort blocked", BLOCK,
     "orca automations edit bot-1 --agent antigravity --model gemini-4-neon"),
    ("repo automation on claude blocked", BLOCK,
     "orca automations edit bot-1 --agent claude --model opus"),
    ("repo automation --agent bot allowed", ALLOW,
     "orca automations edit bot-1 --agent bot"),
    ("boss automation on opus allowed", ALLOW,
     "orca automations edit boss-1 --model opus"),
    ("boss automation --agent bot allowed", ALLOW,
     "orca automations edit boss-1 --agent bot"),
    ("boss automation on agy blocked", BLOCK,
     "orca automations edit boss-1 --agent antigravity --model gemini-4-neon --effort high"),
    ("boss automation on agy after flags blocked", BLOCK,
     "orca automations edit --agent antigravity --model gemini-4-neon --effort high boss-1"),
    ("boss automation on opus after flags allowed", ALLOW,
     "orca automations edit --model opus boss-1"),
    ("boss automation on agy after = flags blocked", BLOCK,
     "orca automations edit --agent=antigravity --model=gemini-4-neon --effort=high boss-1"),
    ("boss automation on agy after boolean flag blocked", BLOCK,
     "orca automations edit --disabled boss-1 --agent antigravity --model gemini-4-neon --effort high"),
    ("boss automation on agy after flags and boolean flag blocked", BLOCK,
     "orca automations edit --agent antigravity --model gemini-4-neon --effort high --disabled boss-1"),
    ("boss automation on agy after -- separator blocked", BLOCK,
     "orca automations edit --agent antigravity --model gemini-4-neon --effort high -- boss-1"),
    ("boss automation on agy after -- prompt value blocked", BLOCK,
     'orca automations edit --agent antigravity --model gemini-4-neon --effort high --prompt "---\nCheck" boss-1'),
    ("boss automation on opus after -- prompt value allowed", ALLOW,
     'orca automations edit --model opus --prompt "---\nCheck" boss-1'),
    ("boss automation on agy after unknown boolean flag blocked", BLOCK,
     "orca automations edit --agent antigravity --model gemini-4-neon --effort high --verbose boss-1"),
    ("boss automation on agy with unmatched id blocked", BLOCK,
     "orca automations edit --agent antigravity --model gemini-4-neon --effort high nope"),
    ("boss automation on agy after empty flag value blocked", BLOCK,
     'orca automations edit --agent antigravity --model gemini-4-neon --effort high --base-branch "" boss-1'),
    ("boss automation --agent bot after unknown boolean flag allowed", ALLOW,
     "orca automations edit --agent bot --verbose boss-1"),
    ("create boss automation on opus allowed", ALLOW,
     'orca automations create --name n --bot "Boss Bot" --model opus --prompt p'),
    ("create boss automation by bot id on agy blocked", BLOCK,
     "orca automations create --name n --bot bot-boss-id --agent antigravity --model gemini-4-neon --effort high --prompt p"),
    ("create boss automation by bot id on opus allowed", ALLOW,
     "orca automations create --name n --bot bot-boss-id --model opus --prompt p"),
    ("create repo automation on agy allowed", ALLOW,
     'orca automations create --name n --bot "Repo Bot" --agent antigravity --model gemini-4-neon --effort high'),
    ("create repo automation on sonnet blocked", BLOCK,
     'orca automations create --name n --bot "Repo Bot" --model sonnet'),
]

AGY_CLAUDE_BASH = [
    ("worker on claude-sonnet-5-5-high", ALLOW, CREATE_AGY % ("w-1", AGY_CLAUDE_SONNET)),
    ("worker on claude-opus-5-5-high blocked", BLOCK, CREATE_AGY % ("w-1", AGY_CLAUDE_OPUS)),
    ("worker on gemini blocked in agy-claude", BLOCK, CREATE_AGY % ("w-1", AGY_HYDRO)),
    ("worker on claude route blocked in agy-claude", BLOCK, CREATE % ("w-1", OK)),
    ("wrong agent with matching agy-claude flags", BLOCK, "orca worktree create --name w-1 --agent claude " + AGY_CLAUDE_SONNET),
    ("plan on claude-opus-5-5-high", ALLOW, CREATE_AGY % ("plan-1", AGY_CLAUDE_OPUS)),
    ("plan on claude-sonnet-5-5-high blocked", BLOCK, CREATE_AGY % ("plan-1", AGY_CLAUDE_SONNET)),
    ("plan on claude route blocked in agy-claude", BLOCK, CREATE % ("plan-1", PLAN)),
    ("orchestrator on claude-opus-5-5-high", ALLOW, CREATE_AGY % ("orchestrator-1", AGY_CLAUDE_OPUS)),
    ("cli on claude-opus-5-5-high", ALLOW, CREATE_AGY % ("cli-1", AGY_CLAUDE_OPUS)),
    ("grill on claude-opus-5-5-high", ALLOW, CREATE_AGY % ("grill-1", AGY_CLAUDE_OPUS)),
    ("review on claude-sonnet-5-5-high", ALLOW, CREATE_AGY % ("review-1", AGY_CLAUDE_SONNET)),
    ("loop on claude-sonnet-5-5-high", ALLOW, CREATE_AGY % ("loop-1", AGY_CLAUDE_SONNET)),
    ("launch worker on claude-sonnet-5-5-high", ALLOW, "orca agent launch --agent antigravity " + AGY_CLAUDE_SONNET),
    ("launch worker on claude route blocked", BLOCK, "orca agent launch --agent claude " + OK),
    ("worker-start without terminal blocked", BLOCK,
     "orca orchestration worker-start --agent antigravity --model claude-sonnet-5-5-high --spec x"),
    ("repo automation on claude-opus-5-5-high allowed", ALLOW,
     "orca automations edit bot-1 --agent antigravity --model claude-opus-5-5-high"),
    ("repo automation --agent bot allowed", ALLOW,
     "orca automations edit bot-1 --agent bot"),
    ("repo automation on claude route blocked", BLOCK,
     "orca automations edit bot-1 --agent claude --model opus"),
    ("create repo automation on claude-opus-5-5-high allowed", ALLOW,
     'orca automations create --name n --bot "Repo Bot" --agent antigravity --model claude-opus-5-5-high'),
    ("create repo automation on sonnet blocked", BLOCK,
     'orca automations create --name n --bot "Repo Bot" --model sonnet'),
]

HYBRID_BASH = [
    ("worker allows claude sonnet", ALLOW, CREATE % ("w-1", OK)),
    ("worker allows agy gemini-4-hydrogen high", ALLOW, CREATE_AGY % ("w-1", AGY_HYDRO)),
    ("worker blocks claude opus", BLOCK, CREATE % ("w-1", PLAN)),
    ("worker blocks agy gemini-4-neon", BLOCK, CREATE_AGY % ("w-1", AGY)),
    ("loop allows claude sonnet", ALLOW, CREATE % ("loop-1", OK)),
    ("loop allows agy gemini-4-hydrogen high", ALLOW, CREATE_AGY % ("loop-1", AGY_HYDRO)),
    ("loop blocks claude opus", BLOCK, CREATE % ("loop-1", PLAN)),
    ("review allows claude sonnet", ALLOW, CREATE % ("review-1", OK)),
    ("review blocks agy gemini-4-hydrogen high", BLOCK, CREATE_AGY % ("review-1", AGY_HYDRO)),
    ("plan requires claude opus", ALLOW, CREATE % ("plan-1", PLAN)),
    ("plan blocks sonnet", BLOCK, CREATE % ("plan-1", OK)),
    ("grill requires claude opus", ALLOW, CREATE % ("grill-1", PLAN)),
    ("orchestrator requires claude opus", ALLOW, CREATE % ("orchestrator-1", PLAN)),
    ("cli requires claude opus", ALLOW, CREATE % ("cli-1", PLAN)),
    ("launch worker allows claude sonnet", ALLOW, "orca agent launch --agent claude " + OK),
    ("launch worker allows agy hydrogen", ALLOW, "orca agent launch --agent antigravity " + AGY_HYDRO),
    ("launch worker blocks agy neon", BLOCK, "orca agent launch --agent antigravity " + AGY),
    ("worker-start without terminal blocked", BLOCK, "orca orchestration worker-start --spec x"),
    ("worker-start --on allows claude sonnet", ALLOW,
     "orca orchestration worker-start --on EG377 --agent claude --model sonnet --spec x"),
    ("worker-start --on allows agy hydrogen", ALLOW,
     "orca orchestration worker-start --on EG377 --agent antigravity --model gemini-4-hydrogen --effort high --spec x"),
    ("worker-start --on blocks agy neon", BLOCK,
     "orca orchestration worker-start --on EG377 --agent antigravity --model gemini-4-neon --effort high --spec x"),
    ("bot automation requires opus or bot", ALLOW, "orca automations edit bot-1 --model opus"),
    ("bot automation blocks sonnet", BLOCK, "orca automations edit bot-1 --model sonnet"),
]

CUSTOM_BASH = [
    ("worker on the custom model and surface", ALLOW, CREATE % ("x", "--model haiku --surface chat")),
    ("worker on the default", BLOCK, CREATE % ("x", OK)),
    ("chat worker-start with the model", ALLOW, "orca orchestration worker-start --agent claude --model haiku --spec x"),
    ("chat worker-start without the model", BLOCK, "orca orchestration worker-start --agent claude --spec x"),
    ("plan keeps the default surface", ALLOW,
     CREATE % ("plan-x", "--model claude-sonnet-5-5 --surface terminal")),
    ("grill keeps the default", ALLOW, CREATE % ("grill-x", PLAN)),
    ("review uses reviewer override", ALLOW, CREATE_AGY % ("review-7", AGY)),
    ("review rejects worker override", BLOCK, CREATE % ("review-7", "--model haiku --surface chat")),
    ("loop accepts worker override", ALLOW, CREATE % ("loop-7", "--model haiku --surface chat")),
    ("loop accepts reviewer override", ALLOW, CREATE_AGY % ("loop-7", AGY)),
    ("loop rejects grill", BLOCK, CREATE % ("loop-7", PLAN)),
    ("bot automation on the custom model", ALLOW,
     "orca automations create --name n --bot b --agent claude --model sonnet"),
    ("bot automation on the default blocked", BLOCK,
     "orca automations create --name n --bot b --model opus"),
]

CHAT_ROLE_BASH = [
    ("chat review worker-start with reviewer flags", ALLOW,
     "orca orchestration worker-start --name review-1 --agent antigravity --model gemini-4-neon --effort high --spec x"),
    ("chat review worker-start rejects worker flags", BLOCK,
     "orca orchestration worker-start --name review-1 --agent claude --model haiku --spec x"),
    ("chat review worker-start via --worktree with reviewer flags", ALLOW,
     "orca orchestration worker-start --worktree name:review-1 --agent antigravity --model gemini-4-neon --effort high --spec x"),
    ("chat review worker-start via --worktree rejects worker flags", BLOCK,
     "orca orchestration worker-start --worktree name:review-1 --agent claude --model haiku --spec x"),
]


REPOS = {"result": {"repos": [
    {"id": "64ed486f-0085-477a-9d9f-a4552aef276f", "path": "/remote/twenty", "displayName": "twenty-orca",
     "gitRemoteIdentity": {"canonicalKey": "github.com/georgetown-mdi-gates4/twenty",
                           "remoteUrl": "https://github.com/georgetown-mdi-gates4/twenty.git"}},
]}}


def main():
    failures = []
    extra_cases = 0
    with tempfile.TemporaryDirectory() as tmp:
        orca = Path(tmp, "orca")
        orca.write_text(
            "#!/bin/sh\n"
            "[ -n \"$FAKE_ORCA_FAIL\" ] && exit 1\n"
            "case \"$1 $2\" in\n"
            "  'bot list') echo '%s' ;;\n"
            "  'automations list') echo '%s' ;;\n"
            "  'repo list') echo '%s' ;;\n"
            "esac\n" % (json.dumps(BOTS), json.dumps(LIST), json.dumps(REPOS))
        )
        orca.chmod(0o755)
        env = dict(os.environ, HOME=tmp, PATH=tmp + os.pathsep + os.environ.get("PATH", ""))

        def run(tool, data, cwd=tmp, extra_env=None):
            call_env = dict(env, **extra_env) if extra_env else env
            return subprocess.run([sys.executable, HOOK], env=call_env, capture_output=True, text=True, cwd=cwd,
                                  input=json.dumps({"tool_name": tool, "tool_input": data, "cwd": cwd}))

        def ywm(*args):
            r = subprocess.run([sys.executable, YW_MODELS, *args], env=env, capture_output=True, text=True)
            if r.returncode != 0:
                failures.append("yw-models %s failed: %s" % (" ".join(args), r.stderr or r.stdout))

        for name, want, command in BASH:
            got = run("Bash", {"command": command})
            if got.returncode != want or "Traceback" in got.stderr or (
                    want == BLOCK and len(got.stderr.strip().splitlines()) != 1):
                failures.append("%s: want %d got %d %s" % (name, want, got.returncode, got.stderr.strip()))
        extra_cases += 1
        got_remote_claude = run("Bash", {
            "command": "orca orchestration worker-start --on EG377 --worktree id:repo-1::/path/to/w-1 --spec x"
        })
        if (got_remote_claude.returncode != BLOCK
                or "`--agent claude --model sonnet`" not in got_remote_claude.stderr):
            failures.append("claude remote worker-start deny message: got %r" % got_remote_claude.stderr)

        # launch with no --worktree takes the workspace of the call's folder
        grill = Path(tmp, "grill-9", "sub")
        grill.mkdir(parents=True)
        Path(grill.parent, ".git").write_text("x")
        for want, flg in ((ALLOW, PLAN), (BLOCK, OK)):
            got = run("Bash", {"command": "orca agent launch --agent claude " + flg}, str(grill))
            if got.returncode != want:
                failures.append("launch from a grill folder, %s: want %d got %d" % (flg, want, got.returncode))

        for name, data, want, model in AGENT:
            got = run("Agent", data)
            out = json.loads(got.stdout)["hookSpecificOutput"] if got.stdout.strip() else None
            ok = got.returncode == want
            if model:
                ok = ok and out and out["updatedInput"] == dict(data, model=model) \
                    and "permissionDecision" not in out
            else:
                ok = ok and out is None
            if not ok:
                failures.append("agent %s: got %d %s" % (name, got.returncode, got.stdout or got.stderr))

        # agy-week preset via ~/.yw-models.json
        ywm("use", "agy-week", "--no-automations")
        for name, want, command in AGY_BASH:
            got = run("Bash", {"command": command})
            if got.returncode != want or "Traceback" in got.stderr or (
                    want == BLOCK and len(got.stderr.strip().splitlines()) != 1):
                failures.append("agy-week, %s: want %d got %d %s" % (name, want, got.returncode, got.stderr.strip()))
        extra_cases += 1
        got_remote_agy = run("Bash", {
            "command": "orca orchestration worker-start --on EG377 --worktree id:repo-1::/path/to/w-1 --spec x"
        })
        if (got_remote_agy.returncode != BLOCK
                or "`--agent antigravity --model gemini-4-hydrogen --effort high`" not in got_remote_agy.stderr):
            failures.append("agy-week remote worker-start deny message: got %r" % got_remote_agy.stderr)
        # Synthetic catalog fixture keeps per-bot exception handling covered
        iso_bots = Path(tmp, "bot_exception_repo")
        (iso_bots / "hooks").mkdir(parents=True)
        (iso_bots / "tools").mkdir(parents=True)
        shutil.copy2(HOOK, iso_bots / "hooks" / "model-rule.py")
        shutil.copy2(ROOT / "hooks" / "handrail_config.py", iso_bots / "hooks" / "handrail_config.py")
        shutil.copy2(ROOT / "tools" / "yw_models.py", iso_bots / "tools" / "yw_models.py")
        shutil.copy2(ROOT / "tools" / "yw_models_pool.py", iso_bots / "tools" / "yw_models_pool.py")
        syn_cat = json.loads((ROOT / "tools" / "models.json").read_text(encoding="utf-8"))
        syn_cat.pop("pinned_automations", None)
        syn_cat["presets"]["alt"] = json.loads(json.dumps(syn_cat["presets"]["agy-week"]))
        syn_cat["presets"]["alt"]["automations_follow_bot"] = False
        syn_cat["presets"]["alt"]["roles"]["automation"] = {
            "agent": "antigravity", "model": "gemini-4-neon", "effort": "high", "surface": "terminal"
        }
        syn_cat["presets"]["alt"]["bots"] = {
            "Boss Bot": {"agent": "claude", "model": "opus", "effort": "", "surface": "chat"}
        }
        (iso_bots / "tools" / "models.json").write_text(json.dumps(syn_cat), encoding="utf-8")
        Path(tmp, ".yw-models.json").write_text(json.dumps({"preset": "alt"}), encoding="utf-8")
        syn_hook = str(iso_bots / "hooks" / "model-rule.py")
        for name, want, command in SYNTHETIC_BOT_EXCEPTION_BASH:
            got = subprocess.run([sys.executable, syn_hook], env=env, capture_output=True, text=True, cwd=tmp,
                                 input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": tmp}))
            if got.returncode != want or "Traceback" in got.stderr or (
                    want == BLOCK and len(got.stderr.strip().splitlines()) != 1):
                failures.append("bot-exception, %s: want %d got %d %s" % (name, want, got.returncode, got.stderr.strip()))
        for name, want, command in (
            ("failed lookup blocks model edit", BLOCK,
             "orca automations edit --agent antigravity --model gemini-4-neon --effort high boss-1"),
            ("failed lookup allows --agent bot", ALLOW,
             "orca automations edit --agent bot boss-1"),
        ):
            got = subprocess.run([sys.executable, syn_hook], env=dict(env, FAKE_ORCA_FAIL="1"),
                                 capture_output=True, text=True, cwd=tmp,
                                 input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": tmp}))
            if got.returncode != want or "Traceback" in got.stderr or (
                    want == BLOCK and len(got.stderr.strip().splitlines()) != 1):
                failures.append("bot-exception, %s: want %d got %d %s" % (name, want, got.returncode, got.stderr.strip()))
        # Failed lookup and unknown id must fail closed for all edit model/agent flags under claude preset
        ywm("use", "claude", "--no-automations")
        for fail_label, fail_cmd, fail_extra in (
            ("failed lookup blocks agy edit", "orca automations edit qw-1 --agent antigravity --model gemini-pro-orchestrator-neon", {"FAKE_ORCA_FAIL": "1"}),
            ("failed lookup blocks claude opus edit", "orca automations edit qw-1 --agent claude --model opus", {"FAKE_ORCA_FAIL": "1"}),
            ("failed lookup blocks --agent bot edit", "orca automations edit qw-1 --agent bot", {"FAKE_ORCA_FAIL": "1"}),
            ("unknown id blocks claude opus edit", "orca automations edit nope --agent claude --model opus", None),
            ("unknown id blocks --agent bot edit", "orca automations edit nope --agent bot", None),
        ):
            extra_cases += 1
            got_fail = run("Bash", {"command": fail_cmd}, extra_env=fail_extra)
            if got_fail.returncode != BLOCK or "Traceback" in got_fail.stderr or len(got_fail.stderr.strip().splitlines()) != 1:
                failures.append("%s: want %d got %d %s" % (fail_label, BLOCK, got_fail.returncode, got_fail.stderr))
        ywm("use", "agy-week", "--no-automations")
        # Agent tool is allowed without Gemini rewrite when subagent/Plan use antigravity Gemini
        for kind in ("Plan", "general-purpose"):
            got = run("Agent", {"prompt": "p", "subagent_type": kind})
            if got.returncode != ALLOW or got.stdout.strip():
                failures.append("agy-week, agent %s: want allow without rewrite got %d %s" % (kind, got.returncode, got.stdout))
        got_agy_fork = run("Agent", {"prompt": "p", "subagent_type": "fork"})
        if got_agy_fork.returncode != BLOCK or "gemini" in got_agy_fork.stderr:
            failures.append("agy-week, agent fork: want block without gemini model got %d %s" % (
                got_agy_fork.returncode, got_agy_fork.stderr))

        # agy-claude preset via ~/.yw-models.json (Route A, cross-route rejection, Agent family, invoke_subagent)
        ywm("use", "agy-claude", "--no-automations")
        for name, want, command in AGY_CLAUDE_BASH:
            got = run("Bash", {"command": command})
            if got.returncode != want or "Traceback" in got.stderr or (
                    want == BLOCK and len(got.stderr.strip().splitlines()) != 1):
                failures.append("agy-claude, %s: want %d got %d %s" % (name, want, got.returncode, got.stderr.strip()))
        for kind, model in (("Plan", "opus"), ("general-purpose", "sonnet")):
            extra_cases += 1
            got = run("Agent", {"prompt": "p", "subagent_type": kind})
            out = json.loads(got.stdout)["hookSpecificOutput"] if got.stdout.strip() else None
            if got.returncode != ALLOW or not out or out["updatedInput"].get("model") != model:
                failures.append("agy-claude, agent %s: want %s got %s" % (kind, model, got.stdout or got.stderr))
        extra_cases += 1
        got_ac_fork = run("Agent", {"prompt": "p", "subagent_type": "fork"})
        if got_ac_fork.returncode != BLOCK or '"sonnet"' not in got_ac_fork.stderr:
            failures.append("agy-claude, agent fork: got %d %s" % (got_ac_fork.returncode, got_ac_fork.stderr))
        for sub_name, sub_want, sub_args in (
            ("research allows inherit", ALLOW, {"TypeName": "research", "Role": "R", "Prompt": "p", "Model": "inherit"}),
            ("research allows pro", ALLOW, {"TypeName": "research", "Role": "R", "Prompt": "p", "Model": "pro"}),
            ("research allows omitted Model", ALLOW, {"TypeName": "research", "Role": "R", "Prompt": "p"}),
            ("research blocks flash", BLOCK, {"TypeName": "research", "Role": "R", "Prompt": "p", "Model": "flash"}),
            ("research blocks flash_lite", BLOCK, {"TypeName": "research", "Role": "R", "Prompt": "p", "Model": "flash_lite"}),
            ("Plan allows pro", ALLOW, {"TypeName": "Plan", "Role": "P", "Prompt": "p", "Model": "pro"}),
            ("Plan allows inherit", ALLOW, {"TypeName": "Plan", "Role": "P", "Prompt": "p", "Model": "inherit"}),
            ("Plan blocks flash", BLOCK, {"TypeName": "Plan", "Role": "P", "Prompt": "p", "Model": "flash"}),
            ("fork blocked", BLOCK, {"TypeName": "fork", "Role": "F", "Prompt": "p"}),
        ):
            extra_cases += 1
            got_sub = subprocess.run([sys.executable, HOOK], env=env, capture_output=True, text=True, cwd=tmp,
                                     input=json.dumps({"toolCall": {"name": "invoke_subagent", "args": sub_args}}))
            if got_sub.returncode != sub_want or "Traceback" in got_sub.stderr:
                failures.append("agy-claude invoke_subagent %s: want %d got %d %s" % (
                    sub_name, sub_want, got_sub.returncode, got_sub.stderr.strip()))

        # hybrid preset via ~/.yw-models.json (split worker pool vs strict reviewer)
        ywm("use", "hybrid", "--no-automations")
        for name, want, command in HYBRID_BASH:
            extra_cases += 1
            got = run("Bash", {"command": command})
            if got.returncode != want or "Traceback" in got.stderr or (
                    want == BLOCK and len(got.stderr.strip().splitlines()) != 1):
                failures.append("hybrid, %s: want %d got %d %s" % (name, want, got.returncode, got.stderr.strip()))
        for msg_label, msg_cmd in (
            ("worker create deny names both pool specs", CREATE % ("w-1", PLAN)),
            ("worker-start deny names both pool specs", "orca orchestration worker-start --spec x"),
        ):
            extra_cases += 1
            got_msg = run("Bash", {"command": msg_cmd})
            if (got_msg.returncode != BLOCK
                    or "--agent claude --model sonnet --surface terminal" not in got_msg.stderr
                    or "--agent antigravity --model gemini-4-hydrogen --effort high --surface terminal" not in got_msg.stderr):
                failures.append("hybrid, %s: got %r" % (msg_label, got_msg.stderr))

        # active builder-ab trial via ~/.yw-models.json allows both trial worker specs, keeps reviewer strict
        ywm("use", "claude", "--no-automations")
        ywm("trial", "start", "builder-ab")
        for tr_name, tr_want, tr_cmd in (
            ("trial allows claude sonnet high worker", ALLOW, CREATE % ("loop-1", "--model sonnet --effort high --surface terminal")),
            ("trial allows antigravity hydrogen high worker", ALLOW, CREATE_AGY % ("loop-1", AGY_HYDRO)),
            ("trial blocks antigravity neon worker", BLOCK, CREATE_AGY % ("loop-1", AGY)),
            ("trial keeps reviewer claude sonnet", ALLOW, CREATE % ("review-1", OK)),
            ("trial blocks antigravity reviewer", BLOCK, CREATE_AGY % ("review-1", AGY_HYDRO)),
        ):
            extra_cases += 1
            got = run("Bash", {"command": tr_cmd})
            if got.returncode != tr_want or "Traceback" in got.stderr or (
                    tr_want == BLOCK and len(got.stderr.strip().splitlines()) != 1):
                failures.append("trial, %s: want %d got %d %s" % (tr_name, tr_want, got.returncode, got.stderr.strip()))
        ywm("trial", "stop")

        # 4-round escalation exemption via YW_ESCALATE=<owner/repo>#<pr-number> (Claude Code + --agy)
        gh_esc = Path(tmp, "gh")
        gh_esc_data = Path(tmp, "gh-esc.json")
        gh_esc.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "if os.environ.get('FAKE_GH_FAIL'):\n"
            "    sys.stderr.write('gh timed out\\n')\n"
            "    sys.exit(1)\n"
            "args = sys.argv[1:]\n"
            "data = json.load(open(os.environ['FAKE_GH_DATA']))\n"
            "if args[:1] == ['api']:\n"
            "    p = next((a for a in args if a.startswith('repos/')), None)\n"
            "    if p not in data: sys.exit(1)\n"
            "    print(json.dumps([data[p]] if '--slurp' in args else data[p]))\n"
            "    sys.exit(0)\n"
            "sys.exit(2)\n",
            encoding="utf-8",
        )
        gh_esc.chmod(0o755)
        esc_repo = Path(tmp, "esc_repo")
        esc_repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=str(esc_repo), check=True)
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/o/r.git"], cwd=str(esc_repo), check=True)
        esc_proj_json = Path(tmp, "esc_projects.json")
        esc_proj_json.write_text(json.dumps({
            "projects": {
                "demo": {"repo": "o/r", "orca_repo_id": "repo-1"},
                "twenty": {"repo": "georgetown-mdi-gates4/twenty", "orca_repo_id": "rid-twenty"},
            }
        }), encoding="utf-8")
        bot_user = {"login": "yiming-reviewer[bot]"}
        gh_esc_data.write_text(json.dumps({
            "repos/o/r/pulls/43/reviews": [
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T01:00:00Z", "user": bot_user},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T02:00:00Z", "user": bot_user},
                {"state": "COMMENTED", "body": "REVIEW 0", "submitted_at": "2026-12-07T03:00:00Z", "user": bot_user},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T03:30:00Z", "user": {"login": "emmanuelwunjc"}},
                {"state": "PENDING", "body": "BLOCK 1", "submitted_at": None, "user": bot_user},
            ],
            "repos/o/r/pulls/44/reviews": [
                {"state": "COMMENTED", "body": "BLOCK 2", "submitted_at": "2026-12-07T01:00:00Z", "user": bot_user},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T02:00:00Z", "user": bot_user},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T03:00:00Z", "user": bot_user},
                {"state": "COMMENTED", "body": "REVIEW 0", "submitted_at": "2026-12-07T04:00:00Z", "user": bot_user},
            ],
            "repos/o/r/pulls/45/reviews": [
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T01:00:00Z", "user": {"login": "emmanuelwunjc"}},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T02:00:00Z", "user": {"login": "emmanuelwunjc"}},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T03:00:00Z", "user": {"login": "emmanuelwunjc"}},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T04:00:00Z", "user": {"login": "emmanuelwunjc"}},
            ],
            "repos/georgetown-mdi-gates4/twenty/pulls/2701/reviews": [
                {"state": "COMMENTED", "body": "BLOCK 2", "submitted_at": "2026-12-07T01:00:00Z", "user": bot_user},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T02:00:00Z", "user": bot_user},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T03:00:00Z", "user": bot_user},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T04:00:00Z", "user": bot_user},
            ],
            "repos/other/repo/pulls/99/reviews": [
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T01:00:00Z", "user": bot_user},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T02:00:00Z", "user": bot_user},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T03:00:00Z", "user": bot_user},
                {"state": "COMMENTED", "body": "BLOCK 1", "submitted_at": "2026-12-07T04:00:00Z", "user": bot_user},
            ],
        }), encoding="utf-8")
        esc_env = {"FAKE_GH_DATA": str(gh_esc_data), "PROJECTS_JSON": str(esc_proj_json)}

        def check_esc(label, want, cmd, agy=False, extra=None, want_text=None, cwd=None):
            nonlocal extra_cases
            extra_cases += 1
            call_env = dict(esc_env, **(extra or {}))
            call_cwd = cwd or str(esc_repo)
            if agy:
                got = subprocess.run(
                    [sys.executable, HOOK, "--agy"], env=dict(env, **call_env), capture_output=True, text=True, cwd=call_cwd,
                    input=json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": cmd, "Cwd": call_cwd}}}),
                )
                parsed = json.loads(got.stdout) if got.stdout.strip() else {}
                got_code = BLOCK if parsed.get("decision") == "deny" else ALLOW
                reason = parsed.get("reason", "")
                if got.returncode != 0 or got_code != want or "Traceback" in got.stderr or (want_text and want_text not in reason):
                    failures.append("esc agy %s: want %d got %d out=%r err=%r" % (label, want, got_code, got.stdout, got.stderr))
            else:
                got = run("Bash", {"command": cmd}, cwd=call_cwd, extra_env=call_env)
                if (got.returncode != want or "Traceback" in got.stderr
                        or (want == BLOCK and len(got.stderr.strip().splitlines()) != 1)
                        or (want_text and want_text not in got.stderr)):
                    failures.append("esc %s: want %d got %d %s" % (label, want, got.returncode, got.stderr.strip()))

        ywm("use", "claude", "--no-automations")
        check_esc("no proof blocks opus worker", BLOCK, CREATE % ("w-1", PLAN))
        check_esc("no proof blocks opus launch", BLOCK, "orca agent launch --agent claude " + PLAN)
        check_esc("3 trusted rounds blocked (untrusted ignored)", BLOCK,
                  "YW_ESCALATE=o/r#43 " + (CREATE % ("w-1", PLAN)), want_text="3 non-PASS review rounds")
        check_esc("4 untrusted BLOCK reviews blocked", BLOCK,
                  "YW_ESCALATE=o/r#45 " + (CREATE % ("w-1", PLAN)), want_text="0 non-PASS review rounds")
        check_esc("foreign repo in YW_ESCALATE refused", BLOCK,
                  "YW_ESCALATE=other/repo#99 " + (CREATE % ("w-1", PLAN)), want_text="does not match target workspace repo")
        check_esc("unresolved target repo refused (fail closed)", BLOCK,
                  "YW_ESCALATE=o/r#44 " + (CREATE % ("w-1", PLAN)), cwd=tmp, want_text="cannot determine the target workspace repo")
        check_esc("4 rounds allowed on worktree create", ALLOW,
                  "YW_ESCALATE=o/r#44 " + (CREATE % ("w-1", PLAN)))
        check_esc("4 rounds allowed after env", ALLOW,
                  "env YW_ESCALATE=o/r#44 " + (CREATE % ("w-1", PLAN)))
        check_esc("4 rounds allowed after export", ALLOW,
                  "export YW_ESCALATE=o/r#44; " + (CREATE % ("w-1", PLAN)))
        check_esc("subshell export does not leak after closing paren", BLOCK,
                  "(export YW_ESCALATE=o/r#44); " + (CREATE % ("w-1", PLAN)))
        check_esc("subshell export overwrite does not leak outside", ALLOW,
                  "export YW_ESCALATE=o/r#44; (export YW_ESCALATE=other/repo#99); " + (CREATE % ("w-1", PLAN)))
        check_esc("non-leading YW_ESCALATE ignored and blocked", BLOCK,
                  "timeout 60 YW_ESCALATE=o/r#44 " + (CREATE % ("w-1", PLAN)))
        check_esc("4 rounds allowed on agent launch via --worktree path", ALLOW,
                  "YW_ESCALATE=o/r#44 orca agent launch --agent claude --worktree path:" + str(esc_repo) + " " + PLAN, cwd=tmp)
        check_esc("4 rounds allowed on remote worker-start", ALLOW,
                  "YW_ESCALATE=o/r#44 orca orchestration worker-start --on EG377 --worktree id:repo-1::/path/to/w-1 --agent claude --model opus --spec x")
        check_esc("remote worker-start resolves twenty id via orca repo list", ALLOW,
                  "YW_ESCALATE=georgetown-mdi-gates4/twenty#2701 orca orchestration worker-start --on EG377 --worktree id:64ed486f-0085-477a-9d9f-a4552aef276f::/remote/w-1 --agent claude --model opus --spec x", cwd=tmp)
        check_esc("id:<repo-id>::<path> uses repo id, not local path", BLOCK,
                  "YW_ESCALATE=o/r#44 orca orchestration worker-start --on EG377 --worktree id:rid-twenty::" + str(esc_repo) + " --agent claude --model opus --spec x", want_text="does not match target workspace repo")
        check_esc("remote worker-start --on without --worktree fails closed", BLOCK,
                  "YW_ESCALATE=o/r#44 orca orchestration worker-start --on EG377 --agent claude --model opus --spec x", want_text="cannot determine the target workspace repo")
        check_esc("remote worker-start --environment without --worktree fails closed", BLOCK,
                  "YW_ESCALATE=o/r#44 orca orchestration worker-start --environment EG377 --agent claude --model opus --spec x", want_text="cannot determine the target workspace repo")
        check_esc("remote new-child without --repo fails closed", BLOCK,
                  "YW_ESCALATE=o/r#44 orca orchestration worker-start --on EG377 --worktree new-child --agent claude --model opus --spec x",
                  want_text="cannot determine the target workspace repo")
        check_esc("remote new-top-level without --repo fails closed", BLOCK,
                  "YW_ESCALATE=o/r#44 orca orchestration worker-start --on EG377 --worktree new-top-level --agent claude --model opus --spec x",
                  want_text="cannot determine the target workspace repo")
        check_esc("remote new-child with --repo id:twenty allowed", ALLOW,
                  "YW_ESCALATE=georgetown-mdi-gates4/twenty#2701 orca orchestration worker-start --on EG377 --worktree new-child --repo id:rid-twenty --agent claude --model opus --spec x",
                  cwd=tmp)
        for sel_name, sel_val in (
            ("name:", "name:w-1"), ("branch:", "branch:feat/x"), ("issue:", "issue:44"),
            ("identity:", "identity:abc"), ("folder:", "folder:f-1"), ("bare path", "/tmp/other-ws"),
        ):
            check_esc("unsupported --worktree %s fails closed" % sel_name, BLOCK,
                      "YW_ESCALATE=o/r#44 orca agent launch --agent claude --worktree " + sel_val + " " + PLAN,
                      want_text="cannot determine the target workspace repo")
        check_esc("projects.json --repo id matches twenty repo", ALLOW,
                  "YW_ESCALATE=georgetown-mdi-gates4/twenty#2701 " + (CREATE % ("w-1", "--repo id:rid-twenty " + PLAN)), cwd=tmp)
        check_esc("--repo name:twenty matches twenty repo", ALLOW,
                  "YW_ESCALATE=georgetown-mdi-gates4/twenty#2701 " + (CREATE % ("w-1", "--repo name:twenty " + PLAN)), cwd=tmp)
        check_esc("--repo owner/name.git strips .git suffix", ALLOW,
                  "YW_ESCALATE=georgetown-mdi-gates4/twenty#2701 " + (CREATE % ("w-1", "--repo georgetown-mdi-gates4/twenty.git " + PLAN)), cwd=tmp)
        check_esc("projects.json --repo id refuses foreign YW_ESCALATE repo", BLOCK,
                  "YW_ESCALATE=o/r#44 " + (CREATE % ("w-1", "--repo id:rid-twenty " + PLAN)), cwd=tmp, want_text="does not match target workspace repo")
        check_esc("wrong model blocked with YW_ESCALATE", BLOCK,
                  "YW_ESCALATE=o/r#44 " + (CREATE % ("w-1", "--model haiku --surface terminal")))
        check_esc("wrong effort blocked with YW_ESCALATE", BLOCK,
                  "YW_ESCALATE=o/r#44 " + (CREATE % ("w-1", "--model opus --effort high --surface terminal")))
        check_esc("cross-route model blocked with YW_ESCALATE", BLOCK,
                  "YW_ESCALATE=o/r#44 " + (CREATE_AGY % ("w-1", AGY)))
        check_esc("malformed YW_ESCALATE blocked", BLOCK,
                  "YW_ESCALATE=bad " + (CREATE % ("w-1", PLAN)), want_text="<owner/repo>#<pr-number>")
        check_esc("reviewer role stays blocked with YW_ESCALATE", BLOCK,
                  "YW_ESCALATE=o/r#44 " + (CREATE % ("review-1", PLAN)))
        check_esc("gh failure blocks (fail closed)", BLOCK,
                  "YW_ESCALATE=o/r#44 " + (CREATE % ("w-1", PLAN)), extra={"FAKE_GH_FAIL": "1"}, want_text="could not verify")

        # Failover blocks YW_ESCALATE
        ywm("failover", "worker", "--no-automations")
        check_esc("failover blocks YW_ESCALATE", BLOCK,
                  "YW_ESCALATE=o/r#44 " + (CREATE % ("w-1", PLAN)), want_text="failover is active")
        ywm("reset", "--no-automations")

        # Antigravity agy-week and agy-claude routes (both Bash and --agy)
        ywm("use", "agy-week", "--no-automations")
        check_esc("agy-week neon without proof blocked via --agy", BLOCK, CREATE_AGY % ("w-1", AGY), agy=True)
        check_esc("agy-week neon 3 rounds blocked via --agy", BLOCK,
                  "YW_ESCALATE=o/r#43 " + (CREATE_AGY % ("w-1", AGY)), agy=True, want_text="3 non-PASS review rounds")
        check_esc("agy-week neon untrusted 4 rounds blocked via --agy", BLOCK,
                  "YW_ESCALATE=o/r#45 " + (CREATE_AGY % ("w-1", AGY)), agy=True, want_text="0 non-PASS review rounds")
        check_esc("agy-week neon foreign repo refused via --agy", BLOCK,
                  "YW_ESCALATE=other/repo#99 " + (CREATE_AGY % ("w-1", AGY)), agy=True, want_text="does not match target workspace repo")
        check_esc("agy-week neon 4 rounds allowed via --agy", ALLOW,
                  "YW_ESCALATE=o/r#44 " + (CREATE_AGY % ("w-1", AGY)), agy=True)
        check_esc("agy-week wrong neon effort blocked via --agy", BLOCK,
                  "YW_ESCALATE=o/r#44 " + (CREATE_AGY % ("w-1", "--model gemini-4-neon --effort low --surface terminal")), agy=True)
        check_esc("agy-week gh failure blocked via --agy", BLOCK,
                  "YW_ESCALATE=o/r#44 " + (CREATE_AGY % ("w-1", AGY)), agy=True, extra={"FAKE_GH_FAIL": "1"}, want_text="could not verify")
        ywm("use", "agy-claude", "--no-automations")
        check_esc("agy-claude opus 4 rounds allowed", ALLOW,
                  "YW_ESCALATE=o/r#44 " + (CREATE_AGY % ("w-1", AGY_CLAUDE_OPUS)))
        ywm("use", "claude", "--no-automations")
        gh_esc.unlink()
        gh_esc_data.unlink()
        esc_proj_json.unlink()

        # Expired until falls back to previous preset (claude)
        state_file = Path(tmp, ".yw-models.json")
        state_file.write_text(json.dumps({
            "preset": "agy-week", "previous_preset": "claude", "until": "2000-01-01"
        }))
        if run("Bash", {"command": CREATE % ("w-1", OK)}).returncode != ALLOW:
            failures.append("expired agy-week did not fall back to claude")
        if run("Bash", {"command": CREATE_AGY % ("w-1", AGY_HYDRO)}).returncode != BLOCK:
            failures.append("expired agy-week still allowed agy")

        # Custom per-role overrides via yw-models set
        state_file.unlink()
        ywm("set", "worker", "claude", "haiku", "-", "chat")
        ywm("set", "plan", "claude", "claude-sonnet-5-5")
        ywm("set", "reviewer", "antigravity", "gemini-4-neon", "high", "terminal")
        ywm("set", "subagent", "claude", "haiku")
        ywm("set", "automation", "claude", "sonnet", "--no-automations")
        for name, want, command in CUSTOM_BASH:
            got = run("Bash", {"command": command})
            if got.returncode != want:
                failures.append("custom, %s: want %d got %d %s" % (name, want, got.returncode, got.stderr.strip()))
        for kind, model in (("Plan", "sonnet"), ("general-purpose", "haiku")):
            got = run("Agent", {"prompt": "p", "subagent_type": kind})
            if '"model": "%s"' % model not in got.stdout:
                failures.append("custom, agent %s: want %s got %s" % (kind, model, got.stdout))

        # Non-worker role on chat surface via worker-start (--name and --worktree)
        ywm("set", "reviewer", "antigravity", "gemini-4-neon", "high", "chat")
        for name, want, command in CHAT_ROLE_BASH:
            got = run("Bash", {"command": command})
            if got.returncode != want or "Traceback" in got.stderr or (
                    want == BLOCK and len(got.stderr.strip().splitlines()) != 1):
                failures.append("chat-role, %s: want %d got %d %s" % (name, want, got.returncode, got.stderr.strip()))
        # A repo config cannot change the roles or disable model_rule
        state_file.unlink()
        repo = Path(tmp, "repo")
        repo.mkdir()
        Path(repo, ".handrail.toml").write_text("[rules]\nmodel_rule = false\n")
        Path(repo, ".yw-models.json").write_text(json.dumps({"preset": "agy-week"}))
        if run("Bash", {"command": CREATE_AGY % ("x", AGY)}, str(repo)).returncode != BLOCK:
            failures.append("a repo config changed the roles or disabled the rule")

        # The user can switch the rule off via ~/.handrail.toml, and broken configs keep defaults armed
        config = Path(tmp, ".handrail.toml")
        for text, want in (("[rules]\nmodel_rule = false\n", ALLOW), ("not toml [", BLOCK)):
            config.write_text(text)
            got = run("Bash", {"command": CREATE % ("x", PLAN)})
            if got.returncode != want or "Traceback" in got.stderr:
                failures.append("handrail %r: want %d got %d %s" % (text, want, got.returncode, got.stderr))
        config.unlink()
        for bad_state in ("not json {", json.dumps({"preset": "nope"}), json.dumps({"overrides": "bad"})):
            state_file.write_text(bad_state)
            got = run("Bash", {"command": CREATE % ("x", PLAN)})
            if got.returncode != BLOCK or "Traceback" in got.stderr:
                failures.append("bad state %r: want %d got %d %s" % (bad_state, BLOCK, got.returncode, got.stderr))

        # agy-shaped payloads (run_command, manage_task send_input, send_command_input, invoke_subagent)
        # plus --agy JSON mode and direct Python check_agy() entry point
        state_file.unlink()
        ywm("use", "agy-week", "--no-automations")
        ywm("tier", "orchestrator", "low")

        def run_raw(payload, extra_args=(), cwd=tmp):
            return subprocess.run([sys.executable, HOOK, *extra_args], env=env, capture_output=True, text=True,
                                  cwd=cwd, input=json.dumps(payload))

        agy_payload_cases = [
            ("agy run_command bad claude worker", BLOCK,
             {"toolCall": {"name": "run_command", "args": {"CommandLine": CREATE % ("w-1", OK), "Cwd": tmp}}}),
            ("agy run_command good agy worker", ALLOW,
             {"toolCall": {"name": "run_command", "args": {"CommandLine": CREATE_AGY % ("w-1", AGY_HYDRO), "Cwd": tmp}}}),
            ("agy run_command orchestrator respects tier low", ALLOW,
             {"toolCall": {"name": "run_command", "args": {
                 "CommandLine": CREATE_AGY % ("orchestrator-1", "--model gemini-4-neon --effort low --surface terminal"),
                 "Cwd": tmp}}}),
            ("agy run_command orchestrator blocks high when tiered low", BLOCK,
             {"toolCall": {"name": "run_command", "args": {"CommandLine": CREATE_AGY % ("orchestrator-1", AGY), "Cwd": tmp}}}),
            ("agy run_command non-orca allowed", ALLOW,
             {"toolCall": {"name": "run_command", "args": {"CommandLine": "git status", "Cwd": tmp}}}),
            ("agy manage_task send_input blocks bad worker-start", BLOCK,
             {"toolCall": {"name": "manage_task", "args": {
                 "Action": "send_input", "TaskId": "t1",
                 "Input": "orca orchestration worker-start --spec x"}}}),
            ("agy manage_task list allowed", ALLOW,
             {"toolCall": {"name": "manage_task", "args": {"Action": "list"}}}),
            ("agy send_command_input blocks bad create", BLOCK,
             {"toolCall": {"name": "send_command_input", "args": {"Input": CREATE % ("w-1", OK)}}}),
            ("agy invoke_subagent blocks fork", BLOCK,
             {"toolCall": {"name": "invoke_subagent", "args": {"TypeName": "fork", "Role": "R", "Prompt": "p"}}}),
            ("agy invoke_subagent allows inherit under claude subagent role", ALLOW,
             {"toolCall": {"name": "invoke_subagent", "args": {"TypeName": "research", "Role": "R", "Prompt": "p", "Model": "inherit"}}}),
        ]
        for name, want, payload in agy_payload_cases:
            got = run_raw(payload)
            if got.returncode != want or "Traceback" in got.stderr:
                failures.append("%s: want %d got %d %s" % (name, want, got.returncode, got.stderr.strip()))

        # --agy mode prints JSON {"decision": "deny", "reason": ...} and exits 0
        got_agy_mode = run_raw(agy_payload_cases[0][2], extra_args=("--agy",))
        try:
            parsed_agy = json.loads(got_agy_mode.stdout)
        except ValueError:
            parsed_agy = {}
        if got_agy_mode.returncode != 0 or parsed_agy.get("decision") != "deny" or not parsed_agy.get("reason"):
            failures.append("--agy deny output malformed: rc=%d out=%r err=%r" % (
                got_agy_mode.returncode, got_agy_mode.stdout, got_agy_mode.stderr))
        got_agy_ok = run_raw(agy_payload_cases[1][2], extra_args=("--agy",))
        if got_agy_ok.returncode != 0 or got_agy_ok.stdout.strip():
            failures.append("--agy allow output not empty: rc=%d out=%r" % (got_agy_ok.returncode, got_agy_ok.stdout))

        # agy invoke_subagent enforces Model when subagent role uses antigravity
        ywm("set", "subagent", "antigravity", "flash")
        for sub_name, sub_want, sub_args in (
            ("flash blocks pro", BLOCK, {"TypeName": "research", "Role": "R", "Prompt": "p", "Model": "pro"}),
            ("flash blocks omitted Model (defaults inherit)", BLOCK, {"TypeName": "research", "Role": "R", "Prompt": "p"}),
            ("flash allows flash", ALLOW, {"TypeName": "research", "Role": "R", "Prompt": "p", "Model": "flash"}),
        ):
            extra_cases += 1
            got_sub = run_raw({"toolCall": {"name": "invoke_subagent", "args": sub_args}})
            if got_sub.returncode != sub_want or "Traceback" in got_sub.stderr:
                failures.append("agy invoke_subagent %s: want %d got %d %s" % (
                    sub_name, sub_want, got_sub.returncode, got_sub.stderr.strip()))

        # agy_subagent_models mapping for neon, hydrogen, orchestrator-neon -> ["inherit", "pro"] and omitted Model -> "inherit"
        for agy_sub_model in ("gemini-4-neon", "gemini-4-hydrogen", "gemini-pro-orchestrator-neon"):
            ywm("set", "subagent", "antigravity", agy_sub_model)
            for sub_name, sub_want, sub_args in (
                ("%s allows pro" % agy_sub_model, ALLOW, {"TypeName": "research", "Role": "R", "Prompt": "p", "Model": "pro"}),
                ("%s allows inherit" % agy_sub_model, ALLOW, {"TypeName": "research", "Role": "R", "Prompt": "p", "Model": "inherit"}),
                ("%s allows omitted Model (defaults inherit)" % agy_sub_model, ALLOW, {"TypeName": "research", "Role": "R", "Prompt": "p"}),
                ("%s blocks flash" % agy_sub_model, BLOCK, {"TypeName": "research", "Role": "R", "Prompt": "p", "Model": "flash"}),
                ("%s blocks flash_lite" % agy_sub_model, BLOCK, {"TypeName": "research", "Role": "R", "Prompt": "p", "Model": "flash_lite"}),
            ):
                extra_cases += 1
                got_sub = run_raw({"toolCall": {"name": "invoke_subagent", "args": sub_args}})
                if got_sub.returncode != sub_want or "Traceback" in got_sub.stderr:
                    failures.append("agy invoke_subagent %s: want %d got %d %s" % (
                        sub_name, sub_want, got_sub.returncode, got_sub.stderr.strip()))

        # Callable check_agy() entry point for agy/hook.py
        spec = importlib.util.spec_from_file_location("model_rule_mod", HOOK)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        extra_cases += 2
        deny_res = mod.check_agy(agy_payload_cases[0][2], home=tmp)
        allow_res = mod.check_agy(agy_payload_cases[1][2], home=tmp)
        if not (isinstance(deny_res, dict) and deny_res.get("decision") == "deny"):
            failures.append("check_agy deny failed: %r" % (deny_res,))
        if allow_res is not None:
            failures.append("check_agy allow failed: %r" % (allow_res,))

        # --agy and check_agy() fail closed on invalid JSON, non-object JSON, and malformed toolCall/args
        def run_text(raw_text, extra_args=("--agy",), hook_path=HOOK):
            return subprocess.run([sys.executable, hook_path, *extra_args], env=env,
                                  capture_output=True, text=True, cwd=tmp, input=raw_text)

        def check_agy_deny(label, proc):
            nonlocal extra_cases
            extra_cases += 1
            try:
                parsed = json.loads(proc.stdout)
            except ValueError:
                parsed = {}
            if (proc.returncode != 0 or "Traceback" in proc.stderr
                    or parsed.get("decision") != "deny" or not parsed.get("reason")):
                failures.append("--agy fail-closed %s: rc=%d out=%r err=%r" % (
                    label, proc.returncode, proc.stdout, proc.stderr))

        check_agy_deny("invalid JSON", run_text("{not valid json"))
        malformed_payloads = [
            ("null JSON", None),
            ("list JSON", []),
            ("string JSON", "hello"),
            ("int JSON", 42),
            ("missing toolCall", {}),
            ("non-dict toolCall", {"toolCall": "run_command"}),
            ("null toolCall", {"toolCall": None}),
            ("missing toolCall.name", {"toolCall": {"args": {}}}),
            ("non-dict toolCall.args string", {"toolCall": {"name": "run_command", "args": "bad"}}),
            ("non-dict toolCall.args list", {"toolCall": {"name": "run_command", "args": []}}),
        ]
        for label, bad_payload in malformed_payloads:
            check_agy_deny(label, run_text(json.dumps(bad_payload)))
            extra_cases += 1
            res = mod.check_agy(bad_payload, home=tmp)
            if not (isinstance(res, dict) and res.get("decision") == "deny" and res.get("reason")):
                failures.append("check_agy fail-closed %s: got %r" % (label, res))

        # Corrupt and missing tools/models.json fail closed with deny JSON and no traceback
        iso = Path(tmp, "corrupt_repo")
        (iso / "hooks").mkdir(parents=True)
        (iso / "tools").mkdir(parents=True)
        shutil.copy2(HOOK, iso / "hooks" / "model-rule.py")
        shutil.copy2(ROOT / "hooks" / "handrail_config.py", iso / "hooks" / "handrail_config.py")
        shutil.copy2(ROOT / "tools" / "yw_models.py", iso / "tools" / "yw_models.py")
        shutil.copy2(ROOT / "tools" / "yw_models_pool.py", iso / "tools" / "yw_models_pool.py")
        (iso / "tools" / "models.json").write_text("{corrupt catalog", encoding="utf-8")
        check_agy_deny(
            "corrupt models.json",
            run_text(json.dumps(agy_payload_cases[1][2]), hook_path=str(iso / "hooks" / "model-rule.py")),
        )
        orig_data_file = mod.yw_models.DATA_FILE
        try:
            for label, bad_file in (
                ("corrupt models.json", iso / "tools" / "models.json"),
                ("missing models.json", iso / "tools" / "missing-models.json"),
            ):
                extra_cases += 1
                mod.yw_models.DATA_FILE = bad_file
                res = mod.check_agy(agy_payload_cases[1][2], home=tmp)
                if not (isinstance(res, dict) and res.get("decision") == "deny" and res.get("reason")):
                    failures.append("check_agy %s: got %r" % (label, res))
        finally:
            mod.yw_models.DATA_FILE = orig_data_file

    for line in failures:
        print("FAIL " + line)
    total = len(BASH) + len(AGENT) + len(AGY_BASH) + len(AGY_CLAUDE_BASH) + len(SYNTHETIC_BOT_EXCEPTION_BASH) + len(CUSTOM_BASH) + len(CHAT_ROLE_BASH) + 17 + len(agy_payload_cases) + 2 + extra_cases
    print("%d of %d cases pass" % (total - len(failures), total))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
