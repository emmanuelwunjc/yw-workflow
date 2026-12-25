#!/usr/bin/env python3
"""Self-test for the home folder path category (hooks/pii_home.py).

The guard reads GitHub write commands. All paths are assembled at runtime.
"""
import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("base", HERE / "pii-env-guard-selftest.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

LABEL = "home folder path"
NAME = "jdoe" + "kim"
QUOTED_ADVICE = ("A gh write in this command can be text inside quotes. The guard cannot "
                 "tell such text from a command that runs. Write each path in this "
                 "command relative to the working folder.")


def path(kind, name=NAME):
    sep = "\\" if kind == "win" else "/"
    head = {"mac": ["", "Users"], "linux": ["", "home"],
            "win": ["C:", "Users"], "winfwd": ["C:", "Users"]}[kind]
    return sep.join(head + [name, "notes", "a.md"])


FORMS = ("mac", "linux", "win", "winfwd")


def main():
    failures, cases = [], 0
    with tempfile.TemporaryDirectory(prefix="pii-home-test-",
                                     dir=base._non_scratch_temp_base()) as tmp:
        tmp = Path(tmp)
        home = tmp / "home"
        home.mkdir()
        repo = base.init_repo(tmp / "repo")

        def run(command, tool="Bash"):
            payload = {"tool_name": tool, "cwd": str(repo), "tool_input": {"command": command}}
            # The PowerShell words are read at the entry point of the hook.
            entry = base.invoke_cli if tool == "PowerShell" else base.invoke
            return entry(payload, home, repo)

        def check(label, command, want, tool="Bash", advice="~"):
            nonlocal cases
            cases += 1
            proc = run(command, tool)
            decision, reason = base.parse_decision(proc)
            if decision != want:
                failures.append(f"FAIL {label}: want {want}, got {decision} {reason!r} {proc.stderr!r}")
            elif want == "deny":
                if LABEL not in reason or advice not in reason:
                    failures.append(f"FAIL {label}: reason {reason!r}")
                if NAME in proc.stdout + proc.stderr:
                    failures.append(f"FAIL {label}: the output repeats the path")

        def body_file(name, text):
            (repo / name).write_text(text, encoding="utf-8")
            return name

        for kind in FORMS:
            text = "see " + path(kind)
            body = body_file(f"{kind}.md", text)
            json_body = body_file(f"{kind}.json", '{"body": "%s"}' % text.replace("\\", "\\\\"))
            check(f"{kind} review body", f"gh pr review 1 --comment --body '{text}'", "deny")
            check(f"{kind} issue comment", f'gh issue comment 1 -b "{text}"', "deny")
            check(f"{kind} body file", f"gh issue comment 1 --body-file {body}", "deny")
            check(f"{kind} gh api field", f"gh api repos/o/r/issues -f 'body={text}'", "deny")
            check(f"{kind} gh api file field", f"gh api repos/o/r/issues -F body=@{body}", "deny")
            check(f"{kind} gh api input", f"gh api repos/o/r/issues --input {json_body}", "deny")

        leak = path("mac")
        for label, command in (
            ("after prose with a slash", f"gh issue comment 1 -b '/home/a b /home/{NAME}/'"),
            ("name with a space", f"gh issue comment 1 -b 'C:/Users/Ann {NAME}/a'"),
            ("pr title", f"gh pr create -t '{leak}' -b ok"),
            ("close comment", f"gh issue close 1 -c '{leak}'"),
            ("heredoc body", f"gh issue comment 1 -F - <<'EOF'\nit's at {leak}\nEOF"),
            ("body file written here", f"cat > n.md <<'EOF'\n{leak}\nEOF\ngh pr create -F n.md"),
            ("piped text", f"echo '{leak}' | gh issue comment 1 --body-file -"),
            ("variable", f"B='{leak}'; gh issue comment 1 --body \"$B\""),
            ("path as argument and in text", f"cd {leak} && gh issue comment 1 -b '{leak}'"),
            ("file URL", f"gh issue comment 1 -b file://{leak}"),
            ("raw field keeps its at sign", f"gh api repos/o/r/issues -f body=@{leak}"),
        ):
            check(label, command, "deny")
        check("PowerShell", f"gh issue comment 1 --body '{path('win')}'", "deny", tool="PowerShell")

        # A posting script sends this input for its body file before it posts.
        script_file = tmp / "post.md"
        script_file.write_text(path("linux"), encoding="utf-8")
        check("posting script", f'gh issue comment 1 --body-file "{script_file.as_posix()}"', "deny")

        for kind in FORMS:
            script = """python3 -c "p=r'%s'; c='a && gh issue comment 5 --body x'" """
            check(f"{kind} gh write inside quotes", script % path(kind), "deny",
                  advice=QUOTED_ADVICE)
            check(f"{kind} inside quotes, relative path", script % "notes/a.md", "allow")
            check(f"{kind} plain gh write", f'gh issue comment 5 --body "see {path(kind)}"', "deny")
        check("quoted and plain gh write",
              f"echo 'a && gh pr create' && gh issue comment 5 -b '{leak}'", "deny")

        guard_home = base.HOOK_MOD.pii_home

        def selection_fails(parts):
            raise ValueError("no selection")

        real_selection = guard_home.runs_gh_write
        guard_home.runs_gh_write = selection_fails
        try:
            check("the advice selection raises", script % path("mac"), "deny")
        finally:
            guard_home.runs_gh_write = real_selection
        # The hook makes no such refusal today. The new sentence speaks about a command.
        for tool, tool_input in (("Bash", {}), ("Write", {"command": "x"})):
            cases += 1
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                guard_home.deny(["home_path"], payload={"tool_name": tool, "tool_input": tool_input})
            answer = json.loads(out.getvalue())["hookSpecificOutput"]
            if guard_home.HOME_ADVICE not in answer["permissionDecisionReason"]:
                failures.append(f"FAIL advice for {tool} without a shell command")

        clean = body_file("clean.md", "no path here")
        for kind in ("mac", "linux", "winfwd"):
            p = path(kind)
            for label, command in (
                ("--body-file", f"gh issue comment 1 --body-file {p}"),
                ("--body-file=", f"gh issue comment 1 --body-file={p}"),
                ("-F file", f"gh pr create -t ok -F '{p}'"),
                ("cd", f"cd {p} && gh issue comment 1 --body-file {clean}"),
                ("-F field=@", f"gh api repos/o/r/issues -F body=@{p}"),
                ("--input", f"gh api repos/o/r/issues --input {p}"),
                ("stdin", f"gh issue comment 1 -F - < {p}"),
                ("cat", f'gh issue comment 1 --body "$(cat {p})"'),
                ("bare cat", f"gh issue comment 1 --body $(cat {p})"),
                ("output", f"gh issue comment 1 -b ok > {p}"),
                ("git -C", f"git -C {p} status && gh issue comment 1 -b ok"),
            ):
                check(f"{kind} {label} argument", command, "allow")
        check("PowerShell folder", f"Set-Location '{path('win')}'; gh issue comment 1 -b ok",
              "allow", tool="PowerShell")

        for name in ("<name>", "$USER", "you", "user", "runner", "example"):
            for kind in FORMS:
                check(f"placeholder {kind} {name}",
                      f"gh issue comment 1 -b '{path(kind, name)}'", "allow")
        for label, command in (
            ("tilde", "gh issue comment 1 -b '~/notes/a.md'"),
            ("folder inside a tree", f"gh issue comment 1 -b 'src/Users/{NAME}/a.ts'"),
            ("web address", f"gh issue comment 1 -b 'https://site.test/home/{NAME}/'"),
            ("local command", f"ls {leak}"),
            ("commit", f"git commit -m '{leak}'"),
            ("gh read", f"gh issue view 1 | grep {leak}"),
            ("gh api read", f"gh api repos/o/r | grep {leak}"),
        ):
            check(label, command, "allow")
        cases += 1
        written = base.invoke({"tool_name": "Write", "cwd": str(repo), "tool_input": {
            "file_path": str(repo / "f.md"), "content": leak}}, home, repo)
        if base.parse_decision(written)[0] != "allow":
            failures.append("FAIL a file write must pass")

        (repo / ".handrail.toml").write_text(
            "[pii_env_guard]\nallow_patterns = ['%s']\n" % NAME, encoding="utf-8")
        check("allow_patterns", f"gh issue comment 1 -b '{leak}'", "allow")

    hooks = HERE.parent
    for rel in ("pii_home.py", "tests/pii-home-path-selftest.py"):
        cases += 1
        listed = subprocess.run(["git", "-C", str(hooks), "ls-files", "-s", "--", rel],
                                capture_output=True, encoding="utf-8", check=True).stdout
        if not listed.startswith("100755"):
            failures.append(f"FAIL mode of {rel}: {listed!r}")

    for line in failures:
        print(line)
    print(f"{cases - len(failures)}/{cases} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
