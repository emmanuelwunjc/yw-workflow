#!/usr/bin/env python3
"""Self-test of priority ordering in skills/space-cleanup/start_queue.py."""
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "space-cleanup"
sys.path.insert(0, str(SKILL))
import start_queue  # noqa: E402


class PriorityOrder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.state = self.root / "state"
        self.state.mkdir()
        self.cfg = {
            **json.loads((SKILL / "config.json").read_text(encoding="utf-8")),
            "state_dir": str(self.state),
            "queue_load_per_core": 4,
            "queue_resend_hours": 4,
            "live_agents_max": 0,
            "queue_priority_labels": ["P0", "P1"],
        }
        self.issue_labels = {}
        self.pr_refs = {}
        self.fail_issues = set()
        self.empty_issues = set()
        self.gh_calls = []
        self.sent = []

    def add_note(self, repo="o/alpha", ticket="", pr="", lock_key="", spec="", age_seconds=100, failed=None, writer="helper"):
        key, fields = start_queue.identify(repo=repo, ticket=ticket, pr=pr, spec=spec, lock_key=lock_key)
        note = {
            **fields,
            "bot": "alpha-bot",
            "writer": writer,
            "reason": "busy",
            "created": time.time() - age_seconds,
            "sent": None,
        }
        if failed is not None:
            note["failed"] = failed
        start_queue.save(self.cfg, note)
        return key

    def fake_run(self, cmd, *args, **kwargs):
        if cmd[0] == "gh":
            self.gh_calls.append(cmd)
            if cmd[1:3] == ["pr", "list"]:
                return subprocess.CompletedProcess(cmd, 0, "[]", "")
            if cmd[1:3] == ["pr", "view"]:
                pr = cmd[3]
                if "--json" in cmd and cmd[cmd.index("--json") + 1] == "closingIssuesReferences":
                    refs = [{"number": n} for n in self.pr_refs.get(pr, [])]
                    return subprocess.CompletedProcess(cmd, 0, json.dumps({"closingIssuesReferences": refs}), "")
                return subprocess.CompletedProcess(cmd, 0, json.dumps({"state": "OPEN"}), "")
            if cmd[1:3] == ["issue", "view"]:
                ticket = cmd[3]
                if "--json" in cmd and cmd[cmd.index("--json") + 1] == "labels":
                    if ticket in self.fail_issues:
                        raise subprocess.CalledProcessError(1, cmd, stderr="gh failed")
                    if ticket in self.empty_issues:
                        return subprocess.CompletedProcess(cmd, 0, "", "")
                    labels = [{"name": name} for name in self.issue_labels.get(ticket, [])]
                    return subprocess.CompletedProcess(cmd, 0, json.dumps({"labels": labels}), "")
                return subprocess.CompletedProcess(cmd, 0, json.dumps({"state": "OPEN"}), "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def fake_orca(self, *args, **kwargs):
        if args[:2] == ("orchestration", "send"):
            self.sent.append(args[args.index("--subject") + 1])
        return {}

    def run_notice(self, load_avg=0.0):
        self.gh_calls.clear()
        self.sent.clear()
        buf = io.StringIO()
        with patch.object(os, "getloadavg", create=True, return_value=(load_avg, load_avg, load_avg)), \
             patch.object(subprocess, "run", side_effect=self.fake_run), \
             patch.object(start_queue, "orca", side_effect=self.fake_orca), \
             redirect_stdout(buf), redirect_stderr(buf):
            start_queue.notice(self.cfg)
        return self.sent[:], buf.getvalue()

    def label_reads(self):
        return [c for c in self.gh_calls if "--json" in c and c[c.index("--json") + 1] in ("labels", "closingIssuesReferences")]

    def test_newer_p1_beats_older_p2(self):
        self.issue_labels = {"10": ["P2"], "11": ["P1"]}
        self.add_note(ticket="10", age_seconds=200)
        self.add_note(ticket="11", age_seconds=100)
        sent, out = self.run_notice()
        self.assertEqual(sent, ["Room now, start o/alpha#11"], out)

    def test_p0_before_p1_and_same_rank_by_age(self):
        self.issue_labels = {"10": ["P1"], "11": ["P0"], "12": ["P0"]}
        self.add_note(ticket="10", age_seconds=300)
        self.add_note(ticket="11", age_seconds=200)
        self.add_note(ticket="12", age_seconds=100)
        self.assertEqual(self.run_notice()[0], ["Room now, start o/alpha#11"])
        self.assertEqual(self.run_notice()[0], ["Room now, start o/alpha#12"])
        self.assertEqual(self.run_notice()[0], ["Room now, start o/alpha#10"])

    def test_pr_note_uses_best_closed_issue_label_even_with_ticket(self):
        self.issue_labels = {"10": ["P1"], "20": ["P2"], "21": ["P0"]}
        self.pr_refs = {"7": [20, 21]}
        self.add_note(ticket="10", age_seconds=200)
        self.add_note(ticket="10", pr="7", spec="fix.txt", age_seconds=100)
        sent, out = self.run_notice()
        self.assertEqual(sent, ["Room now, start o/alpha pr-7 fix.txt"], out)

    def test_lock_key_and_failed_read_go_behind_p0_and_p1(self):
        self.issue_labels = {"12": ["P1"]}
        self.empty_issues = {"10"}
        self.fail_issues = {"11"}
        self.add_note(lock_key="job", age_seconds=400)
        self.add_note(ticket="10", age_seconds=300)
        self.add_note(ticket="11", age_seconds=200)
        self.add_note(ticket="12", age_seconds=100)
        sent, out = self.run_notice()
        self.assertEqual(sent, ["Room now, start o/alpha#12"], out)
        self.assertIn("o/alpha#10", out)
        self.assertIn("o/alpha#11", out)
        self.assertFalse(any("lock:job" in " ".join(c) for c in self.gh_calls))
        self.assertEqual(self.run_notice()[0], ["Room now, start lock:job"])
        self.assertEqual(self.run_notice()[0], ["Room now, start o/alpha#10"])
        self.assertEqual(self.run_notice()[0], ["Room now, start o/alpha#11"])

    def test_failed_send_stays_behind_even_with_p0(self):
        self.issue_labels = {"10": ["P0"], "11": ["P2"]}
        self.add_note(ticket="10", age_seconds=200, failed=time.time() - 60)
        self.add_note(ticket="11", age_seconds=100)
        sent, out = self.run_notice()
        self.assertEqual(sent, ["Room now, start o/alpha#11"], out)

    def test_empty_or_missing_priority_labels_keeps_age_order_and_reads_no_label(self):
        self.issue_labels = {"10": ["P2"], "11": ["P0"]}
        for cfg_value in ([], None):
            for p in self.state.glob("queue/*.json"):
                p.unlink()
            if cfg_value is None:
                self.cfg.pop("queue_priority_labels", None)
            else:
                self.cfg["queue_priority_labels"] = cfg_value
            self.add_note(ticket="10", age_seconds=200)
            self.add_note(ticket="11", age_seconds=100)
            sent, out = self.run_notice()
            self.assertEqual(sent, ["Room now, start o/alpha#10"], out)
            self.assertEqual(self.label_reads(), [])

    def test_one_due_note_reads_no_label(self):
        self.issue_labels = {"10": ["P0"]}
        self.add_note(ticket="10", age_seconds=100)
        sent, out = self.run_notice()
        self.assertEqual(sent, ["Room now, start o/alpha#10"], out)
        self.assertEqual(self.label_reads(), [])

    def test_no_free_room_reads_no_label(self):
        self.issue_labels = {"10": ["P1"], "11": ["P0"]}
        self.add_note(ticket="10", age_seconds=200)
        self.add_note(ticket="11", age_seconds=100)
        sent, out = self.run_notice(load_avg=100.0)
        self.assertEqual(sent, [], out)
        self.assertEqual(self.label_reads(), [])

    def test_pr_note_reads_a_closed_ticket_in_that_ticket_repo(self):
        self.issue_labels = {"10": ["P1"], "20": ["P0"]}
        self.pr_refs = {"7": [20]}
        self.add_note(ticket="10", age_seconds=200)
        self.add_note(pr="7", spec="fix.txt", age_seconds=100)
        run = self.fake_run

        def with_repo(cmd, *args, **kwargs):
            out = run(cmd, *args, **kwargs)
            if "closingIssuesReferences" in cmd and cmd[1:3] == ["pr", "view"]:
                refs = [{"number": 20, "repository": {"name": "beta", "owner": {"login": "o"}}}]
                out.stdout = json.dumps({"closingIssuesReferences": refs})
            return out

        self.fake_run = with_repo
        sent, out = self.run_notice()
        self.assertEqual(sent, ["Room now, start o/alpha pr-7 fix.txt"], out)
        self.assertTrue(any(c[1:4] == ["issue", "view", "20"] and "o/beta" in c for c in self.gh_calls), out)

    def test_load_that_goes_high_during_label_reads_sends_nothing(self):
        self.issue_labels = {"10": ["P1"], "11": ["P0"]}
        self.add_note(ticket="10", age_seconds=200)
        self.add_note(ticket="11", age_seconds=100)
        run = self.fake_run

        def load_goes_high(cmd, *args, **kwargs):
            if "labels" in cmd:
                os.getloadavg.return_value = (100.0, 100.0, 100.0)
            return run(cmd, *args, **kwargs)

        self.fake_run = load_goes_high
        sent, out = self.run_notice()
        self.assertEqual(sent, [], out)
        self.assertTrue(self.label_reads())

    def test_shipped_config_ranks_p0_then_p1(self):
        shipped = json.loads((SKILL / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(shipped["queue_priority_labels"], ["P0", "P1"])


if __name__ == "__main__":
    unittest.main()
