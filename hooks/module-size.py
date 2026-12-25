#!/usr/bin/env python3
"""PostToolUse hook (Write|Edit|MultiEdit|NotebookEdit): tell the model that a saved code file is long."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_io  # noqa: E402
import handrail_config
import module_size_lib

NOTICE = """File size: `{path}` has {n} lines. The warning starts above {split} lines. The limit is {ceiling} lines.
The change is saved. Do not undo it.
If your task creates this file or changes the structure of this code, split the file by responsibility.
If it does not, keep your change as you wrote it and continue. Name the file and its line count in your report.
If the file had more than {ceiling} lines before your change, add this line to the pull request text: `size-exemption: {path} | <reason>`. Only the reviewer can accept it.
Do not join lines. Do not remove comments or blank lines. Do not write the file in another form."""


def _config_dir(target: Path, cwd: str) -> str:
    cur = target if target.is_dir() else target.parent
    while cur != cur.parent and not cur.exists():
        cur = cur.parent
    if cur.is_dir():
        return str(cur)
    return cwd if cwd and os.path.isdir(cwd) else os.getcwd()


def _tell_model(text: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}))


def main():
    payload = hook_io.event_or_exit(__file__, "PostToolUse")
    tool = payload.get("tool_name")
    if payload.get("hook_event_name") != "PostToolUse" or tool not in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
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
        _tell_model(f"File size check: handrail config error ({handrail_config.safe_error(exc)})")
        sys.exit(0)
    if not cfg.enabled("module_size"):
        sys.exit(0)

    repo_root = module_size_lib.resolve_repo_root(target, cwd)
    try:
        size_cfg = module_size_lib.load_module_size_config(repo_root, strict=False)
    except module_size_lib.ModuleSizeConfigError as exc:
        _tell_model(f"File size check: config error: {exc}")
        sys.exit(0)

    try:
        lines = module_size_lib.count_lines(target.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        sys.exit(0)
    if lines > size_cfg.split_trigger:
        rel_path = module_size_lib.repo_relative_path(target, repo_root)
        _tell_model(NOTICE.format(path=rel_path, n=lines, split=size_cfg.split_trigger, ceiling=size_cfg.hard_ceiling))
    sys.exit(0)


if __name__ == "__main__":
    main()
