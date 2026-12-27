#!/usr/bin/env python3
"""Self-test of skills/space-cleanup/start_queue.py: the wait check, the notes and the notice, also through
start_worker.py and cleanup.py. Fake orca and gh. Offline. PC2 is an invented computer name."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import start_queue_pool_cases as pool_cases
import start_queue_remote_cases as remote_cases

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "space-cleanup"
START = ROOT / "orca" / "loop" / "start.sh"
HIGH, NORMAL = -1, 1e9  # queue_load_per_core values that any real load is above, or below

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
fix, name, args = Path(os.environ["FIX"]), Path(sys.argv[0]).name, sys.argv[1:]
with (fix / "calls").open("a") as f:
    f.write(name + " " + " ".join(args) + "\n")
def load(f, other):
    return json.loads((fix / f).read_text()) if (fix / f).exists() else other
if name == "orca":
    key = " ".join(args[:2])
    env = args[args.index("--environment") + 1] if "--environment" in args else "local"
    if (env == "PC2" and (fix / "silent").exists()) or (fix / f"silent-{env}").exists() or {key, *args} & set(load("fail.json", [])):
        sys.exit("no answer")
    result = {"worktree ps": {"worktrees": load(f"ws-{env}.json", load("ws.json", [])), "truncated": (fix / f"truncated-{env}").exists()},
              "terminal list": {"terminals": [], "truncated": False},
              "automations list": {"automations": []}}.get(key, {})
    print(json.dumps({"ok": True, "result": result}))
else:
    if (fix / "gh_fails").exists():
        sys.exit("gh failed")
    if args[0] == "api":
        print(json.dumps([[{"id": 1, "body": "PASS", "user": {"login": "yiming-reviewer[bot]"}, "created_at": "2026-01-01T00:00:00Z"}]]
                         if args[1].endswith("/comments") else {"labels": [], "state": "open"}))
    elif args[:2] == ["issue", "view"]:
        print(json.dumps(load("issue.json", {"state": "OPEN"})))
    elif args[:2] == ["pr", "view"]:
        print(json.dumps(load("pr.json", {"state": "OPEN"})))
    else:
        print(json.dumps(load("prs.json", [])))
'''


@unittest.skipIf(os.name == "nt", "space-cleanup is for macOS and Linux")
class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.fix, bin_ = self.root / "fix", self.root / "bin"
        for folder in (self.fix, bin_, self.root / "bot", self.root / "state"):
            folder.mkdir()
        for tool in ("orca", "gh"):
            (bin_ / tool).write_text(FAKE)
            (bin_ / tool).chmod(0o755)
        (self.root / "bot" / "bot.json").write_text('{"name": "alpha-bot"}')
        self.cfg = json.loads((SKILL / "config.json").read_text())
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("ORCA_", "YW_"))}
        self.env.update(PATH=f"{bin_}:{os.environ['PATH']}", FIX=str(self.fix), HOME=str(self.root), USERPROFILE=str(self.root),
                        SPACE_CLEANUP_CONFIG=str(self.root / "config.json"), BOT_HOME=str(self.root / "bot"))
        self.settings(queue_load_per_core=HIGH, state_dir=str(self.root / "state"), queue_remote_environment="PC2")
        self.alive()
        (self.fix / "silent").write_text("")

    def settings(self, **values):
        self.cfg.update(values)
        (self.root / "config.json").write_text(json.dumps(self.cfg))

    def alive(self, minutes_ago=0):
        (self.root / "state" / "last_precheck").write_text(str(time.time() - minutes_ago * 60))

    def put(self, name, value):
        (self.fix / name).write_text(json.dumps(value))

    def run_py(self, script, *args, env=None):
        out = subprocess.run([sys.executable, str(SKILL / script), *args], env={**self.env, **(env or {})},
                             capture_output=True, text=True, timeout=60, cwd=self.root)
        return out.returncode, out.stdout + out.stderr

    def check(self, *args, env=None):
        return self.run_py("start_queue.py", "check", "--bot-home", str(self.root / "bot"), *args, env=env)

    def notes(self):
        return sorted((json.loads(p.read_text()) for p in (self.root / "state" / "queue").glob("*.json")),
                      key=lambda n: n["created"])

    def calls(self, text):
        path = self.fix / "calls"
        return [c for c in path.read_text().splitlines() if text in c] if path.exists() else []


TICKET = ("--repo", "o/alpha", "--ticket", "42")


class Check(pool_cases.PoolHolds, remote_cases.EmptyHost, Base):
    def test_high_load_and_silent_computer_wait(self):
        code, out = self.check(*TICKET)
        self.assertEqual(code, 13, out)
        self.assertRegex(out, r"WAIT o/alpha#42: load [\d.]+ for each core \(limit -1\) and PC2 does not answer\. You get a message")
        self.assertRegex(out, r"WAITING o/alpha#42 bot=alpha-bot age=0h00m reason=load [\d.]+ for each core")
        self.assertEqual([(n["ticket"], n["bot"], n["writer"]) for n in self.notes()], [("42", "alpha-bot", "start.sh")])

    def test_cases_that_start(self):
        (self.fix / "silent").unlink()
        self.assertEqual(self.check(*TICKET)[0], 0, "PC2 answers")
        (self.fix / "silent").write_text("")
        self.settings(queue_load_per_core=NORMAL)
        self.assertEqual(self.check(*TICKET)[0], 0, "a second limit, normal load")
        self.settings(queue_load_per_core=HIGH, exempt_projects=["O/Alpha"])
        self.assertEqual(self.check(*TICKET)[0], 0, "exempt")
        self.assertEqual(self.check("--lock-key", "job")[0], 0, "no repo and an exempt list")
        self.assertEqual(self.check(*TICKET, env={"YW_WAIT_CHECKED": "1"})[0], 0)
        self.assertEqual(self.notes(), [])

    def test_exempt_list_of_the_local_config(self):
        (self.root / "state" / "config.local.json").write_text('{"exempt_projects": ["o/alpha"]}')
        self.assertEqual(self.check(*TICKET)[0], 0)

    def test_limit_zero_turns_the_queue_off(self):
        self.settings(queue_load_per_core=0)
        self.alive(minutes_ago=999)
        self.assertEqual(self.check(*TICKET), (0, ""))
        self.assertEqual(self.calls("worktree ps"), [])

    def test_old_or_absent_precheck_warns_and_lists(self):
        self.check(*TICKET)
        for step in (lambda: self.alive(minutes_ago=46), (self.root / "state" / "last_precheck").unlink):
            step()
            code, out = self.check("--repo", "o/alpha", "--ticket", "43")
            self.assertEqual(code, 0, out)
            self.assertIn("WARNING: Space cleanup is off or old. No queue. The start continues.", out)
            self.assertIn("WAITING o/alpha#42", out)
        self.assertEqual(len(self.notes()), 1)

    def test_no_bot_is_refused_with_no_note(self):
        (self.root / "bot" / "bot.json").unlink()
        code, out = self.check(*TICKET)
        self.assertEqual(code, 13, out)
        self.assertIn("REFUSED (exit 13): load", out)
        self.assertIn("No note is kept and nothing starts this by itself. Start it again later.", out)
        self.assertEqual(self.notes(), [])

    def test_bot_json_of_the_folder_when_no_bot_home_is_set(self):
        (self.root / "bot.json").write_text('{"name": "beta-bot"}')
        del self.env["BOT_HOME"]
        code, out = self.run_py("start_queue.py", "check", *TICKET)
        self.assertEqual(code, 13, out)
        self.assertEqual([n["bot"] for n in self.notes()], ["beta-bot"])

    def test_keys(self):
        code, out = self.check("--repo", "o/alpha")
        self.assertEqual(code, 0, out)
        self.assertIn("WARNING: no key for a wait. The start continues.", out)
        self.check(*TICKET)
        first = self.notes()[0]["created"]
        self.check(*TICKET)
        self.assertEqual([n["created"] for n in self.notes()], [first], "the same key keeps the first note")
        self.check(*TICKET, "--pr", "7", "--spec", "fix.txt")
        self.check("--repo", "o/alpha", "--ticket", "pr-7", "--spec", "review.txt")
        self.assertEqual([n["key"] for n in self.notes()[1:]], ["o/alpha pr-7 fix.txt", "o/alpha pr-7 review.txt"])
        self.assertEqual(self.notes()[1]["spec"], str(self.root / "fix.txt"), "the full path")

    def test_the_silent_computer_is_not_asked_again(self):
        (self.fix / "silent").unlink()
        self.assertEqual(self.check(*TICKET, env={"YW_REMOTE_FAILED": "1"})[0], 13)
        self.assertEqual(self.calls("--environment PC2"), [])

    def test_done_drop_and_list(self):
        self.check(*TICKET)
        self.check("--lock-key", "job")
        self.run_py("start_queue.py", "done", *TICKET)
        self.assertEqual([n["key"] for n in self.notes()], ["lock:job"])
        self.assertIn("WAITING lock:job bot=alpha-bot age=", self.run_py("start_queue.py", "list")[1])
        self.assertIn("WAITING lock:job", self.run_py("cleanup.py")[1], "the dry run prints the list")
        self.assertEqual(self.run_py("start_queue.py", "drop", "lock:job")[0], 0)
        self.assertEqual((self.notes(), self.run_py("start_queue.py", "drop", "lock:job")[0]), ([], 1))


class Notice(Base):
    def waiting(self, *args, writer="start.sh"):
        self.settings(queue_load_per_core=HIGH)
        self.assertEqual(self.check(*args, "--writer", writer)[0], 13)

    def apply(self, load=NORMAL):
        self.settings(queue_load_per_core=load)
        (self.fix / "calls").unlink(missing_ok=True)
        code, out = self.run_py("cleanup.py", "--apply")
        return self.calls("orchestration send"), out

    def test_one_message_for_each_run_oldest_first(self):
        self.waiting(*TICKET, "--spec", "spec.txt")
        self.waiting("--repo", "o/alpha", "--ticket", "43")
        (self.root / "spec.txt").write_text("x")
        sent, out = self.apply()
        self.assertEqual(len(sent), 1, out)
        for text in ("--to bot:alpha-bot --type handoff --subject Room now, start o/alpha#42", "Ticket: #42", f"Spec file: {self.root / 'spec.txt'}"):
            self.assertIn(text, (self.fix / "calls").read_text())
        sent, out = self.apply()
        self.assertEqual((len(sent), "start o/alpha#43" in sent[0]), (1, True), out)
        self.assertEqual(self.apply()[0], [], "no new message before queue_resend_hours")
        path = next((self.root / "state" / "queue").glob("*42*.json"))
        path.write_text(json.dumps({**json.loads(path.read_text()), "sent": time.time() - 5 * 3600}))
        self.assertEqual(len(self.apply()[0]), 1, "and one after")

    def test_high_load_and_a_failed_send(self):
        self.waiting("--lock-key", "job")
        self.assertEqual(self.apply(load=HIGH)[0], [])
        self.put("fail.json", ["orchestration send"])
        sent, out = self.apply()
        self.assertIn("FAILED queue message lock:job", out)
        self.assertIsNone(self.notes()[0]["sent"])
        self.put("fail.json", [])
        self.assertIn("Lock key: job", (self.apply(), (self.fix / "calls").read_text())[1])

    def test_a_failed_send_does_not_block_the_next_note(self):
        (self.root / "bot" / "bot.json").write_text('{"name": "gone-bot"}')
        self.waiting(*TICKET)
        (self.root / "bot" / "bot.json").write_text('{"name": "alpha-bot"}')
        self.waiting("--lock-key", "job")
        self.put("fail.json", ["bot:gone-bot"])
        self.assertIn("FAILED queue message o/alpha#42", self.apply()[1])
        sent, out = self.apply()
        self.assertEqual((len(sent), "start lock:job" in sent[0]), (1, True), out)
        self.assertEqual([bool(n["sent"]) for n in self.notes()], [False, True], "the failed note stays due")
        self.assertEqual(len(self.apply()[0]), 1, "and is tried again")

    def test_no_room_at_the_agent_limit(self):
        self.waiting(*TICKET)
        self.settings(live_agents_max=1)
        self.put("ws.json", [{"path": "/x", "hostId": "local", "agents": [{"state": "working"}]}])
        self.assertEqual(self.apply()[0], [])

    def test_a_live_worker_removes_ticket_and_lock_notes_only(self):
        self.waiting(*TICKET)
        self.waiting("--lock-key", "job")
        self.waiting("--repo", "o/alpha", "--ticket", "pr-7", "--spec", "review.txt")
        self.put("ws.json", [{"path": "/x", "name": "w", "linkedIssue": 42, "linkedPR": 7, "lockKey": "job",
                              "agents": [{"state": "working"}]}])
        sent, out = self.apply()
        self.assertEqual([n["key"] for n in self.notes()], ["o/alpha pr-7 review.txt"], out)
        self.assertEqual((len(sent), "start o/alpha pr-7 review.txt" in sent[0]), (1, True), "no message for a dropped note")

    def test_open_pr_and_closed_states(self):
        self.put("prs.json", [{"closingIssuesReferences": [{"number": 42}, {"number": 43}]}])
        self.waiting(*TICKET)
        self.waiting("--repo", "o/alpha", "--ticket", "43", writer="helper")
        self.waiting("--repo", "o/alpha", "--ticket", "pr-7", "--spec", "review.txt")
        self.waiting("--repo", "o/alpha", "--ticket", "42", "--pr", "7", "--spec", "fix.txt")
        self.settings(pr_list_limit=12345)
        self.apply(load=HIGH)
        self.assertTrue(self.calls("--limit 12345 --json closingIssuesReferences"), "the list limit is a setting")
        self.assertEqual([n["key"] for n in self.notes()],
                         ["o/alpha#43", "o/alpha pr-7 review.txt", "o/alpha pr-7 fix.txt"])
        (self.fix / "gh_fails").write_text("")
        self.put("issue.json", {"state": "CLOSED"})
        self.put("pr.json", {"state": "MERGED"})
        self.apply(load=HIGH)
        self.assertEqual(len(self.notes()), 3, "a failed read removes nothing")
        (self.fix / "gh_fails").unlink()
        self.assertEqual((self.apply()[0], self.notes()), ([], []))

    def test_a_failed_cleanup_step_does_not_stop_the_notice(self):
        self.waiting(*TICKET, "--spec", "gone.txt")
        self.put("fail.json", ["terminal list"])
        sent, out = self.apply()
        self.assertEqual(len(sent), 1, out)
        self.assertRegex(out, r"SUMMARY apply .*failed=[1-9]", "a cleanup step did fail")
        self.assertIn("(the file is gone)", (self.fix / "calls").read_text())

    def test_precheck(self):
        (self.root / "state" / "last_apply").write_text(str(time.time()))  # inside min_gap_minutes
        (self.root / "state" / "last_precheck").unlink()
        self.assertEqual(self.run_py("cleanup.py", "--precheck")[0], 1)
        self.assertTrue((self.root / "state" / "last_precheck").exists())
        self.waiting(*TICKET)
        self.settings(queue_load_per_core=NORMAL)
        self.assertEqual(self.run_py("cleanup.py", "--precheck")[0], 0, "a due note and room")
        path = next((self.root / "state" / "queue").glob("*.json"))
        for age, code, why in ((60, 1, "a failed send waits"), (5 * 3600, 0, "and is then tried again")):
            path.write_text(json.dumps({**json.loads(path.read_text()), "failed": time.time() - age}))
            self.assertEqual(self.run_py("cleanup.py", "--precheck")[0], code, why)
        self.settings(queue_load_per_core=HIGH)
        self.assertEqual(self.run_py("cleanup.py", "--precheck")[0], 1, "no room")


class Helper(remote_cases.HostFlags, Base):
    """start_worker.py. No case needs placement: a silent --on computer, or --heavy."""
    def command(self, where, then=""):
        code = f"import sys; open({str(self.root / 'started')!r}, 'a').write({where!r} + ' '); {then}"
        return [sys.executable, "-c", code] + (["--on", "PC2"] if where == "remote" else [])

    def helper(self, *extra, remote="", mac=None):
        (self.root / "started").unlink(missing_ok=True)
        (self.fix / "calls").unlink(missing_ok=True)
        code, out = self.run_py("start_worker.py", *extra, "--remote", *self.command("remote", remote),
                                "--local", *(mac or self.command("mac")))
        started = self.root / "started"
        return code, started.read_text().split() if started.exists() else [], out

    def start_sh(self, *args):
        (self.root / "spec.txt").write_text("fix #42")
        (self.root / "projects.json").write_text(json.dumps({"projects": {"alpha": {"repo": "o/alpha", "orca_repo_id": "rid"}}}))
        self.env["PROJECTS_JSON"] = str(self.root / "projects.json")
        return ["bash", str(START), "--project", "alpha", *args]

    def test_another_command_waits(self):
        code, started, out = self.helper("--ticket", "42", "--repo", "o/alpha")
        self.assertEqual((code, started), (13, []), out)
        self.assertEqual([(n["key"], n["spec"], n["writer"]) for n in self.notes()], [("o/alpha#42", "", "helper")])

    def test_no_key_runs_with_a_warning(self):
        code, started, out = self.helper("--heavy", remote="sys.exit(1)")
        self.assertEqual((code, started, self.notes()), (0, ["remote", "mac"], []), out)
        self.assertIn("WARNING: no key for a wait", out)

    def test_a_good_start_removes_the_note(self):
        for where, extra in (("mac", ()), ("remote", ("--heavy",))):
            self.check(*TICKET)
            (self.fix / "silent").unlink()
            self.settings(queue_load_per_core=NORMAL)
            if where == "remote":
                code, started, out = self.helper("--ticket", "42", "--repo", "o/alpha", *extra)
            else:
                code, started, out = self.helper("--ticket", "42", "--repo", "o/alpha", "--heavy", remote="sys.exit(1)")
            self.assertEqual((code, started[-1], self.notes()), (0, where, []), out)
            self.settings(queue_load_per_core=HIGH)
            (self.fix / "silent").write_text("")

    def test_start_sh_is_checked_one_time(self):
        script = self.root / "start.sh"
        script.write_text('echo "checked=${YW_WAIT_CHECKED:-no} failed=${YW_REMOTE_FAILED:-no}"; exit 13\n')
        code, started, out = self.helper("--ticket", "42", "--repo", "o/alpha", mac=["bash", str(script)])
        self.assertEqual((code, self.notes()), (13, []), out)
        self.assertIn("checked=no failed=1", out)

    def test_silent_first_check_reaches_the_real_start_sh(self):
        mac = self.start_sh("-", str(self.root / "spec.txt"), "42", "42")
        code, started, out = self.helper("--ticket", "42", "--repo", "o/alpha", mac=mac)
        self.assertEqual((code, started), (13, []), out)
        self.assertEqual(len(self.calls("--environment PC2")), 1, "the first check only")
        self.assertEqual([n["writer"] for n in self.notes()], ["start.sh"])

    def test_reviewer_start_after_a_failed_remote_start(self):
        mac = self.start_sh("-", str(self.root / "spec.txt"), "pr-7")
        code, started, out = self.helper("--heavy", remote="sys.exit(1)", mac=mac)
        self.assertEqual((code, started), (13, ["remote"]), out)
        self.assertEqual([(n["pr"], n["spec"]) for n in self.notes()], [("7", str(self.root / "spec.txt"))])
        self.assertEqual(self.calls("--environment PC2"), [])


if __name__ == "__main__":
    unittest.main()
