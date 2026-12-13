#!/usr/bin/env python3
"""Self-test for tools/yw_models_escalate.py (stepped escalation ladder)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import yw_models_escalate as esc
from yw_models import validate_effort

EFFORTS = ("medium", "high")
KEY = "claude:sonnet"
BASE = {"agent": "claude", "model": "sonnet", "effort": "medium", "surface": "terminal"}
LADDER = [
    {"after_rounds": 2, "effort": "high"},
    {"after_rounds": 4, "on_non_falling": True, "model": "opus"},
]


def resolve(raw, **kwargs):
    return esc.resolve_escalations(raw, validate_effort, EFFORTS, **kwargs)


def rejected(raw, **kwargs):
    try:
        resolve(raw, **kwargs)
    except ValueError:
        return True
    return False


def main():
    failures = []

    def check(name, cond, detail=""):
        print("%s %s" % ("PASS" if cond else "FAIL", name))
        if not cond:
            failures.append("%s: %s" % (name, detail))

    check("None and {} -> {}", resolve(None) == {} and resolve({}) == {})
    for raw in ([], "x", 0):
        check("non-object %r rejected" % (raw,), rejected(raw))

    got = resolve({KEY: {"agent": "claude", "model": "opus", "effort": None, "surface": None}})
    check("legacy object -> one step at 4 rounds",
          got == {KEY: [{"after_rounds": 4, "on_non_falling": False, "agent": "claude", "model": "opus"}]}, got)
    got = resolve({KEY: LADDER})
    check("stepped list resolves",
          got == {KEY: [{"after_rounds": 2, "on_non_falling": False, "effort": "high"},
                        {"after_rounds": 4, "on_non_falling": True, "model": "opus"}]}, got)

    for key in ("claude", ":sonnet", "claude:", 1):
        check("malformed key %r rejected" % (key,), rejected({key: LADDER}))

    good = {"agent": "claude", "model": "opus"}
    bad_objects = {
        "no agent": {"model": "opus"},
        "no model": {"agent": "claude"},
        "empty model": dict(good, model=""),
        "agent None": dict(good, agent=None),
        "model None": dict(good, model=None),
        "bad effort": dict(good, effort="max"),
        "bad surface": dict(good, surface="web"),
        "unknown key": dict(good, after_rounds=2),
        "not an object": "opus",
    }
    for name, entry in bad_objects.items():
        check("legacy %s rejected" % name, rejected({KEY: entry}))

    step = {"after_rounds": 2, "effort": "high"}
    bad_lists = {
        "empty list": [],
        "non-object step": ["high"],
        "missing after_rounds": [{"effort": "high"}],
        "bool after_rounds": [dict(step, after_rounds=True)],
        "zero after_rounds": [dict(step, after_rounds=0)],
        "negative after_rounds": [dict(step, after_rounds=-1)],
        "float after_rounds": [dict(step, after_rounds=2.0)],
        "equal after_rounds": [step, step],
        "falling after_rounds": [dict(step, after_rounds=3), step],
        "non-bool on_non_falling": [dict(step, on_non_falling=1)],
        "None on_non_falling": [dict(step, on_non_falling=None)],
        "no target field": [{"after_rounds": 2}],
        "only None targets": [{"after_rounds": 2, "effort": None, "surface": None}],
        "agent None": [dict(step, agent=None)],
        "model None": [dict(step, model=None)],
        "empty agent": [dict(step, agent="")],
        "non-string model": [dict(step, model=5)],
        "bad effort": [dict(step, effort="max")],
        "non-string effort": [dict(step, effort=3)],
        "bad surface": [dict(step, surface="web")],
        "unknown key": [dict(step, note="x")],
    }
    for name, steps in bad_lists.items():
        check("ladder %s rejected" % name, rejected({KEY: steps}))
    check("unhashable surface with set surfaces raises ValueError",
          rejected({KEY: [dict(step, surface=["chat"])]}, surfaces={"chat", "terminal"})
          and rejected({KEY: dict(good, surface={})}, surfaces={"chat"}))

    ladder = resolve({KEY: LADDER})
    high = dict(BASE, effort="high")
    top = dict(BASE, model="opus")
    for rounds, want in enumerate([BASE, BASE, high, high, top]):
        got = esc.escalate_spec(ladder, BASE, rounds=rounds)
        check("rounds=%d" % rounds, got == (want, want != BASE), got)
        got = esc.escalate_spec(ladder, BASE, rounds=rounds, non_falling=True)
        check("rounds=%d non_falling" % rounds, got == (top, True), got)
    check("default rounds is 4", esc.escalate_spec(ladder, BASE) == (top, True))
    check("no-op step -> changed False", esc.escalate_spec(ladder, high, rounds=2) == (high, False))
    other = dict(BASE, model="haiku")
    check("unknown spec and missing ladder unchanged",
          esc.escalate_spec(ladder, other) == (other, False) and esc.escalate_spec(None, BASE) == (BASE, False))
    check("missing spec fields become empty strings",
          esc.escalate_spec({}, {"agent": "a", "model": "m"})[0]
          == {"agent": "a", "model": "m", "effort": "", "surface": ""})
    before = dict(BASE)
    esc.escalate_spec(ladder, before)
    check("input spec is not mutated", before == BASE)

    got = esc.all_escalation_specs(ladder, BASE)
    check("all specs in ladder order", got == [high, top], got)
    dup = resolve({KEY: [step, dict(step, after_rounds=3), {"after_rounds": 4, "model": "opus"}]})
    got = esc.all_escalation_specs(dup, BASE)
    check("all specs deduplicated", got == [high, top], got)
    got = esc.all_escalation_specs(dup, high)
    check("unchanged steps left out", got == [dict(high, model="opus")], got)
    check("no ladder -> no specs", esc.all_escalation_specs({}, BASE) == [])

    catalog = json.loads((ROOT / "tools" / "models.json").read_text(encoding="utf-8"))
    raw = catalog["escalations"]
    allowed = catalog.get("efforts") or None
    new = esc.resolve_escalations(raw, validate_effort, allowed)
    ladders = {"claude:sonnet": ["sonnet high", "opus high"],
               "antigravity:gemini-4-hydrogen": ["gemini-4-hydrogen high", "gemini-4-neon high"],
               "antigravity:claude-sonnet-5-5-high": ["claude-opus-5-5-high "]}
    check("models.json has the three ladders", set(new) == set(ladders), sorted(new))
    for key, want in ladders.items():
        agent, model = key.split(":", 1)
        got = esc.all_escalation_specs(new, dict(BASE, agent=agent, model=model))
        check("models.json %s ladder" % key, ["%s %s" % (s["model"], s["effort"]) for s in got] == want, got)

    for line in failures:
        print("FAIL " + line)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
