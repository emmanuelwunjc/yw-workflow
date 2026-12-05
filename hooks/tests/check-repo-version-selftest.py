#!/usr/bin/env python3
"""Self-test for tools/version_check.py and tools/check-repo.py version check.

Verifies branch version comparison against origin/main for equal, behind,
ahead, and missing-base cases, both on the helper and end-to-end through
tools/check-repo.py in a temporary git copy.

Run: ./hooks/tests/check-repo-version-selftest.py
"""
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "version_check", ROOT / "tools" / "version_check.py")
vc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vc)

CASES = [
    ("equal version fails with same-as-main message",
     "1.39.0", "1.39.0", False, "version 1.39.0 is the same as main's 1.39.0: bump it"),
    ("equal version in issue example",
     "1.27.3", "1.27.3", False, "version 1.27.3 is the same as main's 1.27.3: bump it"),
    ("behind patch fails with behind-main message",
     "1.38.9", "1.39.0", False, "version 1.38.9 is behind main's 1.39.0: bump it"),
    ("behind multi-digit numeric compare",
     "1.9.10", "1.10.0", False, "version 1.9.10 is behind main's 1.10.0: bump it"),
    ("ahead patch passes with ahead-of-main message",
     "1.40.3", "1.39.0", True, "version 1.40.3 is ahead of main's 1.39.0"),
    ("ahead multi-digit numeric compare",
     "1.10.0", "1.9.10", True, "version 1.10.0 is ahead of main's 1.9.10"),
    ("missing base fails with unknown",
     "1.40.3", "", False, "version 1.40.3 is ahead of main's <unknown>"),
    ("missing branch version fails",
     "", "1.39.0", False, "version is missing (main's 1.39.0): bump it"),
]

failures = 0
for name, version, base, want_ok, want_label in CASES:
    got_label, got_ok = vc.branch_version_check(version, base)
    if got_ok != want_ok or got_label != want_label:
        failures += 1
        print("FAIL %s: want (%r, %r), got (%r, %r)"
              % (name, want_label, want_ok, got_label, got_ok))


def git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t",
         "-c", "commit.gpgsign=false", *args],
        cwd=cwd, check=True, capture_output=True, text=True)


def set_plugin_version(repo, ver):
    p = repo / ".claude-plugin" / "plugin.json"
    data = json.loads(p.read_text())
    data["version"] = ver
    p.write_text(json.dumps(data, indent=2) + "\n")


def run_wired_cases():
    """Run tools/check-repo.py in a temp git copy on equal, behind, ahead branches."""
    tmp = pathlib.Path(tempfile.mkdtemp())
    try:
        files = subprocess.run(
            ["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT,
            capture_output=True, text=True, check=True).stdout.splitlines()
        for rel in files:
            src = ROOT / rel
            if src.is_symlink():
                (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
                os.symlink(os.readlink(src), tmp / rel)
            elif src.is_file():
                (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, tmp / rel)

        set_plugin_version(tmp, "1.39.0")
        git(tmp, "init", "-q")
        git(tmp, "add", "-A")
        git(tmp, "commit", "-q", "--no-verify", "-m", "main base")
        git(tmp, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(tmp, "checkout", "-qb", "test-branch")

        wired = [
            ("equal version fails", "1.39.0", 1,
             "FAIL version 1.39.0 is the same as main's 1.39.0: bump it"),
            ("behind version fails", "1.38.0", 1,
             "FAIL version 1.38.0 is behind main's 1.39.0: bump it"),
            ("ahead version passes", "1.40.3", 0,
             "  ok   version 1.40.3 is ahead of main's 1.39.0"),
        ]
        bad = 0
        for label, ver, want_code, want_line in wired:
            set_plugin_version(tmp, ver)
            git(tmp, "add", ".claude-plugin/plugin.json")
            git(tmp, "commit", "-q", "--no-verify", "--allow-empty", "-m", label)
            res = subprocess.run([sys.executable, "tools/check-repo.py"], cwd=tmp,
                                 capture_output=True, text=True)
            out = res.stdout + res.stderr
            if res.returncode != want_code or want_line not in out:
                bad += 1
                print("FAIL wired %s: want exit %d and %r, got exit %d\n%s"
                      % (label, want_code, want_line, res.returncode, out[-1500:]))
        return bad
    finally:
        shutil.rmtree(tmp)


failures += run_wired_cases()
total = len(CASES) + 3
print("check-repo-version: all %d checks pass" % total if not failures
      else "check-repo-version: %d FAILED" % failures)
sys.exit(1 if failures else 0)
