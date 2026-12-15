#!/usr/bin/env python3
"""Tests for memory_hygiene_checks.py, --precheck and the --apply removal gate.

All in-process, no subprocess. test_memory_hygiene.py imports this class, so CI
runs it. Run alone: python3 skills/orca-bot/test_memory_hygiene_checks.py
"""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import memory_hygiene_checks as checks  # noqa: E402
from memory_hygiene_lib import audit_bot  # noqa: E402
from memory_hygiene_testkit import (  # noqa: E402
    make_bot,
    run_cli_inproc,
    snapshot,
    write_dated_file,
)

TODAY = datetime.date(2026, 6, 15)
HEALTHY = [
    "# Memory",
    "- Current Home Chat handover: memory/HANDOFF.md",
    "- Rule: archive memory/handoff-*.md to memory/archive/",
    "- Rule (deploys): write notes in memory/<topic>.md",
    "- HARD: never force-push",
    "- [TEMP:2999-01-01] the runner is slow",
    "- 2026-06-01 the owner likes short reports",
    "- the build takes two minutes · from: tidy-up",
    "- Rule: tag lessons `[STAGED->repo#N]` or `[STAGED->tools#1]`",
]
POINTER = "- 2026-12-01 Handover: memory/handoff-1.md"


def lines_of(items):
    return [item["line"] for item in items]


class MemoryHygieneChecksTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.bots = self.tmp / "bots"
        self.calls = []

    def bot(self, name, lines=None):
        return make_bot(self.bots, name, memory_lines=lines)

    def cli(self, *args, fail_on=None):
        def fake_orca(cmd, **_kwargs):
            fact = cmd[cmd.index("--fact") + 1]
            self.calls.append(fact)
            ok = not (fail_on and fail_on in fact)
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"ok": ok}), "")

        return run_cli_inproc(
            list(args) + ["--bots-root", str(self.bots)], forget_runner=fake_orca)

    def ledger(self, home):
        path = home / "memory" / "archive" / "hygiene-ledger.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def snapshots(self, home):
        return list((home / "memory" / "archive").glob("MEMORY-*.md"))

    def link(self, target, path):
        try:
            path.symlink_to(target)
        except OSError as exc:
            self.skipTest("symlinks unavailable: %s" % exc)

    def test_byte_caps_count_the_bytes_on_disk(self):
        home = self.bot("alpha")
        for size, status in ((16000, "ok"), (16001, "warn"),
                             (23999, "warn"), (24000, "hard")):
            # Two-byte characters and CRLF: characters and lines would miscount.
            data = "é\r\n".encode("utf-8")
            (home / "MEMORY.md").write_bytes(data + b"x" * (size - len(data)))
            audit = audit_bot(home)
            self.assertEqual((audit["bytes"], audit["byte_status"]), (size, status))
            self.assertEqual(audit["threshold_status"], "ok")

    def test_near_duplicates_at_the_threshold(self):
        # 18 shared words of 25 is exactly 0.72; 17 of 24 is below it.
        words = ["w%d" % i for i in range(25)]
        pair = "- %s\n- %s\n" % (" ".join(words[:18]), " ".join(words))
        self.assertEqual(checks.near_duplicates(pair)[0]["similarity"], 0.72)
        below = "- %s\n- %s\n" % (" ".join(words[:17]), " ".join(words[:24]))
        self.assertEqual(checks.near_duplicates(below), [])
        noisy = ("- 2026-01-01 Restart the worker, then check logs.\n"
                 "- restart worker then check the LOGS · from: chat\n")
        self.assertEqual(checks.near_duplicates(noisy)[0]["lines"], [1, 2])
        opposite = "- always push tags\n- never push tags\n"
        self.assertEqual(checks.near_duplicates(opposite), [])

    def test_temp_and_staged_tags(self):
        text = "\n".join([
            "- [TEMP:2026-06-14] old",
            "- [TEMP:2026-06-15] today",
            "- [TEMP:2026-06-16] later",
            "- [STAGED->owner/repo#12] wording",
        ])
        result = checks.run_checks(text, self.bot("alpha"), today=TODAY)
        self.assertEqual(lines_of(result["expired_temp"]), [1])
        self.assertEqual(lines_of(result["staged_candidates"]), [4])
        self.assertEqual(result["provenance_flags"], [])

    def test_provenance_table(self):
        home = self.bot("alpha", HEALTHY)
        write_dated_file(home / "memory" / "HANDOFF.md", "# now\n", 1700000000)
        audit = audit_bot(home, today=TODAY)
        self.assertEqual(checks.findings(audit), [])
        bad = "- [FACT] no source\n* the sky is blue\n  - nested note\nprose\n"
        self.assertEqual(lines_of(checks.provenance_flags(bad)), [1, 2, 3])

    def test_links_missing_placeholder_and_traversal(self):
        home = self.bot("alpha")
        write_dated_file(home / "memory" / "topic.md", "x\n", 1700000000)
        write_dated_file(home / "secret.md", "x\n", 1700000000)
        (home / "memory" / "folder.md").mkdir()
        text = "\n".join([
            "- see `memory/topic.md`, memory/topic.md. and (memory/topic.md)",
            "- memory/handoff-*.md memory/<topic>.md memory/{a}.md memory/a?.md",
            "- see memory/gone.md and memory/topic.md.bak",
            "- see memory/../secret.md",
            "- see memory/folder.md",
            "- see other/memory/gone.md",
        ])
        found = checks.broken_links(text, home)
        self.assertEqual(
            [(b["line"], b["reason"]) for b in found],
            [(3, "missing"), (4, "traversal"), (5, "not_a_file")])

    def test_links_reject_symlinks(self):
        home = self.bot("alpha")
        outside = self.tmp / "outside"
        write_dated_file(outside / "a.md", "x\n", 1700000000)
        self.link(outside / "a.md", home / "memory" / "file.md")
        self.link(outside, home / "memory" / "dir")
        found = checks.broken_links("- memory/file.md memory/dir/a.md", home)
        self.assertEqual([b["reason"] for b in found], ["symlink", "symlink"])

    def test_precheck_healthy_is_silent(self):
        home = self.bot("alpha", HEALTHY)
        write_dated_file(home / "memory" / "HANDOFF.md", "# now\n", 1700000000)
        before = snapshot(self.bots)
        res = self.cli("--precheck", "--all-bots")
        self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "", ""))
        res = self.cli("--precheck", "--json")
        report = json.loads(res.stdout)
        self.assertEqual((res.returncode, report["mode"]), (0, "precheck"))
        self.assertFalse(report["has_findings"])
        self.assertEqual(snapshot(self.bots), before)

    def test_precheck_findings_exit_one(self):
        self.bot("alpha", ["- 2026-06-01 merged PR #7"])
        self.bot("beta", ["- 2026-06-01 fine"])
        res = self.cli("--precheck")
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertEqual(res.stdout, "alpha: work_state_candidates=L1\n")
        res = self.cli("--precheck", "--json")
        self.assertEqual(res.returncode, 1)
        self.assertTrue(json.loads(res.stdout)["has_findings"])

    def test_precheck_errors_exit_two_and_other_modes_exit_one(self):
        self.bot("alpha", ["- 2026-06-01 fine"])
        for flags in (["--dry-run"], ["--apply", "--all-bots"],
                      ["--forget-fact", "x"], ["--promote-latest"],
                      ["--graduated-to", "o/r#1"], ["--superseded-by", "x"],
                      ["--owner-approved", "1"], ["--repo-root", "."]):
            res = self.cli("--precheck", *flags)
            self.assertEqual(res.returncode, 2, flags)
        self.assertEqual(self.cli("--prec", "--apply", "--all-bots").returncode, 2)
        missing = str(self.tmp / "nope")
        res = self.cli("--precheck", "--bot-home", missing, "--json")
        self.assertEqual(res.returncode, 2)
        self.assertFalse(json.loads(res.stdout)["ok"])
        self.assertEqual(self.cli("--dry-run", "--bot-home", missing).returncode, 1)
        self.assertEqual(self.calls, [])

    def test_blank_receipts_are_refused(self):
        home = self.bot("alpha", [POINTER])
        before = snapshot(home)
        for flag in ("--graduated-to", "--superseded-by",
                     "--owner-approved", "--repo-root"):
            for value in ("", "  "):
                res = self.cli("--apply", "--all-bots", flag, value)
                self.assertEqual(res.returncode, 1, (flag, value))
                self.assertIn("cannot be empty", res.stderr)
        self.assertEqual((snapshot(home), self.calls), (before, []))

    def test_gate_checks_every_bot_before_changing_any(self):
        self.bot("alpha", [POINTER])
        beta = self.bot("beta", ["- Rule: keep memory/handoff-2.md"])
        write_dated_file(beta / "memory" / "handoff-2.md", "x\n", 1700000000)
        before = snapshot(self.bots)
        res = self.cli("--apply", "--all-bots")
        self.assertEqual(res.returncode, 1)
        self.assertIn("protected", res.stderr)
        self.assertEqual((snapshot(self.bots), self.calls), (before, []))

        res = self.cli("--apply", "--all-bots", "--owner-approved", "7")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.calls), 2)
        record = self.ledger(beta)[0]
        self.assertEqual(
            (record["bot"], record["receipt_type"], record["receipt_value"],
             record["protected"]),
            ("beta", "owner_approved", "7", True))
        self.assertEqual([Path(record["snapshot"])], self.snapshots(beta))

    def test_no_removals_means_no_snapshot_or_ledger(self):
        home = self.bot("alpha", ["- 2026-06-01 fine"])
        write_dated_file(home / "memory" / "handoff-1.md", "x\n", 1700000000)
        res = self.cli("--apply", "--all-bots")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((home / "memory" / "archive" / "handoff-1.md").is_file())
        self.assertEqual((self.snapshots(home), self.ledger(home)), ([], []))

    def test_ledger_keeps_forgets_that_ran_before_a_failure(self):
        home = self.bot("alpha", [POINTER, POINTER.replace("-1", "-2"),
                                  POINTER.replace("-1", "-3")])
        res = self.cli("--apply", "--bot", "alpha", fail_on="handoff-2")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual([e["fact"] for e in self.ledger(home)],
                         ["Handover: memory/handoff-1.md"])
        self.assertEqual(len(self.snapshots(home)), 1)

    def test_bad_ledger_stops_before_any_forget(self):
        home = self.bot("alpha", [POINTER])
        os.makedirs(str(home / "memory" / "archive" / "hygiene-ledger.jsonl"))
        res = self.cli("--apply", "--bot", "alpha")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
