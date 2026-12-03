#!/bin/bash
# Owner rules 2026-12-02 and 2026-12-03: loop workers and reviewers run on Sonnet, grills on Opus, and
# the global default is not to be relied on. So every command in this folder that starts an agent names
# its model: --model opus in start-grill.sh, --model sonnet everywhere else.
# Reads every file here but the tests, joins "\" continuations, and skips comment lines. Usage: bash test-model.sh
python3 -I - "$(cd "$(dirname "$0")" && pwd)" <<'PY'
import pathlib, re, sys
bad, seen = [], 0
for f in sorted(pathlib.Path(sys.argv[1]).iterdir()):
    if f.suffix not in (".sh", ".py", ".txt", ".md", ".json") or f.name.startswith("test-"):
        continue
    for line in f.read_text().replace("\\\n", " ").splitlines():
        if line.lstrip().startswith("#") and f.suffix in (".sh", ".py"):
            continue
        if re.search(r"--agent\b|\bagent launch\b", line):
            seen += 1
            want = "opus" if f.name == "start-grill.sh" else "sonnet"
            if not re.search(rf"--model[ =]{want}\b", line):
                bad.append(f"{f.name}: {line.strip()}")
for b in bad:
    print("FAIL wrong or no --model:", b)
if seen < 2:
    print(f"FAIL the scan found {seen} start calls, want at least start.sh and start-grill.sh")
sys.exit(1 if bad or seen < 2 else 0)
PY
