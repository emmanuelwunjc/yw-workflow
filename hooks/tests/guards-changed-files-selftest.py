#!/usr/bin/env python3
"""Offline self-test for .github/actions/guards/collect_changed_files.py."""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github" / "actions" / "guards" / "collect_changed_files.py"
ACTION = ROOT / ".github" / "actions" / "guards" / "action.yml"

FAKE_GH = r"""#!/usr/bin/env python3
import json, os, sys

args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a") as fh:
    fh.write(" ".join(args) + "\n")

if len(args) != 3 or args[0] != "api" or args[1] != "--paginate":
    sys.stderr.write("unexpected gh args: %r\n" % (args,))
    sys.exit(2)

fixtures = json.load(open(os.environ["FAKE_GH_FIXTURES"]))
endpoint = args[2]
if endpoint not in fixtures:
    sys.stderr.write("gh: Not Found (HTTP 404)\n")
    sys.exit(1)

entry = fixtures[endpoint]
if isinstance(entry, dict) and "raw" in entry:
    sys.stdout.write(entry["raw"])
    sys.exit(entry.get("code", 0))
sys.stdout.write(json.dumps(entry))
"""

FIXTURES = {
    "repos/acme/app/pulls/1/files": [],
    "repos/acme/app/pulls/2/files": {"raw": ""},
    "repos/acme/app/pulls/3/files": {"raw": "[][]"},
    "repos/acme/app/pulls/4/files": [[]],
    "repos/acme/app/pulls/5/files": [
        {"filename": "old.py", "status": "removed"},
        {"filename": "docs/gone.md", "status": "removed"},
    ],
    "repos/acme/app/pulls/6/files": {
        "raw": (
            '[{"filename": "a.py", "status": "removed"}]'
            '[{"filename": "b.md", "status": "removed"}]'
        )
    },
    "repos/acme/app/pulls/7/files": [
        {"filename": "src/app.py", "status": "added"},
        {"filename": "old.py", "status": "removed"},
        {"filename": "README.md", "status": "modified"},
        {"filename": "new_name.txt", "status": "renamed"},
    ],
    "repos/acme/app/pulls/8/files": {
        "raw": (
            '[{"filename": "a.py", "status": "added"},'
            '{"filename": "gone.md", "status": "removed"}]'
            '[{"filename": "b.md", "status": "modified"},'
            '{"filename": "a.py", "status": "modified"}]'
        )
    },
    "repos/acme/app/pulls/9/files": {
        "raw": (
            '[{"filename": "p1.py", "status": "added"}]\n'
            '[{"filename": "p2.md", "status": "removed"},'
            '{"filename": "p3.md", "status": "modified"}]\n'
        )
    },
    "repos/acme/app/pulls/10/files": [
        [{"filename": "s1.py", "status": "added"}, {"filename": "s2.py", "status": "removed"}],
        [{"filename": "s3.md", "status": "modified"}],
    ],
    "repos/acme/app/pulls/99/files": {"raw": '{"message": "Bad credentials"}'},
    "repos/acme/app/pulls/100/files": {"raw": "not-json\n"},
}


def run_collector(env_base, log_path, out_path, pr, repo="acme/app"):
    log_path.write_text("")
    cmd = [
        sys.executable,
        str(SCRIPT),
        "--repo",
        repo,
        "--pr",
        str(pr),
        "--out",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env_base)
    calls = [ln for ln in log_path.read_text().splitlines() if ln.strip()]
    return proc, calls


def main() -> int:
    tmp = pathlib.Path(os.path.realpath(tempfile.mkdtemp(prefix="gcf-selftest-")))
    try:
        (tmp / "bin").mkdir()
        fake_gh = tmp / "bin" / "gh"
        fake_gh.write_text(FAKE_GH)
        fake_gh.chmod(0o755)
        fixtures_path = tmp / "fixtures.json"
        fixtures_path.write_text(json.dumps(FIXTURES))
        log_path = tmp / "gh.log"
        out_path = tmp / "yw-changed.txt"
        env_base = dict(
            os.environ,
            PATH=str(tmp / "bin") + os.pathsep + os.environ.get("PATH", ""),
            FAKE_GH_FIXTURES=str(fixtures_path),
            FAKE_GH_LOG=str(log_path),
        )

        failures = []
        total = 0

        def expect(label, proc, calls, want_code, want_out=None, want_stdout=(), want_stderr=(), want_calls=None):
            nonlocal total
            total += 1
            if proc.returncode != want_code:
                failures.append(
                    "%s: wanted exit %d, got %d (stdout=%r, stderr=%r)"
                    % (label, want_code, proc.returncode, proc.stdout, proc.stderr)
                )
            if want_out is not None:
                got_out = out_path.read_text() if out_path.exists() else None
                if got_out != want_out:
                    failures.append("%s: wanted out %r, got %r" % (label, want_out, got_out))
            for needle in want_stdout:
                if needle not in proc.stdout:
                    failures.append("%s: stdout missing %r (got %r)" % (label, needle, proc.stdout))
            for needle in want_stderr:
                if needle not in proc.stderr:
                    failures.append("%s: stderr missing %r (got %r)" % (label, needle, proc.stderr))
            if want_calls is not None and calls != want_calls:
                failures.append("%s: wanted calls %r, got %r" % (label, want_calls, calls))

        # (a) Empty API responses fail closed and name the cause.
        for pr, label in [
            (1, "empty array []"),
            (2, "empty stdout"),
            (3, "concatenated empty pages [][]"),
            (4, "slurped empty page [[]]"),
        ]:
            out_path.write_text("stale.py\n")
            proc, calls = run_collector(env_base, log_path, out_path, pr)
            expect(
                label,
                proc,
                calls,
                1,
                want_out="",
                want_stderr=("API returned no files", "PR #%d" % pr),
                want_calls=["api --paginate repos/acme/app/pulls/%d/files" % pr],
            )

        # (a2) gh failure, error JSON object, malformed JSON, invalid args fail closed.
        for pr, label, needle in [
            (404, "gh HTTP 404", "gh api failed"),
            (99, "API error JSON object", "expected a JSON array"),
            (100, "malformed JSON", "error:"),
        ]:
            out_path.write_text("stale.py\n")
            proc, calls = run_collector(env_base, log_path, out_path, pr)
            expect(label, proc, calls, 1, want_out="", want_stderr=(needle,))

        # (b) Deletion-only PRs pass with explicit log message and empty changed-files file.
        for pr, label, count in [
            (5, "single-page deletion-only PR", 2),
            (6, "multi-page deletion-only PR", 2),
        ]:
            out_path.write_text("stale.py\n")
            proc, calls = run_collector(env_base, log_path, out_path, pr)
            expect(
                label,
                proc,
                calls,
                0,
                want_out="",
                want_stdout=("every changed file was a deletion", "%d unfiltered" % count),
            )

        # (c) Normal PR with mixed statuses writes only non-removed paths.
        proc, calls = run_collector(env_base, log_path, out_path, 7)
        expect(
            "normal mixed-status PR",
            proc,
            calls,
            0,
            want_out="src/app.py\nREADME.md\nnew_name.txt\n",
            want_stdout=("changed files: 3 (4 unfiltered)",),
        )

        # (d) Paginated multi-page API output (concatenated, newline-separated, slurped).
        proc, calls = run_collector(env_base, log_path, out_path, 8)
        expect(
            "concatenated multi-page JSON arrays",
            proc,
            calls,
            0,
            want_out="a.py\nb.md\n",
            want_stdout=("changed files: 2 (4 unfiltered)",),
        )

        proc, calls = run_collector(env_base, log_path, out_path, 9)
        expect(
            "newline-separated multi-page JSON arrays",
            proc,
            calls,
            0,
            want_out="p1.py\np3.md\n",
            want_stdout=("changed files: 2 (3 unfiltered)",),
        )

        proc, calls = run_collector(env_base, log_path, out_path, 10)
        expect(
            "slurped multi-page JSON arrays",
            proc,
            calls,
            0,
            want_out="s1.py\ns3.md\n",
            want_stdout=("changed files: 2 (3 unfiltered)",),
        )

        # Wiring check: action.yml invokes collect_changed_files.py instead of raw --jq.
        total += 1
        action_text = ACTION.read_text()
        if "collect_changed_files.py" not in action_text or "--jq '.[] | select(.status != \"removed\")" in action_text:
            failures.append("action.yml is not wired to collect_changed_files.py")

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
