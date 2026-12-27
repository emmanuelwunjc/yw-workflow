#!/usr/bin/env python3
"""Cases about the remote host names (#1107). start-queue-selftest.py mixes these into its Check and Helper
classes, so they use its fake orca and run with it."""


class EmptyHost:
    """queue_remote_environment is empty, as config.json ships it."""
    def test_empty_remote_host_warns_and_starts(self):
        for limit in (1e-9, 1e9):  # the load is above the first limit and below the second
            self.settings(queue_load_per_core=limit, queue_remote_environment="")
            code, out = self.check("--repo", "o/alpha", "--ticket", "42")
            self.assertEqual(code, 0, out)
            self.assertEqual(len(out.strip().splitlines()), 1, out)
            self.assertRegex(out, r"^WARNING: queue_remote_environment is empty.*config\.local\.json")
        self.assertEqual((self.calls("--environment"), self.notes()), ([], []))

    def test_empty_remote_host_after_a_failed_start_waits(self):
        self.settings(queue_remote_environment="")
        code, out = self.check("--repo", "o/alpha", "--ticket", "42", env={"YW_REMOTE_FAILED": "1"})
        self.assertEqual(code, 13, out)
        self.assertIn("and the remote host does not answer", out)
        self.assertNotIn("WARNING", out)


class HostFlags:
    """The flags of start_worker.py, and the host name in its lines."""
    def two_starts(self, local_flag):
        remote = self.command("remote", "sys.exit(1)")[:-1] + ["remote-b"]
        code, out = self.run_py("start_worker.py", "--heavy", "--remote", *remote, local_flag, *self.command("mac"))
        self.assertEqual((code, (self.root / "started").read_text().split()), (0, ["remote", "mac"]), out)
        return out

    def test_the_lines_name_the_host_of_on(self):
        out = self.two_starts("--local")
        self.assertIn("remote-b start failed", out)
        self.assertIn("Check remote-b for a late worker", out)
        self.assertIn("\tstart\tremote-b\tfailed\t", (self.root / "state" / "ledger.tsv").read_text())

    def test_mac_is_an_alias_of_local(self):
        self.two_starts("--mac")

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
        self.assertEqual(self.calls("--environment PC2"), ["orca diagnostics memory --environment PC2 --json"],
                         "the load and memory before the start, and nothing after it")
