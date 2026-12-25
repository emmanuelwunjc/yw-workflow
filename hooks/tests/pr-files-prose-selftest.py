#!/usr/bin/env python3
"""Which file names tools/pr_files.py takes as prose (#1034). No network.

The four checks that use the rule are tested by pr-size-rule-selftest.py.
"""
import pathlib
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "tools"))
import pr_files  # noqa: E402

# Missing on an older pr_files.py, so that the other cases still run there.
IS_PROSE = getattr(pr_files, "is_prose", None)
FAILS = []

# Files that tell an agent how to work. Each counts, as code does.
NOT_PROSE = [
    # by name, in any folder and any letter case
    "SKILL.md", "CLAUDE.md", "AGENTS.md", "skills/a/SKILL.md", "docs/CLAUDE.md", "src/x/AGENTS.md",
    "skill.md", "Claude.Md", "docs/agents.MD",
    # by folder: agents/ at the root only, .claude/ and .agents/ at any depth
    "agents/builder.md", "Agents/a.md", "agents/sub/a.md",
    ".claude/rules/a.md", "pkg/.claude/a.md", ".Claude/a.md", ".agents/rules/a.md", "pkg/.agents/a.md",
    # other forms of those paths
    "agents\\a.md", ".claude\\rules\\a.md", "./agents/a.md", "agents//a.md",
    # no name before the ending, or no file name at all
    ".md", "docs/.md", "docs/a.md/", "", ".", "./",
]
PROSE = [
    "README.md", "agy/README.md", "docs/HANDOFF.md", "docs/agents/issue-tracker.md", "src/agents/a.md",
    "docs/skills.md", "docs/my.claude/a.md", "docs/adr/0001-example.md", "NOTES.MD",
    # a file that has the name of a listed folder, and a name that only ends like a listed name
    "docs/agents.d.md", "docs/my-skill.md",
]


def expect(label, got, want):
    if got != want or type(got) is not type(want):
        FAILS.append("%s: wanted %r, got %r" % (label, want, got))


expect("pr_files.is_prose exists", IS_PROSE is not None, True)
for names, prose in ((NOT_PROSE, False), (PROSE, True)):
    for name in names:
        expect("review_lines of %r" % name, pr_files.review_lines([([name], 30)]), 0 if prose else 30)
        if IS_PROSE:
            expect("is_prose(%r)" % name, IS_PROSE(name), prose)

# Rows of (names, changed lines). A renamed or copied file has two names.
for label, rows, want in (
    ("25 lines in a skill file", [(["skills/a/SKILL.md"], 25)], 25),
    ("24 lines in a skill file", [(["skills/a/SKILL.md"], 24)], 24),
    ("a skill file beside much prose", [(["skills/a/SKILL.md"], 25), (["README.md"], 900)], 25),
    ("rename into agents/", [(["agents/a.md", "docs/a.md"], 30)], 30),
    ("rename out of agents/", [(["docs/a.md", "agents/a.md"], 30)], 30),
    ("rename into agents/, no edit", [(["agents/a.md", "docs/a.md"], 0)], pr_files.UNCOUNTED),
    ("rename between prose names, no edit", [(["docs/b.md", "docs/a.md"], 0)], 0),
):
    expect(label, pr_files.review_lines(rows), want)

print("\n".join(["FAIL: %d failures" % len(FAILS)] + FAILS) if FAILS
      else "pr-files-prose-selftest: all cases passed")
sys.exit(1 if FAILS else 0)
