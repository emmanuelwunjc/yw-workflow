#!/usr/bin/env python3
"""The 3-line `Needs you` contract that SessionStart gives a bot home (#756).

Read-only. `contract(home)` returns the text for one of three bots: the boss
bot, a bot under a boss, or a bot with no boss set. The boss is `[orca_bot]
boss_bot` / `boss_bot_names` in the user's own ~/.handrail.toml or .json, or
the env YW_BOSS_BOT. A bot or repo config is never read here: a bot can write
its own folder, so it could otherwise name itself the boss.
"""
import json
import os
import sys
from pathlib import Path

HEAD = "[bot-handover] Needs you contract: "
BOSS = HEAD + (
    "you are the boss bot, so your right-sidebar `Needs you` list is the one "
    "place the owner answers.\n"
    "Put every owner decision on a card (`--ask`, `--option`, "
    "`--recommended`) in the owner's language, with its own context. A card "
    "replaces a chat-only question.\n"
    "When the owner answers, relay it to the owning bot (add `--item <id>` "
    "when that bot has an item), then update or close your card.")
CHILD = HEAD + (
    "the boss bot `%(boss)s` owns the owner's one right-sidebar `Needs you` "
    "list.\n"
    "Send every owner decision to it (`orca orchestration send --to "
    "\"bot:%(boss)s\" --type question --subject <text>`) and keep your own "
    "item in `Waiting`.\n"
    "When it relays the answer and you hold an open `Needs you` item, move "
    "that item to `in-progress` or `done` with a comment in the same turn.")
ALONE = HEAD + (
    "put every owner decision on a right-sidebar `Needs you` card (`--ask`, "
    "`--option`, `--recommended`). A card replaces a chat-only question.\n"
    "Make it read on its own: the context, the choices and your pick, in the "
    "owner's language.\n"
    "When the owner answers, pass it to whoever waits on it and update or "
    "close the card in the same turn.")


def _user_section():
    """`[orca_bot]` from the user's own config file, or {}."""
    try:
        import handrail_config
        for path in (Path.home() / n for n in handrail_config.BASENAMES):
            if path.is_file():
                parse = (json.loads if path.suffix == ".json"
                         else handrail_config.parse_toml)
                section = parse(path.read_text(encoding="utf-8")).get("orca_bot")
                return section if isinstance(section, dict) else {}
    except Exception as exc:
        sys.stderr.write("handrail: user config unreadable (%s), no boss bot "
                         "set\n" % type(exc).__name__)
    return {}


def boss_names():
    """The boss bot's names as configured, the main one first."""
    override = os.environ.get("YW_BOSS_BOT", "").strip()
    if override:
        return [override]
    section = _user_section()
    extra = section.get("boss_bot_names")
    names = [section.get("boss_bot")] + (extra if isinstance(extra, list) else [])
    return [n.strip() for n in names if isinstance(n, str) and n.strip()]


def _bot_names(home):
    """The folder name, plus `name` from a regular (non-symlink) bot.json."""
    names = {home.name.casefold()}
    marker = home / "bot.json"
    if not marker.is_symlink():
        try:
            name = json.loads(marker.read_text(encoding="utf-8")).get("name")
            if isinstance(name, str):
                names.add(name.strip().casefold())
        except (OSError, ValueError, AttributeError):
            pass
    return names


def contract(home):
    """The contract text for the bot home `home`."""
    bosses = boss_names()
    if not bosses:
        return ALONE
    if _bot_names(home) & {n.casefold() for n in bosses}:
        return BOSS
    return CHILD % {"boss": bosses[0]}
