#!/usr/bin/env python3
"""Repo checks that the hook self-tests do not cover.

Runnable locally and in CI, deliberately the same command in both, so a green
result before pushing means the same thing as a green result on the PR.

  ./tools/check-repo.py

Checks, each one because something actually broke:
  1. The repo's own prose obeys the two writing rules its own guard enforces.
     Four real violations shipped into skill text before this existed.
  2. Manifests parse. A broken marketplace.json makes the plugin uninstallable
     and nothing else notices. hooks.json names no key twice in one object,
     since json.loads keeps the last and drops the rest without a word.
  3. Hook scripts are executable IN THE GIT INDEX. A hook that loses its exec
     bit fails silently at the exact moment it should block something.
  3b. Every file in hooks/ with "selftest" in its name lives directly in
     hooks/tests/ and matches the glob CI runs, read from ci.yml. A self-test
     outside it never runs in CI.
  4. Every command in hooks.json resolves to a file that exists.
  5. On a branch, the plugin version is ahead of `main`'s version. On trunk
     (or with no trunk to compare), it is at or ahead of the last tag, if
     there is one. `claude plugin update` keys off the version, so a stale
     one is uninstallable in place.
  6. AGENTS.md is a plain, byte-identical copy of CLAUDE.md, so agy and Claude
     Code read the same repo rules.

This file is past the module size limit, and it stays this size on purpose.
Every check traces to a defect that shipped, and a reviewer judged that worth
the friction. A new check needs a defect to point at, never a gap to fill.
"""

import fnmatch
import importlib.util
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
failures = []


def check(name, ok, detail=""):
    print(("  ok   " if ok else "  FAIL ") + name + (("  " + detail) if detail and not ok else ""))
    if not ok:
        failures.append(name)


# 1. the writing rules, enforced by the repo's own guard against its own prose
spec = importlib.util.spec_from_file_location(
    "guard", ROOT / "hooks" / "claude-md-guard.py"
)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

print("writing rules (the repo's own guard, on the repo's own prose)")
before = len(failures)
scanned = 0
# .worktrees holds full checkouts of other branches, so globbing into it
# double-counts and would judge a copy. Anything vendored gets skipped for the
# separate reason that these are this repo's writing rules, not a third party's.
SKIP = {".git", ".worktrees", "node_modules", "vendor", ".venv"}
# NOTICE and LICENSE carry prose too, and an extension-based glob misses them
extra = [ROOT / n for n in ("NOTICE", "LICENSE") if (ROOT / n).exists()]
for md in sorted(ROOT.glob("**/*.md")) + extra:
    # relative, because SKIP against md.parts also matches directories ABOVE
    # the repo: a checkout under any path containing "vendor" skipped everything
    if SKIP & set(md.relative_to(ROOT).parts):
        continue
    scanned += 1
    prose = guard.prose_only(md.read_text())
    rel = md.relative_to(ROOT)
    if guard.EM_DASH in prose:
        check("%s has no em-dash" % rel, False)
    hit = guard.find_negation(prose)
    if hit:
        check("%s has no negation-then-correction" % rel, False, hit[1])
check("found markdown files to scan", scanned > 0)
if len(failures) == before:
    print("  ok   %d markdown files clean" % scanned)

# 1b. the plugin's actual payload. Break a SKILL.md's frontmatter and the skill
# silently vanishes from the plugin, which is the likeliest real regression
# here, and nothing else looks at it. Parsed by hand rather than with pyyaml,
# which is not guaranteed on a runner.
print("skill frontmatter")
skills = sorted(ROOT.glob("skills/*/SKILL.md"))  # top level only, by design
dirs = sorted(d for d in (ROOT / "skills").iterdir() if d.is_dir())
check("skills/ is non-empty", bool(skills))
# a directory without a SKILL.md is a skill that silently left the plugin
check("every skills/ directory has a SKILL.md (%d dirs, %d files)"
      % (len(dirs), len(skills)), len(dirs) == len(skills))
for skill in skills:
    text = skill.read_text().replace("\r\n", "\n")
    # the fence has to be a whole line, or a horizontal rule in the body
    # re-anchors the block and an unterminated one parses as if it closed
    front = ""
    if text.startswith("---\n"):
        rest = text[4:]
        end = rest.find("\n---")
        front = rest[:end] if end != -1 else ""
    # A "---" in the body looks exactly like a terminator, so an unterminated
    # block parses as though it closed. What gives it away is content: a real
    # frontmatter block is key/value lines and nothing else, and a markdown
    # heading or paragraph swept in has no colon.
    stray = [ln for ln in front.splitlines()
             if ln.strip() and ":" not in ln and not ln.startswith((" ", "\t"))]
    check("%s frontmatter is terminated" % skill.parent.name, not stray,
          "swept in: " + repr(stray[:1]))
    keys = {}
    for line in front.splitlines():
        if ":" not in line or line.startswith((" ", "\t", "#")):
            continue
        key, _, value = line.partition(":")
        value = value.strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        # a folded or literal block whose body is gone leaves just the marker
        keys[key.strip()] = "" if value in (">", "|") else value
    want = skill.parent.name
    check("%s frontmatter name is %s" % (want, want), keys.get("name") == want,
          "got " + repr(keys.get("name")))
    check("%s has a description" % want, bool(keys.get("description")))

# 1b-2. Role agents. The Agent tool labels a helper with its agent type, and a
# helper started without one shows as "general-purpose" whatever it does. These
# files give the builder, reviewer, fixer and documenter their own names. A
# file nobody dispatches is dead weight, and a skill that names a type with no
# file starts nothing, so both directions are checked.
print("role agents")
# An allow-list per role, not a deny-list of editing tools: a deny-list let
# MultiEdit, Edit(*) and a YAML list through. A new role has no entry here, so
# adding one forces its author to say what it may use.
READ = {"Read", "Grep", "Glob"}
ROLE_TOOLS = {
    "builder": READ | {"Write", "Edit", "Bash", "Skill"},
    "reviewer": READ | {"Bash"},
    "fixer": READ | {"Write", "Edit", "Bash"},
    "documenter": READ | {"Write", "Edit", "Bash"},
}
# A floor as well as a ceiling: ship-loop has the builder load
# mattpocock-skills:tdd, which needs the Skill tool.
# The documenter needs Bash to run the command behind a claim and to commit
# (yw-workflow #75).
ROLE_REQUIRED = {"builder": {"Skill"}, "documenter": {"Bash"}}
agent_files = sorted((ROOT / "agents").glob("*.md"))
check("agents/ is non-empty", bool(agent_files))
skill_text = {s.parent.name: s.read_text() for s in skills}
for agent in agent_files:
    role = agent.stem
    # whole-line fences, both of them. Splitting on "---" took everything after
    # the first fence, so an unterminated block still parsed and passed.
    fenced = re.match(r"---\n(.*?)\n---(?:\n|$)", agent.read_text().replace("\r\n", "\n"),
                      re.DOTALL)
    check("agent %s frontmatter is terminated" % role, bool(fenced))
    meta = {}
    for line in (fenced.group(1) if fenced else "").splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    check("agent %s frontmatter name is %s" % (role, role), meta.get("name") == role,
          "got " + repr(meta.get("name")))
    check("agent %s has a description" % role, bool(meta.get("description")))
    # owner rule 2026-12-02: helpers run on Sonnet under a session on any model
    check("agent %s runs on sonnet" % role, meta.get("model") == "sonnet",
          "got " + repr(meta.get("model")))
    tools = {t.strip() for t in meta.get("tools", "").split(",") if t.strip()}
    check("agent %s lists its tools" % role, bool(tools))
    check("agent %s has a tool allow-list here" % role, role in ROLE_TOOLS)
    extra = tools - ROLE_TOOLS.get(role, set())
    check("agent %s lists only tools its role allows" % role, not extra,
          "not allowed: " + ", ".join(sorted(extra)))
    missing = ROLE_REQUIRED.get(role, set()) - tools
    check("agent %s lists every tool its role needs" % role, not missing,
          "missing: " + ", ".join(sorted(missing)))
    handle = "yw-workflow:" + role
    check("a skill names %s" % handle,
          any(handle in text for text in skill_text.values()))
named = {m for t in skill_text.values() for m in re.findall(r"yw-workflow:([a-z0-9]+(?:-[a-z0-9]+)*)", t)}
named -= {s.parent.name for s in skills}
check("every agent type a skill names has a file",
      named <= {a.stem for a in agent_files},
      "no file for: " + ", ".join(sorted(named - {a.stem for a in agent_files})))

# 1c. The README describes the skills, and nothing checked that it still did.
# Adding two skills left it claiming seven in one place and nine in another, and
# gave one row a summary that differed from its own skill.
#
# The first version of this check searched the whole README for each one-liner.
# That is green when two rows swap summaries, when a row is deleted and its text
# survives in a code block, and when a row is missing entirely. It has to find
# the row BY NAME and compare that cell, which is why this parses the table.
wiring_for_readme = json.loads((ROOT / "hooks" / "hooks.json").read_text())
print("README agrees with the skills")
# fenced blocks are examples, not claims. Without this, deleting a row and
# leaving its text in a code sample reads as though the row is still there, and
# the guard's own module already knows how to strip them.
readme = guard.strip_fences((ROOT / "README.md").read_text())
WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six",
         7: "seven", 8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve",
         13: "thirteen", 14: "fourteen", 15: "fifteen", 16: "sixteen",
         17: "seventeen", 18: "eighteen", 19: "nineteen", 20: "twenty"}
n = len(skills)
right = {WORDS.get(n, str(n)), str(n)}
# digits count too: "7 skills" beside "Nine skills" is the same defect
# Every "<count> skills" in the README is treated as a claim about the total. A
# subset phrasing ("the two skills at the bottom") would false-positive, and an
# earlier version excluded a leading determiner to allow it. That also excluded
# "The seven skills", which is the drift this check exists for, so the exclusion
# cost more than it bought. Rephrase the README if the subset case ever arises.
stated = set(re.findall(r"\b([a-z]+|\d+)\s+skills\b", readme, re.IGNORECASE))
stated = {w.lower() for w in stated if w.isdigit() or w.lower() in WORDS.values()}
check("README states %d skills and no other count" % n,
      bool(stated & right) and not (stated - right),
      "found: " + ", ".join(sorted(stated)) if stated else "no count found")

# one row per skill in the Skills table, keyed by the bolded name in column one
# only the Skills section counts: a correct copy in a later table must not cover
# for a corrupted row in this one
check("README has a ## Skills section", "## Skills" in readme)
section = readme.split("## Skills", 1)[-1].split("\n## ", 1)[0]
found = re.findall(r"^\|\s*\*\*([a-z0-9-]+)\*\*\s*\|\s*(.+?)\s*\|\s*$",
                   section, re.MULTILINE)
check("no skill is listed twice in the Skills table",
      len(found) == len({n for n, _ in found}),
      "rows: " + ", ".join(n for n, _ in found))
rows = dict(found)
names = {s.parent.name for s in skills}
check("the Skills table has exactly one row per skill",
      set(rows) == names,
      "table only: %s | skills only: %s" % (sorted(set(rows) - names),
                                            sorted(names - set(rows))))
for skill in skills:
    name = skill.parent.name
    text = skill.read_text()
    marker = "**In one line:**"
    if marker not in text:
        check("%s has a one-line summary" % name, False)
        continue
    line = " ".join(text.split(marker, 1)[1].split("\n\n", 1)[0].split())
    check("README row for %s matches its skill" % name,
          " ".join(rows.get(name, "").split()) == line,
          "row: %s | skill: %s" % (rows.get(name, "<missing>"), line))

# 1c-ii. Same treatment for the hooks half of the README, which had none. The
# count and the table drift exactly the way the skills ones did.
wired = sorted({
    hook["command"].split("/")[-1].split()[0]
    for groups in wiring_for_readme["hooks"].values()
    for g in groups for hook in g.get("hooks", [])
})
hn = len(wired)
hright = {WORDS.get(hn, str(hn)), str(hn)}
hstated = {w.lower() for w in re.findall(r"\b([a-z]+|\d+)\s+hooks\b", readme,
                                         re.IGNORECASE)}
hstated = {w for w in hstated if w.isdigit() or w in WORDS.values()}
check("README states %d hooks and no other count" % hn,
      bool(hstated & hright) and not (hstated - hright),
      "found: " + ", ".join(sorted(hstated)) if hstated else "no count found")
check("README has a ## Hooks section", "## Hooks" in readme)
hsection = readme.split("## Hooks", 1)[-1].split("\n## ", 1)[0]
# no intersection: an extra row for a hook that is wired nowhere is a defect too,
# and scoping to the section stops a row in another table covering for a missing
# one here
hfound = re.findall(r"^\|\s*\*\*([a-z0-9_.-]+)\*\*\s*\|", hsection,
                    re.MULTILINE)
check("no hook is listed twice in the Hooks table",
      len(hfound) == len(set(hfound)), "rows: " + ", ".join(hfound))
hook_rows = set(hfound)
check("the Hooks table has exactly one row per wired hook",
      hook_rows == set(wired),
      "table only: %s | wired only: %s" % (sorted(hook_rows - set(wired)),
                                           sorted(set(wired) - hook_rows)))
# ponytail: a hook's description cell is never compared, because unlike a skill
# a hook has no machine-readable summary to compare against. Someone who saw the
# per-row check above will assume parity that is not here.

# 1d. the marketplace description lists skill names by hand, which drifts the
# moment a skill is added. Same failure the README check above exists for.
market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
blurb = market["plugins"][0]["description"]
# tokenised, because a substring test lets "eli5-text" satisfy "eli5"
words = set(re.findall(r"[a-z0-9-]+", blurb.lower()))
missing = sorted(n for n in names if n not in words)
check("marketplace.json names every skill", not missing,
      "missing: " + ", ".join(missing))
# and the other direction: a name left in the blurb after its skill is gone, or
# one that was never a skill. A heuristic over loose words cannot tell a skill
# name from an English one, so the blurb states its list in a fixed shape and
# this parses it: everything between the colon and ", plus".
check("marketplace.json lists its skills after a colon and before ', plus'",
      ":" in blurb and ", plus" in blurb)
listed = blurb.split(":", 1)[-1].split(", plus", 1)[0]
listed = {w.strip() for part in listed.split(",") for w in part.split(" and ")}
listed = {w for w in listed if w}
check("marketplace.json names no skill that does not exist",
      listed <= names, "not skills: " + ", ".join(sorted(listed - names)))
blurb_counts = {w.lower() for w in re.findall(r"\b([a-z]+|\d+)\s+skills\b", blurb,
                                              re.IGNORECASE)}
blurb_counts = {w for w in blurb_counts if w.isdigit() or w in WORDS.values()}
check("marketplace.json states the right count, if it states one",
      not (blurb_counts - right), "found: " + ", ".join(sorted(blurb_counts)))

# 1e. The issue template and ship-loop step 1 name the ticket parts twice, so
# they drift apart unless something compares them (yw-workflow #130).
print("ticket template agrees with ship-loop step 1")
spec = importlib.util.spec_from_file_location(
    "ticket_parts", ROOT / "tools" / "ticket_parts.py")
ticket_parts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ticket_parts)
tmpl_path = ROOT / ticket_parts.TEMPLATE
check(ticket_parts.TEMPLATE + " exists", tmpl_path.exists())
part_problems = ticket_parts.problems(
    tmpl_path.read_text() if tmpl_path.exists() else "",
    (ROOT / ticket_parts.SHIP_LOOP).read_text())
check("template headings and ship-loop step 1 bullets name the same parts",
      not part_problems, "; ".join(part_problems))

# 2. manifests parse
print("manifests")
for rel in (".claude-plugin/marketplace.json", ".claude-plugin/plugin.json",
            "hooks/hooks.json"):
    try:
        json.loads((ROOT / rel).read_text())
        check(rel + " parses", True)
    except Exception as exc:  # noqa: BLE001 - report any parse failure the same way
        check(rel + " parses", False, str(exc))
spec = importlib.util.spec_from_file_location(
    "json_dupes", ROOT / "tools" / "json_dupes.py")
json_dupes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(json_dupes)
try:
    dupes = json_dupes.duplicate_keys((ROOT / "hooks" / "hooks.json").read_text())
except ValueError:
    dupes = []  # the parse check above already failed
check("hooks/hooks.json names no key twice in one object", not dupes, "; ".join(dupes))

# 3. the exec bit as git records it, which is what a fresh clone gets
print("hook permissions (git index, not the local filesystem)")
listing = subprocess.run(
    ["git", "ls-files", "-s", "hooks/"], cwd=ROOT, capture_output=True, text=True
).stdout.splitlines()
# an empty listing would make this whole section check nothing and say so by
# saying nothing, which is the failure this script exists to catch
check("git ls-files found hooks", bool(listing))
for line in listing:
    mode, _, rest = line.partition(" ")
    path = rest.split("\t", 1)[-1]
    if path.endswith((".py", ".sh")):
        check(path + " is executable", mode == "100755", "mode " + mode)

# 3b. CI finds the self-tests by a glob, so a self-test named outside it never
# runs in CI and nothing says so (yw-workflow #128: three split files named
# context-handoff-selftest-<topic>.py held 130 cases that ran locally and
# never in CI).
# The glob is read from ci.yml, so this check and CI cannot disagree.
print("every self-test lives in hooks/tests/ and matches the CI glob")
ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
ci_glob = re.search(r"for t in \./(hooks/tests/\S+);", ci)
check("ci.yml has the self-test loop 'for t in ./hooks/tests/<glob>;'", bool(ci_glob))
if ci_glob:
    for line in listing:
        path = line.split("\t", 1)[-1]
        if "selftest" in path.split("/")[-1]:
            in_tests = path.startswith("hooks/tests/") and "/" not in path[len("hooks/tests/"):]
            check("%s lives directly in hooks/tests/" % path, in_tests)
            check("%s matches CI glob %s" % (path, ci_glob.group(1)),
                  in_tests and fnmatch.fnmatch(path, ci_glob.group(1)))

# 4. every wired command points at something real
print("hooks.json commands resolve")
wiring = wiring_for_readme
for event, groups in wiring["hooks"].items():
    for group in groups:
        for hook in group.get("hooks", []):
            cmd = hook["command"].replace("${CLAUDE_PLUGIN_ROOT}/", "")
            # a wired command may carry arguments ("... remind"), so only the
            # first token is the path
            script = cmd.split()[0]
            check("%s -> %s" % (event, cmd), (ROOT / script).exists())

# 4b. orca/README.md is the map of the Orca workflow (issue #238): every
# tracked file under orca/ is linked from it, so a new script cannot hide.
# Its test is the last WIRED case of hooks/ticket-parts-selftest.py.
print("orca/README.md links every file under orca/")
orca_readme = (ROOT / "orca" / "README.md").read_text()
for path in subprocess.run(["git", "ls-files", "orca"], cwd=ROOT, capture_output=True,
                           text=True, check=True).stdout.splitlines():
    rel = path[len("orca/"):]
    check("orca/README.md links %s" % rel,
          rel == "README.md" or "](%s)" % rel in orca_readme)

# 4c. Owner rule 2026-12-02: workers and reviewers run on Sonnet, and the global
# default is another model. So each start command a skill gives names the model.
# A start with --terminal is exempt: Orca refuses --model there.
print("skill start commands name the worker model")
starts = 0
for md in sorted((ROOT / "skills").glob("**/*.md")):
    if md.is_symlink() or "skills/orca-loop/" in md.as_posix():
        continue
    for line in md.read_text().replace("\\\n", " ").splitlines():
        if re.search(r"--agent claude\b|orchestration worker-start\b", line) and "--terminal" not in line:
            starts += 1
            check("%s: --model sonnet on %s" % (md.relative_to(ROOT), line.strip()),
                  re.search(r"--model[ =]sonnet\b", line) is not None)
check("found skill start commands to scan", starts > 0)

# 4d. The same rule for a helper that has no role file: its model comes from the
# session, so the paragraph of a skill that starts one names the model.
print("skill subagent starts with no role file name the worker model")
loose = 0
for md in sorted((ROOT / "skills").glob("*/SKILL.md")):
    for para in re.split(r"\n\s*\n", md.read_text()):
        flat = " ".join(para.split())
        if re.search(r"`general-purpose` helper|research`? subagents?\b", flat):
            loose += 1
            check('%s: model: "sonnet" in "%s..."' % (md.relative_to(ROOT), flat[:50]),
                  'model: "sonnet"' in flat)
check("found subagent starts with no role file", loose > 0)

# 4e. orca-bot memory hygiene CLI tests (#459)
print("orca-bot memory hygiene tests")
hygiene_test = ROOT / "skills" / "orca-bot" / "test_memory_hygiene.py"
hygiene_res = subprocess.run(
    [sys.executable, str(hygiene_test)],
    cwd=ROOT, capture_output=True, text=True,
)
hygiene_tail = (hygiene_res.stderr or hygiene_res.stdout or "").strip().splitlines()
check("skills/orca-bot/test_memory_hygiene.py passes",
      hygiene_res.returncode == 0,
      hygiene_tail[-1] if hygiene_tail else "")

# 4f. agy reads AGENTS.md and Claude Code reads CLAUDE.md. A copy, because a
# symlink checks out as a text file holding only "CLAUDE.md" when git has
# core.symlinks=false (seen on Windows, 2026-12-07), and git status stays clean.
print("AGENTS.md is a copy of CLAUDE.md")
pair = [ROOT / "CLAUDE.md", ROOT / "AGENTS.md"]
check("AGENTS.md equals CLAUDE.md",
      all(f.is_file() and not f.is_symlink() for f in pair)
      and pair[0].read_bytes() == pair[1].read_bytes(),
      "make AGENTS.md a plain copy: cp CLAUDE.md AGENTS.md")

# 5. A version that never moves is a plugin that never updates: `claude plugin
# update` keys off it, so an edited repo whose version is unchanged installs as
# the old one.
#
# Comparing against the last tag alone was wrong in both directions. It went red
# on `main` the moment a release was tagged, because the released version equals
# its tag by definition, and it went green on a branch that changed files
# without bumping, because that branch also equals the tag. The question is
# different on a branch than on the trunk, so ask it separately.
print("plugin version")
version = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())["version"]
spec = importlib.util.spec_from_file_location(
    "version_check", ROOT / "tools" / "version_check.py")
version_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(version_check)


def run(*args):
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True).stdout.strip()


tag = run("git", "describe", "--tags", "--abbrev=0")
head = run("git", "rev-parse", "HEAD")
trunk = run("git", "rev-parse", "origin/main") or run("git", "rev-parse", "main")

if trunk and head and trunk != head:
    # on a branch: the version has to move, or the change is uninstallable
    before = run("git", "show", "%s:.claude-plugin/plugin.json" % trunk)
    base = json.loads(before)["version"] if before else ""
    label, ok = version_check.branch_version_check(version, base)
    check(label, ok)
elif tag:
    # on the trunk: equal to the last tag is the released state, behind it is not
    check("version %s is at or ahead of last tag %s" % (version, tag),
          version_check.parts(version) >= version_check.parts(tag.lstrip("v")))
else:
    check("version is set (%s), no tag and no trunk to compare" % version,
          bool(version))

print()
if failures:
    print("RESULT: %d failed" % len(failures))
    sys.exit(1)
print("RESULT: repo checks pass")
