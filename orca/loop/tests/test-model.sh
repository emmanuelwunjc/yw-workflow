#!/bin/bash
# Start scripts read agent, model, effort and surface from tools/yw_models.py, with no model id in code.
# Fails when a loop script hardcodes --agent or --model on an agent start, hardcodes a model id from
# tools/models.json, or fails to read flags from yw_models.py. Usage: bash test-model.sh
python3 -I - "$(cd "$(dirname "$0")/.." && pwd)" <<'PY'
import json, pathlib, re, sys

loop_dir = pathlib.Path(sys.argv[1])
catalog = json.loads((loop_dir.parent.parent / "tools" / "models.json").read_text(encoding="utf-8"))
model_ids = set()
for preset in catalog["presets"].values():
    for bucket in (preset.get("roles", {}), preset.get("subagent_types", {}), preset.get("bots", {})):
        for spec in bucket.values():
            if spec.get("model"):
                model_ids.add(spec["model"])
    for pool in (preset.get("role_pools") or {}).values():
        for spec in pool:
            if isinstance(spec, dict) and spec.get("model"):
                model_ids.add(spec["model"])

bad, readers = [], set()
for f in sorted(loop_dir.iterdir()):
    if f.suffix not in (".sh", ".py") or f.name.startswith("test-"):
        continue
    text = f.read_text(encoding="utf-8").replace("\\\n", " ")
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        if "yw_models.py" in line and "flags" in line:
            readers.add(f.name)
        if re.search(r"orca\s+(worktree\s+create|agent\s+launch)\b", line) and re.search(r"--agent\b|--model\b", line):
            bad.append(f"{f.name}: hardcoded --agent/--model on start line: {line.strip()}")
        for m in sorted(model_ids):
            if re.search(rf"\b{re.escape(m)}\b", line, re.IGNORECASE):
                bad.append(f"{f.name}: hardcoded model id {m!r}: {line.strip()}")

want_readers = {"start.sh", "start-grill.sh"}
missing = sorted(want_readers - readers)
for name in missing:
    bad.append(f"{name}: does not read flags from tools/yw_models.py")
for b in bad:
    print("FAIL", b)
sys.exit(1 if bad else 0)
PY
