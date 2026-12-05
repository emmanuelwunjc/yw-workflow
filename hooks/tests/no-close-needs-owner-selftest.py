#!/usr/bin/env python3
"""Self-test for no-close-needs-owner.py (offline, stubbed gh)."""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HOOK = pathlib.Path(__file__).resolve().parent.parent / "no-close-needs-owner.py"

FAKE_GH = r"""#!/usr/bin/env python3
import json, os, sys

args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a") as fh:
    fh.write(" ".join(args) + "\n")

if len(args) < 4 or args[0] != "api" or args[2] != "--jq" or args[3] != "[.labels[].name]":
    sys.stderr.write("unexpected gh args: %r\n" % (args,))
    sys.exit(2)

fixtures = json.load(open(os.environ["FAKE_GH_FIXTURES"]))
endpoint = args[1]
if endpoint not in fixtures:
    sys.stderr.write("gh: Not Found (HTTP 404)\n")
    sys.exit(1)

entry = fixtures[endpoint]
if isinstance(entry, dict) and "raw" in entry:
    sys.stdout.write(entry["raw"])
else:
    sys.stdout.write(json.dumps(entry))
"""

FIXTURES = {
    "repos/acme/app/issues/1": ["needs-owner", "P1"],
    "repos/acme/app/issues/2": ["wayfinder:grilling", "area:guards"],
    "repos/acme/app/issues/3": ["P1", "area:guards"],
    "repos/acme/app/issues/4": [],
    "repos/other/lib/issues/10": ["needs-owner"],
    "repos/other/lib/issues/11": ["wayfinder:grilling"],
    "repos/other/lib/issues/12": ["type:bug"],
    "repos/acme/app/issues/99": {"raw": "not-json\n"},
}


def run_hook(env_base, log_path, body=None, args=None, gh_repo="acme/app"):
    log_path.write_text("")
    env = dict(env_base)
    if gh_repo is None:
        env.pop("GH_REPO", None)
    else:
        env["GH_REPO"] = gh_repo
    if body is None:
        env.pop("PR_BODY", None)
    else:
        env["PR_BODY"] = body
    proc = subprocess.run(
        [sys.executable, str(HOOK)] + list(args or []),
        capture_output=True,
        text=True,
        env=env,
    )
    calls = [ln for ln in log_path.read_text().splitlines() if ln.strip()]
    return proc, calls


def main() -> int:
    tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp(prefix="ncno-selftest-")))
    try:
        (tmp / "bin").mkdir()
        fake_gh = tmp / "bin" / "gh"
        fake_gh.write_text(FAKE_GH)
        fake_gh.chmod(0o755)
        fixtures_path = tmp / "fixtures.json"
        fixtures_path.write_text(json.dumps(FIXTURES))
        log_path = tmp / "gh.log"
        env_base = dict(
            os.environ,
            PATH=str(tmp / "bin") + os.pathsep + os.environ.get("PATH", ""),
            FAKE_GH_FIXTURES=str(fixtures_path),
            FAKE_GH_LOG=str(log_path),
        )
        failures = []
        total = 0

        def expect(label, proc, calls, want_code, want_calls=None, must_stderr=()):
            nonlocal total
            total += 1
            if proc.returncode != want_code:
                failures.append(
                    "%s: wanted exit %d, got %d (stderr=%r)"
                    % (label, want_code, proc.returncode, proc.stderr)
                )
            if want_calls is not None and calls != want_calls:
                failures.append("%s: wanted calls %r, got %r" % (label, want_calls, calls))
            for needle in must_stderr:
                if needle not in proc.stderr:
                    failures.append("%s: stderr missing %r (got %r)" % (label, needle, proc.stderr))

        # 1. Close keyword on needs-owner fails with ticket, label, and Refs #n hint
        proc, calls = run_hook(env_base, log_path, body="Closes #1")
        expect(
            "closes needs-owner",
            proc,
            calls,
            1,
            ["api repos/acme/app/issues/1 --jq [.labels[].name]"],
            ("#1", "needs-owner", "Refs #1"),
        )

        # 2. Close keyword on wayfinder:grilling fails
        proc, calls = run_hook(env_base, log_path, body="fixes: #2")
        expect(
            "fixes wayfinder:grilling",
            proc,
            calls,
            1,
            ["api repos/acme/app/issues/2 --jq [.labels[].name]"],
            ("#2", "wayfinder:grilling", "Refs #2"),
        )

        # 3. Refs #n on needs-owner passes without calling gh
        proc, calls = run_hook(env_base, log_path, body="Refs #1\nRefs #2\nSee acme/app#1")
        expect("refs on blocked tickets", proc, calls, 0, [])

        # 4. Close keyword on ordinary ticket and unlabelled ticket passes
        proc, calls = run_hook(env_base, log_path, body="Closes #3\nResolves #4")
        expect(
            "closes ordinary and empty-label tickets",
            proc,
            calls,
            0,
            [
                "api repos/acme/app/issues/3 --jq [.labels[].name]",
                "api repos/acme/app/issues/4 --jq [.labels[].name]",
            ],
        )

        # 5. Fenced code blocks (backticks, tildes, quoted) ignored without calling gh
        fenced = (
            "Normal prose.\n"
            "```markdown\n"
            "Closes #1\n"
            "Fixes: other/lib#10\n"
            "```\n"
            "~~~\n"
            "Resolves #2\n"
            "~~~\n"
            "> ```\n"
            "> Closed #1\n"
            "> ```\n"
            "Refs #1\n"
        )
        proc, calls = run_hook(env_base, log_path, body=fenced)
        expect("fenced code blocks ignored", proc, calls, 0, [])

        # 6. Inline code ignored without calling gh
        inline = "Write `Refs #1`, not `Closes #1` or ``Fixes: #2``.\n"
        proc, calls = run_hook(env_base, log_path, body=inline)
        expect("inline code ignored", proc, calls, 0, [])

        # 7. Unclosed fenced code block does not hide close keywords
        unclosed = "```\nexample\nCloses #1\n"
        proc, calls = run_hook(env_base, log_path, body=unclosed)
        expect(
            "unclosed fence still scanned",
            proc,
            calls,
            1,
            ["api repos/acme/app/issues/1 --jq [.labels[].name]"],
            ("#1", "needs-owner", "Refs #1"),
        )

        # 8. Cross-repo owner/repo#n and full GitHub issue URL forms
        proc, calls = run_hook(env_base, log_path, body="Fixed: other/lib#10.")
        expect(
            "cross-repo slug",
            proc,
            calls,
            1,
            ["api repos/other/lib/issues/10 --jq [.labels[].name]"],
            ("#10", "other/lib#10", "needs-owner", "Refs #10"),
        )

        proc, calls = run_hook(
            env_base,
            log_path,
            body="RESOLVES https://github.com/other/lib/issues/11#issuecomment-5",
        )
        expect(
            "full issue URL on wayfinder:grilling",
            proc,
            calls,
            1,
            ["api repos/other/lib/issues/11 --jq [.labels[].name]"],
            ("#11", "wayfinder:grilling", "Refs #11"),
        )

        proc, calls = run_hook(
            env_base,
            log_path,
            body="close: https://github.com/other/lib/issues/12",
        )
        expect(
            "full issue URL on ordinary ticket",
            proc,
            calls,
            0,
            ["api repos/other/lib/issues/12 --jq [.labels[].name]"],
        )

        # 9. All 9 keywords, case-insensitive, optional colon, non-keywords ignored
        for kw in ("close", "closes", "closed", "fix", "fixes", "fixed", "resolve", "resolves", "resolved"):
            for fmt in ("%s #1", "%s: #1", "%s:#1"):
                text = fmt % kw.upper()
                proc, calls = run_hook(env_base, log_path, body=text)
                expect(
                    "keyword %r" % text,
                    proc,
                    calls,
                    1,
                    ["api repos/acme/app/issues/1 --jq [.labels[].name]"],
                    ("#1", "Refs #1"),
                )

        proc, calls = run_hook(
            env_base,
            log_path,
            body="encloses #1\nprefix: #1\nfix-up #1\nCloses #\n",
        )
        expect("non-keywords and bare hash ignored", proc, calls, 0, [])

        # 10. gh lookup failure and malformed JSON fail closed mentioning issues: read
        proc, calls = run_hook(env_base, log_path, body="Closes #404")
        expect(
            "gh 404 fails closed",
            proc,
            calls,
            1,
            ["api repos/acme/app/issues/404 --jq [.labels[].name]"],
            ("#404", "issues: read"),
        )

        proc, calls = run_hook(env_base, log_path, body="Closes #99")
        expect(
            "malformed json fails closed",
            proc,
            calls,
            1,
            ["api repos/acme/app/issues/99 --jq [.labels[].name]"],
            ("#99", "issues: read"),
        )

        # 11. File input mode, empty PR_BODY, missing GH_REPO, dedupe
        body_file = tmp / "pr-body.md"
        body_file.write_text("Closes #1\nFixes #1\n")
        proc, calls = run_hook(env_base, log_path, args=[str(body_file)])
        expect(
            "positional file + dedupe",
            proc,
            calls,
            1,
            ["api repos/acme/app/issues/1 --jq [.labels[].name]"],
            ("#1", "needs-owner", "Refs #1"),
        )

        proc, calls = run_hook(env_base, log_path, args=["--body-file", str(body_file)])
        expect(
            "--body-file flag",
            proc,
            calls,
            1,
            ["api repos/acme/app/issues/1 --jq [.labels[].name]"],
        )

        proc, calls = run_hook(env_base, log_path, body="")
        expect("empty PR_BODY passes without gh", proc, calls, 0, [])

        proc, calls = run_hook(env_base, log_path, body="Closes #1", gh_repo=None)
        expect("missing GH_REPO fails closed", proc, calls, 1, [], ("#1", "issues: read"))

        if failures:
            print("FAIL: %d failures in %d cases" % (len(failures), total), file=sys.stderr)
            print("\n".join("  " + f for f in failures), file=sys.stderr)
            return 1
        print("ok: %d cases" % total)
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
