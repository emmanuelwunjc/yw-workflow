#!/usr/bin/env python3
"""Self-test: agy/sync.py accepts a directory junction to the folder agy reads (#882).

A junction is a folder link that `Path.is_symlink()` does not report. On Windows
the test makes real junctions. On other systems it makes symlinks and patches
`Path.is_symlink` to return False for them. All files are in a temporary home.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from agy_plain_copy import ROOT

# argv: agy dir, JSON list of links to hide from is_symlink(), then sync.py arguments.
RUNNER = """
import json, pathlib, sys
sys.path.insert(0, sys.argv[1])
hidden, real = set(json.loads(sys.argv[2])), pathlib.Path.is_symlink
pathlib.Path.is_symlink = lambda self: str(self) not in hidden and real(self)
import sync
sys.exit(sync.run(sys.argv[3:]))
"""


def make_skill(folder):
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(
        f"---\nname: {folder.name}\ndescription: demo\n---\nBody.\n", encoding="utf-8"
    )
    return folder


def junction(link, target):
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                       capture_output=True, check=True)
    else:
        link.symlink_to(target, target_is_directory=True)


def is_link(path):
    """True for a symlink or a junction. A real folder gives False."""
    if os.name == "nt":
        return bool(os.lstat(path).st_file_attributes & 0x400)  # reparse point
    return path.is_symlink()


def sync(home, link, *args):
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    for kind in ("BOTS", "REPOS", "AUTOMATIONS"):
        env[f"ORCA_{kind}_JSON"] = json.dumps({"result": {kind.lower(): []}})
    hidden = [] if os.name == "nt" else [str(link)]
    done = subprocess.run(
        [sys.executable, "-c", RUNNER, str(ROOT / "agy"), json.dumps(hidden), *args, "--json"],
        capture_output=True, text=True, env=env,
    )
    try:
        return done.returncode, json.loads(done.stdout)["units"]
    except (ValueError, KeyError):
        raise AssertionError(f"sync {args} gave no report:\n{done.stdout}\n{done.stderr}")


def claude_skill_link(home, same):
    """An agy skill `demo`, and a junction with its name in ~/.claude/skills."""
    skill = make_skill(home / ".agents" / "skills" / "demo")
    link = home / ".claude" / "skills" / "demo"
    junction(link, skill if same else make_skill(home / "elsewhere" / "demo"))
    return link


def agy_units(units):
    return [(u["unit"], u["status"]) for u in units if u["unit"].startswith("agy_skill:")]


def same_folder_is_no_unit(home):
    link = claude_skill_link(home, same=True)
    code, units = sync(home, link, "--check", "--scope", "global")
    assert agy_units(units) == [], agy_units(units)
    assert code == 1, code  # drift only: the home was never synced


def different_folder_is_a_conflict(home):
    link = claude_skill_link(home, same=False)
    code, units = sync(home, link, "--check", "--scope", "global")
    assert agy_units(units) == [("agy_skill:demo", "conflict")], agy_units(units)
    assert code == 2, code


def apply_keeps_junction_and_lists_skill_once(home):
    link = claude_skill_link(home, same=True)
    code, units = sync(home, link, "--apply", "--scope", "global")
    assert code == 0, (code, [u for u in units if u["status"] == "conflict"])
    assert is_link(link), f"{link} is not a junction after --apply"
    skills_json = home / ".gemini" / "config" / "skills.json"
    assert skills_json.is_file(), "--apply wrote no skills.json"
    claude_dir = link.parent.resolve()
    listed = [name for e in json.loads(skills_json.read_text(encoding="utf-8"))["entries"]
              if Path(e["path"]).resolve() == claude_dir for name in e.get("include_only", [])]
    assert "demo" not in listed, listed


def starter_link(home, same):
    """A bot home whose starter skill `demo` is a junction, then a bots check."""
    skill = make_skill(home / "repo-skills" / "demo")
    bot_home = home / "bot"
    link = bot_home / ".agents" / "skills" / "demo"
    junction(link, skill if same else make_skill(home / "elsewhere" / "demo"))
    conf = json.loads((ROOT / "agy" / "harness.json").read_text(encoding="utf-8"))
    conf["skills"]["auto_discover_repo"] = str(home / "repo-skills")
    conf_path = home / "harness.json"
    conf_path.write_text(json.dumps(conf), encoding="utf-8")
    _, units = sync(home, link, "--check", "--scope", "bots", "--bot-home", str(bot_home),
                    "--skills", "demo", "--config", str(conf_path))
    return [u["detail"] for u in units if "exists as non-symlink" in u["detail"]]


def starter_same_folder_gives_no_warning(home):
    assert starter_link(home, same=True) == []


def starter_different_folder_keeps_warning(home):
    assert len(starter_link(home, same=False)) == 1


def main():
    failed = 0
    for case in (same_folder_is_no_unit, different_folder_is_a_conflict,
                 apply_keeps_junction_and_lists_skill_once,
                 starter_same_folder_gives_no_warning, starter_different_folder_keeps_warning):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                case(Path(tmp).resolve())
                print(f"ok   {case.__name__}")
            except AssertionError as err:
                failed += 1
                print(f"FAIL {case.__name__}: {err}")
    if failed:
        print(f"agy junction self-test: {failed} case(s) failed")
        return 1
    print("agy junction self-test passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
