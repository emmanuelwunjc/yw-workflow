#!/usr/bin/env python3
"""Offline self-test of the storm alarm in space cleanup. Each test calls cleanup.main, as the automation does."""
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SC_DIR = ROOT / "skills" / "space-cleanup"
sys.path[:0] = [str(SC_DIR), str(ROOT / "orca" / "loop")]

import cleanup  # noqa: E402

# config.json wins over these. They let the tests fail with an assertion on code that has no such setting.
FALLBACK = {"storm_load_per_core": 2, "storm_tree_processes": 64, "storm_repeat_minutes": 60}
CORES = 8
LIMIT = 2 * CORES  # the load of the shipped limit: no alarm at this value


def _tree(kids, pid=100, lstart="Mon Jan 1 00:00:00 2024", ppid=1):
    """An agent process with this many child processes, half of them one level deeper."""
    row = {"ppid": ppid, "tty": "ttys001", "age": 60, "lstart": lstart, "comm": "claude", "name": "claude", "command": "claude"}
    procs = {pid: row}
    for i in range(1, kids + 1):
        parent = pid if i <= (kids + 1) // 2 else pid * 1000 + 1
        procs[pid * 1000 + i] = {**row, "ppid": parent, "comm": "sh", "name": "sh", "command": "sh"}
    return procs


class Storm(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name).resolve() / "state"
        self.state.mkdir()
        self.record = self.state / "storms.json"
        self.cfg = {**FALLBACK, **json.loads((SC_DIR / "config.json").read_text(encoding="utf-8")),
                    "state_dir": str(self.state), "bots_dir": str(self.state / "bots")}

    def run_main(self, *args, load=0.0, procs=None, cores=CORES, worktrees=(), automations="[]"):
        """(exit code, STORM lines, stderr). procs "fail" is a ps that fails."""
        table = mock.Mock(side_effect=RuntimeError("ps failed")) if procs == "fail" else mock.Mock(return_value=procs or {})
        self.cwd_of, kill = mock.Mock(return_value="/ws/a"), mock.Mock()
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.multiple(cleanup, config=lambda: self.cfg, memory_pressure=lambda c: False,
                                 snapshot=lambda: {"worktrees": list(worktrees), "terminals": []},
                                 orca=lambda *a, **k: {"automations": json.loads(automations)}), \
             mock.patch.multiple(cleanup.processes, table=table, leases=lambda c: {}, cwd_of=self.cwd_of), \
             mock.patch.multiple(cleanup.start_queue, ready=lambda c: False, notice=lambda c: None), \
             mock.patch.multiple(os, getloadavg=lambda: (load, 0.0, 0.0), cpu_count=lambda: cores, kill=kill), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cleanup.main(list(args))
        kill.assert_not_called()  # an alarm stops no process
        return code, [line for line in out.getvalue().splitlines() if line.startswith("STORM ")], err.getvalue()

    def test_load(self):
        (self.state / "last_apply").write_text(str(time.time()), encoding="utf-8")
        self.assertEqual(self.run_main("--precheck", load=LIMIT + 0.1)[0], 0, "also inside min_gap_minutes")
        self.assertFalse(self.record.exists(), "a precheck records nothing")
        code, lines, _ = self.run_main("--apply", load=LIMIT + 0.1)
        self.assertEqual((code, len(lines)), (4, 1), lines)
        self.assertIn("16.1", lines[0])
        self.assertIn("\tstorm\tload\t", (self.state / "ledger.tsv").read_text(encoding="utf-8"))
        self.assertEqual(self.run_main("--precheck", load=99)[0], 1, "the same alarm again")
        self.assertEqual(self.run_main("--apply", load=99)[:2], (0, []))

    def test_tree(self):
        code, lines, _ = self.run_main("--apply", procs={**_tree(65), **_tree(3, pid=200)})
        self.assertEqual((code, len(lines)), (4, 1), lines)
        for part in ("pid 100 ", " 65 ", "/ws/a"):
            self.assertIn(part, lines[0])
        self.assertEqual(self.cwd_of.call_args_list, [mock.call(100)], "lsof only for a tree above the limit")
        self.assertEqual(self.run_main("--apply", procs=_tree(70))[:2], (0, []), "the same alarm again")
        self.assertEqual(self.run_main("--precheck", procs=_tree(70))[0], 1)
        reused = _tree(65, lstart="Tue Jan 2 00:00:00 2024")
        self.assertEqual(self.run_main("--precheck", procs=reused)[0], 0)
        self.assertEqual(self.run_main("--apply", procs=reused)[0], 4, "another process with the same pid")

    def test_no_ps(self):
        code, _, err = self.run_main("--precheck", load=LIMIT + 1, procs="fail")
        self.assertEqual((code, err.count("\n")), (0, 1), err)
        self.assertIn("ps failed", err)
        self.assertEqual(self.run_main("--precheck", procs="fail")[0], 1)
        quiet = {"path": "/ws/a", "workspaceKind": "folder-workspace", "liveTerminalCount": 1, "lastActivityAt": 1,
                 "agents": [{"state": "done"}]}
        self.assertEqual(self.run_main("--precheck", procs="fail", worktrees=[quiet])[0], 0, "the rest still works")

    def test_nested_agent_counts_in_the_outer_tree(self):
        _, lines, _ = self.run_main("--apply", procs={**_tree(3), **_tree(65, pid=200, ppid=100001)})
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("pid 100 ", lines[0])
        self.assertIn(" 69 ", lines[0])

    def test_no_alarm(self):
        off = {"storm_load_per_core": 0, "storm_tree_processes": 0}
        for name, cfg, case in (("at both limits", {}, {"load": LIMIT, "procs": _tree(64)}),
                                ("turned off", off, {"load": 999, "procs": _tree(65)}),
                                ("cores not known", {}, {"load": 999, "cores": None})):
            with self.subTest(name), mock.patch.dict(self.cfg, cfg):
                self.assertEqual(self.run_main("--precheck", **case)[0], 1)
                self.assertEqual(self.run_main("--apply", **case)[:2], (0, []))
                self.assertFalse(self.record.exists())

    def test_repeats_after_the_wait(self):
        for minutes, code in ((59, 0), (61, 4)):
            self.record.write_text(json.dumps({"load": time.time() - minutes * 60}), encoding="utf-8")
            self.assertEqual(self.run_main("--apply", load=99)[0], code, minutes)

    def test_bad_record_is_no_record(self):
        for raw in (b"{broken", b"[]", b"null", b"\xff\xfe", b'{"load": "x"}', b'{"load": null}', b'{"load": 1' + b"0" * 400 + b"}"):
            with self.subTest(raw[:12]):
                self.record.write_bytes(raw)
                self.assertEqual(self.run_main("--precheck", load=99)[0], 0)
                self.assertEqual(self.run_main("--apply", load=99)[0], 4)
                self.assertEqual(list(json.loads(self.record.read_text(encoding="utf-8"))), ["load"])

    def test_failed_write_keeps_the_old_record(self):
        self.record.write_text("{}", encoding="utf-8")
        with mock.patch.object(os, "replace", side_effect=OSError("disk full")):
            code, lines, _ = self.run_main("--apply", load=99)
        self.assertEqual((code, len([line for line in lines if " 99" in line])), (1, 1), lines)
        self.assertEqual(self.record.read_text(encoding="utf-8"), "{}")

    def test_failed_action_wins(self):
        code, lines, _ = self.run_main("--apply", load=99, automations="null")
        self.assertEqual((code, len(lines)), (1, 1), lines)

    def test_dry_run(self):
        for _ in range(2):
            code, lines, _ = self.run_main(load=99, procs=_tree(65))
            self.assertEqual((code, len(lines)), (0, 2), lines)
        self.assertFalse(self.record.exists())
        self.run_main("--apply", load=99)
        self.assertEqual(len(self.run_main(load=99)[1]), 1, "a dry run also shows an alarm that is recorded")


if __name__ == "__main__":
    unittest.main()
