#!/bin/bash
# Owner rule 2026-12-02: loop workers, reviewers and grills run on Sonnet, and the global default is
# another model. So every command in this folder that starts an agent names --model sonnet.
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
            if not re.search(r"--model[ =]sonnet\b", line):
                bad.append(f"{f.name}: {line.strip()}")
for b in bad:
    print("FAIL no --model sonnet:", b)
if seen < 2:
    print(f"FAIL the scan found {seen} start calls, want at least start.sh and start-grill.sh")
sys.exit(1 if bad or seen < 2 else 0)
PY
