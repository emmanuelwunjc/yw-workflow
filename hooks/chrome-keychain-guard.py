#!/usr/bin/env python3
"""Refuse a headless Chrome start that has no --use-mock-keychain.

PreToolUse hook for Bash, Write, Edit and MultiEdit. A write is judged on the
file as it is after the change. `scan <files>` checks files, for CI: it exits 1
and prints file and line for each fault.

The rule and its limits are in chrome_keychain.py and docs/HOOKS.md.
Off switch: `[rules] chrome_keychain = false` in `~/.handrail.toml`.
"""
import json
import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chrome_keychain  # noqa: E402
import hook_io  # noqa: E402
try:
    import handrail_config
except Exception:  # a missing or broken config must not disarm the guard
    handrail_config = None

# A crash refuses a call whose input holds one of these.
RISKY = ("headless", "mock-keychain", "default_args", "DefaultArgs", "DefaultFlags", "excludeSwitches")


def after_change(tool, tool_input, path):
    """The text of the file when the call is done."""
    if tool == "Write":
        content = tool_input.get("content")
        return content if isinstance(content, str) else ""
    edits = tool_input.get("edits")
    edits = edits if isinstance(edits, list) and edits else [tool_input]
    text = chrome_keychain.read_script(path)
    added = []
    for edit in edits:
        old = edit.get("old_string") or ""
        new = edit.get("new_string") or ""
        added.append(new)
        if text is not None and old and old in text:
            text = text.replace(old, new) if edit.get("replace_all") else text.replace(old, new, 1)
        else:  # the file or the old text cannot be read: judge the new text alone
            text = None
    return "\n".join(added) if text is None else text


def faults(payload):
    tool, tool_input = payload.get("tool_name"), payload.get("tool_input") or {}
    cwd = payload.get("cwd") or os.getcwd()
    if tool == "Bash":
        return chrome_keychain.command_faults(tool_input.get("command") or "", cwd)
    if tool not in ("Write", "Edit", "MultiEdit"):
        return []
    name = tool_input.get("file_path")
    if not isinstance(name, str) or not name:
        return []
    path = os.path.join(cwd, name)
    text = after_change(tool, tool_input, path)
    if not chrome_keychain.code_file(path, text):
        return []
    return [f"{name}:{number}: {message}" for number, message in chrome_keychain.scan_text(text)]


def enabled(cwd):
    if handrail_config is None:
        return True
    try:
        return handrail_config.load(cwd=cwd).enabled("chrome_keychain")
    except Exception as exc:
        sys.stderr.write("handrail: config unreadable (%s), enforcing defaults\n" % handrail_config.safe_error(exc))
        return True


def scan(names):
    status = 0
    for name in names:
        text = chrome_keychain.read_script(name)
        if text is None or not chrome_keychain.code_file(name, text):
            continue
        for number, message in chrome_keychain.scan_text(text):
            print(f"{name}:{number}: {message}")
            status = 1
    return status


def main():
    if sys.argv[1:2] == ["scan"]:
        sys.exit(scan(sys.argv[2:]))
    payload = hook_io.event_or_exit(__file__)
    try:
        found = faults(payload)
    except Exception:
        traceback.print_exc()
        text = json.dumps(payload.get("tool_input"))
        if any(word in text for word in RISKY):
            print("Blocked: chrome-keychain-guard failed, so this call is not checked.", file=sys.stderr)
            sys.exit(2)
        sys.exit(0)
    cwd = payload.get("cwd")
    # the config costs a git call, so read it only when there is a hit
    if found and enabled(cwd if cwd and os.path.isdir(cwd) else os.getcwd()):
        print("Blocked by chrome-keychain-guard:\n- " + "\n- ".join(found[:5]), file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
