#!/usr/bin/env python3
"""Self-test for skills/orca-bot/memory_diff_gate.py. Offline, temp dirs only.

Run: ./hooks/tests/memory-diff-gate-selftest.py
"""
import contextlib
import datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2] / "skills" / "orca-bot"
sys.path.insert(0, str(SKILL_DIR))
import memory_diff_gate as gate  # noqa: E402
from memory_hygiene_lib import HygieneError  # noqa: E402

NOW = datetime.datetime(2026, 1, 2, 3, 4, 5)
STAMP = "MEMORY-20260102-030405"

UNPROTECTED = [
    "",
    "# Rules",
    "Rule: a line with no bullet",
    "HARD line with no bullet",
    "- 2026-01-01 the build moved to a new runner",
    "- [FACT] the service listens on one port",
    "- [TEMP:2026-01-01] pause deploys",
    "- [STAGED->tools#12] retry the flaky step",
    "- Home Chat handover: memory/handoff-2026-12-01-101010.md",
    "- Handover: memory/handoff.md",
    "- Current Home Chat handover: memory/HANDOFF.md",
    "- Current Home Chat handover: memory/HANDOFF.md · from: home-chat",
]
PROTECTED = [
    "- Rule: never force push",
    "- Rule (git): never force push",
    "- 2026-01-01 Rule: never force push",
    "- 2026-01-01 Rule (owner, chat): ask first",
    "- 2026-01-01 HARD: ask before spending",
    "- [TEMP:2026-01-01] HARD freeze on deploys",
    "- Owner wants replies in short sentences",
    "  * Owner wants a star bullet kept",
    "- [TEMP:soon] a malformed tag stays protected",
    "- Read the HARDWARE notes",
]


def link_or_skip(case, target, link):
    try:
        os.symlink(str(target), str(link), target_is_directory=Path(target).is_dir())
    except (OSError, NotImplementedError) as exc:
        case.skipTest("symlinks unavailable: %s" % exc)


class GateCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "bot"
        self.home.mkdir()
        self.memory = self.home / "MEMORY.md"
        self.ledger = self.home / "memory" / "archive" / "hygiene-ledger.jsonl"

    def write_memory(self, *lines):
        self.memory.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


class ProtectedRuleTable(unittest.TestCase):
    def test_table(self):
        for line in UNPROTECTED:
            self.assertFalse(gate.is_protected_rule(line), line)
        for line in PROTECTED:
            self.assertTrue(gate.is_protected_rule(line), line)


class Removals(GateCase):
    LINES = [
        "- Rule: never force push",
        "- 2026-01-01  Rule:  never   force push · from: home-chat",
        "- 2026-01-01 the runner changed",
        "- Rule: force push is blocked by a hook",
    ]

    def refused(self, facts, **receipts):
        with self.assertRaises(HygieneError):
            gate.validate_removals(self.LINES, facts, **receipts)

    def test_matching_and_fail_closed(self):
        result = gate.validate_removals(self.LINES, ["the runner changed"])
        self.assertEqual(result["entries"], [
            {"fact": "the runner changed", "matched": 1, "protected": False}])
        ok = gate.validate_removals(self.LINES, ["Rule: never force push"], owner_approved="7")
        self.assertEqual(ok["entries"], [
            {"fact": "Rule: never force push", "matched": 2, "protected": True}])
        self.refused(["Rule: never force push"])
        self.refused(["an owner rule that is not in the file"])
        self.refused(["- Rule: absent rule"])
        self.refused(["   "])
        absent = gate.validate_removals(self.LINES, ["- 2026-01-01 absent note"])
        self.assertFalse(absent["entries"][0]["protected"])
        # one raw form protected is enough, even when a second is not
        self.refused(["- 2026-01-01 the runner changed", "Rule: never force push"])

    def test_graduated_to(self):
        fact = ["Rule: never force push"]
        for ref in ("owner/repo#1", "https://github.com/owner/repo/pull/12"):
            gate.validate_removals(self.LINES, fact, graduated_to=ref)
        (self.root / "guard.py").write_text("x\n", encoding="utf-8")
        gate.validate_removals(self.LINES, fact, graduated_to="guard.py",
                               repo_root=str(self.root))
        gate.validate_removals(self.LINES, fact, graduated_to=str(self.root / "guard.py"))
        for ref in ("owner/repo#0", "owner/repo#1\n", "https://github.com/owner/repo/issues/1",
                    "http://github.com/owner/repo/pull/1", "", "  ", "bot", "missing.py"):
            self.refused(fact, graduated_to=ref, repo_root=str(self.root))

    def test_graduated_to_symlink_refused(self):
        (self.root / "real.py").write_text("x\n", encoding="utf-8")
        link_or_skip(self, self.root / "real.py", self.root / "link.py")
        self.refused(["Rule: never force push"], graduated_to=str(self.root / "link.py"))

    def test_superseded_by(self):
        fact = ["Rule: never force push"]
        for live in ("- Rule: force push is blocked by a hook",
                     "Rule: force push is blocked by a hook"):
            gate.validate_removals(self.LINES, fact, superseded_by=live)
        for dead in ("", "  ", "- Rule: not in the file", "- Rule: never force push",
                     self.LINES[1]):
            self.refused(fact, superseded_by=dead)
        self.refused(fact + ["Rule: force push is blocked by a hook"],
                     superseded_by="- Rule: force push is blocked by a hook")

    def test_owner_approved(self):
        fact = ["Rule: never force push"]
        for item in ("1", "42", "item:7"):
            gate.validate_removals(self.LINES, fact, owner_approved=item)
        for bad in ("", " ", "none", "yes", "TODO", "0", "007", "item:", "item:0", "7\n", "#7"):
            self.refused(fact, owner_approved=bad)
        # a bad receipt refuses even a batch with nothing protected in it
        self.refused(["the runner changed"], owner_approved="yes")
        self.refused(fact, owner_approved="7", graduated_to="owner/repo#1")


class Snapshots(GateCase):
    def test_absent_memory_is_a_no_op(self):
        self.assertIsNone(gate.snapshot_memory(self.home, now=NOW))
        self.assertFalse((self.home / "memory").exists())

    def test_same_second_collisions_keep_every_copy(self):
        made = []
        for text in ("one", "two", "three"):
            self.memory.write_bytes(("- %s\r\n" % text).encode("utf-8"))
            made.append(gate.snapshot_memory(self.home, now=NOW))
        self.assertEqual([p.name for p in made],
                         [STAMP + ".md", STAMP + "-1.md", STAMP + "-2.md"])
        self.assertEqual([p.read_bytes() for p in made],
                         [b"- one\r\n", b"- two\r\n", b"- three\r\n"])

    def test_symlink_escapes_refused(self):
        outside = self.root / "outside"
        outside.mkdir()
        self.write_memory("- [FACT] x")
        (self.home / "memory").mkdir()
        link_or_skip(self, outside, self.home / "memory" / "archive")
        with self.assertRaises(HygieneError):
            gate.snapshot_memory(self.home, now=NOW)
        with self.assertRaises(HygieneError):
            gate.append_ledger(self.home, [{"action": "forget"}])
        self.assertEqual(list(outside.iterdir()), [])

    def test_symlinked_ledger_refused(self):
        outside = self.root / "outside.jsonl"
        outside.write_text("", encoding="utf-8")
        self.ledger.parent.mkdir(parents=True)
        link_or_skip(self, outside, self.ledger)
        with self.assertRaises(HygieneError):
            gate.append_ledger(self.home, [{"action": "forget"}])
        self.assertEqual(outside.read_bytes(), b"")

    def test_ledger_that_is_a_directory_refused(self):
        self.ledger.mkdir(parents=True)
        with self.assertRaises(HygieneError):
            gate.append_ledger(self.home, [{"action": "forget"}])


class Cli(GateCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = gate.main(["--bot-home", str(self.home)] + list(args))
        return code, out.getvalue(), err.getvalue()

    def test_record_writes_snapshot_and_appends_ledger(self):
        (self.home / "bot.json").write_text('{"name": "Demo"}', encoding="utf-8")
        self.write_memory("- 2026-01-01 old note", "- Rule: keep me")
        before = self.memory.read_bytes()

        code, _, err = self.run_cli("--record", "--fact", "Rule: keep me")
        self.assertEqual(code, 1)
        self.assertIn("Rule: keep me", err)
        self.assertFalse((self.home / "memory").exists(), "a refusal writes nothing")

        self.assertEqual(self.run_cli("--record", "--fact", "old note")[0], 0)
        code, out, _ = self.run_cli("--record", "--fact", "Rule: keep me",
                                    "--owner-approved", "item:3")
        self.assertEqual(code, 0)
        rows = [json.loads(x) for x in self.ledger.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(r["bot"], r["action"], r["fact"], r["protected"], r["receipt_type"],
                           r["receipt_value"]) for r in rows],
                         [("Demo", "forget", "old note", False, None, None),
                          ("Demo", "forget", "Rule: keep me", True, "owner_approved", "item:3")])
        self.assertTrue(all(r["timestamp"] and Path(r["snapshot"]).is_file() for r in rows))
        self.assertEqual(json.loads(out)["snapshot"], rows[1]["snapshot"])
        self.assertEqual(self.memory.read_bytes(), before, "the gate never edits MEMORY.md")

    def test_check_is_read_only(self):
        self.write_memory("- 2026-01-01 old note")
        self.assertEqual(self.run_cli("--check", "--fact", "old note")[0], 0)
        self.assertEqual(self.run_cli("--check")[0], 1)
        self.assertFalse((self.home / "memory").exists())

    def test_script_smoke(self):
        self.write_memory("- Rule: keep me")
        script = str(SKILL_DIR / "memory_diff_gate.py")
        base = [sys.executable, script, "--bot-home", str(self.home)]
        refused = subprocess.run(base + ["--check", "--fact", "Rule: keep me"],
                                 capture_output=True, text=True)
        self.assertEqual(refused.returncode, 1, refused.stderr)
        self.assertIn("refusing", refused.stderr)
        snap = subprocess.run(base + ["--snapshot"], capture_output=True, text=True)
        self.assertEqual(snap.returncode, 0, snap.stderr)
        self.assertTrue(Path(json.loads(snap.stdout)["snapshot"]).is_file())


if __name__ == "__main__":
    unittest.main()
