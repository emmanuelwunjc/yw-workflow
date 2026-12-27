#!/usr/bin/env python3
"""Self-test of the pool of remote hosts (#1108): skills/space-cleanup/host_pool.py, start_worker.py and the
repeatable --require-env of orca/loop/live_clash.py. Fake orca (host_pool_testkit.py). Offline. The wait queue
cases are in start_queue_pool_cases.py, which start-queue-selftest.py runs.
Test: python3 hooks/tests/host-pool-selftest.py"""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from host_pool_testkit import ROOT, SKILL, Base, agents, command, late_worker

sys.path.insert(0, str(SKILL))
import host_pool  # noqa: E402

SPECULATIVE = ("weight", "health_cmd", "capabilities", "host_selection_strategy")


def names(hosts):
    return [h.name for h in hosts]


class Config(unittest.TestCase):
    def test_config_json_ships_an_empty_pool(self):
        text = (SKILL / "config.json").read_text()
        self.assertEqual(json.loads(text)["remote_hosts"], [])
        for field in SPECULATIVE:
            self.assertNotIn(field, text)

    def test_enabled_hosts_skips_disabled_and_reads_each_field(self):
        cfg = {"remote_hosts": [{"name": "remote-a", "enabled": False},
                                {"name": "remote-b", "priority": 5, "max_live_agents": 2, "start_timeout_seconds": 1.5}]}
        (host,) = host_pool.enabled_hosts(cfg)
        self.assertEqual((host.name, host.priority, host.max_live_agents, host.start_timeout_seconds),
                         ("remote-b", 5, 2, 1.5))

    def test_queue_remote_environment_only_when_the_pool_is_empty(self):
        cfg = {"remote_hosts": [], "queue_remote_environment": "remote-c"}
        self.assertEqual(names(host_pool.enabled_hosts(cfg)), ["remote-c"])
        cfg["remote_hosts"] = [{"name": "remote-a", "enabled": False}]
        self.assertEqual(host_pool.enabled_hosts(cfg), [])
        self.assertEqual(host_pool.enabled_hosts({}), [])

    def test_bad_entries_raise(self):
        for bad in ("remote-a", [{}], [{"name": "-a"}], [{"name": "a b"}], [{"name": "a", "priority": "1"}],
                    [{"name": "a", "enabled": 1}], [{"name": "a", "max_live_agents": -1}],
                    [{"name": "a", "max_live_agents": True}], [{"name": "a", "start_timeout_seconds": 0}],
                    [{"name": "a"}, {"name": "A"}]):
            with self.subTest(remote_hosts=bad), self.assertRaises(ValueError):
                host_pool.enabled_hosts({"remote_hosts": bad})

    def test_all_configured_hosts_keeps_disabled_queue_and_cli_hosts(self):
        cfg = {"remote_hosts": [{"name": "remote-a", "enabled": False}], "queue_remote_environment": "remote-b"}
        self.assertEqual(host_pool.all_configured_hosts(cfg, ["REMOTE-A", "remote-c"]),
                         ["remote-a", "remote-b", "remote-c"])

    def test_rank_by_priority_then_agents_then_name(self):
        probed = [(host_pool.Host("remote-c"), "ok", 0), (host_pool.Host("remote-b"), "ok", 1),
                  (host_pool.Host("remote-a"), "ok", 1), (host_pool.Host("remote-d", priority=1), "ok", 9),
                  (host_pool.Host("remote-e", priority=0), "full", 0)]
        self.assertEqual(names(host_pool.rank_candidates(probed)), ["remote-d", "remote-c", "remote-a", "remote-b"])


class Probe(Base):
    def probe(self, **entry):
        with mock.patch.dict(os.environ, {"PATH": self.env["PATH"], "FIX": str(self.fix)}):
            return host_pool.probe_host(host_pool.Host("remote-a", **entry), 30)

    def test_counts_live_agents_of_that_host(self):
        other = {"path": "/w/x", "hostId": "runtime:other", "agents": [{"state": "working"}]}
        child = {"path": "/w/c", "hostId": "remote-a", "agents": [{"state": "done", "children": [{"state": "working"}]}]}
        self.fix_file("ws-remote-a.json", [*agents(1), *agents(2, "done"), other, child])
        self.assertEqual(self.probe()[:2], ("ok", 2))
        self.assertEqual(self.probe(max_live_agents=2)[:2], ("full", 2))
        self.assertEqual(self.probe(max_live_agents=3)[:2], ("ok", 2))

    def test_silent_is_unreachable_and_a_bad_list_raises(self):
        self.fix_file("silent-remote-a")
        self.assertEqual(self.probe()[0], "unreachable")
        (self.fix / "silent-remote-a").unlink()
        self.fix_file("truncated-remote-a")
        with self.assertRaises(host_pool.VerificationError):
            self.probe()


class RequireEnv(Base):
    def clash(self, *required):
        flags = [a for name in required for a in ("--require-env", name)]
        return subprocess.run([sys.executable, str(ROOT / "orca" / "loop" / "live_clash.py"), "--ticket", "42", "--envs",
                               "local,remote-a,remote-b,remote-c", "--allow-unreachable-remote", *flags],
                              env=self.env, capture_output=True, text=True, timeout=60)

    def test_one_line_for_each_silent_required_host(self):
        for host in ("remote-a", "remote-b", "remote-c"):
            self.fix_file(f"silent-{host}")
        out = self.clash("remote-a", "REMOTE-B")
        self.assertEqual(out.returncode, 14, out.stderr)
        self.assertEqual([l for l in out.stderr.splitlines() if l.startswith("UNSEEN_ENV:")],
                         ["UNSEEN_ENV: remote-a", "UNSEEN_ENV: remote-b"])
        self.assertEqual(out.stderr.count("WARNING:"), 3)

    def test_a_clash_and_a_bad_list_come_before_unseen(self):
        self.fix_file("silent-remote-a")
        self.fix_file("truncated-remote-c")
        self.assertEqual(self.clash("remote-a").returncode, 11)
        self.fix_file("ws-remote-b.json", late_worker())
        self.assertEqual(self.clash("remote-a").returncode, 10)


class Precedence(Base):
    def test_single_remote_never_expands(self):
        self.pool("remote-a", "remote-b")
        self.fix_file("exit-remote-a", "1")
        code, started, out = self.single("remote-a")
        self.assertEqual((code, started), (0, ["remote-a", "mac"]), out)
        self.assertEqual(self.yw_remote_failed(), "1")

    def test_single_remote_reads_the_start_timeout_of_its_entry(self):
        self.pool({"name": "remote-a", "start_timeout_seconds": 0.5, "enabled": False, "max_live_agents": 1})
        self.fix_file("ws-remote-a.json", agents(3))
        self.assertEqual(self.single("remote-a")[1], ["remote-a"], "no probe: the #1107 behavior")
        self.fix_file("sleep-remote-a")
        code, started, out = self.single("remote-a")
        self.assertEqual((code, started), (0, ["remote-a", "mac"]), out)
        self.assertIn("timed out", out)

    def test_repeated_remote_ranks_the_named_hosts_only(self):
        self.pool("remote-a", "remote-b", {"name": "remote-c", "priority": 1})
        self.fix_file("ws-remote-a.json", agents(2))
        code, started, out = self.repeated("remote-a", "remote-b")
        self.assertEqual((code, started), (0, ["remote-b"]), out)
        self.fix_file("exit-remote-a", "1")
        self.fix_file("exit-remote-b", "1")
        code, started, out = self.repeated("remote-a", "remote-b")
        self.assertEqual((code, started), (0, ["remote-b", "remote-a", "mac"]), out)
        self.assertEqual(self.yw_remote_failed(), "1")

    def test_repeated_remote_uses_a_disabled_host_that_it_names(self):
        self.pool({"name": "remote-a", "enabled": False, "priority": 1}, "remote-b")
        code, started, out = self.repeated("remote-a", "remote-b")
        self.assertEqual((code, started), (0, ["remote-a"]), out)
        self.assertIn("remote-a has enabled: false", out)

    def test_template_ranks_the_enabled_hosts(self):
        self.pool("remote-b", {"name": "remote-a", "priority": 200}, {"name": "remote-c", "enabled": False, "priority": 1})
        for extra in (("--on", "{host}", "{host}"), ("--tag={host}", "{host}"), ()):
            with self.subTest(extra=extra):
                code, started, out = self.template(extra=extra)
                self.assertEqual((code, started), (0, ["remote-b"]), out)

    def test_template_substitutes_in_any_argument_or_appends_on(self):
        self.assertEqual(host_pool.expand_template(["run", "--tag={host}", "x"], "remote-a"), ["run", "--tag=remote-a", "x"])
        self.assertEqual(host_pool.expand_template(["run"], "remote-a"), ["run", "--on", "remote-a"])

    def test_template_falls_back_to_the_queue_host(self):
        self.pool(queue_remote_environment="remote-c")
        code, started, out = self.template()
        self.assertEqual((code, started), (0, ["remote-c"]), out)

    def test_template_with_no_enabled_host_goes_local(self):
        for hosts in ((), ({"name": "remote-a", "enabled": False},)):
            with self.subTest(hosts=hosts):
                self.pool(*hosts)
                code, started, out = self.template()
                self.assertEqual((code, started), (0, ["mac"]), out)
                warnings = [l for l in out.splitlines() if l.startswith("WARNING:") and "no remote start" in l]
                self.assertEqual(len(warnings), 1, out)
                self.assertRegex(warnings[0], r"remote_hosts.*config\.local\.json")
                self.assertEqual(self.yw_remote_failed(), "unset")

    def test_usage_errors_start_nothing(self):
        self.pool("remote-a")
        local = ["--local", *command("mac")]
        cases = {"both": ["--remote", *command("remote-a"), "--remote-template", "x", *local],
                 "both, template first": ["--remote-template", "x", "--remote", *command("remote-a"), *local],
                 "neither": local,
                 "two templates": ["--remote-template", "x", "--remote-template", "y", *local],
                 "empty template": ["--remote-template", *local],
                 "duplicate hosts": ["--remote", *command("remote-a"), "--remote", *command("REMOTE-A"), *local],
                 "repeated without --on": ["--remote", *command("remote-a"), "--remote", "true", *local],
                 "--on with no name": ["--remote", "true", "--on", *local]}
        for label, args in cases.items():
            with self.subTest(label):
                code, started, out = self.run_worker(*args)
                self.assertEqual((code, started), (2, []), out)

    def test_a_bad_pool_entry_starts_nothing(self):
        self.pool({"name": "remote-a", "priority": "first"})
        code, started, out = self.single("remote-a")
        self.assertEqual((code, started), (2, []), out)
        self.assertIn("priority", out)

    def test_each_command_is_checked_before_the_first_start(self):
        bad = ["orca", "orchestration", "worker-start", "--on", "remote-b", "--agent", "nobody", "--spec", "x"]
        code, started, out = self.run_worker("--heavy", "--remote", *command("remote-a"), "--remote", *bad,
                                             "--local", *command("mac"))
        self.assertEqual((code, started, self.calls("worktree ps")), (2, [], []), out)
        self.assertIn("model rule", out)
        self.pool("remote-a", "remote-b")
        code, started, out = self.run_worker("--heavy", "--remote-template", "orca", "orchestration", "worker-start",
                                             "--agent", "nobody", "--spec", "x", "--local", *command("mac"))
        self.assertEqual((code, started), (2, []), out)
        self.assertIn("model rule", out)


class Clash(Base):
    def test_a_live_worker_on_a_disabled_or_full_host_stops_each_form(self):
        self.pool("remote-a", {"name": "remote-c", "enabled": False, "max_live_agents": 1})
        self.fix_file("ws-remote-c.json", late_worker())
        for run in (lambda: self.single("remote-a", "--ticket", "42"), lambda: self.template("--ticket", "42"),
                    lambda: self.repeated("remote-a", "remote-b", flags=("--ticket", "42"))):
            code, started, out = run()
            self.assertEqual((code, started), (10, []), out)

    def test_a_host_that_missed_the_check_gets_no_start_when_it_answers_later(self):
        self.pool("remote-a", "remote-b")
        for run in (lambda: self.template("--ticket", "42"),
                    lambda: self.repeated("remote-a", "remote-b", flags=("--ticket", "42"))):
            self.fix_file("silent-once-remote-a")
            code, started, out = run()
            self.assertEqual((code, started), (0, ["remote-b"]), out)
            self.assertRegex(self.ledger(), r"\tstart\tremote-a\tskipped\t")

    def test_a_single_silent_host_is_skipped_for_the_local_computer(self):
        self.fix_file("silent-once-remote-a")
        code, started, out = self.single("remote-a", "--ticket", "42")
        self.assertEqual((code, started), (0, ["mac"]), out)
        self.assertEqual(self.yw_remote_failed(), "1")


class Failover(Base):
    def setUp(self):
        super().setUp()
        self.pool("remote-a", "remote-b", "remote-c")

    def test_the_next_ranked_host_gets_the_start(self):
        self.fix_file("exit-remote-a", "1")
        code, started, out = self.template()
        self.assertEqual((code, started), (0, ["remote-a", "remote-b"]), out)
        self.assertRegex(self.ledger(), r"\tstart\tremote-a\tfailed\t")

    def test_full_and_silent_hosts_go_local_as_failed(self):
        self.pool({"name": "remote-a", "max_live_agents": 1}, "remote-b")
        self.fix_file("ws-remote-a.json", agents(1))
        self.fix_file("silent-remote-b")
        code, started, out = self.template()
        self.assertEqual((code, started), (0, ["mac"]), out)
        self.assertEqual(self.yw_remote_failed(), "1")

    def test_a_skipped_host_is_not_a_failed_host(self):
        for exit_code in ("15", "16"):
            with self.subTest(exit_code=exit_code):
                for host in ("remote-a", "remote-b", "remote-c"):
                    self.fix_file(f"exit-{host}", exit_code if host == "remote-a" else "1")
                code, started, out = self.template()
                self.assertEqual((code, started), (0, ["remote-a", "remote-b", "remote-c", "mac"]), out)
                self.assertEqual(self.yw_remote_failed(), "unset")
                self.assertRegex(self.ledger(), r"\tstart\tremote-a\tskipped\t")

    def test_a_writing_antigravity_command_is_skipped_on_each_host(self):
        code, started, out = self.template(extra=("--agent", "antigravity", "--on", "{host}", "{host}"))
        self.assertEqual((code, started), (0, ["mac"]), out)
        self.assertEqual(out.count("no-GitHub-login"), 3, out)
        self.assertEqual(self.yw_remote_failed(), "unset")

    def test_a_late_worker_stops_the_failover(self):
        self.fix_file("exit-remote-a", "1")
        self.fix_file("late-remote-a", late_worker())
        code, started, out = self.template("--ticket", "42")
        self.assertEqual((code, started), (10, ["remote-a"]), out)

    def test_a_remote_clash_exit_stops_the_failover(self):
        for exit_code in (10, 11):
            self.fix_file("exit-remote-a", str(exit_code))
            code, started, out = self.template()
            self.assertEqual((code, started), (exit_code, ["remote-a"]), out)

    def test_a_late_check_that_reads_a_bad_list_tries_no_other_host(self):
        self.fix_file("exit-remote-a", "1")
        self.fix_file("then-truncated-remote-a", "remote-a")
        code, started, out = self.template("--ticket", "42")
        self.assertEqual((code, started), (0, ["remote-a", "mac"]), out)
        self.assertIn("late worker check was not possible", out)
        self.assertEqual(self.yw_remote_failed(), "unset", "remote-b and remote-c were not tried")

    def test_a_late_check_with_a_silent_failed_host_goes_on(self):
        self.fix_file("exit-remote-a", "1")
        self.fix_file("then-silent-remote-a", "remote-a")
        code, started, out = self.template("--ticket", "42")
        self.assertEqual((code, started), (0, ["remote-a", "remote-b"]), out)
        self.assertIn("late worker check was not possible", out)

    def test_a_host_that_misses_the_late_check_is_not_tried(self):
        self.fix_file("exit-remote-a", "1")
        self.fix_file("then-silent-remote-a", "remote-b")
        code, started, out = self.template("--ticket", "42")
        self.assertEqual((code, started), (0, ["remote-a", "remote-c"]), out)
        self.assertNotIn("check was not possible", out)

    def test_each_host_has_its_own_start_timeout(self):
        self.pool({"name": "remote-a", "start_timeout_seconds": 0.5}, "remote-b")
        self.fix_file("sleep-remote-a")
        code, started, out = self.template()
        self.assertEqual((code, started), (0, ["remote-a", "remote-b"]), out)

    def test_a_probe_that_reads_a_bad_list_starts_nothing(self):
        self.fix_file("truncated-remote-b")
        code, started, out = self.template()
        self.assertEqual((code, started), (11, []), out)


if __name__ == "__main__":
    unittest.main()
