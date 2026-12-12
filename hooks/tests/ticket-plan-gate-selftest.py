#!/usr/bin/env python3
"""Offline self-test for the Loop 1 3-check AUTOMATIC BLOCK gate in skill docs."""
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


def extract_loop1_section(name, text):
    heading = TARGETS[name][1]
    m = re.search(r"^" + re.escape(heading) + r"\b[^\n]*\n(.*)", text.replace("\r\n", "\n"), re.M | re.S)
    if not m:
        return None
    level = len(heading) - len(heading.lstrip("#"))
    stop = re.search(r"\n#{1," + str(level) + r"} ", m.group(1))
    return m.group(1)[:stop.start()] if stop else m.group(1)


def check_skill_gate(name, text):
    sec = extract_loop1_section(name, text)
    if sec is None:
        return [f"{name}: missing Loop 1 section ({TARGETS[name][1]})"]
    low = re.sub(r"\s+", " ", sec).lower()
    errs = []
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
    return errs


def run_negative_cases():
    c1 = "1. Single-concern atomicity: <= 4 non-test source files unless split-exemption or mechanical deletion/rename.\n"
    c2 = "2. Isolated TDD attribution: failing-then-passing verification test proving that specific concern broke.\n"
    c3 = "3. Parallelism: split independent concerns into separate tickets with minimal shared-file overlap.\n"
    base = "## 0. Ticket-Plan Review Loop\nAUTOMATIC BLOCK gate:\n"
    cases = [
        ("valid", base + c1 + c2 + c3, None),
        ("drop check 1", base + c2 + c3, "check 1"),
        ("drop check 2", base + c1 + c3, "check 2"),
        ("drop check 3", base + c1 + c2, "check 3"),
        ("out-of-section", "## 0. Ticket-Plan Review Loop\nEmpty.\n## 1. Ticket\nAUTOMATIC BLOCK\n" + c1 + c2 + c3, "AUTOMATIC BLOCK"),
    ]
    errs = []
    for label, sample, want in cases:
        got = check_skill_gate("ship-loop", sample)
        if want is None and got:
            errs.append(f"negative case {label!r}: expected pass, got {got}")
        elif want is not None and not any(want in e for e in got):
            errs.append(f"negative case {label!r}: expected {want!r} in {got}")
    return errs


def main():
    errs = run_negative_cases()
    for name, (path, _) in TARGETS.items():
        errs.extend(check_skill_gate(name, path.read_text(encoding="utf-8")))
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
