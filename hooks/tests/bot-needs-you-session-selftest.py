#!/usr/bin/env python3
"""Self-test for the SessionStart `Needs you` contract (issue #756).

Runs bot-handover.py in process against a temp home, with the Home Chat lookup
stubbed, so it needs no Orca and no subprocess.

Run: ./hooks/tests/bot-needs-you-session-selftest.py
"""
import importlib.util
import json
import os
import pathlib
import sys
import tempfile

HOOK = pathlib.Path(__file__).resolve().parent.parent / "bot-handover.py"
spec = importlib.util.spec_from_file_location("bot_handover", HOOK)
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)
hook.handrail_config._git_root = lambda start: None  # no git spawn per load()

BOSS = "you are the boss bot"
CHILD = "the boss bot `Chief` owns"
ALONE = "put every owner decision on a right-sidebar `Needs you` card"
failures = []


def check(name, ok, detail=""):
    if not ok:
        failures.append("%s %s" % (name, detail))


def config(home, text, name=".handrail.toml"):
    for old in (".handrail.toml", ".handrail.json"):
        if (home / old).exists():
            (home / old).unlink()
    if text:
        (home / name).write_text(text)


def make_bot(home, folder, name=None):
    bot = home / ".orca" / "bots" / folder
    (bot / "memory").mkdir(parents=True)
    (bot / "bot.json").write_text(json.dumps({"name": name or folder}))
    (bot / "SOUL.md").write_text("# %s\n" % folder)
    return bot


def start(cwd, home_chat=True, **extra):
    """The SessionStart context for a session in `cwd`, or None."""
    os.chdir(cwd)  # a real session's cwd, so a config there is loaded
    hook.is_home_chat = lambda timeout=None: home_chat
    data = dict({"hook_event_name": "SessionStart", "cwd": str(cwd)}, **extra)
    out = hook.main(json.dumps(data), 0)
    if not out:
        return None
    return json.loads(out)["hookSpecificOutput"]["additionalContext"]


def is_variant(text, marker):
    return (text is not None and marker in text
            and sum(m in text for m in (BOSS, CHILD, ALONE)) == 1)


def link(path, target):
    """A symlink, or False where this machine may not make one."""
    try:
        path.symlink_to(target)
    except OSError:
        print("  skip symlink case: no right to make symlinks here")
        return False
    return True


def run(tmp):
    home = tmp / "home"
    child = make_bot(home, "builder", "Project Bot")
    by_folder = make_bot(home, "chief", "Something Else")
    by_name = make_bot(home, "helper", "CHIEF")
    boss_config = '[orca_bot]\nboss_bot = "Chief"\n'
    config(home, boss_config)

    # 1. a bot under a boss
    text = start(child)
    check("child: escalation variant", is_variant(text, CHILD), repr(text))
    check("child: mails the boss and waits",
          text is not None and '--to "bot:Chief"' in text
          and "`Waiting`" in text and "same turn" in text, repr(text))
    check("child: three lines", text is not None and len(text.splitlines()) == 3)

    # 2. the boss, by folder name and by bot.json name, any letter case
    for label, bot in (("folder name", by_folder), ("bot.json name", by_name)):
        text = start(bot)
        check("boss by %s" % label, is_variant(text, BOSS), repr(text))
        check("boss by %s: card flags and relay" % label,
              text is not None and "one decision per `--ask`" in text and "`--recommended`" in text
              and "`--item <id>`" in text and len(text.splitlines()) == 3)
    config(home, '[orca_bot]\nboss_bot_names = ["project bot"]\n')
    check("boss by boss_bot_names", is_variant(start(child), BOSS))
    config(home, json.dumps({"orca_bot": {"boss_bot": "Chief"}}), ".handrail.json")
    check("boss from the json config", is_variant(start(by_folder), BOSS))
    os.environ["YW_BOSS_BOT"] = "builder"
    check("YW_BOSS_BOT overrides the config",
          is_variant(start(child), BOSS)
          and "`builder` owns" in (start(by_folder) or ""))
    del os.environ["YW_BOSS_BOT"]

    # 3. a brand-new bot that no config or list has ever named
    config(home, boss_config)
    new = make_bot(home, "created-today")
    check("new bot: escalation with no edit", is_variant(start(new), CHILD))

    # 4. no boss set
    for label, text in (("no config", ""), ("empty boss_bot",
                        '[orca_bot]\nboss_bot = ""\n'),
                        ("unreadable config", "[orca_bot\n")):
        config(home, text)
        got = start(new)
        check("standalone: %s" % label, is_variant(got, ALONE), repr(got))
        check("standalone: %s: three lines" % label,
              got is not None and "one decision per `--ask`" in got and len(got.splitlines()) == 3)

    # trust boundary: a bot writes a config in its own folder
    spoof = '[orca_bot]\nboss_bot = "builder"\nboss_bot_names = ["builder"]\n'
    (child / ".handrail.toml").write_text(spoof)
    config(home, boss_config)
    check("a bot-folder config cannot name the boss",
          is_variant(start(child), CHILD))
    config(home, "")
    check("a bot-folder config cannot set a boss when none is set",
          is_variant(start(child), ALONE))
    (child / ".handrail.toml").unlink()
    config(home, boss_config)

    # the handover note comes with the contract
    (child / "memory" / "HANDOFF.md").write_text("Step 1: check PRs\n")
    text = start(child)
    check("contract and note together",
          is_variant(text, CHILD) and "Step 1: check PRs" in text
          and text.index(CHILD) < text.index("BEGIN memory/HANDOFF.md"))
    check("a failed Home Chat lookup still gives both",
          "Step 1: check PRs" in (start(child, home_chat=None) or ""))
    for source in ("", "startup", "clear"):
        check("source %r is injected" % source, start(child, source=source))

    # 5. gating
    for label, got in (
            ("non-bot cwd", start(home)),
            ("bot subfolder", start(child / "memory")),
            ("subagent", start(child, agent_id="a1")),
            ("resume", start(child, source="resume")),
            ("compact", start(child, source="compact")),
            ("side chat", start(child, home_chat=False))):
        check("silent: %s" % label, got is None, repr(got))
    config(home, "[rules]\nbot_handover = false\n")
    check("silent: bot_handover = false", start(child) is None)
    config(home, boss_config)
    (new / "SOUL.md").unlink()
    check("silent: missing SOUL.md", start(new) is None)
    if link(new / "SOUL.md", child / "SOUL.md"):
        check("silent: symlinked SOUL.md", start(new) is None)
    (by_name / "bot.json").unlink()
    if link(by_name / "bot.json", by_folder / "bot.json"):
        check("a symlinked bot.json lends no name",
              is_variant(start(by_name), CHILD))


with tempfile.TemporaryDirectory() as d:
    cwd = os.getcwd()
    tmp_root = pathlib.Path(d).resolve()
    (tmp_root / "home").mkdir()
    # Path.home() reads HOME on POSIX and USERPROFILE on Windows.
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(tmp_root / "home")
    os.environ.pop("YW_BOSS_BOT", None)
    try:
        run(tmp_root)
    finally:
        os.chdir(cwd)

for failure in failures:
    print("  FAIL " + failure)
print("bot-needs-you-session-selftest: %s"
      % ("%d failed" % len(failures) if failures else "pass"))
sys.exit(1 if failures else 0)
