#!/usr/bin/env python3
"""Cases for faults inside agy/hook.py: in mode pre it answers deny by itself.

agy-windows-start-selftest.py runs them with its own `check`, so a failure here
fails that test. It also holds the small helpers that both files use.
"""
import json
import os
import shlex
import subprocess
import sys

from agy_plain_copy import ROOT

sys.path.insert(0, str(ROOT / "agy"))
import installed  # noqa: E402


def one_answer(out):
    """The JSON object that stdout holds, or None when it holds no single object."""
    try:
        answer = json.loads(out)
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None


def shell_call(repo):
    return json.dumps({"conversationId": "t", "cwd": str(repo), "toolCall": {
        "name": "run_command", "args": {"CommandLine": "echo hello", "Cwd": str(repo)}}}).encode("utf-8")


def trust_workspace(home, repo):
    """Add `repo` to the isolated `home` agy trustedWorkspaces list."""
    settings_path = home / ".gemini" / "antigravity-cli" / "settings.json"
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.is_file() else {}
    trusted = list(data.get("trustedWorkspaces") or [])
    entry = str(repo.resolve())
    if entry not in trusted:
        trusted.append(entry)
    data["trustedWorkspaces"] = trusted
    settings_path.write_text(json.dumps(data), encoding="utf-8")


def make_repo(repo, command, trust_home=None):
    """A git repo whose one PreToolUse repo hook runs `command`."""
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True, timeout=60)
    (repo / ".claude").mkdir()
    hook = {"type": "command", "command": command}
    (repo / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [hook]}]}}), encoding="utf-8")
    if trust_home is not None:
        trust_workspace(trust_home, repo)
    return shell_call(repo)


def says(**answer):
    return f"echo {shlex.quote(json.dumps(answer))}"


def decides(decision):
    return says(hookSpecificOutput={"permissionDecision": decision, "permissionDecisionReason": "yw-test"})


def quiet_guards(hooks):
    """The two guards that hook.py starts for every shell call, each one passing."""
    hooks.mkdir(parents=True, exist_ok=True)
    (hooks / "no-ai-attribution.py").write_text("", encoding="utf-8")
    (hooks / "git-safety-guard.sh").write_text("exit 0\n", encoding="utf-8")


def check_adapter_faults(tmp, check):
    """hook.py itself answers deny when something in mode pre raises or exits."""
    repo = tmp / "fault-repo"
    deny = make_repo(repo, "echo yw-test >&2; exit 2", trust_home=tmp)
    env = dict(os.environ, HOME=str(tmp), USERPROFILE=str(tmp))

    def adapter(name, module=None, guards=None):
        folder = tmp / name / "plugin"
        hooks, tools = tmp / name / "hooks", tmp / name / "tools"
        for path in (folder, tools):
            path.mkdir(parents=True)
        quiet_guards(hooks)
        for file in installed.COPIED:
            (folder / file).write_bytes((ROOT / "agy" / file).read_bytes())
        (folder / "paths.json").write_text(json.dumps({"hooks": str(hooks)}), encoding="utf-8")
        if module is not None:
            (folder / "yw_shell.py").write_text(module, encoding="utf-8")
        for file, code in (guards or {}).items():
            (tmp / name / file).write_text(code, encoding="utf-8")
        return folder / "hook.py"

    def run(hook, payload=deny, before="", mode="pre"):
        start = f"import runpy, sys; {before}sys.argv = [{str(hook)!r}, {mode!r}]; " \
                f"runpy.run_path({str(hook)!r}, run_name='__main__')"
        return subprocess.run([sys.executable, "-c", start], input=payload, capture_output=True, env=env, timeout=60)

    def denied(label, hook, payload=deny):
        done = run(hook, payload)
        answer = one_answer(done.stdout)
        check(f"{label}: deny", done.returncode == 0 and bool(answer) and answer.get("decision") == "deny",
              (done.returncode, done.stdout, done.stderr[-300:]))

    notice = "import json\nprint(json.dumps({'hookSpecificOutput': {'additionalContext': 'yw-notice'}}))\n"
    transcript = tmp / "transcript.jsonl"
    transcript.write_text(json.dumps({"type": "USER_INPUT", "content": "hi"}) + "\n", encoding="utf-8")
    turn = json.dumps({"conversationId": "t", "cwd": str(repo), "transcriptPath": str(transcript)}).encode("utf-8")
    hook = adapter("notice", guards={"hooks/context-handoff.py": notice})
    for mode in ("pre-invocation", "post-invocation"):
        done = run(hook, turn, mode=mode)
        steps = (one_answer(done.stdout) or {}).get("injectSteps") or []
        check(f"{mode}: the notice text arrives",
              [s["systemMessage"]["systemMessage"] for s in steps] == ["yw-notice"], (done.stdout, done.stderr[-300:]))
    (hook.parent / "context_hook.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    for mode in ("pre-invocation", "post-invocation"):
        done = run(hook, turn, mode=mode)
        check(f"{mode}: a context_hook.py that does not load is named",
              b"context_hook.py" in done.stderr, (done.returncode, done.stdout, done.stderr[-300:]))
    done = run(hook)
    check("a context_hook.py that does not load: the usual deny of mode pre",
          (done.returncode, one_answer(done.stdout)) == (0, {"decision": "deny", "reason": "yw-test"}), done.stdout)

    real = (ROOT / "agy" / "yw_shell.py").read_text(encoding="utf-8")  # each name that hook.py imports
    shell = real + "\n\ndef git_shell(name):\n    return name\n\n\ndef decided(*args, **kwargs):\n    "
    handrail = "DEFAULTS = {}\n"
    denied("yw_shell.py exits at import", adapter("exit-shell", module="import sys\nsys.exit()\n"))
    hook = adapter("exit-calls")
    (hook.parent / "tool_calls.py").write_text("import sys\nsys.exit()\n", encoding="utf-8")
    denied("tool_calls.py exits at import", hook)
    hook = adapter("exit-root")
    (hook.parent / "repo_root.py").write_text("import sys\nsys.exit()\n", encoding="utf-8")
    denied("repo_root.py exits at import", hook)
    hook = adapter("exit-repo-hooks")
    (hook.parent / "repo_hooks.py").write_text("import sys\nsys.exit()\n", encoding="utf-8")
    denied("repo_hooks.py exits at import", hook)
    hook = adapter("exit-dispatch")
    (hook.parent / "pre_dispatch.py").write_text("import sys\nsys.exit()\n", encoding="utf-8")
    done = run(hook)  # the repo hook denies too, so the reason must name the file
    check("pre_dispatch.py exits at import: a deny that names it",
          "pre_dispatch.py" in (one_answer(done.stdout) or {}).get("reason", ""), (done.stdout, done.stderr[-300:]))
    denied("handrail_config.py exits at import",
           adapter("exit-config", guards={"hooks/handrail_config.py": "raise SystemExit(0)\n"}))
    denied("local_review.py exits at import", adapter("exit-review", guards={
        "hooks/handrail_config.py": handrail + "def load(cwd=None):\n    return None\n",
        "tools/local_review.py": "raise SystemExit(0)\n"}))
    denied("a function raises SystemExit", adapter("call-exit", module=shell + "raise SystemExit(0)\n"))
    denied("a function raises an error", adapter("call-error", module=shell + "raise RuntimeError('yw')\n"))
    denied("a function raises a BaseException", adapter("call-base", module=shell + "raise KeyboardInterrupt\n"))

    hook = adapter("usual")
    done = run(hook, before="sys.stderr = None; ")
    check("no stderr: the usual deny", done.returncode == 0 and one_answer(done.stdout)
          == {"decision": "deny", "reason": "yw-test"}, (done.returncode, done.stdout))
    warns = make_repo(tmp / "warns", says(systemMessage="yw-warning"), trust_home=tmp)
    done = run(hook, warns, before="sys.stderr = None; ")
    check("no stderr: a warning stays out of the answer", (done.returncode, done.stdout) == (0, b""),
          (done.returncode, done.stdout))
    done = run(hook, before="sys.stdout = None; ")
    check("no stdout: status 0 and no error", (done.returncode, done.stderr) == (0, b""),
          (done.returncode, done.stderr[-300:]))
    done = run(hook, mode="bogus")
    check("an unknown mode: status 2 and no stdout", (done.returncode, done.stdout) == (2, b""),
          (done.returncode, done.stdout, done.stderr))

    for number, decision in enumerate(("deny", "DENY", "Deny", "dEnY")):
        denied(f"a repo hook says {decision}", hook, make_repo(tmp / f"case-{number}", decides(decision), trust_home=tmp))
        rule = adapter(f"rule-{number}", guards={
            "hooks/model-rule.py": f"print('{{\"decision\": \"{decision}\", \"reason\": \"yw\"}}')\n"})
        denied(f"model-rule.py says {decision}", rule, shell_call(tmp))
