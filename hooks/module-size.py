#!/usr/bin/env python3
"""PreToolUse hook (Write|Edit|MultiEdit|NotebookEdit): enforce module size limits."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_io  # noqa: E402
import handrail_config
import module_size_lib


def _config_dir(target: Path, cwd: str) -> str:
    cur = target if target.is_dir() else target.parent
    while cur != cur.parent and not cur.exists():
        cur = cur.parent
    if cur.is_dir():
        return str(cur)
    return cwd if cwd and os.path.isdir(cwd) else os.getcwd()


def _simulate_write(target: Path, inp: dict):
    content = inp.get("content") if "content" in inp else inp.get("new_source")
    if not isinstance(content, str):
        return None
    append = bool(inp.get("append"))
    if target.is_file():
        try:
            old_text = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        old_lines = module_size_lib.count_lines(old_text)
        new_text = (old_text + content) if append else content
        return old_lines, module_size_lib.count_lines(new_text), False
    return 0, module_size_lib.count_lines(content), True


def _simulate_edit(target: Path, inp: dict):
    if not target.is_file():
        return None
    raw_edits = inp.get("edits")
    if isinstance(raw_edits, list) and len(raw_edits) > 0:
        candidates = raw_edits
    else:
        candidates = [{
            "old_string": inp.get("old_string"),
            "new_string": inp.get("new_string"),
            "replace_all": inp.get("replace_all"),
        }]
    valid_edits = [
        e for e in candidates
        if isinstance(e, dict)
        and isinstance(e.get("old_string"), str)
        and e["old_string"] != ""
        and isinstance(e.get("new_string"), str)
    ]
    if not valid_edits:
        return None
    try:
        old_text = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    sim_text = old_text
    for entry in valid_edits:
        old_s = entry["old_string"]
        new_s = entry["new_string"]
        if old_s in sim_text:
            if entry.get("replace_all"):
                sim_text = sim_text.replace(old_s, new_s)
            else:
                sim_text = sim_text.replace(old_s, new_s, 1)
    return module_size_lib.count_lines(old_text), module_size_lib.count_lines(sim_text), False


def main():
    try:
        payload = json.loads(hook_io.read_input() or "{}")
    except ValueError:
        sys.exit(0)
    if not isinstance(payload, dict):
        sys.exit(0)
    tool = payload.get("tool_name")
    if tool not in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        sys.exit(0)
    inp = payload.get("tool_input")
    if not isinstance(inp, dict):
        sys.exit(0)
    raw_path = inp.get("file_path") or inp.get("notebook_path") or ""
    if not isinstance(raw_path, str) or not raw_path.strip():
        sys.exit(0)
    if not module_size_lib.is_code_file(raw_path):
        sys.exit(0)

    cwd = payload.get("cwd") or os.getcwd()
    target = Path(raw_path)
    if not target.is_absolute():
        target = Path(cwd) / target

    cfg_dir = _config_dir(target, cwd)
    try:
        cfg = handrail_config.load(cwd=cfg_dir)
    except Exception as exc:
        print(
            f"Blocked: handrail config error ({handrail_config.safe_error(exc)})",
            file=sys.stderr,
        )
        sys.exit(2)
    if not cfg.enabled("module_size"):
        sys.exit(0)

    repo_root = module_size_lib.resolve_repo_root(target, cwd)
    try:
        size_cfg = module_size_lib.load_module_size_config(repo_root, strict=False)
    except module_size_lib.ModuleSizeConfigError as exc:
        print(f"BLOCKED: module-size config error: {exc}", file=sys.stderr)
        sys.exit(2)

    sim = _simulate_write(target, inp) if tool in ("Write", "NotebookEdit") else _simulate_edit(target, inp)
    if sim is None:
        sys.exit(0)
    old_lines, new_lines, is_new = sim
    rel_path = module_size_lib.repo_relative_path(target, repo_root)
    decision = module_size_lib.evaluate_change(
        rel_path, old_lines, new_lines, is_new=is_new, config=size_cfg
    )
    if not decision.allowed:
        cite = f" {cfg.citation()}" if cfg.citation() else ""
        print(f"{decision.message}{cite}", file=sys.stderr)
        sys.exit(2)
    if decision.action == "warn" and decision.message:
        print(json.dumps({"systemMessage": decision.message}))
    sys.exit(0)


if __name__ == "__main__":
    main()
