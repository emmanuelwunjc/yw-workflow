#!/usr/bin/env python3
"""Self-test: a listed guard that gives no answer refuses the call.

Claude Code reads two values on a hook entry in hooks/hooks.json. "timeout" is
the time the hook gets, in seconds. "onFailure": "block" refuses the call when
the hook fails or passes that time. Each PreToolUse entry of a listed guard has
both. It needs one entry at least for each of its shell tools.

Run: python3 hooks/tests/hook-fail-block-selftest.py
"""
import copy
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BOTH = ("Bash", "PowerShell")
# guard file -> (seconds, shell tools). One step of the review check can take 90 seconds.
# The plan check has no PowerShell entry (#843).
GUARDS = {
    "git-safety-guard.sh": (60, BOTH),
    "loop1-plan-guard.py": (120, ("Bash",)),
    "model-rule.py": (45, BOTH),
    "needs-you-atomicity-guard.py": (60, BOTH),
    "no-email-send.py": (60, ("Bash",)),
    "no-write-guard.py": (60, BOTH),
    "pii-env-guard.py": (60, BOTH),
    "require-code-review.py": (120, BOTH),
}
FAILED = []


def check(ok, label):
    if not ok:
        FAILED.append(label)
        print(f"FAIL {label}")


def entries(wiring, guard):
    """Each (matcher, entry) under PreToolUse that runs `guard`."""
    return [(group.get("matcher", "*"), hook)
            for group in wiring.get("hooks", {}).get("PreToolUse", [])
            for hook in group.get("hooks", [])
            if Path(hook.get("command", "").split(" ")[0]).name == guard]


def problems(wiring):
    """What is wrong with the entries of the listed guards. Empty when nothing is."""
    found = []
    for guard, (seconds, tools) in GUARDS.items():
        mine = entries(wiring, guard)
        for tool in tools:
            if not any(matcher == "*" or re.fullmatch(matcher, tool) for matcher, _ in mine):
                found.append(f"{guard} has no PreToolUse entry for {tool}")
        for matcher, hook in mine:
            name = f"{guard} ({matcher}, {hook.get('if', 'no filter')})"
            if hook.get("onFailure") != "block":
                found.append(f'{name} lacks "onFailure": "block"')
            if hook.get("timeout") != seconds:
                found.append(f'{name} lacks "timeout": {seconds}')
    return found


def complete(wiring):
    """A copy of `wiring` in which each listed entry has both values."""
    out = copy.deepcopy(wiring)
    for guard, (seconds, _) in GUARDS.items():
        for _, hook in entries(out, guard):
            hook.update(onFailure="block", timeout=seconds)
    return out


wiring = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
for line in problems(wiring):
    check(False, line)

# The check itself: it fails for each value that is absent, and when it finds no entry.
good = complete(wiring)
check(not problems(good), "a complete wiring passes")
check(problems({"hooks": {"PreToolUse": []}}), "a wiring with no guard entry fails")
for guard in GUARDS:
    for index in range(len(entries(good, guard))):
        for value in ("onFailure", "timeout"):
            broken = copy.deepcopy(good)
            del entries(broken, guard)[index][1][value]
            check(problems(broken), f"{guard} entry {index} without {value} fails")

print(f"RESULT: {len(FAILED)} failed")
raise SystemExit(1 if FAILED else 0)
