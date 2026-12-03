#!/usr/bin/env python3
"""Self-test for model-rule.py. Run it after any edit to that hook.

A fake `orca` on PATH answers `automations list`, and HOME is a temp folder, so
the defaults apply unless a case writes a config. Nothing real starts.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HOOK = str(Path(__file__).with_name("model-rule.py"))
BLOCK, ALLOW = 2, 0
LIST = {"result": {"automations": [{"id": "bot-1", "bot": {"botId": "b"}}, {"id": "proj-1"}]}}
CREATE = "orca worktree create --name %s --agent claude %s"
OK = "--model sonnet --surface terminal"
PLAN = "--model opus --surface terminal"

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
    # b. worktree create and agent launch
    ("sonnet terminal", ALLOW, CREATE % ("loop-1", OK)),
    ("full sonnet id", ALLOW, CREATE % ("loop-1", "--model=claude-sonnet-5-5 --surface=terminal")),
    ("sonnet chat", BLOCK, CREATE % ("loop-1", "--model sonnet --surface chat")),
    ("no model", BLOCK, CREATE % ("loop-1", "--surface terminal")),
    ("no surface", BLOCK, CREATE % ("loop-1", "--model sonnet")),
    ("opus worker", BLOCK, CREATE % ("loop-1", PLAN)),
    ("opus grill", ALLOW, CREATE % ('"grill-$t-x"', PLAN)),
    ("opus plan", ALLOW, CREATE % ("plan-x", PLAN)),
    ("sonnet grill", BLOCK, CREATE % ("grill-4", OK)),
    ("chat grill", BLOCK, CREATE % ("grill-4", "--model opus --surface chat")),
    ("no agent", ALLOW, "orca worktree create --name x --json"),
    ("codex agent", ALLOW, "orca worktree create --name x --agent codex"),
    ("agent in a variable", BLOCK, 'orca worktree create --name x --agent "$A"'),
    ("flags inside the prompt do not count", BLOCK,
     CREATE % ("x", '--prompt "use --model sonnet --surface terminal"')),
    ("launch, sonnet terminal", ALLOW, "orca agent launch --agent claude " + OK),
    ("launch, no model", BLOCK, "orca agent launch --agent claude"),
    ("launch into a grill by path", ALLOW, "orca agent launch --agent claude --worktree path:/w/grill-4 " + PLAN),
    ("launch into a grill, sonnet", BLOCK, "orca agent launch --agent claude --worktree name:grill-4 " + OK),
    ("launch, $ORCA_CLI_COMMAND", BLOCK, "$ORCA_CLI_COMMAND agent launch --agent claude"),
    # c. automations
    ("bot create, sonnet", BLOCK, "orca automations create --name n --bot b --model sonnet --prompt p"),
    ("bot create, opus", ALLOW, "orca automations create --name n --bot b --model opus --prompt p"),
    ("bot create, no model", ALLOW, "orca automations create --name n --bot b --prompt p"),
    ("project create, sonnet", ALLOW, "orca automations create --name n --provider claude --model sonnet"),
    ("bot edit, sonnet", BLOCK, "orca automations edit bot-1 --model sonnet"),
    ("bot edit by --id, sonnet", BLOCK, "orca automations edit --id bot-1 --model sonnet"),
    ("bot edit, opus", ALLOW, "orca automations edit bot-1 --model opus"),
    ("project edit, sonnet", ALLOW, "orca automations edit proj-1 --model sonnet"),
    ("unknown id, sonnet", BLOCK, "orca automations edit nope --model sonnet"),
    ("edit with no model", ALLOW, "orca automations edit bot-1 --disabled"),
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

CUSTOM = """[model_rule]
bot = { model = "sonnet" }
plan = { model = "claude-sonnet-5-5" }
worker = { model = "haiku", surface = "chat" }
subagent = { model = "haiku" }
"""
CUSTOM_BASH = [
    ("worker on the custom model and surface", ALLOW, CREATE % ("x", "--model haiku --surface chat")),
    ("worker on the default", BLOCK, CREATE % ("x", OK)),
    ("chat worker-start with the model", ALLOW, "orca orchestration worker-start --agent claude --model haiku --spec x"),
    ("chat worker-start without the model", BLOCK, "orca orchestration worker-start --agent claude --spec x"),
    ("plan keeps the default surface", ALLOW,
     CREATE % ("plan-x", "--model claude-sonnet-5-5 --surface terminal")),
    ("grill keeps the default", ALLOW, CREATE % ("grill-x", PLAN)),
    ("bot on the custom model", ALLOW, "orca automations create --name n --bot b --model sonnet"),
    ("bot on the default", BLOCK, "orca automations create --name n --bot b --model opus"),
]


def main():
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        orca = Path(tmp, "orca")
        orca.write_text("#!/bin/sh\necho '%s'\n" % json.dumps(LIST))
        orca.chmod(0o755)
        env = dict(os.environ, HOME=tmp, PATH=tmp + os.pathsep + os.environ.get("PATH", ""))

        def run(tool, data, cwd=tmp):
            return subprocess.run([sys.executable, HOOK], env=env, capture_output=True, text=True, cwd=cwd,
                                  input=json.dumps({"tool_name": tool, "tool_input": data, "cwd": cwd}))

        for name, want, command in BASH:
            got = run("Bash", {"command": command})
            if got.returncode != want or "Traceback" in got.stderr or (
                    want == BLOCK and len(got.stderr.strip().splitlines()) != 1):
                failures.append("%s: want %d got %d %s" % (name, want, got.returncode, got.stderr.strip()))
        # launch with no --worktree takes the workspace of the call's folder
        grill = Path(tmp, "grill-9", "sub")
        grill.mkdir(parents=True)
        Path(grill.parent, ".git").write_text("x")
        for want, flags in ((ALLOW, PLAN), (BLOCK, OK)):
            got = run("Bash", {"command": "orca agent launch --agent claude " + flags}, str(grill))
            if got.returncode != want:
                failures.append("launch from a grill folder, %s: want %d got %d" % (flags, want, got.returncode))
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
        # a custom user config changes what each role needs
        config = Path(tmp, ".handrail.toml")
        config.write_text(CUSTOM)
        for name, want, command in CUSTOM_BASH:
            got = run("Bash", {"command": command})
            if got.returncode != want:
                failures.append("custom, %s: want %d got %d %s" % (name, want, got.returncode, got.stderr.strip()))
        for kind, model in (("Plan", "sonnet"), ("general-purpose", "haiku")):
            got = run("Agent", {"prompt": "p", "subagent_type": kind})
            if '"model": "%s"' % model not in got.stdout:
                failures.append("custom, agent %s: want %s got %s" % (kind, model, got.stdout))
        # a repo config cannot change the roles
        config.unlink()
        repo = Path(tmp, "repo")
        repo.mkdir()
        Path(repo, ".handrail.toml").write_text(CUSTOM + "[rules]\nmodel_rule = false\n")
        if run("Bash", {"command": CREATE % ("x", "--model haiku --surface chat")}, str(repo)).returncode != BLOCK:
            failures.append("a repo config changed the roles")
        # the user can switch the rule off, and a broken config keeps the defaults
        for text, want in (("[rules]\nmodel_rule = false\n", ALLOW), ("not toml [", BLOCK),
                           ('[model_rule]\nworker = "opus"\n', BLOCK)):
            config.write_text(text)
            got = run("Bash", {"command": CREATE % ("x", PLAN)})
            if got.returncode != want or "Traceback" in got.stderr:
                failures.append("config %r: want %d got %d %s" % (text, want, got.returncode, got.stderr))
    for line in failures:
        print("FAIL " + line)
    total = len(BASH) + len(AGENT) + len(CUSTOM_BASH) + 8
    print("%d of %d cases pass" % (total - len(failures), total))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
