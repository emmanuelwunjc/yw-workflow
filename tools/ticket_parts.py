"""Compare the ticket parts in the issue template with ship-loop step 1.

The template's parts are its `## ` headings. Step 1's parts are the bold lead
of each bullet, e.g. `- **Reproduction.** ...`, inside `## 1. Ticket`.
`problems()` returns one line per difference, and an empty list when both
name the same parts in the same order with ELI5 first.
tools/check-repo.py runs it on the real files.
Self-test: hooks/tests/ticket-parts-selftest.py.
"""
import re

TEMPLATE = ".github/ISSUE_TEMPLATE/ticket.md"
SHIP_LOOP = "skills/ship-loop/SKILL.md"


def template_parts(text):
    return re.findall(r"^## (.+?)\s*$", text, re.MULTILINE)


def step1_parts(text):
    section = text.split("\n## 1. Ticket\n", 1)
    if len(section) < 2:
        return []
    body = section[1].split("\n## ", 1)[0]
    return re.findall(r"^- \*\*(.+?)\.\*\*", body, re.MULTILINE)


def problems(template_text, ship_loop_text):
    tmpl = template_parts(template_text)
    step = step1_parts(ship_loop_text)
    out = []
    if not tmpl:
        out.append("found no parts in the template")
    if not step:
        out.append("found no parts in ship-loop step 1")
    out += ["template lacks: " + p for p in step if p not in tmpl]
    out += ["ship-loop step 1 lacks: " + p for p in tmpl if p not in step]
    # membership alone passes a part named twice, so count each one too
    out += ["template names twice: " + p for p in set(tmpl) if tmpl.count(p) > 1]
    out += ["ship-loop step 1 names twice: " + p
            for p in set(step) if step.count(p) > 1]
    if tmpl and tmpl[0] != "ELI5":
        out.append("template first part must be ELI5, got: " + tmpl[0])
    # compare shared unique parts in order so missing or duplicated parts do
    # not trigger a false order mismatch
    shared = set(tmpl) & set(step)
    tmpl_order = [p for p in dict.fromkeys(tmpl) if p in shared]
    step_order = [p for p in dict.fromkeys(step) if p in shared]
    if tmpl_order != step_order:
        out.append(
            "part order differs: template has (%s), ship-loop step 1 has (%s)"
            % (", ".join(tmpl_order), ", ".join(step_order))
        )
    return out
