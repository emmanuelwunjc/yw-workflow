#!/usr/bin/env python3
"""Wait queue cases of the pool of remote hosts (#1108). start-queue-selftest.py mixes these into its Check
class, so they use its fake orca and run with it."""

TICKET = ("--repo", "o/alpha", "--ticket", "42")
FULL = {"name": "remote-a", "max_live_agents": 1}


class PoolHolds:
    def pool(self, *hosts, **files):
        """remote_hosts, and fix files: silent_<h>, truncated_<h> or busy_<h> (one agent in work)."""
        self.settings(remote_hosts=[{"name": h} if isinstance(h, str) else h for h in hosts])
        for name in files:
            kind, host = name.split("_", 1)
            host = host.replace("_", "-")
            if kind == "busy":
                self.put(f"ws-{host}.json", [{"path": "/x", "agents": [{"state": "working"}]}])
            else:
                (self.fix / f"{kind}-{host}").write_text("")

    def test_all_full_waits(self):
        self.pool(FULL, {**FULL, "name": "remote-b"}, busy_remote_a=1, busy_remote_b=1)
        code, out = self.check(*TICKET)
        self.assertEqual(code, 13, out)
        self.assertIn("and remote-a is full, remote-b is full", out)

    def test_full_and_silent_waits(self):
        self.pool(FULL, "remote-b", busy_remote_a=1, silent_remote_b=1)
        code, out = self.check(*TICKET)
        self.assertEqual(code, 13, out)
        self.assertIn("and remote-a is full, remote-b does not answer", out)

    def test_one_free_host_starts(self):
        self.pool(FULL, "remote-b", busy_remote_a=1)
        self.assertEqual(self.check(*TICKET)[0], 0)
        self.assertEqual(self.notes(), [])

    def test_a_list_that_cannot_be_trusted_keeps_the_hold(self):
        self.pool("remote-a", truncated_remote_a=1)
        code, out = self.check(*TICKET)
        self.assertEqual(code, 13, out)
        self.assertIn("remote-a gives a list that cannot be trusted", out)

    def test_no_enabled_host_warns_and_starts(self):
        self.pool({"name": "remote-a", "enabled": False})
        code, out = self.check(*TICKET)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.strip().splitlines()), 1, out)
        self.assertRegex(out, r"^WARNING: .*remote_hosts.*config\.local\.json")
        self.assertEqual((self.calls("--environment"), self.notes()), ([], []))

    def test_a_failed_remote_start_waits_before_any_probe(self):
        for hosts in (({"name": "remote-a", "enabled": False},), ("remote-a",)):
            with self.subTest(hosts=hosts):
                self.pool(*hosts)
                self.assertEqual(self.check(*TICKET, env={"YW_REMOTE_FAILED": "1"})[0], 13)
                self.assertEqual(self.calls("--environment"), [])
