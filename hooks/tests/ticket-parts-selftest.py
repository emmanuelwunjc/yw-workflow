#!/usr/bin/env python3
"""Self-test for tools/ticket_parts.py, the check that the issue template and
ship-loop step 1 name the same ticket parts.

Each case is a broken input and the problem text it must contain. The valid
case must give no problem. It lives in hooks/ so the loop that runs every
self-test, in CI and by hand, runs it too.

Run: ./hooks/tests/ticket-parts-selftest.py
"""
import importlib.util
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "ticket_parts", ROOT / "tools" / "ticket_parts.py")
tp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tp)

PARTS = ["ELI5", "Problem", "Reproduction", "Acceptance criteria", "Verification"]


def template(parts):
    head = "---\nname: Ticket\nabout: x\n---\n\nSay what is wrong.\n\n"
    return head + "".join("## %s\n\ntext\n\n" % p for p in parts)


def ship_loop(parts):
    bullets = "".join("- **%s.** text\n" % p for p in parts)
    return ("# Ship loop\n\n## 1. Ticket\n\nIntro.\n\n" + bullets
            + "\nOutro.\n\n## 2. Branch\n\n- **Reproduction.** not step 1\n")


CASES = [
    # name, template text, ship-loop text, problem text it must contain
    ("valid", template(PARTS), ship_loop(PARTS), None),
    ("part dropped from the template", template(PARTS[:-1]), ship_loop(PARTS),
     "template lacks: Verification"),
    ("part dropped from step 1", template(PARTS), ship_loop(PARTS[1:]),
     "ship-loop step 1 lacks: ELI5"),
    ("template heading differs only in case",
     template(PARTS[:-1] + ["verification"]), ship_loop(PARTS),
     "template lacks: Verification"),
    ("template part is a ### heading",
     template(PARTS[:-1]) + "### Verification\n\ntext\n", ship_loop(PARTS),
     "template lacks: Verification"),
    ("template names a part twice", template(PARTS + PARTS[:1]),
     ship_loop(PARTS), "template names twice: ELI5"),
    ("step 1 names a part twice", template(PARTS),
     ship_loop(PARTS + PARTS[1:2]),
     "ship-loop step 1 names twice: Problem"),
    ("template has no headings", "no headings here", ship_loop(PARTS),
     "found no parts in the template"),
    ("ship-loop has no step 1", template(PARTS), "# Ship loop\n",
     "found no parts in ship-loop step 1"),
]

# Exact list assertions for first-part, order, and mixed-diagnostic cases.
EXACT_CASES = [
    ("template first part is not ELI5 even when step 1 matches",
     template(["Problem", "ELI5", "Reproduction", "Acceptance criteria", "Verification"]),
     ship_loop(["Problem", "ELI5", "Reproduction", "Acceptance criteria", "Verification"]),
     ["template first part must be ELI5, got: Problem"]),
    ("template moves ELI5 after Problem",
     template(["Problem", "ELI5", "Reproduction", "Acceptance criteria", "Verification"]),
     ship_loop(PARTS),
     [
         "template first part must be ELI5, got: Problem",
         "part order differs: template has (Problem, ELI5, Reproduction, Acceptance criteria, Verification), "
         "ship-loop step 1 has (ELI5, Problem, Reproduction, Acceptance criteria, Verification)",
     ]),
    ("template and step 1 list parts in different orders",
     template(["ELI5", "Reproduction", "Problem", "Acceptance criteria", "Verification"]),
     ship_loop(PARTS),
     [
         "part order differs: template has (ELI5, Reproduction, Problem, Acceptance criteria, Verification), "
         "ship-loop step 1 has (ELI5, Problem, Reproduction, Acceptance criteria, Verification)",
     ]),
    ("different order with missing part preserves missing diagnostic",
     template(["ELI5", "Verification", "Problem", "Acceptance criteria"]),
     ship_loop(PARTS),
     [
         "template lacks: Reproduction",
         "part order differs: template has (ELI5, Verification, Problem, Acceptance criteria), "
         "ship-loop step 1 has (ELI5, Problem, Acceptance criteria, Verification)",
     ]),
    ("dropped trailing part does not trigger false order error",
     template(PARTS[:-1]),
     ship_loop(PARTS),
     ["template lacks: Verification"]),
]

failures = 0
for name, tmpl, ship, want in CASES:
    got = tp.problems(tmpl, ship)
    ok = (got == []) if want is None else any(want in p for p in got)
    if not ok:
        failures += 1
        print("FAIL %s: want %r, got %r" % (name, want, got))

for name, tmpl, ship, want_list in EXACT_CASES:
    got = tp.problems(tmpl, ship)
    if got != want_list:
        failures += 1
        print("FAIL %s: want %r, got %r" % (name, want_list, got))



def check_repo_in_copy(drop, path=None):
    """Run tools/check-repo.py in a copy of the repo, modifying `path`
    (default: the ticket template) by removing `drop` or calling `drop(text)`
    when callable. The copy gets a git index, because check-repo reads exec
    bits from it. Return (exit code, output)."""
    tmp = pathlib.Path(tempfile.mkdtemp())
    try:
        files = subprocess.run(
            ["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT,
            capture_output=True, text=True, check=True).stdout.splitlines()
        for rel in files:
            # a symlink (e.g. skills/orca-loop) stays a symlink, or the copy loses a skill
            if (ROOT / rel).is_symlink():
                (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
                os.symlink(os.readlink(ROOT / rel), tmp / rel)
            elif (ROOT / rel).is_file():
                (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / rel, tmp / rel)
        if drop:
            f = tmp / (path or tp.TEMPLATE)
            text = f.read_text()
            f.write_text(drop(text) if callable(drop) else text.replace(drop, ""))
        # the commit and the origin/main ref make the copy look like the trunk,
        # so the version check has a trunk to compare against and passes
        for args in (["init", "-q"], ["add", "-A"],
                     ["commit", "-q", "--no-verify", "-m", "copy"],
                     ["update-ref", "refs/remotes/origin/main", "HEAD"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t",
                            "-c", "commit.gpgsign=false", *args],
                           cwd=tmp, check=True)
        run = subprocess.run([sys.executable, "tools/check-repo.py"], cwd=tmp,
                             capture_output=True, text=True)
        return run.returncode, run.stdout + run.stderr
    finally:
        shutil.rmtree(tmp)


# The cases above test the comparison. These test that check-repo.py calls it
# and acts on the result, and the last one tests check-repo's orca/README.md
# link check. The unchanged copy must pass, so the failure of a changed copy
# comes from the dropped text and nothing else.
WIRED = [
    ("check-repo passes on an unchanged copy", None, None, 0,
     "RESULT: repo checks pass"),
    ("check-repo fails when a template heading is dropped",
     "## Verification\n", None, 1, "template lacks: Verification"),
    ("check-repo fails when template swaps ELI5 and Problem",
     lambda s: s.replace("## ELI5", "## TMP").replace("## Problem", "## ELI5").replace("## TMP", "## Problem"),
     None, 1, "template first part must be ELI5, got: Problem"),
    # orca/README.md must link every file under orca/ (issue #238).
    ("check-repo fails when orca/README.md drops a link",
     "(loop/stall.sh)", "orca/README.md", 1,
     "FAIL orca/README.md links loop/stall.sh"),
    # AGENTS.md is a committed copy of CLAUDE.md, and the two must not drift.
    ("check-repo fails when AGENTS.md differs from CLAUDE.md",
     "# yw-workflow\n", "AGENTS.md", 1, "FAIL AGENTS.md equals CLAUDE.md"),
]
for name, drop, path, want_code, want_text in WIRED:
    code, out = check_repo_in_copy(drop, path)
    if code != want_code or want_text not in out:
        failures += 1
        print("FAIL %s: want exit %d and %r, got exit %d\n%s"
              % (name, want_code, want_text, code, out[-1500:]))

total = len(CASES) + len(EXACT_CASES) + len(WIRED)
print("ticket-parts: all %d checks pass" % total if not failures
      else "ticket-parts: %d FAILED" % failures)
sys.exit(1 if failures else 0)
