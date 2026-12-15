#!/usr/bin/env python3
"""Tests for skills/orca-bot/memory_hygiene.py.

Run:
  python3 skills/orca-bot/test_memory_hygiene.py
  /usr/bin/python3 skills/orca-bot/test_memory_hygiene.py
"""
from argparse import Namespace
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

from memory_hygiene import resolve_targets  # noqa: E402
from memory_hygiene_lib import HygieneError, normalize_fact  # noqa: E402
from memory_hygiene_testkit import (  # noqa: E402
    FAIL_FORGET_PAYLOADS,
    OK_FORGET_PAYLOADS,
    empty_flag_cases,
    make_bot,
    make_stub_orca,
    prepare_symlink_case,
    read_stub_calls,
    run_apply_with_payload,
    run_cli,
    run_cli_inproc,
    setup_dry_run_bots,
    snapshot,
    write_dated_file,
)
from test_memory_hygiene_checks import MemoryHygieneChecksTests  # noqa: E402, F401
from test_memory_hygiene_nits import MemoryHygieneNitTests  # noqa: E402, F401


class MemoryHygieneTests(unittest.TestCase):
    def test_cli_flag_validation(self):
        with tempfile.TemporaryDirectory() as d:
            bots = Path(d) / "bots"
            make_bot(bots, "alpha-bot")
            bad_cases = [
                ["--apply", "--bots-root", str(bots)],
                ["--apply", "--bot-home", str(bots / "alpha-bot")],
                ["--dry-run", "--apply", "--bot", "alpha-bot", "--bots-root", str(bots)],
                ["--bot", "alpha-bot", "--all-bots", "--bots-root", str(bots)],
                ["--bot-home", str(bots / "alpha-bot"), "--all-bots"],
            ]
            for argv in bad_cases:
                res = run_cli_inproc(argv)
                self.assertNotEqual(res.returncode, 0, argv)

    def test_inproc_helper_restores_process_state(self):
        with tempfile.TemporaryDirectory() as d:
            before = (dict(os.environ), os.getcwd(), subprocess.run)
            res = run_cli_inproc(
                ["--no-such-flag"], env_extra={"ORCA_STUB_LOG": d}, cwd=d,
                forget_runner=lambda cmd, **kwargs: None,
            )
            self.assertEqual(res.returncode, 2)
            self.assertIn("--no-such-flag", res.stderr)
            self.assertEqual((dict(os.environ), os.getcwd(), subprocess.run), before)

    def test_dry_run_thresholds_pointers_and_json_no_mutation(self):
        with tempfile.TemporaryDirectory() as d:
            bots = Path(d) / "bots"
            setup_dry_run_bots(bots)

            before = snapshot(bots)
            res = run_cli(["--bots-root", str(bots), "--json"])
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(snapshot(bots), before)

            data = json.loads(res.stdout)
            self.assertTrue(data["ok"])
            self.assertEqual(data["mode"], "dry-run")
            by_dir = {b["dir_name"]: b for b in data["bots"]}
            self.assertEqual(by_dir["ok-bot"]["threshold_status"], "ok")
            self.assertEqual(by_dir["warn-bot"]["threshold_status"], "warn")
            self.assertEqual(by_dir["urgent-bot"]["threshold_status"], "urgent")
            self.assertFalse(by_dir["urgent-bot"]["at_or_over_cliff"])

            cb = by_dir["cliff-bot"]
            self.assertEqual(cb["bot_name"], "Cliff Display")
            self.assertEqual(cb["line_count"], 200)
            self.assertEqual(cb["threshold_status"], "urgent")
            self.assertTrue(cb["at_or_over_cliff"])
            self.assertEqual(
                [p["fact"] for p in cb["dated_handover_pointers"]],
                [
                    "Home Chat handover: memory/handoff-2026-12-01-101010.md",
                    "Handover: memory/handoff.md",
                ],
            )
            self.assertEqual([f["name"] for f in cb["unarchived_handoff_files"]], ["handoff-2026-12-01.md"])
            self.assertEqual(
                [c["fact"] for c in cb["work_state_candidates"]],
                [
                    "Merged PR #42 at abc1234 via worker-12",
                    "Dispatched task_feeb1234 in ctx_6b372488",
                ],
            )

    def test_normalize_fact(self):
        raw = "  -   2026-12-04   Home   Chat handover: memory/handoff-1.md   · from: home-chat  "
        self.assertEqual(normalize_fact(raw), "Home Chat handover: memory/handoff-1.md")
        self.assertEqual(normalize_fact("Plain   fact · from: tidy-up"), "Plain fact")

    def test_apply_uses_resolved_name_forget_fact_and_never_edits_memory_md(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bots = tmp / "bots"
            stub, log = make_stub_orca(tmp)
            lines = [
                "- Current Home Chat handover: memory/HANDOFF.md",
                "- 2026-12-01  Home Chat handover:  memory/handoff-2026-12-01.md · from: home-chat",
                "- 2026-12-02 Stale rule about PR #99 · from: tidy-up",
                "- 2026-12-03 Work-state PR #100 commit abc1234",
            ]
            home = make_bot(bots, "alpha_dir", bot_name="Alpha Display", memory_lines=lines)
            mem_bytes = (home / "MEMORY.md").read_bytes()

            res = run_cli(
                [
                    "--apply", "--bot", "Alpha Display",
                    "--bots-root", str(bots),
                    "--forget-fact", "- 2026-12-02  Stale rule about PR #99 · from: tidy-up",
                    "--json",
                ],
                env_extra={"ORCA_CLI_COMMAND": str(stub), "ORCA_STUB_LOG": str(log)},
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual((home / "MEMORY.md").read_bytes(), mem_bytes)
            calls = read_stub_calls(log)
            self.assertEqual(
                calls,
                [
                    ["bot", "memory", "forget", "--bot", "Alpha Display",
                     "--fact", "Home Chat handover: memory/handoff-2026-12-01.md", "--json"],
                    ["bot", "memory", "forget", "--bot", "Alpha Display",
                     "--fact", "Stale rule about PR #99", "--json"],
                ],
            )

            # Matching by folder name still passes bot.json display name to orca.
            log.unlink()
            res2 = run_cli(
                ["--apply", "--bot", "alpha_dir", "--bots-root", str(bots), "--orca-cmd", str(stub)],
                env_extra={"ORCA_STUB_LOG": str(log)},
            )
            self.assertEqual(res2.returncode, 0, res2.stderr)
            self.assertEqual(read_stub_calls(log)[0][4], "Alpha Display")

    def test_failed_forget_stops_immediately(self):
        for mode in ("exit", "bad_json", "not_ok", "nested_fail"):
            with tempfile.TemporaryDirectory() as d:
                tmp = Path(d)
                bots = tmp / "bots"
                stub, log = make_stub_orca(tmp)
                home = make_bot(
                    bots, "alpha-bot",
                    memory_lines=[
                        "- 2026-12-01 Handover: memory/handoff-1.md",
                        "- 2026-12-02 Handover: memory/handoff-2.md",
                    ],
                )
                old_file = home / "memory" / "handoff-1.md"
                write_dated_file(old_file, "# old\n", 1700000000)

                res = run_cli(
                    ["--apply", "--bot", "alpha-bot", "--bots-root", str(bots),
                     "--orca-cmd", str(stub), "--json"],
                    env_extra={"ORCA_STUB_LOG": str(log), "ORCA_STUB_MODE": mode},
                )
                self.assertNotEqual(res.returncode, 0, mode)
                out = json.loads(res.stdout)
                self.assertFalse(out["ok"])
                self.assertEqual(len(read_stub_calls(log)), 1)
                self.assertTrue(old_file.exists())

    def test_empty_and_whitespace_flags_fail_and_mutate_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bots = tmp / "bots"
            stub, log = make_stub_orca(tmp)
            home = make_bot(bots, "alpha", memory_lines=["- 2026-12-01 Handover: memory/handoff-1.md"])
            write_dated_file(home / "memory" / "handoff-1.md", "# old\n", 1700000000)
            before = snapshot(bots)
            for argv in empty_flag_cases(bots, stub):
                res = run_cli_inproc(argv, cwd=str(bots))
                self.assertNotEqual(res.returncode, 0, argv)
                self.assertFalse(json.loads(res.stdout)["ok"], argv)
                self.assertEqual(snapshot(bots), before, argv)
                self.assertEqual(read_stub_calls(log), [], argv)
            for ns in (
                Namespace(bot="", bot_home=None, bots_root=str(bots), all_bots=False),
                Namespace(bot="alpha", bot_home="", bots_root=str(bots), all_bots=False),
                Namespace(bot=None, bot_home=None, bots_root="", all_bots=False),
            ):
                with self.assertRaises(HygieneError):
                    resolve_targets(ns)

    def test_forget_payload_validation_rejects_zero_match_and_keeps_valid_shapes(self):
        # The first payload of each table also runs through real subprocesses.
        fail_cases = [(FAIL_FORGET_PAYLOADS[0], True)] + [(p, False) for p in FAIL_FORGET_PAYLOADS]
        ok_cases = [(OK_FORGET_PAYLOADS[0], True)] + [(p, False) for p in OK_FORGET_PAYLOADS]
        for payload, real in fail_cases:
            res, out, calls, handoff_exists = run_apply_with_payload(payload, real)
            self.assertNotEqual(res.returncode, 0, payload)
            self.assertFalse(out["ok"], payload)
            self.assertEqual(len(calls), 1, payload)
            self.assertTrue(handoff_exists, payload)
        for payload, real in ok_cases:
            res, out, calls, handoff_exists = run_apply_with_payload(payload, real)
            self.assertEqual(res.returncode, 0, (payload, res.stderr))
            self.assertTrue(out["ok"], payload)
            self.assertEqual(len(calls), 2, payload)
            self.assertFalse(handoff_exists, payload)

    def test_symlink_rejection_across_all_targets(self):
        for label in ("bot_home", "memory_dir", "archive_dir", "memory_md", "handoff_md", "unarchived_file"):
            with tempfile.TemporaryDirectory() as d:
                tmp = Path(d)
                bots = tmp / "bots"
                bots.mkdir()
                outside = tmp / "outside"
                outside.mkdir()
                stub, log = make_stub_orca(tmp)
                prepare_symlink_case(label, bots, outside)

                dry = run_cli_inproc(["--bot", "bad-bot", "--bots-root", str(bots), "--json"])
                self.assertNotEqual(dry.returncode, 0, label)
                self.assertIn("symlink", dry.stderr.lower(), label)

                app = run_cli_inproc(
                    ["--apply", "--bot", "bad-bot", "--bots-root", str(bots),
                     "--orca-cmd", str(stub), "--json"],
                    env_extra={"ORCA_STUB_LOG": str(log)},
                )
                self.assertNotEqual(app.returncode, 0, label)
                self.assertEqual(read_stub_calls(log), [], label)

    def test_collision_safe_archiving_and_promote_latest(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bots = tmp / "bots"
            stub, log = make_stub_orca(tmp)
            home = make_bot(bots, "alpha-bot")
            old1 = home / "memory" / "handoff-2026-12-01.md"
            old2 = home / "memory" / "handoff-2026-12-02.md"
            existing_arch = home / "memory" / "archive" / "handoff-2026-12-01.md"
            write_dated_file(old1, "older\n", 1700000100)
            write_dated_file(old2, "newest\n", 1700000200)
            write_dated_file(existing_arch, "keep-archive\n", 1700000050)

            res = run_cli_inproc(
                ["--apply", "--bot", "alpha-bot", "--bots-root", str(bots),
                 "--orca-cmd", str(stub), "--promote-latest", "--json"],
                env_extra={"ORCA_STUB_LOG": str(log)},
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            promoted = home / "memory" / "HANDOFF.md"
            self.assertTrue(promoted.is_file())
            self.assertEqual(promoted.read_text(encoding="utf-8"), "newest\n")
            self.assertEqual(int(os.stat(promoted).st_mtime), 1700000200)

            self.assertFalse(old1.exists())
            self.assertFalse(old2.exists())
            self.assertEqual(existing_arch.read_text(encoding="utf-8"), "keep-archive\n")
            collided = home / "memory" / "archive" / "handoff-2026-12-01-1.md"
            moved_newest = home / "memory" / "archive" / "handoff-2026-12-02.md"
            self.assertEqual(collided.read_text(encoding="utf-8"), "older\n")
            self.assertEqual(int(os.stat(collided).st_mtime), 1700000100)
            self.assertEqual(moved_newest.read_text(encoding="utf-8"), "newest\n")
            self.assertEqual(int(os.stat(moved_newest).st_mtime), 1700000200)

            # Second run with existing memory/HANDOFF.md never overwrites it.
            write_dated_file(home / "memory" / "handoff-2026-12-03.md", "later\n", 1700000300)
            res2 = run_cli_inproc(
                ["--apply", "--bot", "alpha-bot", "--bots-root", str(bots),
                 "--orca-cmd", str(stub), "--promote-latest", "--json"],
                env_extra={"ORCA_STUB_LOG": str(log)},
            )
            self.assertEqual(res2.returncode, 0, res2.stderr)
            self.assertEqual(promoted.read_text(encoding="utf-8"), "newest\n")
            self.assertTrue((home / "memory" / "archive" / "handoff-2026-12-03.md").is_file())

    def test_bot_home_all_bots_and_text_output(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bots = tmp / "bots"
            stub, log = make_stub_orca(tmp)
            a = make_bot(bots, "alpha-bot", memory_lines=["- 2026-12-01 Handover: memory/handoff-a.md"])
            make_bot(bots, "beta-bot", memory_lines=["- 2026-12-02 Handover: memory/handoff-b.md"])
            dry_text = run_cli_inproc(["--bot-home", str(a)])
            self.assertEqual(dry_text.returncode, 0, dry_text.stderr)
            self.assertIn("Mode: dry-run", dry_text.stdout)
            self.assertIn("Handover: memory/handoff-a.md", dry_text.stdout)
            bad = run_cli_inproc(["--apply", "--bot-home", str(a), "--bot", "wrong-bot", "--orca-cmd", str(stub)])
            self.assertNotEqual(bad.returncode, 0)
            all_res = run_cli_inproc(
                ["--apply", "--all-bots", "--bots-root", str(bots), "--orca-cmd", str(stub)],
                env_extra={"ORCA_STUB_LOG": str(log)},
            )
            self.assertEqual(all_res.returncode, 0, all_res.stderr)
            self.assertIn("Summary: 2 bot(s)", all_res.stdout)
            self.assertEqual([c[4] for c in read_stub_calls(log)], ["alpha-bot", "beta-bot"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
