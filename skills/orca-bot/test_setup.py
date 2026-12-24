#!/usr/bin/env python3
"""Offline self-check of setup.py, the orca-bot setup step.

Runs setup.py against a temp home with a fake `orca` on PATH, so it needs no
Orca install. CI runs it through hooks/orca-bot-selftest.py.

Run: python3 skills/orca-bot/test_setup.py
"""
import hashlib
import pathlib
import re
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
SETUP = HERE / "setup.py"
MEMORY_FILES = ("feedback-delegate-fixes.md", "feedback-tell-agent-not-owner.md")
ORCA_OWNED = ("AGENTS.md", "CLAUDE.md", "bot.json", "MEMORY.md")
failures = []


def check(name, ok, detail=""):
    print(("  ok   " if ok else "  FAIL ") + name + (("  " + detail) if detail and not ok else ""))
    if not ok:
        failures.append(name)


def make_world(tmp, with_orca=True, with_soul=True):
    """A temp home with one bot, `demo`, laid out as Orca lays one out."""
    home = tmp / "home"
    bot = home / ".orca" / "bots" / "demo"
    (bot / "memory").mkdir(parents=True)
    for name in ORCA_OWNED:
        (bot / name).write_text("orca wrote %s\n" % name)
    if with_soul:
        (bot / "SOUL.md").write_text("# Demo\n\nRuns the demo repo.\n")
    bindir = tmp / "bin"
    bindir.mkdir()
    if with_orca:
        fake = bindir / "orca"
        fake.write_text("#!/bin/sh\nexit 0\n")
        fake.chmod(0o755)
    return home, bot, bindir


def run(home, bindir, *args):
    env = {"HOME": str(home), "USERPROFILE": str(home), "PATH": str(bindir)}
    return subprocess.run([sys.executable, str(SETUP), *args],
                          env=env, capture_output=True, text=True)


def snapshot(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def one_line(r):
    out = (r.stdout + r.stderr).strip()
    return bool(out) and "\n" not in out


with tempfile.TemporaryDirectory() as d:
    print("stops with one line when orca is missing")
    home, bot, bindir = make_world(pathlib.Path(d), with_orca=False)
    before = snapshot(home / ".orca")
    r = run(home, bindir, "demo")
    check("exit is not 0", r.returncode != 0)
    check("one line of output", one_line(r), repr(r.stdout + r.stderr))
    check("names orca", "orca" in (r.stdout + r.stderr))
    check("nothing changed", snapshot(home / ".orca") == before)

with tempfile.TemporaryDirectory() as d:
    print("stops with one line when SOUL.md is missing")
    home, bot, bindir = make_world(pathlib.Path(d), with_soul=False)
    before = snapshot(home / ".orca")
    r = run(home, bindir, "demo")
    check("exit is not 0", r.returncode != 0)
    check("one line of output", one_line(r), repr(r.stdout + r.stderr))
    check("names SOUL.md", "SOUL.md" in (r.stdout + r.stderr))
    check("nothing changed", snapshot(home / ".orca") == before)
    r = run(home, bindir, "nobody")
    check("an unknown bot stops too", r.returncode != 0 and one_line(r))

with tempfile.TemporaryDirectory() as d:
    print("refuses a name that leaves ~/.orca/bots")
    home, bot, bindir = make_world(pathlib.Path(d))
    # a SOUL.md where each bad name points, so a name fails only by the guard
    for decoy in ("SOUL.md", "bots/SOUL.md", "demo/SOUL.md"):
        (home / ".orca" / decoy).parent.mkdir(parents=True, exist_ok=True)
        (home / ".orca" / decoy).write_text("# decoy\n")
    before = snapshot(home / ".orca")
    for bad in ("../demo", "demo/../demo", "", ".", ".."):
        r = run(home, bindir, bad)
        check("refuses %r" % bad, r.returncode != 0 and one_line(r))
    r = run(home, bindir)
    check("refuses no name", r.returncode != 0)
    check("nothing changed", snapshot(home / ".orca") == before)

with tempfile.TemporaryDirectory() as d:
    print("writes the pointer block and the memory files")
    home, bot, bindir = make_world(pathlib.Path(d))
    owned = {n: (bot / n).read_bytes() for n in ORCA_OWNED}
    soul_before = (bot / "SOUL.md").read_text()
    r = run(home, bindir, "demo")
    check("exit is 0", r.returncode == 0, r.stdout + r.stderr)
    soul = (bot / "SOUL.md").read_text()
    check("SOUL.md keeps its old text first", soul.startswith(soul_before))
    marker = (HERE / "templates" / "soul-pointer.md").read_text().splitlines()[0]
    check("the marker line is a comment that names the skill",
          marker.startswith("<!--") and "orca-bot" in marker)
    check("SOUL.md holds the marker once", soul.count(marker) == 1)
    check("SOUL.md names the skill", "yw-workflow:orca-bot" in soul)
    for name in MEMORY_FILES:
        f = bot / "memory" / name
        check("wrote memory/%s" % name,
              f.exists() and f.read_text() == (HERE / "templates" / "memory" / name).read_text())
    check("AGENTS.md, CLAUDE.md, bot.json, MEMORY.md unchanged",
          all((bot / n).read_bytes() == b for n, b in owned.items()))
    check("wrote nothing else in the bot home",
          set(snapshot(bot)) == {*ORCA_OWNED, "SOUL.md", *("memory/" + n for n in MEMORY_FILES)})

    print("a second run changes nothing")
    before = snapshot(home / ".orca")
    r = run(home, bindir, "demo")
    check("exit is 0", r.returncode == 0, r.stdout + r.stderr)
    check("nothing changed", snapshot(home / ".orca") == before)

with tempfile.TemporaryDirectory() as d:
    print("keeps a memory file the bot already has")
    home, bot, bindir = make_world(pathlib.Path(d))
    mine = bot / "memory" / MEMORY_FILES[0]
    mine.write_text("the bot's own words\n")
    r = run(home, bindir, "demo")
    check("exit is 0", r.returncode == 0, r.stdout + r.stderr)
    check("left it alone", mine.read_text() == "the bot's own words\n")
    check("wrote the other one", (bot / "memory" / MEMORY_FILES[1]).exists())

with tempfile.TemporaryDirectory() as d:
    print("makes memory/ when the bot home has none")
    home, bot, bindir = make_world(pathlib.Path(d))
    (bot / "memory").rmdir()
    r = run(home, bindir, "demo")
    check("exit is 0", r.returncode == 0, r.stdout + r.stderr)
    check("wrote both memory files",
          all((bot / "memory" / n).exists() for n in MEMORY_FILES))

def check_bad_memory(label, prepare):
    """Verify setup stops with one line and writes nothing for non-folder memory."""
    with tempfile.TemporaryDirectory() as d:
        print(label)
        tmp = pathlib.Path(d)
        home, bot, bindir = make_world(tmp)
        (bot / "memory").rmdir()
        extra_check = prepare(tmp, bot)
        before = snapshot(home / ".orca")
        r = run(home, bindir, "demo")
        check("exit is not 0", r.returncode != 0)
        check("one line of output", one_line(r), repr(r.stdout + r.stderr))
        check("names memory", "memory" in (r.stdout + r.stderr))
        check("nothing changed, SOUL.md too", snapshot(home / ".orca") == before)
        if extra_check:
            extra_check()


def make_plain_file(_tmp, bot):
    (bot / "memory").write_text("not a folder\n")


def make_dangling_symlink(tmp, bot):
    target = tmp / "missing-memory"
    (bot / "memory").symlink_to(target)
    return lambda: check("did not create symlink target",
                         (bot / "memory").is_symlink() and not target.exists())


def make_dir_symlink(tmp, bot):
    outside = tmp / "outside-memory"
    outside.mkdir()
    (bot / "memory").symlink_to(outside)
    return lambda: check("wrote nothing through the symlink",
                         (bot / "memory").is_symlink() and list(outside.iterdir()) == [])


check_bad_memory("stops with one line when memory is a plain file", make_plain_file)
check_bad_memory("stops with one line when memory is a dangling symlink", make_dangling_symlink)
check_bad_memory("stops with one line when memory is a symlink to another folder", make_dir_symlink)


def check_symlink_soul(label, prepare):
    """Verify setup stops with one stderr line and writes nothing when SOUL.md is a symlink."""
    with tempfile.TemporaryDirectory() as d:
        print(label)
        tmp = pathlib.Path(d)
        home, bot, bindir = make_world(tmp, with_soul=False)
        (bot / "memory").rmdir()
        extra_check = prepare(tmp, bot)
        before = snapshot(home / ".orca")
        r = run(home, bindir, "demo")
        err = r.stderr.strip()
        check("exit is not 0", r.returncode != 0)
        check("one stderr line", r.stdout == "" and bool(err) and "\n" not in err, repr(r.stdout + r.stderr))
        check("names SOUL.md and symlink", "SOUL.md" in err and "symlink" in err, repr(err))
        check("nothing changed in .orca", snapshot(home / ".orca") == before)
        check("no memory/ directory created",
              not (bot / "memory").exists() and not (bot / "memory").is_symlink())
        extra_check()


def make_dangling_soul(tmp, bot):
    target = tmp / "missing-soul.md"
    (bot / "SOUL.md").symlink_to(target)
    return lambda: check("did not create symlink target",
                         (bot / "SOUL.md").is_symlink() and not target.exists())


def make_file_soul(tmp, bot):
    outside = tmp / "outside.md"
    outside.write_text("# Outside\n")
    (bot / "SOUL.md").symlink_to(outside)
    return lambda: check("outside target file unchanged",
                         (bot / "SOUL.md").is_symlink() and outside.read_text() == "# Outside\n")


check_symlink_soul("stops with one stderr line when SOUL.md is a dangling symlink", make_dangling_soul)
check_symlink_soul("stops with one stderr line when SOUL.md is a symlink to an outside file", make_file_soul)

with tempfile.TemporaryDirectory() as d:
    print("keeps a dangling symlink at a memory file name")
    home, bot, bindir = make_world(pathlib.Path(d))
    link = bot / "memory" / MEMORY_FILES[0]
    target = bot / "gone.md"
    link.symlink_to(target)
    r = run(home, bindir, "demo")
    check("exit is 0", r.returncode == 0, r.stdout + r.stderr)
    check("did not write through the link", not target.exists())
    check("the link is still a link", link.is_symlink())

DATE = re.compile(r"\b20\d\d-\d\d-\d\d\b")


def check_rule_dates(skill_text):
    """Return (sections, checks) where each check is (label, has_date)."""
    rules = skill_text.split("\n## The rules\n", 1)[-1].split("\n## ", 1)[0]
    sections = re.split(r"\n(?=### )", rules)[1:]
    results = []
    for sec in sections:
        title = sec.splitlines()[0]
        results.append(("%s names a date" % title, bool(DATE.search(sec))))
        for bullet in re.findall(r"^- \*\*.*?(?=^- |^[ \t]*$|\Z)", sec, re.M | re.S):
            results.append(("%s: %s names a date" % (title, bullet.split("**")[1]),
                            bool(DATE.search(bullet))))
    return sections, results


print("SKILL.md names a source date for each rule")
skill = (HERE / "SKILL.md").read_text()
sections, date_results = check_rule_dates(skill)
check("SKILL.md has rule sections", len(sections) >= 4, str(len(sections)))
for label, ok in date_results:
    check(label, ok)

print("date check stops bold bullets at blank lines and rules at ## headings")
_, bullet_res = check_rule_dates(
    "\n## The rules\n\n### 1. Example\n\n"
    "- **Undated rule.** No date here.\n\n"
    "Plain paragraph with a date 2026-11-24.\n"
)
check("undated bold bullet fails despite dated paragraph after blank line",
      any(label.endswith("Undated rule. names a date") and not ok
          for label, ok in bullet_res))

_, heading_res = check_rule_dates(
    "\n## The rules\n\n### 1. Last rule\n\n"
    "No date inside this rule.\n\n"
    "## Appendix\n\nDated 2026-11-24.\n"
)
check("undated last rule fails despite date under later ## heading",
      any(label == "### 1. Last rule names a date" and not ok
          for label, ok in heading_res))

print("SKILL.md uses yw-models flags and includes #409 rules")
check("SKILL.md references yw-models flags worker", "yw-models flags worker" in skill)
check("SKILL.md has no hardcoded --agent claude", "--agent claude" not in skill)
check("SKILL.md includes PM-boundary rule", "Never bypass a project's PM bot." in skill)
check("SKILL.md includes single-source-of-truth rule", "Single-source-of-truth items across bots." in skill)
check("SKILL.md includes needs-owner item rule", "One owner-question item per `needs-owner` ticket." in skill)
check("SKILL.md includes needs-owner verification commands",
      "gh issue list --label needs-owner --state open --json number --jq length" in skill
      and 'orca bot item list --bot "<bot name>" --json' in skill)
delegate_tmpl = (HERE / "templates" / "memory" / "feedback-delegate-fixes.md").read_text()
check("delegate template uses yw-models flags worker", "yw-models flags worker" in delegate_tmpl)
check("delegate template has no hardcoded Sonnet", "Sonnet" not in delegate_tmpl)

print("RESULT: " + ("FAIL: " + ", ".join(failures) if failures else "orca-bot setup checks pass"))
sys.exit(1 if failures else 0)
