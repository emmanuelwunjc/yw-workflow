#!/usr/bin/env python3
"""PreToolUse Bash guard: require ELI5 and repo PR template sections."""
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_io  # noqa: E402
import handrail_config
import pr_cmd_parser
import pr_template_lookup
import pr_template_validate

_FAST_GH = re.compile(r"\bgh\b")
_FAST_SUB = re.compile(r"\b(?:pr|api)\b")


def main():
    try:
        payload = json.loads(hook_io.read_input() or "{}")
    except ValueError:
        sys.exit(0)
    if payload.get("tool_name") != "Bash":
        sys.exit(0)
    cmd = str((payload.get("tool_input") or {}).get("command") or "")
    if not (_FAST_GH.search(cmd) and _FAST_SUB.search(cmd)):
        sys.exit(0)
    cwd = payload.get("cwd") or os.getcwd()
    calls = pr_cmd_parser.parse_pr_writes(cmd, cwd)
    if not calls:
        sys.exit(0)
    for call in calls:
        repo_root = pr_template_lookup.resolve_local_repo_root(
            call.target_repo, call.effective_cwd or cwd
        )
        cfg_dir = str(repo_root) if repo_root else (call.effective_cwd or cwd)
        try:
            cfg = handrail_config.load(cwd=cfg_dir)
        except Exception as exc:
            print(
                f"Blocked: handrail config error ({handrail_config.safe_error(exc)})",
                file=sys.stderr,
            )
            sys.exit(2)
        if not cfg.enabled("pr_template_guard"):
            continue
        if repo_root is not None:
            raw_templates = pr_template_lookup.load_pr_templates_local(repo_root)
        elif call.target_repo:
            raw_templates = pr_template_lookup.load_pr_templates_remote(call.target_repo)
        else:
            raw_templates = {}
        err = pr_template_validate.validate_pr(call, raw_templates, cfg)
        if err:
            print(
                f"Blocked PR write ({call.kind}): {err}\n"
                "Fix the PR body to include ## ELI5 and all required PR template sections.",
                file=sys.stderr,
            )
            sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
