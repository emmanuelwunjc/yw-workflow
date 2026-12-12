#!/usr/bin/env python3
"""Offline TDD self-test for dynamic workflow caps in skill docs."""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "orca" / "loop"))
import caps  # noqa: E402

SKILL_RULES = {
    "pm": {
        "path": ROOT / "skills" / "pm" / "SKILL.md",
        "required": (
            "projects.json",
            "pr_cap",
            "worker_cap",
            "projects.py",
            "**In one line:**",
            '"4 PRs open"',
        ),
    },
    "ship-loop": {
        "path": ROOT / "skills" / "ship-loop" / "SKILL.md",
        "required": (
            "projects.json",
            "worker_cap",
            "**In one line:**",
            "## 0. Ticket-Plan Review Loop",
            "## 1. Ticket",
        ),
    },
    "git-worktrees": {
        "path": ROOT / "skills" / "git-worktrees" / "SKILL.md",
        "required": (
            "projects.json",
            "worker_cap",
            "**In one line:**",
        ),
    },
}

BANNED_CAP_PATTERNS = (
    ("hardcoded 4-branch ceiling", re.compile(r"\bMore than four left\b", re.I)),
    ("hardcoded 4-PR limit", re.compile(r"\b4-PR WIP limit\b", re.I)),
    ("hardcoded 2-to-4 worker limit", re.compile(r"\b(?:2\s+to\s+4|two\s+to\s+four)\s+(?:workers?|concurrent\s+worktrees?|at\s+once)\b", re.I)),
    ("hardcoded 4-implementer ceiling", re.compile(r"\bAt\s+most\s+(?:4|four)\s+(?:implementers?|workers?|concurrent\s+worktrees?|open\s+PRs?|PRs?)\b", re.I)),
    ("hardcoded ceiling of four", re.compile(r"\bceiling\s+of\s+(?:4|four)\b", re.I)),
)


def check_skill_text(name, text):
    """Return diagnostic errors for a skill doc's workflow-cap wording."""
    errs = []
    for token in SKILL_RULES[name]["required"]:
        if token not in text:
            errs.append(f"{name}: missing required reference {token!r}")
    for lineno, line in enumerate(text.splitlines(), 1):
        for label, pat in BANNED_CAP_PATTERNS:
            if pat.search(line):
                errs.append(f"{name}:{lineno}: {label}: {line.strip()}")
        if caps.is_stale_cap_line(line):
            errs.append(f"{name}:{lineno}: stale cap phrase flagged by caps.py: {line.strip()}")
    return errs


def run_negative_cases():
    """Verify hardcoded cap phrases and missing tokens fail with clear diagnostics."""
    good_pm = '**In one line:** ok\n"4 PRs open"\nprojects.json pr_cap worker_cap projects.py (default 4)\n'
    good_ship = '**In one line:** ok\n## 0. Ticket-Plan Review Loop\n## 1. Ticket\nprojects.json worker_cap (default 4)\n'
    good_wt = '**In one line:** ok\nprojects.json worker_cap (fallback 4)\n'
    cases = [
        ("valid pm", "pm", good_pm, None),
        ("valid ship-loop", "ship-loop", good_ship, None),
        ("valid git-worktrees", "git-worktrees", good_wt, None),
        ("pm missing projects.json", "pm", good_pm.replace("projects.json", "config"), "missing required reference 'projects.json'"),
        ("pm hardcoded 4-branch", "pm", good_pm + "More than four left: start no new ticket.\n", "hardcoded 4-branch ceiling"),
        ("pm hardcoded 4-PR", "pm", good_pm + "respecting the 4-PR WIP limit\n", "hardcoded 4-PR limit"),
        ("pm hardcoded 2 to 4 workers", "pm", good_pm + "waves (2 to 4 workers)\n", "hardcoded 2-to-4 worker limit"),
        ("ship-loop hardcoded implementers", "ship-loop", good_ship + "At most four implementers run at once.\n", "hardcoded 4-implementer ceiling"),
        ("git-worktrees hardcoded ceiling", "git-worktrees", good_wt + "counts toward the ceiling of four.\n", "hardcoded ceiling of four"),
        ("stale cap phrase via caps.py", "pm", good_pm + "at most 4 workers at once\n", "stale cap phrase flagged by caps.py"),
        ("stale pr_cap is 4 via caps.py", "pm", good_pm + "pr_cap is 4 when unset\n", "stale cap phrase flagged by caps.py"),
    ]
    errs = []
    for label, skill, sample, want in cases:
        got = check_skill_text(skill, sample)
        if want is None and got:
            errs.append(f"negative case {label!r}: expected pass, got {got}")
        elif want is not None and not any(want in e for e in got):
            errs.append(f"negative case {label!r}: expected {want!r} in {got}")
    return errs


def main():
    errs = run_negative_cases()
    for name, spec in SKILL_RULES.items():
        errs.extend(check_skill_text(name, spec["path"].read_text(encoding="utf-8")))
    for err in errs:
        print("FAIL:", err)
    if errs:
        return 1
    print("workflow-caps-skills: all checks pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
