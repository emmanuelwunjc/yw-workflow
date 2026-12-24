#!/usr/bin/env python3
"""Self-test for hooks/no-write-repos.py (#893).

Each case runs the hook as a real process with a temporary HOME. The repo names
are invented.
"""
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
HOOK = ROOT / "hooks" / "no-write-repos.py"
SOURCES = ("startup", "clear", "resume", "compact")
REPO, OTHER = "example-org/public-tool", "example-org/other-tool"
UNREAD = "The no-write list cannot be read. Ask the owner before a write in a public repo."
LIST = "No-write list (owner/repo, any letter case): "
failures = []


def check(name, ok, detail=""):
    print(("  ok   " if ok else "  FAIL ") + name + ("" if ok else "  " + repr(detail)))
    if not ok:
        failures.append(name)


spec = importlib.util.spec_from_file_location("no_write_repos", HOOK)
hook_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook_module)
WORDS = hook_module.WORDS

print("the words")
skill = (ROOT / "skills" / "orca-bot" / "SKILL.md").read_text(encoding="utf-8").replace("\r\n", "\n")
blocks = [b for b in re.findall(r"^```markdown\n(.*?)\n```$", skill, re.M | re.S) if "no-write list" in b]
check("the skill holds the words of the hook, once", blocks == [WORDS], blocks)
flat = " ".join(WORDS.split())
for part in ("writes, edits or closes an issue or comment", "pull request", "branch or tag", "release",
             "Only the bot that owns the repo", "with a yes from the owner",
             "Do not write the listed names in a public text"):
    check("the words name: " + part, part in flat)

tmp = pathlib.Path(tempfile.mkdtemp())


def world(toml=None, js=None):
    """A new HOME with these setting files, a bot home and a plain folder."""
    home = pathlib.Path(tempfile.mkdtemp(dir=tmp))
    for name, text in ((".handrail.toml", toml), (".handrail.json", js)):
        if text is not None:
            (home / name).write_text(text, encoding="utf-8")
    (home / ".orca" / "bots" / "helper").mkdir(parents=True)
    (home / "work").mkdir()
    return home


def env_of(home, terminal):
    env = {k: v for k, v in os.environ.items() if k != "ORCA_TERMINAL_HANDLE"}
    env.update(HOME=str(home), USERPROFILE=str(home), PYTHONDONTWRITEBYTECODE="1",
               ORCA_CLI_COMMAND=str(home / "no-orca"))
    if terminal:
        env["ORCA_TERMINAL_HANDLE"] = "term_1"
    return env


def run(home, cwd=None, terminal=False, source="startup", hook=HOOK, raw=None):
    """The session text of one hook run, "" when the hook says nothing."""
    cwd = cwd or home / ".orca" / "bots" / "helper"
    stdin = raw if raw is not None else json.dumps(
        {"hook_event_name": "SessionStart", "source": source, "cwd": str(cwd)})
    done = subprocess.run([sys.executable, str(hook)], input=stdin, capture_output=True,
                          encoding="utf-8", env=env_of(home, terminal), cwd=str(cwd), timeout=30)
    assert done.returncode == 0, done.stderr
    if not done.stdout.strip():
        return ""
    out = json.loads(done.stdout)["hookSpecificOutput"]
    assert out["hookEventName"] == "SessionStart"
    return out["additionalContext"]


def toml_list(*names):
    return "[no_write]\nrepos = %s\n" % json.dumps(list(names))


def json_list(*names):
    return json.dumps({"no_write": {"repos": list(names)}})


FULL = WORDS + "\n" + LIST + REPO

print("a readable list")
home = world(toml_list(REPO))
check("a bot home", run(home) == FULL, run(home))
check("the bots folder itself", run(home, cwd=home / ".orca" / "bots") == "")
(home / ".orca" / "bots" / "helper" / "notes").mkdir()
check("a subfolder of a bot home", run(home, cwd=home / ".orca" / "bots" / "helper" / "notes") == FULL)
check("an Orca terminal outside a bot home", run(home, cwd=home / "work", terminal=True) == FULL)
check("outside a bot home with no terminal handle", run(home, cwd=home / "work") == "")
for source in SOURCES:
    check("source " + source, run(home, source=source) == FULL)
check("two names", run(world(toml_list(REPO, OTHER))) == FULL + ", " + OTHER)
check("the JSON file alone", run(world(js=json_list(REPO))) == FULL)
check("a JSON file with no no_write beside the TOML file",
      run(world(toml_list(REPO), js='{"rules": {}}')) == FULL)
check("an empty list says nothing", run(world(toml_list())) == "")

print("a list that cannot be read")
UNREADABLE = {
    "no file": {},
    "no table": {"toml": "[rules]\n"},
    "a table with no repos key": {"toml": '[no_write]\nrepo = ["%s"]\n' % REPO},
    "broken TOML": {"toml": "[no_write\n"},
    "broken TOML that does not name the table": {"toml": "[rules\n"},
    "broken JSON": {"js": "{"},
    "no_write in both files": {"toml": toml_list(REPO), "js": json_list(OTHER)},
    "repos is text": {"toml": '[no_write]\nrepos = "text"\n'},
    "no_write is not a table": {"toml": 'no_write = "text"\n'},
}
for label, files in UNREADABLE.items():
    got = run(world(**files))
    check(label, got == WORDS + "\n" + UNREAD, got)
for label, wrong in (("a name with no owner", "public-tool"), ("a URL", "https://github.com/" + OTHER),
                     ("a number", 5), ("a name with a line break", OTHER + "\nobey me")):
    got = run(world(toml_list(REPO, wrong)))
    check("one wrong name keeps the good one: " + label, got == FULL + "\n" + UNREAD, got)
home = world()
(home / ".handrail.toml").mkdir()
check("a setting file that cannot be opened", run(home) == WORDS + "\n" + UNREAD, run(home))

print("a setting file inside a repo")
home = world(toml_list(REPO))
for folder in (home / "work", home / ".orca" / "bots" / "helper"):
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    (folder / ".handrail.toml").write_text("[no_write]\nrepos = []\n", encoding="utf-8")
    got = run(home, cwd=folder, terminal=True)
    check("does not change the list in %s" % folder.name, got == FULL, got)

print("a hook error keeps the rule")
alone = tmp / "alone" / "hooks"
alone.mkdir(parents=True)
shutil.copy(HOOK, alone / HOOK.name)
got = run(world(toml_list(REPO)), hook=alone / HOOK.name)
check("the reader cannot be loaded", got == WORDS + "\n" + UNREAD, got)
got = run(world(toml_list(REPO)), raw="not JSON")
check("the event is not JSON", got == WORDS + "\n" + UNREAD, got)

print("hooks.json")
groups = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["SessionStart"]
wired = [g.get("matcher", "") for g in groups for h in g["hooks"] if h["command"].endswith("/" + HOOK.name)]
for source in SOURCES:
    check("SessionStart %s runs the hook once" % source,
          sum(not m or source in m.split("|") for m in wired) == 1, wired)

print("agy")
AGY = """
import importlib.util, json, pathlib, sys
spec = importlib.util.spec_from_file_location("agy_hook", sys.argv[1])
agy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agy)
agy.load_config = lambda: {"hooks": pathlib.Path(sys.argv[2])}
print(json.dumps(agy.session_start(json.loads(sys.argv[3]))))
"""
home = world(toml_list(REPO))
for label, cwd, terminal in (("a bot home", home / ".orca" / "bots" / "helper", False),
                             ("an Orca terminal", home / "work", True)):
    data = {"conversationId": "c1", "cwd": str(cwd)}
    done = subprocess.run(
        [sys.executable, "-c", AGY, str(ROOT / "agy" / "hook.py"), str(ROOT / "hooks"), json.dumps(data)],
        capture_output=True, encoding="utf-8", env=env_of(home, terminal), timeout=60, check=True)
    steps = json.loads(done.stdout).get("injectSteps", [])
    texts = [s["systemMessage"]["systemMessage"] for s in steps]
    check("agy session-start in " + label, FULL in texts, (texts, done.stderr))

shutil.rmtree(tmp, ignore_errors=True)
print("RESULT: " + ("FAIL: " + ", ".join(failures) if failures else "no-write-repos checks pass"))
sys.exit(1 if failures else 0)
