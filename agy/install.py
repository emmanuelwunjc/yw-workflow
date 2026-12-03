#!/usr/bin/env python3
"""Install the agy harness on this machine from harness.json. Safe to re-run.

Every file that exists and would change is first copied to <file>.bak-<date>.
Billing keys (useG1Credits) are never written.
"""
import datetime
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import rules  # noqa: E402

PLUGIN_HOOKS = {"yw-guards": {
    "PreToolUse": [{"matcher": "*", "hooks": [
        {"type": "command", "command": "python3 ./hook.py pre", "timeout": 60}]}],
    "Stop": [{"type": "command", "command": "python3 ./hook.py stop", "timeout": 30}],
}}


def put(path, text):
    """Write text to path. Keep the first backup of the day."""
    if path.exists():
        if path.read_text(encoding="utf-8") == text:
            return
        backup = path.with_name(f"{path.name}.bak-{datetime.date.today()}")
        if not backup.exists():
            shutil.copy2(path, backup)
            print(f"backup {backup}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(f"wrote  {path}")


def dump(value):
    return json.dumps(value, indent=2) + "\n"


def merge(current, wanted):
    """Settings the harness names win. Permission lists are joined."""
    out = dict(current, **{k: v for k, v in wanted.items() if k != "permissions"})
    perms = dict(current.get("permissions") or {})
    for kind, items in wanted.get("permissions", {}).items():
        perms[kind] = list(dict.fromkeys(perms.get(kind, []) + items))
    out["permissions"] = perms
    return out


def main(config=HERE / "harness.json"):
    conf = json.loads(config.read_text(encoding="utf-8"))
    for path in rules.write(conf):
        print(f"wrote  {path}")
    plugin = Path(conf["plugin_dir"]).expanduser()
    put(plugin / "plugin.json", dump({"name": plugin.name}))
    put(plugin / "hooks.json", dump(PLUGIN_HOOKS))
    put(plugin / "paths.json", dump(conf["paths"]))
    put(plugin / "hook.py", (HERE / "hook.py").read_text(encoding="utf-8"))
    # agy rejects "~" in skills.json, so write absolute paths.
    entries = [dict(e, path=str(Path(e["path"]).expanduser())) for e in conf["skills"]["entries"]]
    put(Path(conf["skills_file"]).expanduser(), dump(dict(conf["skills"], entries=entries)))
    settings = Path(conf["settings_file"]).expanduser()
    current = json.loads(settings.read_text(encoding="utf-8")) if settings.exists() else {}
    merged = merge(current, conf["settings"])
    if merged != current:
        put(settings, dump(merged))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
