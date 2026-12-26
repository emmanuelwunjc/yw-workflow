#!/usr/bin/env python3
"""Offline self-test for the Loop 1 fatal-only 5-class gate and AUTOMATIC BLOCKs in skill docs."""
import importlib.util
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
TARGETS = {
    "ship-loop": (ROOT / "skills/ship-loop/SKILL.md", "## 0. Ticket-Plan Review Loop"),
    "pm": (ROOT / "skills/pm/SKILL.md", "### 1b. Run the Ticket-Plan Review Loop"),
    "fresh-eye": (ROOT / "skills/fresh-eye/SKILL.md", "### Loop 1 Ticket-Plan Review"),
}
LANG = "yw-workflow:language-fit"
LANG_SKILL = ROOT / "skills/language-fit/SKILL.md"
LANG_SOURCES = ROOT / "skills/language-fit/references/sources.md"
# Texts outside the Loop 1 section that load the skill too: (file, heading of the part to read, or None for all).
LANG_CALLERS = (
    ("skills/ship-loop/SKILL.md", "## 1. Ticket"),
    ("skills/harden/SKILL.md", "## Kickoff layout"),
    ("orca/loop/worker-rules.txt", None),
    (".github/ISSUE_TEMPLATE/ticket.md", None),
)
LANG_NAMES = ("Python", "Rust", "Go", "C", "C++", "Java or Kotlin", "JavaScript", "TypeScript",
              "Swift", "C#", "Shell", "SQL")
LANG_QUESTIONS = ("Existing part", "Host or library", "Install", "Measured limit", "Check",
                  "Later changes and modularity", "Agents", "Real bugs", "Reviewer", "Default")


def extract_loop1_section(name, text):
    heading = TARGETS[name][1]
    return section_at(heading, text)


def section_at(heading, text):
    m = re.search(r"^" + re.escape(heading) + r"\b[^\n]*\n(.*)", text.replace("\r\n", "\n"), re.M | re.S)
    if not m:
        return None
    level = len(heading) - len(heading.lstrip("#"))
    stop = re.search(r"\n#{1," + str(level) + r"} ", m.group(1))
    return m.group(1)[:stop.start()] if stop else m.group(1)


def _check_fatal_classes(name, low):
    errs = []
    if not ("only" in low and "fatal" in low and all(f"({c})" in low for c in "abcde")):
        errs.append(f"{name}: missing 5-class fatal-only blocking rule (classes (a)-(e))")
    if not ("(a)" in low and "goal" in low and "owner requirement" in low):
        errs.append(f"{name}: missing class (a) (misunderstood goal or owner requirement)")
    if not ("(b)" in low and "architecture" in low and "hard-rule" in low
            and "eli5" in low and "issue_template" in low and "automatic block" in low):
        errs.append(f"{name}: missing class (b) (architecture/hard-rule and ELI5/ISSUE_TEMPLATE AUTOMATIC BLOCK)")
    if not ("(c)" in low and "hooks/module_size_lib.py" in low
            and "scope creep" in low and "active prs" in low):
        errs.append(f"{name}: missing class (c) (scope/split/size and hooks/module_size_lib.py)")
    if not ("(d)" in low and "data-integrity" in low and "security" in low
            and ("privacy/pii" in low or "pii" in low)
            and "irreversible-write" in low and ">= $5" in low):
        errs.append(f"{name}: missing class (d) (data-integrity/security/PII/irreversible-write/>= $5 spend)")
    if not ("(e)" in low and "verifiable acceptance criteria" in low):
        errs.append(f"{name}: missing class (e) (missing verifiable acceptance criteria)")
    if not ("non-blocking nit" in low and "loop 2" in low
            and "never blocks loop 1" in low):
        errs.append(f"{name}: missing non-fatal nit routing to Loop 2")
    return errs


def _check_language_rule(name, sec):
    """The language rule must be in class (b), the part that says what blocks a plan."""
    m_b = re.search(r"\(b\) Architecture.*?(?=\(c\) Scope)", sec, re.S)
    low = re.sub(r"\s+", " ", m_b.group(0) if m_b else "").lower()
    if not (LANG in low and "## language" in low and "no evidence" in low):
        return [f"{name}: missing {LANG} blocker (no language part or no evidence) inside class (b)"]
    errs = []
    if "existing file" not in low:
        errs.append(f"{name}: missing {LANG} exception for a change inside an existing file")
    if "number of languages in a repo never blocks" not in low:
        errs.append(f"{name}: missing {LANG} rule that the number of languages never blocks")
    return errs


REVIEW_LINE = (
    ("compares the new files", r"compare each new code file with the `## language` part[^.]*" + LANG),
    ("blocks a file that no line covers", r"blocking when no line of that part covers the file"),
    ("blocks a different language", r"or when its language is different\."),
    ("defines when a line covers a file", r"a line covers a file when\b"),
    ("exempts test files", r"a new test file is exempt\."),
    ("exempts older plans", r"a plan that got its pass before this rule[^.]*(?:\d\.[^.]*)*and has no language part is exempt\."),
    ("dates plugin version 1.41.0", r"1\.41\.0[^.)]*2026-12-24[^.)]*#920"),
)
CHECK_ROWS = {
    "Swift": (r"\bcheck\b", r"\bswift test\b"),
    "C++": (r"\bcheck\b", r"-fsanitize=|sanitizer|\btests?\b"),
    "SQL": (r"\bcheck\b", r"\btest database\b"),
}


def check_code_review_line(text):
    """The prompt of a code review must compare the new files with the language of the plan."""
    low = re.sub(r"\s+", " ", section_at("## Prompt skeleton", text) or "").lower()
    return [f"fresh-eye: the code review prompt lacks the line that {what} ({LANG})"
            for what, pattern in REVIEW_LINE if not re.search(pattern, low)]


def check_sources(text):
    """Each language has a full row, and no number stands without a source link."""
    errs, rows = [], {}
    for line in text.splitlines():
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            rows[cells[0]] = cells
            if re.search(r"\d", re.sub(r"\]\[\w+\]", "", " ".join(cells[1:]))) and "][" not in line:
                errs.append(f"language-fit: a number with no source link in: {line[:70]}")
    for name in LANG_NAMES:
        cells = rows.get(name)
        if not cells:
            errs.append(f"language-fit: no table row for {name}")
        elif len(cells) != 5 or not all(cells):
            errs.append(f"language-fit: the row of {name} is not full (good for, bad for, agents, install)")
        elif not all(k in cells[4].lower() for k in ("macos", "windows", "cloud")):
            errs.append(f"language-fit: the row of {name} lacks the cost on macOS, Windows or in the cloud")
        else:
            errs += [f"language-fit: a number with no source link in the row of {name}: {c[:50]}"
                     for c in cells[1:] if re.search(r"\d", c) and "][" not in c]
            if name in CHECK_ROWS:
                low_c = cells[3].lower()
                if not all(re.search(p, low_c) for p in CHECK_ROWS[name]):
                    errs.append(f"language-fit: the row of {name} lacks how an agent checks its work")
                if "][" not in cells[3] and "inference" not in low_c:
                    errs.append(f"language-fit: the row of {name} lacks a source link or inference mark")
    return errs


def check_language_skill(text):
    """Check the small-ticket table row and what-counts-as-code answers."""
    plan = section_at("## The language part of a plan", text) or ""
    rows = [re.sub(r"\s+", " ", ln).lower() for ln in plan.splitlines() if ln.startswith("|")]
    errs = [] if any(all(k in r for k in ("small ticket", "no plan review", "no new code file", "needs no")) for r in rows) else [
        "language-fit: plan table lacks the small-ticket no-plan-review exception"]
    code_lines = [re.sub(r"\s+", " ", ln).lower() for ln in (section_at("## What counts as code", text) or "").splitlines()]
    return errs + [f"language-fit: 'What counts as code' lacks {k}"
                   for k in ("workflow file with shell lines", "sql file", "generated file")
                   if not any(re.search(rf"\b{k}\b[^:]*:\*{{0,2}}\s*(?:does not count|counts) as code\b", ln) for ln in code_lines)]


def check_language_callers():
    errs = check_code_review_line(TARGETS["fresh-eye"][0].read_text(encoding="utf-8"))
    for rel, heading in LANG_CALLERS:
        text = (ROOT / rel).read_text(encoding="utf-8")
        part = section_at(heading, text) if heading else text
        if LANG not in (part or ""):
            errs.append(f"{rel}: does not name {LANG}" + (f" under {heading!r}" if heading else ""))
    if not (LANG_SKILL.is_file() and LANG_SOURCES.is_file()):
        return errs + ["skills/language-fit: SKILL.md or references/sources.md is missing"]
    skill = LANG_SKILL.read_text(encoding="utf-8")
    errs += check_sources(LANG_SOURCES.read_text(encoding="utf-8"))
    errs += check_language_skill(skill)
    found = re.findall(r"^\d+\. \*\*(.+?):\*\*", skill, re.M)
    if found != list(LANG_QUESTIONS):
        errs.append(f"language-fit: the ten questions or their order differ: {found}")
    errs += [f"language-fit: missing {t!r}" for t in (
        "## Language", "Language:", "Decided by:", "Evidence:", "Cost:", "because it changes existing code",
        "No language is the default", "## What is not known", "One repo may hold several languages") if t not in skill]
    return errs


def check_skill_gate(name, text):
    sec = extract_loop1_section(name, text)
    if sec is None:
        return [f"{name}: missing Loop 1 section ({TARGETS[name][1]})"]
    low = re.sub(r"\s+", " ", sec).lower()
    errs = _check_fatal_classes(name, low) + _check_language_rule(name, sec)
    if "automatic block" not in low:
        errs.append(f"{name}: missing AUTOMATIC BLOCK gate")
    if not (("single-concern" in low or "single concern" in low)
            and re.search(r"(?:<=|at most|max(?:imum)?)\s*4\b", low)
            and ("non-test" in low or "non test" in low)
            and "source file" in low
            and ("split-exemption" in low or "split exemption" in low or "mechanical" in low)):
        errs.append(f"{name}: missing check 1 (single-concern atomicity, <= 4 non-test source files, exemption)")
    if not (("isolated tdd" in low or "tdd attribution" in low)
            and ("fail" in low and "pass" in low)
            and ("concern" in low or "attribution" in low)):
        errs.append(f"{name}: missing check 2 (isolated TDD attribution)")
    if not ("parallel" in low
            and re.search(r"\bsplit\b|separate ticket", low)
            and any(k in low for k in ("overlap", "disjoint", "shared-file", "shared file"))):
        errs.append(f"{name}: missing check 3 (parallelism and minimal shared-file overlap)")
    m_c = re.search(r"\(c\).*?(?=\(d\))", sec, re.S | re.I)
    m_fl = (
        re.search(r"(?:^|\n)[ \t]*-[ \t]*\*{0,2}file layout\b.*", m_c.group(0), re.S | re.I)
        if m_c
        else None
    )
    if m_fl is None:
        errs.append(f"{name}: missing scoped yw-workflow:split-first multi-section shared-file blocker inside class (c)")
    else:
        fl_low = re.sub(r"\s+", " ", m_fl.group(0)).lower()
        if not ("yw-workflow:split-first" in fl_low
                and "new project skeleton" in fl_low
                and "multi-section" in fl_low
                and ("shared file" in fl_low or "shared-file" in fl_low)):
            errs.append(f"{name}: missing scoped yw-workflow:split-first multi-section shared-file blocker")
        if not ("one-off script" in fl_low
                and "small" in fl_low
                and "non-expanding" in fl_low
                and "single-concern tool" in fl_low
                and ("everyday" in fl_low or "routine" in fl_low)
                and "single-point" in fl_low
                and "exempt" in fl_low):
            errs.append(f"{name}: missing split-first exemptions (one-off scripts, small non-expanding single-concern tools, routine single-point edits)")
    return errs


def run_negative_cases():
    fatal_hdr = "Loop 1 may BLOCK ONLY on these 5 fatal defect classes:\n"
    ca = "- (a) Misunderstood goal or owner requirement.\n"
    cb_base = "- (b) Architecture or hard-rule violation, including missing ## ELI5 / skipped .github/ISSUE_TEMPLATE/ section AUTOMATIC BLOCK.\n"
    cl_rule = "New code with no ## Language part, or with no evidence in it, blocks (yw-workflow:language-fit).\n"
    cl_exist = "A change inside an existing file needs one line, as the skill says.\n"
    cl_count = "The number of languages in a repo never blocks.\n"
    cl = cl_rule + cl_exist + cl_count
    cb = cb_base + cl
    cc = "- (c) Scope, split, or size violation: scope creep, active PRs, hooks/module_size_lib.py, and the 3-check AUTOMATIC BLOCK:\n"
    c1 = "1. Single-concern atomicity: <= 4 non-test source files unless split-exemption or mechanical deletion/rename.\n"
    c2 = "2. Isolated TDD attribution: failing-then-passing verification test proving that specific concern broke.\n"
    c3 = "3. Parallelism: split independent concerns into separate tickets with minimal shared-file overlap.\n"
    csf_rule = "File layout (yw-workflow:split-first): ONLY for new project skeletons or new multi-section features, packing multiple independent sections into one shared file is a Loop 1 blocker per yw-workflow:split-first."
    csf_exempt = "One-off scripts, small non-expanding single-concern tools, and everyday/routine single-point edits are explicitly exempt."
    csf = f"- {csf_rule} {csf_exempt}\n"
    cd = "- (d) Data-integrity, security, privacy/PII, irreversible-write, or unapproved spend (>= $5, per owner decision).\n"
    ce = "- (e) Missing verifiable acceptance criteria.\n"
    nits = "Every other finding is a non-blocking nit for Loop 2 and never blocks Loop 1.\n"
    valid = "## 0. Ticket-Plan Review Loop\n" + fatal_hdr + ca + cb + cc + c1 + c2 + c3 + csf + cd + ce + nits
    cases = [
        ("valid", valid, None),
        ("drop check 1", valid.replace(c1, ""), "check 1"),
        ("drop check 2", valid.replace(c2, ""), "check 2"),
        ("drop check 3", valid.replace(c3, ""), "check 3"),
        ("drop split-first", valid.replace(csf, ""), "multi-section shared-file blocker"),
        ("drop split-first keeping planning step",
         "## 0. Ticket-Plan Review Loop\n1. Run yw-workflow:split-first for new project skeletons or multi-section features (one-off scripts, small non-expanding single-concern tools, and everyday/routine single-point edits are exempt).\n"
         + fatal_hdr + ca + cb + cc + c1 + c2 + c3 + cd + ce + nits,
         "multi-section shared-file blocker"),
        ("drop split-first exemption", valid.replace(csf_exempt, ""), "exempt"),
        ("drop one-off script exemption", valid.replace("One-off scripts, ", ""), "exempt"),
        ("drop small tool exemption", valid.replace("small non-expanding single-concern tools, and ", ""), "exempt"),
        ("drop language rule", valid.replace(cl, ""), "blocker (no language part"),
        ("language rule only outside class b", valid.replace(cl, "") + cl, "blocker (no language part"),
        ("drop existing file exception", valid.replace(cl_exist, ""), "exception for a change inside"),
        ("drop number of languages", valid.replace(cl_count, ""), "number of languages never blocks"),
        ("drop class a", valid.replace(ca, ""), "class (a)"),
        ("drop class b", valid.replace(cb, ""), "class (b)"),
        ("drop class c", valid.replace(cc, ""), "class (c)"),
        ("drop class d", valid.replace(cd, ""), "class (d)"),
        ("drop class e", valid.replace(ce, ""), "class (e)"),
        ("drop nit routing", valid.replace(nits, ""), "non-fatal nit"),
        ("out-of-section", "## 0. Ticket-Plan Review Loop\nEmpty.\n## 1. Ticket\n" + valid.split("\n", 1)[1], "5-class fatal-only"),
    ]
    errs = []
    for label, sample, want in cases:
        got = check_skill_gate("ship-loop", sample)
        if want is None and got:
            errs.append(f"negative case {label!r}: expected pass, got {got}")
        elif want is not None and not any(want in e for e in got):
            errs.append(f"negative case {label!r}: expected {want!r} in {got}")
    covers = (f"Compare each new code file with the `## Language` part of the ticket (`{LANG}`)."
              " It is BLOCKING when no line of that part covers the file, or when its language is different."
              " A line covers a file when it names the file's path or folder.")
    tests = " A new test file is exempt."
    older = " A plan that got its PASS before this rule (plugin version 1.41.0, merged 2026-12-24 in #920) and has no language part is exempt."
    head = "## Prompt skeleton\n"
    full = head + covers + tests + older
    agents_cell = {"Swift": "check with swift test ([a][b])", "C++": "check tests with sanitizer (our inference)",
                   "SQL": "check on a test database (our inference)"}
    table = "".join(f"| {n} | good | bad | {agents_cell.get(n, 'agents')} | macOS, Windows and cloud |\n"
                    for n in LANG_NAMES)
    skill_ok = ("## The language part of a plan\n"
                "| A small ticket with no plan review and no new code file | Needs no `## Language` part. |\n"
                "## What counts as code\n- A workflow file with shell lines: does not count as code.\n- A SQL file: counts as code.\n- A generated file: does not count as code.\n")
    for label, check, sample, want in (
        ("review line", check_code_review_line, full, None),
        ("no review line", check_code_review_line, head + "Read the code.", "compares the new files"),
        ("review line that does not block", check_code_review_line, full.replace("BLOCKING", "a nit"), "no line covers"),
        ("no different language", check_code_review_line, full.replace("is different", "is new"), "a different language"),
        ("no covers definition", check_code_review_line, full.replace("A line covers a file when", "It matches when"), "defines when a line covers"),
        ("no test exemption", check_code_review_line, full.replace(tests, ""), "exempts test files"),
        ("no older plan exemption", check_code_review_line, full.replace(older, ""), "exempts older plans"),
        ("no version date", check_code_review_line, full.replace(", merged 2026-12-24 in #920", ""), "dates plugin version"),
        ("review line outside the prompt", check_code_review_line, head + "Read.\n## Notes\n" + covers, "compares"),
        ("full table", check_sources, table, None),
        ("missing row", check_sources, table.replace("| Go | good | bad | agents | macOS, Windows and cloud |\n", ""), "no table row for Go"),
        ("empty cell", check_sources, table.replace("| Go | good |", "| Go |  |"), "row of Go is not full"),
        ("no cloud cost", check_sources, table.replace("| Go | good | bad | agents | macOS, Windows and cloud |\n", "| Go | good | bad | agents | macOS, Windows |\n"), "in the cloud"),
        ("number with no source", check_sources, table.replace("| Go | good |", "| Go | 3 times faster |"), "no source link"),
        ("number with a source", check_sources, table.replace("| Go | good |", "| Go | 3 times faster ([a][b]) |"), None),
        ("swift lacks check", check_sources, table.replace("check with swift test", "runs apps"), "row of Swift lacks how"),
        ("cpp lacks attribution", check_sources, table.replace("sanitizer (our inference)", "sanitizer"), "row of C++ lacks a source"),
        ("sql lacks check", check_sources, table.replace("check on a test database", "runs queries"), "row of SQL lacks how"),
        ("valid language skill", check_language_skill, skill_ok, None),
        ("no small ticket row", check_language_skill, skill_ok.replace("small ticket", "other"), "small-ticket"),
        ("no workflow file", check_language_skill, skill_ok.replace("workflow file with shell lines", "ci"), "workflow file"),
        ("workflow answer deleted with second sentence", check_language_skill, skill_ok.replace("workflow file with shell lines: does not count as code.", "workflow file with shell lines: wires commands. A script it calls counts as code."), "workflow file"),
        ("no sql file", check_language_skill, skill_ok.replace("SQL file", "db"), "sql file"),
        ("unanswered sql file", check_language_skill, skill_ok.replace("SQL file: counts as code", "SQL file: TBD"), "sql file"),
        ("no generated file", check_language_skill, skill_ok.replace("generated file", "build"), "generated file"),
    ):
        got = check(sample)
        if (want is None and got) or (want is not None and not any(want in e for e in got)):
            errs.append(f"negative case {label!r}: expected {want!r}, got {got}")
    return errs


def check_loop1_round_wiring(name, text):
    sec = extract_loop1_section(name, text)
    if sec is None:
        return [f"{name}: missing Loop 1 section ({TARGETS[name][1]})"]
    required = ("check-dispatch", "loop1:routine", "LOOP1_PIVOT", "LOOP1_OWNER_RESOLVED")
    return [
        f"{name}: missing {token!r} in Loop 1 section"
        for token in required
        if token not in sec
    ]


def main():
    errs = run_negative_cases()
    for name, (path, _) in TARGETS.items():
        text = path.read_text(encoding="utf-8")
        errs.extend(check_skill_gate(name, text))
        if name in ("ship-loop", "pm"):
            errs.extend(check_loop1_round_wiring(name, text))
    errs.extend(check_language_callers())
    spec = importlib.util.spec_from_file_location("ticket_parts", ROOT / "tools" / "ticket_parts.py")
    tp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tp)
    for e in tp.problems((ROOT / tp.TEMPLATE).read_text(encoding="utf-8"), (ROOT / tp.SHIP_LOOP).read_text(encoding="utf-8")):
        errs.append(f"ticket_parts: {e}")
    for e in errs:
        print("FAIL:", e)
    if errs:
        return 1
    print("ticket-plan-gate: all checks pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
