#!/usr/bin/env python3
"""The worker model that the owner gives to one bot (read by model-rule.py).

    [orca_bot.worker_models.demo-bot]   # folder name under ~/.orca/bots, any letter case
    agent = "antigravity"
    model = "gemini-4-neon"
    effort = "high"                     # without it, the start must have no --effort

Only the user's own ~/.handrail.toml or .json counts, through the reader of
bot_needs_you.py: a symlink or a file that cannot be read gives nothing. The
folder where the session started names the bot. A `cd` or a `Cwd` argument in
the command does not change it. A wrong entry gives nothing, and the normal
model rule then applies.
Self-test: hooks/tests/bot-worker-models-selftest.py.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import bot_needs_you  # noqa: E402
import yw_models  # noqa: E402

KEYS = {"agent", "model", "effort"}


def start_folder(payload):
    """Where the session started: `cwd` of an agy payload, CLAUDE_PROJECT_DIR in Claude Code."""
    return payload.get("cwd") if "toolCall" in payload else os.environ.get("CLAUDE_PROJECT_DIR")


def bot_folder(start, bots, path=os.path):
    """The lower-cased name of the folder in `bots` that holds `start`, or "". Links are followed first."""
    if not isinstance(start, str) or not path.isabs(start):
        return ""
    try:
        real, root = path.realpath(start), path.realpath(bots)
    except (OSError, ValueError):
        return ""
    head = path.join(root, "")
    if not path.normcase(real).startswith(path.normcase(head)):
        return ""
    return real[len(head):].split(path.sep)[0].casefold()


def allowed(payload, efforts, home=None):
    """[the spec of the bot that runs this session], or [] when the normal rule applies alone."""
    base = Path(home or Path.home())
    folder = bot_folder(start_folder(payload), str(base / ".orca" / "bots"))
    table = bot_needs_you.user_section(base).get("worker_models", {}) if folder else {}
    try:
        if not isinstance(table, dict):
            raise ValueError("not a table")
        entries = [entry for name, entry in table.items() if name.strip().casefold() == folder]
        if not entries:
            return []
        if len(entries) > 1 or not isinstance(entries[0], dict) or set(entries[0]) - KEYS:
            raise ValueError("not one table with the known keys")
        return [yw_models.validate_role(dict({"effort": ""}, **entries[0], surface="terminal"), folder, efforts)]
    except ValueError:
        sys.stderr.write("handrail: user [orca_bot.worker_models] is not valid for this bot, so the normal "
                         "model rule applies\n")
        return []


def fits(spec, found):
    """True when the flags `found` of a start are exactly `spec`. The surface is a terminal or not named."""
    return (found.get("--agent") == spec["agent"]
            and yw_models.is_model(found.get("--model", ""), spec["model"], spec["agent"])
            and (found.get("--effort") == spec["effort"] if spec["effort"] else "--effort" not in found)
            and found.get("--surface", spec["surface"]) == spec["surface"])
