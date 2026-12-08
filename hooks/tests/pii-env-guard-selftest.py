#!/usr/bin/env python3
"""Self-test for hooks/pii-env-guard.py. Run after any edit to that hook.

All synthetic secret and PII fixtures are assembled at runtime from pieces so
this file contains zero literal tokens, emails, or billing IDs.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "pii-env-guard.py"

# Synthetic fixtures assembled at runtime so this test file stays clean.
FAKE_EMAIL_1 = "alice" + "@" + "fakecorp.com"
FAKE_EMAIL_2 = "bob.smith" + "@" + "sampleorg.edu"
FAKE_BILLING = "A1B2C3" + "-" + "D4E5F6" + "-" + "123456"
FAKE_SA_IAM = "svc" + "@" + "fake-proj-123" + ".iam.gserviceaccount.com"
FAKE_SA_DEV = "987654321-compute" + "@" + "developer.gserviceaccount.com"
FAKE_PEM_RSA = "-----" + "BEGIN RSA PRIVATE KEY" + "-----"
FAKE_PEM_GEN = "-----" + "BEGIN PRIVATE KEY" + "-----"
FAKE_PEM_SSH = "-----" + "BEGIN OPENSSH PRIVATE KEY" + "-----"
FAKE_TOKENS = {
    "ghp": "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6",
    "gho": "gho_" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6L5k4",
    "ghs": "ghs_" + "M1n2B3v4C5x6Z7a8S9d0F1g2H3j4K5l6",
    "sk": "sk-" + "proj-Q1w2E3r4T5y6U7i8O9p0A1s2D3f4G5h6",
    "AIza": "AIza" + "SyA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7",
    "xoxb": "xoxb-" + "1234567890-9876543210-AbCdEfGhIjKlMnOp",
    "xoxp": "xoxp-" + "1234567890-9876543210-ZyXwVuTsRqPoNmLk",
    "AKIA": "AKIA" + "9X8Y7Z6W5V4U3T2S",
}
FAKE_PROJ_VAL = "acme-prod-9942"
FAKE_API_VAL = "k9m2p5q8r1s4t7v0"
FAKE_PASS_VAL = "Tr0ub4dor99!"


# The folder `/tmp` names: on Windows, Git Bash maps it to the user temp folder.
SLASH_TMP = Path(tempfile.gettempdir() if sys.platform == "win32" else "/tmp")


def init_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "test@example.com"],
                   check=True, capture_output=True)
    return path


def invoke(payload, home, cwd):
    env = dict(os.environ, HOME=str(home))
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        env=env,
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )


def parse_decision(proc):
    """Return (decision, reason) from hook stdout. Validates exit 0 contract."""
    if proc.returncode != 0:
        return f"exit:{proc.returncode}", proc.stderr
    if not proc.stdout.strip():
        return "allow", ""
    data = json.loads(proc.stdout)
    out = data.get("hookSpecificOutput") or {}
    if out.get("hookEventName") != "PreToolUse":
        return "bad_event", proc.stdout
    return out.get("permissionDecision", "missing"), out.get("permissionDecisionReason", "")


def _non_scratch_temp_base():
    """Return a writable temp parent directory outside /tmp and /private/tmp.

    On Linux, tempfile.gettempdir() is /tmp, which pii-env-guard skips as a
    scratch directory. Placing repo test fixtures outside /tmp ensures the
    self-test exercises the real guard path on both macOS and Linux CI.
    """
    scratch = (Path("/tmp").resolve(), Path("/private/tmp").resolve())

    def outside_scratch(candidate):
        try:
            p = Path(candidate).resolve()
        except OSError:
            return False
        if not p.is_dir() or not os.access(p, os.W_OK):
            return False
        return not any(p.is_relative_to(s) for s in scratch)

    for cand in (os.environ.get("RUNNER_TEMP"), tempfile.gettempdir(), Path.home()):
        if cand and outside_scratch(cand):
            return str(Path(cand).resolve())
    return str(Path(__file__).resolve().parents[2])


def main():
    failures = []
    cases = 0

    def expect_deny(name, payload, home, cwd, want_category, forbidden_raw=()):
        nonlocal cases
        cases += 1
        proc = invoke(payload, home, cwd)
        decision, reason = parse_decision(proc)
        if "Traceback" in proc.stderr:
            failures.append(f"FAIL {name}: traceback on stderr: {proc.stderr!r}")
            return
        if decision != "deny":
            failures.append(f"FAIL {name}: want deny, got {decision!r} stdout={proc.stdout!r} stderr={proc.stderr!r}")
            return
        if want_category not in reason:
            failures.append(f"FAIL {name}: reason missing {want_category!r}: {reason!r}")
        if ".env" not in reason or ".env.example" not in reason:
            failures.append(f"FAIL {name}: reason missing .env/.env.example guidance: {reason!r}")
        combined = proc.stdout + "\n" + proc.stderr
        for secret in forbidden_raw:
            if secret and secret in combined:
                failures.append(f"FAIL {name}: raw value leaked into hook output")

    def expect_allow(name, payload, home, cwd):
        nonlocal cases
        cases += 1
        proc = invoke(payload, home, cwd)
        decision, reason = parse_decision(proc)
        if "Traceback" in proc.stderr:
            failures.append(f"FAIL {name}: traceback on stderr: {proc.stderr!r}")
            return
        if decision != "allow":
            failures.append(f"FAIL {name}: want allow, got {decision!r} reason={reason!r}")

    with tempfile.TemporaryDirectory(prefix="pii-env-guard-test-",
                                     dir=_non_scratch_temp_base()) as tmp:
        tmp = Path(tmp)
        home = tmp / "home"
        home.mkdir()
        repo = init_repo(tmp / "repo")

        def write_payload(rel, content):
            return {"tool_name": "Write", "cwd": str(repo),
                    "tool_input": {"file_path": str(repo / rel), "content": content}}

        def edit_payload(rel, old, new):
            return {"tool_name": "Edit", "cwd": str(repo),
                    "tool_input": {"file_path": str(repo / rel),
                                   "old_string": old, "new_string": new}}

        def bash_payload(cmd, cwd=None):
            return {"tool_name": "Bash", "cwd": str(cwd or repo),
                    "tool_input": {"command": cmd}}

        # --- Category 1: email_address ---
        expect_deny("email: real .com blocked",
                    write_payload("setup.py", f'OWNER = "{FAKE_EMAIL_1}"\n'),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("email: real .edu blocked",
                    write_payload("docs.md", f"Contact {FAKE_EMAIL_2} for help.\n"),
                    home, repo, "real email address", [FAKE_EMAIL_2])
        expect_deny("email: sentence-ending period blocked",
                    write_payload("docs.md", f"Contact {FAKE_EMAIL_1}.\n"),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("email: trailing hyphen suffix blocked",
                    write_payload("docs.md", f"See {FAKE_EMAIL_1}-old\n"),
                    home, repo, "real email address", [FAKE_EMAIL_1])

        allowed_emails = [
            "user@example.edu",
            "alice@example.com",
            "dev@sub.example.org",
            "qa@example.net",
            "local@localhost",
            "sub@app.localhost",
            "nobody@domain.invalid",
            "alice@realdomain.test",
            "noreply@github.com",
            "12345+dev@users.noreply.github.com",
            "noreply@anthropic.com",
            "noreply@google.com",
            "git@github.com:org/repo.git",
            "assets/icon@2x.png",
        ]
        for em in allowed_emails:
            expect_allow(f"email allowed: {em}",
                         write_payload("ok.txt", f"ref: {em}\n"), home, repo)

        # --- Category 2: gcp_billing_id ---
        expect_deny("billing: concrete ID blocked",
                    write_payload("deploy.sh", f"billingAccounts/{FAKE_BILLING}\n"),
                    home, repo, "GCP billing account ID", [FAKE_BILLING])
        expect_allow("billing: all-zero placeholder passes",
                     write_payload(".env.example", "BILLING_ID=000000-000000-000000\n"),
                     home, repo)
        expect_allow("billing: lowercase uuid passes",
                     write_payload("id.txt", "a1b2c3d4-e5f6-1234-5678-90abcdef1234\n"),
                     home, repo)

        # --- Category 3: gcp_service_account ---
        expect_deny("sa: concrete iam.gserviceaccount blocked",
                    write_payload("deploy.sh", f"SA={FAKE_SA_IAM}\n"),
                    home, repo, "concrete GCP service account address", [FAKE_SA_IAM])
        expect_deny("sa: developer.gserviceaccount blocked",
                    write_payload("deploy.sh", f"acct: {FAKE_SA_DEV}\n"),
                    home, repo, "concrete GCP service account address", [FAKE_SA_DEV])
        expect_deny("sa: sentence-ending period blocked",
                    write_payload("docs.md", f"Use {FAKE_SA_IAM}.\n"),
                    home, repo, "concrete GCP service account address", [FAKE_SA_IAM])
        expect_deny("sa: angle brackets around concrete SA blocked",
                    write_payload("docs.md", f"Use <{FAKE_SA_IAM}> for deploys\n"),
                    home, repo, "concrete GCP service account address", [FAKE_SA_IAM])
        expect_deny("sa: braces around concrete SA blocked",
                    write_payload("docs.md", f"{{{FAKE_SA_IAM}}}\n"),
                    home, repo, "concrete GCP service account address", [FAKE_SA_IAM])
        expect_deny("sa: html code tag around concrete SA blocked",
                    write_payload("docs.html", f"<code>{FAKE_SA_IAM}</code>\n"),
                    home, repo, "concrete GCP service account address", [FAKE_SA_IAM])

        # Verify service account is NOT misclassified as real email address
        cases += 1
        sa_proc = invoke(write_payload("sa.txt", f"{FAKE_SA_IAM}\n"), home, repo)
        _, sa_reason = parse_decision(sa_proc)
        if "real email address" in sa_reason:
            failures.append(f"FAIL sa: misclassified as email: {sa_reason!r}")

        for ok_sa in (
            "svc@${GCP_PROJECT}.iam.gserviceaccount.com",
            "${SA_NAME}@$PROJECT_ID.iam.gserviceaccount.com",
            "svc@your-project.iam.gserviceaccount.com",
            "svc@example-project.iam.gserviceaccount.com",
            "<sa>@<project-id>.iam.gserviceaccount.com",
            "<sa>@<project>.iam.gserviceaccount.com",
        ):
            expect_allow(f"sa placeholder passes: {ok_sa}",
                         write_payload("deploy.sh", f"acct={ok_sa}\n"), home, repo)

        # --- Category 4: private_key_or_token ---
        for label, pem in (("RSA", FAKE_PEM_RSA), ("generic", FAKE_PEM_GEN), ("OpenSSH", FAKE_PEM_SSH)):
            expect_deny(f"pem {label} blocked",
                        write_payload("key.pem", pem + "\n"),
                        home, repo, "private key header or API token", [pem])
        for prefix, tok in FAKE_TOKENS.items():
            expect_deny(f"token {prefix} blocked",
                        write_payload("cfg.py", f't = "{tok}"\n'),
                        home, repo, "private key header or API token", [tok])
        for ok_tok in (
            "sk-" + "x" * 28,
            "AKIA" + "IOSFODNN7EXAMPLE",
            "ghp_" + "your_placeholder_token_here",
        ):
            expect_allow(f"placeholder token passes: {ok_tok[:12]}",
                         write_payload(".env.example", f"TOK={ok_tok}\n"), home, repo)

        # --- Category 5: hardcoded_env_assignment ---
        env_block_cases = [
            ("shell export GCP_PROJECT", f"export GCP_PROJECT={FAKE_PROJ_VAL}\n", FAKE_PROJ_VAL),
            ("shell GCP_PROJECT", f"GCP_PROJECT={FAKE_PROJ_VAL}\n", FAKE_PROJ_VAL),
            ("shell GCP_PROJECT_ID", f"GCP_PROJECT_ID={FAKE_PROJ_VAL}\n", FAKE_PROJ_VAL),
            ("shell subshell prefix GCP_PROJECT", f"(GCP_PROJECT={FAKE_PROJ_VAL} ./deploy.sh)\n", FAKE_PROJ_VAL),
            ("shell command subst GCP_PROJECT", f"echo $(GCP_PROJECT={FAKE_PROJ_VAL} ./deploy.sh)\n", FAKE_PROJ_VAL),
            ("shell subshell trailing GCP_PROJECT", f"(cd app && GCP_PROJECT={FAKE_PROJ_VAL})\n", FAKE_PROJ_VAL),
            ("python call string arg GCP_PROJECT", f'subprocess.run("GCP_PROJECT={FAKE_PROJ_VAL} ./deploy.sh")\n', FAKE_PROJ_VAL),
            ("triple-double-quoted string arg GCP_PROJECT",
             f'code = """\nsubprocess.run("GCP_PROJECT={FAKE_PROJ_VAL} ./deploy.sh")\n"""\n', FAKE_PROJ_VAL),
            ("triple-single-quoted string arg GCP_PROJECT",
             f"code = '''\nsubprocess.run('GCP_PROJECT={FAKE_PROJ_VAL} ./deploy.sh')\n'''\n", FAKE_PROJ_VAL),
            ("triple-quoted escaped inner quote GCP_PROJECT",
             f'code = """\nrun("a \\"b\\" GCP_PROJECT={FAKE_PROJ_VAL}")\n"""\n', FAKE_PROJ_VAL),
            ("triple-quoted escaped outer-delim string GCP_PROJECT",
             f'code = """\nrun(\\"GCP_PROJECT={FAKE_PROJ_VAL} ./deploy.sh\\")\n"""\n', FAKE_PROJ_VAL),
            ("quoted python kwarg GCP_PROJECT", f'run(GCP_PROJECT="{FAKE_PROJ_VAL}")\n', FAKE_PROJ_VAL),
            ("quoted BILLING_ACCOUNT", f'BILLING_ACCOUNT = "{FAKE_PROJ_VAL}"\n', FAKE_PROJ_VAL),
            ("quoted BILLING_ID", f'BILLING_ID="{FAKE_PROJ_VAL}"\n', FAKE_PROJ_VAL),
            ("quoted SERVICE_ACCOUNT", f'SERVICE_ACCOUNT="{FAKE_PROJ_VAL}"\n', FAKE_PROJ_VAL),
            ("python API_KEY", f'API_KEY = "{FAKE_API_VAL}"\n', FAKE_API_VAL),
            ("python SECRET_KEY", f"SECRET_KEY = '{FAKE_API_VAL}'\n", FAKE_API_VAL),
            ("json AUTH_TOKEN", f'{{"AUTH_TOKEN": "{FAKE_API_VAL}"}}\n', FAKE_API_VAL),
            ("yaml PASSWORD", f"PASSWORD: {FAKE_PASS_VAL}\n", FAKE_PASS_VAL),
            ("prefixed SLACK_API_KEY", f'SLACK_API_KEY="{FAKE_API_VAL}"\n', FAKE_API_VAL),
        ]
        for label, body, raw in env_block_cases:
            expect_deny(f"env blocked: {label}",
                        write_payload("script.sh", body),
                        home, repo, "hardcoded sensitive environment variable assignment", [raw])

        env_allow_cases = [
            ("shell $VAR", "export GCP_PROJECT=$GCP_PROJECT_ID\n"),
            ("shell ${VAR}", 'GCP_PROJECT="${GCP_PROJECT_ID}"\n'),
            ("shell $(cmd)", "API_KEY=$(gcloud secrets versions access latest --secret=k)\n"),
            ("gha secrets", "GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}\n"),
            (".env.example placeholders",
             "GCP_PROJECT=your-project-id\n"
             "BILLING_ACCOUNT=000000-000000-000000\n"
             "SERVICE_ACCOUNT=svc@your-project.iam.gserviceaccount.com\n"
             "API_KEY=changeme\n"
             "SECRET_KEY=<insert-secret-here>\n"
             "AUTH_TOKEN=replace-me\n"
             "PASSWORD=\n"),
            ("python comparison ==", f'if API_KEY == "{FAKE_API_VAL}":\n    pass\n'),
            ("python os.environ", 'API_KEY = os.environ.get("API_KEY")\n'),
            ("python tight os.getenv", 'API_KEY=os.getenv("API_KEY")\n'),
            ("python dict kwarg os.getenv", 'env = dict(API_KEY=os.getenv("API_KEY"))\n'),
            ("python call kwarg var", "run(GCP_PROJECT=proj_name)\n"),
            ("python subprocess dict kwarg",
             "subprocess.run(cmd, env=dict(os.environ, GITHUB_TOKEN=token_str))\n"),
            ("python subprocess dict multi-kwarg",
             'subprocess.run(cmd, env=dict(os.environ, GITHUB_TOKEN=token_str, MODE="1"))\n'),
            ("triple-quoted python dict kwarg var",
             "code = " + '"""\n' + "cfg = dict(API_KEY=default_key)\n" + '"""\n'),
            ("triple-quoted escaped inner quote then kwarg var",
             "code = " + '"""\n' + 'run("a \\"b\\"", API_KEY=default_key)\n' + '"""\n'),
            ("yaml schema type", "API_KEY: string\nPASSWORD: required\n"),
            ("prose colon line", "PASSWORD: put your secret in the gitignored env file\n"),
        ]
        for label, body in env_allow_cases:
            expect_allow(f"env allowed: {label}",
                         write_payload(".env.example", body), home, repo)

        # --- Diff-aware Edit ---
        expect_allow("edit: keep existing email untouched",
                     edit_payload("app.py",
                                  f'OWNER = "{FAKE_EMAIL_1}"\nx = 1\n',
                                  f'OWNER = "{FAKE_EMAIL_1}"\nx = 2\n'),
                     home, repo)
        expect_allow("edit: remove existing email",
                     edit_payload("app.py",
                                  f'OWNER = "{FAKE_EMAIL_1}"\n',
                                  'OWNER = "user@example.edu"\n'),
                     home, repo)
        expect_allow("edit: reindent existing email line",
                     edit_payload("app.py",
                                  f'OWNER = "{FAKE_EMAIL_1}"\n',
                                  f'  OWNER = "{FAKE_EMAIL_1}"  # legacy\n'),
                     home, repo)
        expect_deny("edit: add new email blocked",
                    edit_payload("app.py", "x = 1\n", f'x = 1\nOWNER = "{FAKE_EMAIL_1}"\n'),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("edit: replace email with different email blocked",
                    edit_payload("app.py",
                                 f'OWNER = "{FAKE_EMAIL_1}"\n',
                                 f'OWNER = "{FAKE_EMAIL_2}"\n'),
                    home, repo, "real email address", [FAKE_EMAIL_2])
        expect_deny("edit: duplicate existing email blocked",
                    edit_payload("app.py",
                                 f'A = "{FAKE_EMAIL_1}"\n',
                                 f'A = "{FAKE_EMAIL_1}"\nB = "{FAKE_EMAIL_1}"\n'),
                    home, repo, "real email address", [FAKE_EMAIL_1])

        # --- NotebookEdit ---
        expect_deny("notebook: blocks real email",
                    {"tool_name": "NotebookEdit", "cwd": str(repo),
                     "tool_input": {"notebook_path": str(repo / "nb.ipynb"),
                                    "new_source": f'email = "{FAKE_EMAIL_1}"'}},
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_allow("notebook: /tmp path skipped",
                     {"tool_name": "NotebookEdit", "cwd": str(repo),
                      "tool_input": {"notebook_path": "/tmp/scratch.ipynb",
                                     "new_source": f'email = "{FAKE_EMAIL_1}"'}},
                     home, repo)

        # --- Scratch /tmp and untracked vs tracked .env ---
        expect_allow("write: /tmp file skipped",
                     {"tool_name": "Write", "cwd": str(repo),
                      "tool_input": {"file_path": "/tmp/pii-guard-scratch-test.txt",
                                     "content": f"GCP_PROJECT={FAKE_PROJ_VAL}\n{FAKE_EMAIL_1}\n"}},
                     home, repo)
        expect_allow("write: untracked .env skipped",
                     write_payload(".env", f"GCP_PROJECT={FAKE_PROJ_VAL}\nAPI_KEY={FAKE_API_VAL}\n"),
                     home, repo)
        expect_allow("write: untracked .env.local skipped",
                     write_payload(".env.local", f"PASSWORD={FAKE_PASS_VAL}\n"),
                     home, repo)

        # Relative file_path resolved against payload cwd even when process cwd is /tmp
        expect_deny("write: relative path under repo while proc cwd is /tmp",
                    {"tool_name": "Write", "cwd": str(repo),
                     "tool_input": {"file_path": "setup.py",
                                    "content": f"GCP_PROJECT={FAKE_PROJ_VAL}\n"}},
                    home, SLASH_TMP, "hardcoded sensitive environment variable assignment",
                    [FAKE_PROJ_VAL])
        expect_deny("edit: relative path under repo while proc cwd is /tmp",
                    {"tool_name": "Edit", "cwd": str(repo),
                     "tool_input": {"file_path": "setup.py",
                                    "old_string": "x = 1\n",
                                    "new_string": f"x = 1\nGCP_PROJECT={FAKE_PROJ_VAL}\n"}},
                    home, SLASH_TMP, "hardcoded sensitive environment variable assignment",
                    [FAKE_PROJ_VAL])
        expect_deny("notebook: relative path under repo while proc cwd is /tmp",
                    {"tool_name": "NotebookEdit", "cwd": str(repo),
                     "tool_input": {"notebook_path": "nb.ipynb",
                                    "new_source": f'email = "{FAKE_EMAIL_1}"'}},
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])

        # Tracked .env must NOT be skipped
        (repo / ".env").write_text("SAFE=1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-f", ".env"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "track env"],
                       check=True, capture_output=True)
        expect_deny("write: tracked .env blocked",
                    write_payload(".env", f"GCP_PROJECT={FAKE_PROJ_VAL}\n"),
                    home, repo, "hardcoded sensitive environment variable assignment",
                    [FAKE_PROJ_VAL])
        subprocess.run(["git", "-C", str(repo), "rm", "-q", "--cached", ".env"],
                       check=True, capture_output=True)
        (repo / ".env").unlink()

        # --- Bash tool ---
        expect_deny("bash: git commit -m with email",
                    bash_payload(f'git commit -m "fix for {FAKE_EMAIL_1}"'),
                    home, repo, "real email address", [FAKE_EMAIL_1])

        msg_file = repo / "commit-msg.txt"
        msg_file.write_text(f"feat: deploy\n\nBilling: {FAKE_BILLING}\n", encoding="utf-8")
        expect_deny("bash: git commit -F message file",
                    bash_payload("git commit -F commit-msg.txt"),
                    home, repo, "GCP billing account ID", [FAKE_BILLING])
        expect_deny("bash: git commit --file= message file",
                    bash_payload("git commit --file=commit-msg.txt"),
                    home, repo, "GCP billing account ID", [FAKE_BILLING])
        expect_deny("bash: git commit -F- stdin redirect",
                    bash_payload("git commit -F- < commit-msg.txt"),
                    home, repo, "GCP billing account ID", [FAKE_BILLING])
        expect_deny("bash: gh pr create --body-file=- stdin redirect",
                    bash_payload("gh pr create --title x --body-file=- < commit-msg.txt"),
                    home, repo, "GCP billing account ID", [FAKE_BILLING])
        expect_deny("bash: gh pr -R repo create with email",
                    bash_payload(f'gh pr -R o/r create --title x --body "{FAKE_EMAIL_1}"'),
                    home, repo, "real email address", [FAKE_EMAIL_1])

        latin_msg = repo / "latin-msg.txt"
        latin_msg.write_bytes(b"Caf\xe9: " + FAKE_EMAIL_1.encode("ascii") + b"\n")
        expect_deny("bash: git commit -F non-UTF-8 message file",
                    bash_payload("git commit -F latin-msg.txt"),
                    home, repo, "real email address", [FAKE_EMAIL_1])

        # Message file in /tmp is STILL checked for git commit / gh pr
        tmp_msg = SLASH_TMP / f"pii-guard-test-pr-body-{os.getpid()}.md"
        tmp_msg.write_text(f"Contact: {FAKE_EMAIL_1}\n", encoding="utf-8")
        try:
            expect_deny("bash: gh pr create --body-file in /tmp",
                        bash_payload(f"gh pr create --title test --body-file /tmp/{tmp_msg.name}"),
                        home, repo, "real email address", [FAKE_EMAIL_1])
            expect_deny("bash: gh issue comment -F in /tmp",
                        bash_payload(f"gh issue comment 1 -F /tmp/{tmp_msg.name}"),
                        home, repo, "real email address", [FAKE_EMAIL_1])
        finally:
            tmp_msg.unlink(missing_ok=True)

        # Bash file redirects & heredocs
        expect_deny("bash: heredoc redirect into repo file",
                    bash_payload(f"cat <<'EOF' > setup.sh\nexport GCP_PROJECT={FAKE_PROJ_VAL}\nEOF"),
                    home, repo, "hardcoded sensitive environment variable assignment",
                    [FAKE_PROJ_VAL])
        expect_deny("bash: echo redirect into repo file",
                    bash_payload(f'echo "API_KEY={FAKE_API_VAL}" >> config.sh'),
                    home, repo, "hardcoded sensitive environment variable assignment",
                    [FAKE_API_VAL])
        expect_deny("bash: no-space redirect into repo file",
                    bash_payload(f'echo "{FAKE_EMAIL_1}">secret.py'),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: noclobber >| redirect into repo file",
                    bash_payload(f'echo "{FAKE_EMAIL_1}" >| secret.py'),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: zsh noclobber >>| redirect into repo file",
                    bash_payload(f'echo "{FAKE_EMAIL_1}" >>| secret.py'),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: zsh noclobber >! redirect into repo file",
                    bash_payload(f'echo "{FAKE_EMAIL_1}" >! secret.py'),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: zsh noclobber >>! redirect into repo file",
                    bash_payload(f'echo "{FAKE_EMAIL_1}" >>! secret.py'),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_allow("bash: zsh noclobber >! redirect into /tmp allowed",
                     bash_payload(f'echo "{FAKE_EMAIL_1}" >! /tmp/scratch-out.txt'),
                     home, repo)
        expect_allow("bash: zsh noclobber >>| redirect into /tmp allowed",
                     bash_payload(f'echo "{FAKE_EMAIL_1}" >>| /tmp/scratch-out.txt'),
                     home, repo)
        expect_deny("bash: heredoc with 2>/dev/null still scanned",
                    bash_payload(f"dd of=x.py <<'EOF' 2>/dev/null\n{FAKE_EMAIL_1}\nEOF"),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: heredoc with 2>&1 still scanned",
                    bash_payload(f"dd of=x.py <<'EOF' 2>&1\n{FAKE_EMAIL_1}\nEOF"),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: heredoc with single-quoted semicolon still scanned",
                    bash_payload(
                        "python3 -c 'import sys; open(\"x.py\",\"w\").write(sys.stdin.read())' <<'EOF'\n"
                        f"{FAKE_EMAIL_1}\nEOF"
                    ),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: heredoc piped after double-quoted semicolon still scanned",
                    bash_payload(f'echo "a; b" | dd of=x.py <<\'EOF\'\n{FAKE_EMAIL_1}\nEOF'),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: heredoc with escaped semicolon still scanned",
                    bash_payload(f"echo a\\; b | dd of=x.py <<'EOF'\n{FAKE_EMAIL_1}\nEOF"),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: hyphenated heredoc delimiter does not swallow trailing redirect",
                    bash_payload(
                        "cat <<'END-FILE' > /tmp/ok.txt\nsafe\nEND-FILE\n"
                        f'echo "{FAKE_EMAIL_1}" > secret.py'
                    ),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: hyphenated heredoc delimiter does not swallow trailing git commit",
                    bash_payload(
                        f"cat > /tmp/msg.txt <<'END-MSG'\n{FAKE_EMAIL_1}\nEND-MSG\n"
                        "git commit -F /tmp/msg.txt"
                    ),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: dotted tab-stripped heredoc delimiter closes cleanly",
                    bash_payload(
                        'cat <<- "END.FILE" > /tmp/ok.txt\n\tsafe\n\tEND.FILE\n'
                        f'echo "{FAKE_EMAIL_1}" > secret.py'
                    ),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: backslash-escaped heredoc delimiter closes cleanly",
                    bash_payload(
                        "cat <<\\END-FILE > /tmp/ok.txt\nsafe\nEND-FILE\n"
                        f'echo "{FAKE_EMAIL_1}" > secret.py'
                    ),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_allow("bash: hyphenated heredoc to /tmp with safe trailing command allowed",
                     bash_payload(f"cat <<'END-FILE' > /tmp/ok.txt\n{FAKE_EMAIL_1}\nEND-FILE\necho done"),
                     home, repo)
        expect_deny("bash: arithmetic shift $((1 << 2)) does not swallow trailing redirect",
                    bash_payload(f'echo $((1 << 2)) > /tmp/ok.txt\necho "{FAKE_EMAIL_1}" > secret.py'),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: nested subshell ((true); dd <<EOF) still scanned",
                    bash_payload(f"((true); dd of=x.py <<'EOF')\n{FAKE_EMAIL_1}\nEOF"),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: nested subshell ((true) || true) && dd <<EOF still scanned",
                    bash_payload(f"((true) || true) && dd of=x.py <<'EOF'\n{FAKE_EMAIL_1}\nEOF"),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: nested arithmetic parens $(( ((1 + 2) + 3) )) && dd <<EOF still scanned",
                    bash_payload(f"echo $(( ((1 + 2) + 3) )) && dd of=x.py <<'EOF'\n{FAKE_EMAIL_1}\nEOF"),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: nested parens before shift $(( (1 + (2)) << 1 )) does not swallow redirect",
                    bash_payload(f'echo $(( (1 + (2)) << 1 )) > /tmp/ok.txt\necho "{FAKE_EMAIL_1}" > secret.py'),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: cmd subst subshell $((true); dd <<EOF) still scanned",
                    bash_payload(f"echo $((true); dd of=x.py <<'EOF')\n{FAKE_EMAIL_1}\nEOF"),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: bare arith (( (1 + (2)) << 1 )) does not swallow redirect",
                    bash_payload(f'(( (1 + (2)) << 1 )) > /tmp/ok.txt\necho "{FAKE_EMAIL_1}" > secret.py'),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_allow("bash: heredoc piped via |& into /tmp allowed",
                     bash_payload(f"cat <<'EOF' |& cat > /tmp/ok.txt\n{FAKE_EMAIL_1}\nEOF"),
                     home, repo)
        expect_deny("bash: backgrounded exempt heredoc does not exempt next heredoc",
                    bash_payload(
                        f"cat <<'EOF' > /tmp/ok.txt & dd of=x.py <<'EOF2'\n"
                        f"safe\nEOF\n{FAKE_EMAIL_1}\nEOF2"
                    ),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: cd from /tmp into repo then redirect",
                    bash_payload(f'cd {repo} && echo "{FAKE_EMAIL_1}" > secret.py', cwd="/tmp"),
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: cd -P from /tmp into repo then redirect",
                    bash_payload(f'cd -P {repo} && echo "{FAKE_EMAIL_1}" > secret.py', cwd="/tmp"),
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: cd -L -P -- from /tmp into repo then redirect",
                    bash_payload(f'cd -L -P -- {repo} && echo "{FAKE_EMAIL_1}" > secret.py', cwd="/tmp"),
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: cd -P -e from /tmp into repo then redirect",
                    bash_payload(f'cd -P -e {repo} && echo "{FAKE_EMAIL_1}" > secret.py', cwd="/tmp"),
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: env assignment before cd from /tmp into repo",
                    bash_payload(f'FOO=1 cd {repo} && echo "{FAKE_EMAIL_1}" > secret.py', cwd="/tmp"),
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: negated cd from /tmp into repo",
                    bash_payload(f'! cd {repo} || echo "{FAKE_EMAIL_1}" > secret.py', cwd="/tmp"),
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: time cd from /tmp into repo",
                    bash_payload(f'time cd {repo} && echo "{FAKE_EMAIL_1}" > secret.py', cwd="/tmp"),
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: while cd from /tmp into repo",
                    bash_payload(f'while cd {repo}; do echo "{FAKE_EMAIL_1}" > secret.py; break; done', cwd="/tmp"),
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: command -- cd from /tmp into repo",
                    bash_payload(f'command -- cd {repo} && echo "{FAKE_EMAIL_1}" > secret.py', cwd="/tmp"),
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: bare cd from /tmp then redirect",
                    bash_payload(f'cd && echo "{FAKE_EMAIL_1}" > secret.py', cwd="/tmp"),
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: bare cd -P from /tmp then redirect",
                    bash_payload(f'cd -P && echo "{FAKE_EMAIL_1}" > secret.py', cwd="/tmp"),
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: bare cd -- from /tmp then redirect",
                    bash_payload(f'cd -- && echo "{FAKE_EMAIL_1}" > secret.py', cwd="/tmp"),
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: env assignment bare cd from /tmp then redirect",
                    bash_payload(f'FOO=1 cd && echo "{FAKE_EMAIL_1}" > secret.py', cwd="/tmp"),
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])
        expect_deny("bash: bare cd before newline from /tmp then redirect",
                    bash_payload(f'cd\necho "{FAKE_EMAIL_1}" > secret.py', cwd="/tmp"),
                    home, SLASH_TMP, "real email address", [FAKE_EMAIL_1])
        expect_allow("bash: non-command cd word in /tmp keeps scratch allow",
                     bash_payload(f'echo cd && echo "{FAKE_EMAIL_1}" > scratch.txt', cwd="/tmp"),
                     home, SLASH_TMP)
        expect_allow("bash: echo cd then /tmp redirect allowed",
                     bash_payload(f'echo cd && echo "{FAKE_EMAIL_1}" > /tmp/ok.txt', cwd="/tmp"),
                     home, SLASH_TMP)
        expect_allow("bash: command -v cd does not change directory",
                     bash_payload(f'command -v cd && echo "{FAKE_EMAIL_1}" > scratch.txt', cwd="/tmp"),
                     home, SLASH_TMP)

        # cd sub && redirect to tracked sub/.env must be blocked
        sub_dir = repo / "sub"
        sub_dir.mkdir()
        (sub_dir / ".env").write_text("SAFE=1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-f", "sub/.env"],
                       check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "track sub env"],
                       check=True, capture_output=True)
        expect_deny("bash: cd sub redirect to tracked sub/.env blocked",
                    bash_payload(f'cd sub && echo "GCP_PROJECT={FAKE_PROJ_VAL}" > .env'),
                    home, repo, "hardcoded sensitive environment variable assignment",
                    [FAKE_PROJ_VAL])
        expect_deny("bash: cd -L sub redirect to tracked sub/.env blocked",
                    bash_payload(f'cd -L sub && echo "GCP_PROJECT={FAKE_PROJ_VAL}" > .env'),
                    home, repo, "hardcoded sensitive environment variable assignment",
                    [FAKE_PROJ_VAL])
        subprocess.run(["git", "-C", str(repo), "rm", "-q", "--cached", "sub/.env"],
                       check=True, capture_output=True)
        (sub_dir / ".env").unlink()

        expect_deny("bash: tee into repo file",
                    bash_payload(f'echo "{FAKE_EMAIL_1}" | tee notes.txt'),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        expect_allow("bash: redirect to /tmp allowed",
                     bash_payload(f"cat <<'EOF' > /tmp/scratch-out.txt\n{FAKE_EMAIL_1}\nEOF"),
                     home, repo)
        expect_allow("bash: redirect to untracked .env allowed",
                     bash_payload(f"echo 'GCP_PROJECT={FAKE_PROJ_VAL}' > .env"),
                     home, repo)
        expect_allow("bash: read-only grep allowed",
                     bash_payload(f'grep -rn "{FAKE_EMAIL_1}" .'),
                     home, repo)
        expect_allow("bash: awk quoted > comparison allowed",
                     bash_payload(f"grep '{FAKE_EMAIL_1}' data.txt | awk 'NR > 1'"),
                     home, repo)

        # Committing / staging .env files via git
        expect_deny("bash: git add .env blocked",
                    bash_payload("git add .env"),
                    home, repo, "staging or committing a local .env file")
        expect_deny("bash: git add -f .env.local blocked",
                    bash_payload("git add -f .env.local"),
                    home, repo, "staging or committing a local .env file")
        expect_deny("bash: git commit .env blocked",
                    bash_payload("git commit -m 'oops' -- .env"),
                    home, repo, "staging or committing a local .env file")
        expect_allow("bash: git add .env.example allowed",
                     bash_payload("git add .env.example"),
                     home, repo)
        expect_allow("bash: git commit mentioning .env in message allowed",
                     bash_payload('git commit -m "docs: explain .env setup"'),
                     home, repo)
        expect_allow("bash: git commit --message .env allowed",
                     bash_payload('git commit --message ".env"'),
                     home, repo)

        # --- .handrail.toml config ---
        # Repo cannot disable (the ratchet)
        (repo / ".handrail.toml").write_text("[rules]\npii_env_guard = false\n", encoding="utf-8")
        expect_deny("config ratchet: repo cannot disable pii_env_guard",
                    write_payload("a.py", f'e = "{FAKE_EMAIL_1}"\n'),
                    home, repo, "real email address", [FAKE_EMAIL_1])

        # User ~/.handrail.toml CAN disable
        (home / ".handrail.toml").write_text("[rules]\npii_env_guard = false\n", encoding="utf-8")
        expect_allow("config: user can disable pii_env_guard",
                     write_payload("a.py", f'e = "{FAKE_EMAIL_1}"\n'),
                     home, repo)
        (home / ".handrail.toml").unlink()

        # Repo allow_patterns allows matched constant while blocking others
        (repo / ".handrail.toml").write_text(
            '[pii_env_guard]\nallow_patterns = ["fakecorp\\\\.com$", "^' + FAKE_PROJ_VAL + '$"]\n',
            encoding="utf-8",
        )
        expect_allow("config allow_patterns: allowed email passes",
                     write_payload("a.py", f'e = "{FAKE_EMAIL_1}"\n'), home, repo)
        expect_allow("config allow_patterns: allowed env value passes",
                     write_payload("a.sh", f"GCP_PROJECT={FAKE_PROJ_VAL}\n"), home, repo)
        expect_deny("config allow_patterns: non-matching email still blocked",
                    write_payload("a.py", f'e = "{FAKE_EMAIL_2}"\n'),
                    home, repo, "real email address", [FAKE_EMAIL_2])

        # Broken config and invalid regex never disarm the guard
        (repo / ".handrail.toml").write_text("not valid toml [\n", encoding="utf-8")
        expect_deny("config: malformed toml keeps guard armed",
                    write_payload("a.py", f'e = "{FAKE_EMAIL_1}"\n'),
                    home, repo, "real email address", [FAKE_EMAIL_1])
        (repo / ".handrail.toml").write_text(
            '[pii_env_guard]\nallow_patterns = ["[unclosed"]\n', encoding="utf-8")
        expect_deny("config: invalid allow regex keeps guard armed",
                    write_payload("a.py", f'e = "{FAKE_EMAIL_1}"\n'),
                    home, repo, "real email address", [FAKE_EMAIL_1])

        # policy_doc citation
        (repo / "POLICY.md").write_text("policy\n", encoding="utf-8")
        (repo / ".handrail.toml").write_text('policy_doc = "POLICY.md"\n', encoding="utf-8")
        cases += 1
        pol_proc = invoke(write_payload("a.py", f'e = "{FAKE_EMAIL_1}"\n'), home, repo)
        pol_dec, pol_reason = parse_decision(pol_proc)
        if pol_dec != "deny" or "See `POLICY.md`." not in pol_reason:
            failures.append(f"FAIL config policy_doc: dec={pol_dec!r} reason={pol_reason!r}")
        (repo / ".handrail.toml").unlink()

        # --- Non-watched tools and malformed stdin ---
        for name, raw_in in (
            ("Read tool ignored", json.dumps({"tool_name": "Read", "tool_input": {"file_path": "x"}})),
            ("non-dict tool_input ignored", json.dumps({"tool_name": "Write", "tool_input": "not-a-dict"})),
            ("empty stdin", ""),
            ("malformed json", "{not json"),
        ):
            cases += 1
            proc = subprocess.run([sys.executable, str(HOOK)], input=raw_in,
                                  capture_output=True, text=True)
            if proc.returncode != 0 or proc.stdout.strip() or "Traceback" in proc.stderr:
                failures.append(f"FAIL {name}: rc={proc.returncode} out={proc.stdout!r} err={proc.stderr!r}")

        # --- Public scan_text() helper ---
        spec = importlib.util.spec_from_file_location("pii_env_guard", HOOK)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cases += 1
        counts = mod.scan_text(f"{FAKE_EMAIL_1}\n{FAKE_BILLING}\n{FAKE_SA_IAM}\n{FAKE_PEM_RSA}\nGCP_PROJECT={FAKE_PROJ_VAL}\n")
        want_counts = {
            "email_address": 1,
            "gcp_billing_id": 1,
            "gcp_service_account": 1,
            "private_key_or_token": 1,
            "hardcoded_env_assignment": 1,
        }
        if counts != want_counts:
            failures.append(f"FAIL scan_text: want {want_counts!r}, got {counts!r}")

        # Hook and self-test files themselves must contain zero literal matches
        for self_file in (HOOK, Path(__file__)):
            cases += 1
            self_hits = mod.scan_text(self_file.read_text(encoding="utf-8"))
            if self_hits:
                failures.append(f"FAIL self-clean {self_file.name}: {self_hits!r}")

    if failures:
        for line in failures:
            print(line)
        print(f"pii-env-guard: {len(failures)}/{cases} FAILED")
        sys.exit(1)
    print(f"pii-env-guard: all {cases} checks pass")


if __name__ == "__main__":
    main()
