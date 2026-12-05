#!/usr/bin/env python3
"""Regression tests for #469 memory_hygiene nits."""
from contextlib import redirect_stderr, redirect_stdout
import errno
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from memory_hygiene import run_cli as run_cli_inproc  # noqa: E402
from memory_hygiene_apply import copy_preserve_no_overwrite  # noqa: E402
from memory_hygiene_lib import (  # noqa: E402
    HygieneError,
    is_dated_handover_pointer,
    resolve_bot_name,
    work_state_reasons,
)
from memory_hygiene_testkit import (  # noqa: E402
    make_bot,
    make_stub_orca,
    read_stub_calls,
    run_cli,
    write_dated_file,
)


class MemoryHygieneNitTests(unittest.TestCase):
    """Regression coverage for OSError JSON output, SHA regex, bot.json, and HANDOFF case."""

    def test_json_mode_emits_structured_error_on_oserror(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bots = tmp / "bots"
            stub, log = make_stub_orca(tmp)
            home = make_bot(bots, "alpha-bot")
            write_dated_file(home / "memory" / "handoff-1.md", "note\n", 1700000000)
            archive_dir = home / "memory" / "archive"
            archive_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(str(archive_dir), 0o555)
            try:
                res = run_cli(
                    ["--apply", "--bot", "alpha-bot", "--bots-root", str(bots),
                     "--orca-cmd", str(stub), "--json"],
                    env_extra={"ORCA_STUB_LOG": str(log)},
                )
            finally:
                os.chmod(str(archive_dir), 0o755)
            self.assertEqual(res.returncode, 1)
            self.assertNotIn("Traceback", res.stderr)
            payload = json.loads(res.stdout)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["mode"], "apply")
            self.assertTrue(payload["error"])

        with tempfile.TemporaryDirectory() as d:
            bots = Path(d) / "bots"
            make_bot(bots, "alpha-bot", memory_lines=["- Rule"])
            out, err = io.StringIO(), io.StringIO()
            with mock.patch("memory_hygiene.audit_bot", side_effect=OSError(errno.EIO, "disk io")), \
                 redirect_stdout(out), redirect_stderr(err):
                code = run_cli_inproc(["--bots-root", str(bots), "--json"])
            self.assertEqual(code, 1)
            payload = json.loads(out.getvalue())
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["mode"], "dry-run")
            self.assertIn("disk io", payload["error"])
            self.assertIn("orca-bot memory-hygiene:", err.getvalue())

    def test_copy_preserve_no_overwrite_unlinks_partial_dest_on_failure(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            src = tmp / "src.md"
            dst = tmp / "dst.md"
            src.write_bytes(b"a" * 100)
            real_write = os.write
            calls = []

            def failing_write(fd, data):
                calls.append(len(data))
                if len(calls) == 1:
                    half = bytes(data)[:10]
                    real_write(fd, half)
                    raise OSError(errno.ENOSPC, "No space left on device")
                return real_write(fd, data)

            with mock.patch("memory_hygiene_apply.os.write", side_effect=failing_write):
                with self.assertRaises(OSError):
                    copy_preserve_no_overwrite(src, dst)
            self.assertFalse(os.path.lexists(dst))

            with mock.patch("memory_hygiene_apply.os.utime", side_effect=OSError(errno.EPERM, "utime")):
                with self.assertRaises(OSError):
                    copy_preserve_no_overwrite(src, dst)
            self.assertFalse(os.path.lexists(dst))

            existing = tmp / "existing.md"
            existing.write_text("keep-me\n", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                copy_preserve_no_overwrite(src, existing)
            self.assertEqual(existing.read_text(encoding="utf-8"), "keep-me\n")

    def test_sha_regex_restricts_lookaheads_to_single_token(self):
        self.assertEqual(work_state_reasons("- Ticket 1234567 waiting for abcdefg"), [])
        self.assertEqual(work_state_reasons("- Session decafbad on 2026-12-04"), [])
        self.assertEqual(work_state_reasons("- Words cabbaged and 98765432"), [])
        self.assertEqual(work_state_reasons("- Merged abc1234"), ["git_sha"])
        self.assertEqual(
            work_state_reasons("- Commit deadbeef0123456789abcdef0123456789abcdef"),
            ["git_sha"],
        )
        self.assertEqual(work_state_reasons("- commit: 1234567"), ["git_sha"])

    def test_malformed_bot_json_raises_hygiene_error(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            bots = tmp / "bots"
            stub, log = make_stub_orca(tmp)
            home = make_bot(bots, "alpha-bot", memory_lines=["- 2026-12-01 Handover: memory/handoff-1.md"])
            (home / "bot.json").write_text("{not-json", encoding="utf-8")
            with self.assertRaises(HygieneError):
                resolve_bot_name(home)

            (home / "bot.json").write_text("", encoding="utf-8")
            with self.assertRaises(HygieneError):
                resolve_bot_name(home)

            dry = run_cli(["--bot", "alpha-bot", "--bots-root", str(bots), "--json"])
            self.assertEqual(dry.returncode, 1)
            dry_json = json.loads(dry.stdout)
            self.assertFalse(dry_json["ok"])
            self.assertIn("bot.json", dry_json["error"])

            app = run_cli(
                ["--apply", "--bot", "alpha-bot", "--bots-root", str(bots),
                 "--orca-cmd", str(stub), "--json"],
                env_extra={"ORCA_STUB_LOG": str(log)},
            )
            self.assertEqual(app.returncode, 1)
            self.assertFalse(json.loads(app.stdout)["ok"])
            self.assertEqual(read_stub_calls(log), [])

            (home / "bot.json").write_text("{}", encoding="utf-8")
            self.assertEqual(resolve_bot_name(home), "alpha-bot")

    def test_is_dated_handover_pointer_case_handling(self):
        self.assertFalse(is_dated_handover_pointer("- Handover: memory/HANDOFF.md"))
        self.assertFalse(is_dated_handover_pointer("- Handover: Memory/HANDOFF.md"))
        self.assertFalse(is_dated_handover_pointer("- Handover: MEMORY/HANDOFF.md"))
        self.assertFalse(is_dated_handover_pointer("- Handover: memory/HANDOFF.MD"))
        self.assertTrue(is_dated_handover_pointer("- Old: memory/handoff.md"))
        self.assertTrue(is_dated_handover_pointer("- Old: Memory/handoff.md"))
        self.assertTrue(is_dated_handover_pointer("- Old: Memory/handoff-2026-12-01.md"))
        self.assertTrue(is_dated_handover_pointer("- Old: Memory/HANDOFF-2026-12-01.md"))
        self.assertTrue(
            is_dated_handover_pointer("- Both Memory/HANDOFF.md and memory/handoff-1.md"),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
