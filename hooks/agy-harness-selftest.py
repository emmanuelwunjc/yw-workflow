#!/usr/bin/env python3
"""Self-test for agy/: the hook adapter, the rules generator and the installer."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "agy"))
import install  # noqa: E402
import rules  # noqa: E402

tmp = Path(tempfile.mkdtemp())
repo = tmp / "repo"
subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
# Stands in for ~/.claude/hooks/english-only.py, which CI does not have.
fake = tmp / "english.py"
fake.write_text("#!/usr/bin/env python3\nimport sys, json\n"
                "d = json.load(sys.stdin)\n"
                "if 'NOTENGLISH' in json.dumps(d['tool_input']): sys.exit(2)\n")
fake.chmod(0o644)  # the real one has no execute bit

conf = json.loads((ROOT / "agy" / "harness.json").read_text())
source = tmp / "rules.md"
source.write_text("# A\n- Memory: when I ask about my own notes, x\n  more x\n- keep me\n"
                  "## B\n" + "b" * 200 + "\n")
conf.update(plugin_dir=str(tmp / "plugin"), skills_file=str(tmp / "skills.json"),
            settings_file=str(tmp / "settings.json"),
            paths={"hooks": str(ROOT / "hooks"), "english_only": str(fake),
                   "state": str(tmp / "state")})
conf["rules"].update(sources=[str(source)], rules_dir=str(tmp / "rules"), max_bytes=1000)
(tmp / "settings.json").write_text('{"colorScheme": "dark", "useG1Credits": false,'
                                   ' "permissions": {"ask": ["command(x)"]}}')
(tmp / "conf.json").write_text(json.dumps(conf))
install.main(tmp / "conf.json")

text = "".join(p.read_text() for p in (tmp / "rules").glob("*.md"))
assert "keep me" in text and "more x" not in text
pieces = rules.split("# a\n" + "x" * 30 + "\n# b\n" + "y" * 30 + "\n", 50)
assert len(pieces) == 2 and all(len(p) <= 50 for p in pieces)
settings = json.loads((tmp / "settings.json").read_text())
assert settings["colorScheme"] == "dark" and settings["useG1Credits"] is False
assert "command(x)" in settings["permissions"]["ask"] and list(tmp.glob("settings.json.bak-*"))


def hook(mode, payload):
    done = subprocess.run([sys.executable, str(tmp / "plugin" / "hook.py"), mode],
                          input=json.dumps(payload), capture_output=True, text=True,
                          check=True, env=dict(os.environ, HOME=str(tmp)))
    return json.loads(done.stdout) if done.stdout.strip() else None


def call(name, **args):
    return hook("pre", {"conversationId": "t", "cwd": str(repo),
                        "toolCall": {"name": name, "args": args}})


footer = "Generated with " + "Claude Code"
assert call("run_command", CommandLine="echo hi") is None
assert call("view_file", Path="x") is None
assert call("run_command", CommandLine="git commit -m x")["decision"] == "deny"  # on main
assert call("run_command", CommandLine=f"gh pr create --body '{footer}'")["decision"] == "deny"
assert call("write_file", Path="a", Content="NOTENGLISH")["decision"] == "deny"
assert call("multi_replace_file_content", TargetFile="a", ReplacementChunks=[
    {"TargetContent": "o", "ReplacementContent": "NOTENGLISH"}])["decision"] == "deny"
assert call("write_file", Path="a", Content="fine") is None

transcript = tmp / "t.jsonl"
dash = chr(0x2014)


def stop(reply, conversation):
    transcript.write_text("".join(json.dumps(s) + "\n" for s in (
        {"type": "USER_INPUT", "content": "q"},
        {"type": "PLANNER_RESPONSE", "content": reply})))
    return hook("stop", {"conversationId": conversation, "transcriptPath": str(transcript)})


assert stop(f"one {dash} two", "s1")["decision"] == "continue"
assert stop("one. two.", "s2") == {"decision": ""}
transcript.write_text("".join(json.dumps(s) + "\n" for s in (
    {"type": "USER_INPUT"}, {"type": "PLANNER_RESPONSE", "content": dash},
    {"type": "SYSTEM_MESSAGE"}, {"type": "PLANNER_RESPONSE", "content": "fixed."})))
assert hook("stop", {"conversationId": "s3", "transcriptPath": str(transcript)}) == {"decision": ""}
stop(f"a {dash} b", "s1")
assert stop(f"a {dash} b", "s1") == {"decision": ""}, "the block budget must end a loop"

(tmp / "plugin" / "paths.json").write_text(json.dumps(
    dict(conf["paths"], english_only=str(tmp / "gone"))))
assert call("write_file", Path="a", Content="fine")["decision"] == "deny"  # fail closed
print("agy harness self-test passed")
