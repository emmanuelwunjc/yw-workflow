"""Live-terminal pre-start clash and non-fallback tests for start_worker.py."""
import json
import shutil
import sys
from pathlib import Path

START = Path(__file__).resolve().parents[2] / "orca" / "loop" / "start.sh"


def run_live_clash_suite(case):
    """Verify keyless pass-through, ticket/lock-key clash exits, and non-fallback on 10/11."""
    # 1. Keyless pass-through skips live_clash even when a live worker on #42 exists.
    def add_live_no_clash():
        rows = json.loads((case.fix / "ws.json").read_text())
        rows.append(case.ws(case.root / "ws-42", live=0, state="working", linkedIssue={"number": 42}))
        case.put("ws.json", rows)

    code, started, out = case.start(setup=add_live_no_clash)
    case.assertEqual((code, started), (0, ["mac"]), out)
    case.assertEqual(len(case.calls("worktree ps")), 2, "placement and the agent limit, no live_clash ps")

    # 2. --ticket clash blocks before placement with exit 10 and zero fallback.
    def add_ticket_clash():
        rows = json.loads((case.fix / "ws.json").read_text())
        rows.append(case.ws(case.root / "ws-42", repo="o/alpha", state="working", linkedIssue={"number": 42}))
        case.put("ws.json", rows)

    code, started, out = case.start(extra=["--ticket", "42", "--repo", "o/alpha"], setup=add_ticket_clash)
    case.assertEqual((code, started), (10, []), out)
    case.assertIn("LIVE_CLASH:", out)
    case.assertEqual(case.ledger(), "")

    # 3. --lock-key clash on remote-a blocks with exit 10.
    def add_remote_lock():
        case.put("ws-remote-a.json", [case.ws(
            case.root / "ops", hostId="remote-a", state="running",
            agents=[{"state": "running", "address": "term_ops", "prompt": "Run [lock:sync-job]"}],
        )])

    code, started, out = case.start(extra=["--lock-key", "sync-job"], setup=add_remote_lock, terminals=40)
    case.assertEqual((code, started), (10, []), out)
    case.assertIn("--environment remote-a", "\n".join(case.calls("worktree ps")))

    # 4. Verification failure (truncated=True) exits 11 without fallback.
    code, started, out = case.start(extra=["--ticket", "42"], setup=lambda: case.put("truncated.json", True))
    case.assertEqual((code, started), (11, []), out)
    case.assertEqual(case.ledger(), "")
    (case.fix / "truncated.json").unlink(missing_ok=True)
    (case.fix / "ws-remote-a.json").unlink(missing_ok=True)

    # 5. Clean --ticket proceeds normally with placement.
    code, started, out = case.start(extra=["--ticket", "42", "--repo", "o/alpha"])
    case.assertEqual((code, started), (0, ["mac"]), out)

    # 6. A ticket with no Loop 1 PASS (with --repo) blocks before placement, and a PASS start is not blocked.
    code, started, out = case.start(extra=["--ticket", "42", "--repo", "o/alpha"], setup=lambda: case.put("verdict.json", [[]]))
    case.assertEqual((code, started), (2, []), out)
    case.assertIn("Loop 1", out)
    (case.fix / "verdict.json").unlink()

    # 7. Child exit 10 or 11 propagates immediately without falling back to --local.
    for rc in (10, 11):
        code, started, out = case.start(case.command("remote", f"sys.exit({rc})"), terminals=40)
        case.assertEqual((code, started), (rc, ["remote"]), out)
        case.assertEqual(case.ledger(), "")

    run_late_worker_cases(case)
    run_antigravity_cases(case)
    run_silent_computer_cases(case)


def run_late_worker_cases(case):
    """A failed remote start is checked for a late worker before the Mac starts."""
    def late(rows=(), put=None):
        """A remote command that leaves `put` (else live `rows` in the remote-a list) and exits 1."""
        name, value = put or ("ws-remote-a.json", list(rows))
        return case.command("remote", f"open({str(case.fix / name)!r}, 'w').write({json.dumps(value)!r}); sys.exit(1)")

    def run(remote, extra=()):
        for name in ("ws-remote-a.json", "truncated.json"):
            (case.fix / name).unlink(missing_ok=True)
        shutil.rmtree(case.root / "state", ignore_errors=True)
        return case.start(remote, extra=extra, terminals=40)

    def worker(folder, **extra):
        return case.ws(case.root / folder, hostId="remote-a", state="working", **extra)

    ticket = ["--ticket", "42", "--repo", "o/alpha"]
    by_ticket = worker("ws-late", repo="o/alpha", linkedIssue={"number": 42})
    for label, extra, rows, name in (("ticket", ticket, [by_ticket], []),
                                     ("--name x", [], [worker("loop-late")], ["--name", "loop-late"]),
                                     ("--name=x", [], [worker("loop-late")], ["--name=loop-late"])):
        with case.subTest(late_worker_by=label):
            code, started, out = run(late(rows) + name, extra)
            case.assertEqual((code, started), (10, ["remote"]), out)
            case.assertIn("LIVE_CLASH:", out)
            case.assertIn("not started on this machine", case.ledger())

    with case.subTest("no late worker"):
        code, started, out = run(late(), ticket)
        case.assertEqual((code, started), (0, ["remote", "mac"]), out)
        case.assertEqual(sum("--environment remote-a" in c for c in case.calls("worktree ps")), 2, "a second check")
        case.assertNotIn("check was not possible", out)

    with case.subTest("remote-a list cannot be trusted"):
        code, started, out = run(late(put=("truncated.json", True)), ticket)
        case.assertEqual((code, started), (0, ["remote", "mac"]), out)
        case.assertIn("late worker check was not possible", out)

    with case.subTest("nothing to check"):
        code, started, out = run(late())
        case.assertEqual((code, started), (0, ["remote", "mac"]), out)
        case.assertIn("no late worker check", out)


def run_antigravity_cases(case):
    """A --local antigravity command starts only when the agy self-check passes on this computer."""
    plugin = case.root / ".gemini" / "config" / "plugins" / "yw-harness"
    plugin.mkdir(parents=True)
    probes, seen = case.fix / "probes", case.fix / "remote-failed"
    agy = ["--agent", "antigravity"]
    note = f"import os; open({str(seen)!r}, 'w').write(os.environ.get('YW_REMOTE_FAILED', 'unset'))"
    real = case.command

    def install(answer):
        fixed = '{"decision": "deny", "reason": "the agy guard adapter gave no answer: run agy/probe.py"}'  # what a command gives when probe.py adds a failing hook.py
        command = f"echo x >> '{probes}'; if [ -f hook.py ]; then echo '{fixed}'; else echo '{answer}'; fi"
        hooks = {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": command}]}]}
        (plugin / "hooks.json").write_text(json.dumps({"yw-guards": hooks}))

    def run(remote=None, mac=agy, answer='{"decision": "deny", "reason": "yw-probe"}', extra=("--read-only",), **kw):
        install(answer)
        for path in (probes, seen):
            path.unlink(missing_ok=True)
        shutil.rmtree(case.root / "state", ignore_errors=True)
        case.command = lambda where, then="": real(where, then) + mac if where == "mac" else real(where, then)
        try:
            return (*case.start(remote, extra=extra, **kw), probes.exists())
        finally:
            del case.command

    with case.subTest("a --local antigravity command runs after the check"):
        code, started, out, asked = run()
        case.assertEqual((code, started, asked), (0, ["mac"], True), out)

    with case.subTest("writing --local antigravity without --read-only exits 2"):
        code, started, out, asked = run(extra=())
        case.assertEqual((code, started, asked), (2, [], False), out)
        for token in ("orca/loop/start.sh", "agy/no_gh_launch.py", "--read-only"):
            case.assertIn(token, out)

    with case.subTest("YW_AGY_READ_ONLY is set only with --read-only and unset otherwise"):
        ro_file = case.fix / "ro-env"
        write_ro = f"import os; open({str(ro_file)!r}, 'w').write(os.environ.get('YW_AGY_READ_ONLY', 'unset'))"
        before_ro = dict(case.env)
        case.env["YW_AGY_READ_ONLY"] = "1"
        try:
            case.command = lambda where, then="": real(where, write_ro if where == "mac" else then)
            try:
                code, started, out = case.start()
                case.assertEqual((code, started, ro_file.read_text()), (0, ["mac"], "unset"), out)
                code, started, out = case.start(extra=["--read-only"])
                case.assertEqual((code, started, ro_file.read_text()), (0, ["mac"], "1"), out)
            finally:
                del case.command
        finally:
            case.env = before_ro

    for mac in (agy, ["--agent=antigravity"]):
        with case.subTest("a failed check starts nothing", mac=mac):
            code, started, out, asked = run(mac=mac, answer="")
            case.assertEqual((code, started, asked), (2, [], True), out)
            case.assertIn("agy self-check failed", out)

    with case.subTest("a --local antigravity command with --on does not run"):
        code, started, out, asked = run(mac=[*agy, "--on", "remote-a"])
        case.assertEqual((code, started, asked), (2, [], False), out)

    with case.subTest("a Claude command runs no check"):
        code, started, out, asked = run(mac=["--agent", "claude"], answer="")
        case.assertEqual((code, started, asked), (0, ["mac"], False), out)

    run_remote_check_cases(case, real, install, run)


def run_remote_check_cases(case, real, install, run):
    """A --remote antigravity command runs after the remote self-check (agy/probe_remote.py)."""
    agy = ["--agent", "antigravity"]
    seen, log = case.fix / "remote-failed", case.fix / "remote.log"
    fake = Path(__file__).resolve().parents[2] / "hooks" / "tests" / "fake_remote_orca.py"
    orca = case.root / "bin" / "orca"
    base = case.root / "base" / "orca"  # the fake reads its own file name, so keep it
    base.parent.mkdir()
    shutil.copy(orca, base)
    orca.write_text(f"#!{sys.executable}\nimport os, sys\n"
                    "a = sys.argv[1:]\n"
                    "if '--environment' in a and a[:2] in (['repo', 'list'], ['terminal', 'create'], "
                    "['terminal', 'read'], ['terminal', 'close']):\n"
                    f"    os.execv({sys.executable!r}, ['python', {str(fake)!r}, *a])\n"
                    f"os.execv({str(base)!r}, ['orca', *a])\n")
    before = dict(case.env)
    case.env["FAKE_LOG"] = str(case.fix)

    def remote(mode, cmd, extra=("--read-only",), mac=None):
        log.unlink(missing_ok=True)
        case.env["FAKE_REMOTE"] = mode
        return run(cmd, mac=([*agy, "-"] if mac is None else mac), extra=extra, terminals=40)

    def checks():
        lines = log.read_text().splitlines() if log.exists() else []
        return sum(line.startswith("terminal create") for line in lines)

    try:
        with case.subTest("a passed remote check starts the worker there, one time"):
            code, started, out, asked = remote("pass", real("remote") + agy)
            case.assertEqual((code, started, asked, checks()), (0, ["remote"], False, 1), out)
        with case.subTest("direct writing --remote antigravity is skipped to --local without --read-only"):
            code, started, out, asked = remote("pass", real("remote") + agy, extra=(), mac=[])
            case.assertEqual((code, started, asked, checks()), (0, ["mac"], False, 0), out)
            case.assertIn("\tstart\tremote-a\tskipped\t", case.ledger())
            case.assertIn("no-GitHub-login", out)
        with case.subTest("exit 16 from --remote skips to --local separately from exit 15"):
            code, started, out, asked = remote("pass", real("remote", "sys.exit(16)"), extra=(), mac=[])
            case.assertEqual((code, started, asked, checks()), (0, ["remote", "mac"], False, 0), out)
            case.assertIn("\tstart\tremote-a\tskipped\t", case.ledger())
            case.assertIn("no-GitHub-login", out)
            case.assertNotIn("agy self-check", out)
        for label, cmd, ran, asks in (("a failed remote check", real("remote") + agy, ["mac"], 1),
                                        ("a command that ends with 15", real("remote", "sys.exit(15)"), ["remote", "mac"], 0)):
            with case.subTest("not started there", command=label):
                code, started, out, asked = remote("failed", cmd)
                case.assertEqual((code, started, asked, checks()), (0, ran, True, asks), out)
                case.assertIn("no antigravity worker starts on remote-a", out)
                case.assertNotIn("start failed", out + case.ledger())
                case.assertIn("\tstart\tremote-a\tskipped\t", case.ledger())
            with case.subTest("YW_REMOTE_FAILED is not set", command=label):
                install("")
                real_then = case.command
                seen.unlink(missing_ok=True)
                note = f"import os; open({str(seen)!r}, 'w').write(os.environ.get('YW_REMOTE_FAILED', 'unset'))"
                case.command = lambda where, then="": real_then(where, note if where == "mac" else then)
                try:
                    code, started, out = case.start(cmd, terminals=40)
                finally:
                    del case.command
                case.assertEqual((code, seen.read_text()), (0, "unset"), out)
        with case.subTest("a Claude command opens no terminal"):
            code, started, out, asked = remote("failed", real("remote"))
            case.assertEqual((code, started, checks()), (0, ["remote"], 0), out)
        with case.subTest("a start.sh command gets the time of its own check on top of the start limit"):
            script = case.root / "script" / "start.sh"
            script.parent.mkdir()
            script.write_text("sleep 1\n")
            limit = case.cfg["remote_start_timeout_seconds"]
            case.cfg["remote_start_timeout_seconds"] = 0.2
            try:
                code, started, out = case.start(["bash", str(script), "--on", "remote-a"], terminals=40)
            finally:
                case.cfg["remote_start_timeout_seconds"] = limit
            case.assertEqual((code, started), (0, []), out)
    finally:
        case.env = before
        shutil.copy(base, orca)


def run_silent_computer_cases(case):
    """A second computer that does not answer (PC2) does not stop the local start."""
    orca = case.root / "bin" / "orca"
    real = case.root / "real" / "orca"  # the fake reads its own file name, so keep it
    real.parent.mkdir()
    shutil.copy(orca, real)
    silent = case.fix / "silent"
    orca.write_text(f"#!{sys.executable}\nimport os, sys\n"
                    f"if 'PC2' in sys.argv and os.path.exists({str(silent)!r}): sys.exit('PC2 does not answer')\n"
                    f"os.execv({str(real)!r}, ['orca', *sys.argv[1:]])\n")

    def command(where, then=""):
        return ["PC2" if a == "remote-a" else a for a in case.command(where, then)]

    def run(extra, remote=None, quiet=True, **mac):
        for name in ("ws.json", "ws-PC2.json", "truncated.json", "fail.json"):
            (case.fix / name).unlink(missing_ok=True)
        shutil.rmtree(case.root / "state", ignore_errors=True)
        silent.unlink(missing_ok=True)
        setup = mac.pop("setup", None)

        def prepare():
            if quiet:
                silent.write_text("")
            if setup:
                setup()

        return case.start(remote or command("remote"), extra=extra, setup=prepare, **mac)

    for label, extra, target, mac in (("ticket, room", ["--ticket", "42"], "#42", {}),
                                      ("lock key, room", ["--lock-key", "job"], "lock:job", {}),
                                      ("ticket, full", ["--ticket", "42"], "#42", {"terminals": 40}),
                                      ("ticket, heavy", ["--ticket", "42", "--heavy"], "#42", {})):
        with case.subTest(silent=label):
            code, started, out = run(extra, **mac)
            case.assertEqual((code, started), (0, ["mac"]), out)
            for text in (out, case.ledger()):
                case.assertIn("PC2 does not answer", text)
                case.assertIn(target, text)

    live = lambda: case.put("ws.json", [case.ws(case.root / "ws-42", state="working", linkedIssue={"number": 42})])
    for label, setup, want in (("clash", live, 10),
                               ("local list unread", lambda: case.put("fail.json", ["worktree ps"]), 11)):
        with case.subTest(keep=label):
            code, started, out = run(["--ticket", "42"], setup=setup)
            case.assertEqual((code, started), (want, []), out)

    with case.subTest(keep="truncated list of the second computer"):
        code, started, out = run(["--ticket", "42"], quiet=False, setup=lambda: case.put("truncated.json", True))
        case.assertEqual((code, started), (11, []), out)

    with case.subTest("the skip path still passes the limit on agents in work"):
        before = dict(case.cfg)
        case.cfg.update(live_agents_max=1, exempt_projects=[])
        busy = lambda: case.put("ws.json", [case.ws(case.root / "other", state="working")])
        try:
            code, started, out = run(["--ticket", "42", "--heavy"], setup=busy)
        finally:
            case.cfg = before
        case.assertEqual((code, started), (12, []), out)
        case.assertIn("AT LIMIT", out)

    die = f"open({str(silent)!r}, 'w').close(); sys.exit(1)"
    with case.subTest(keep="silent at the late check"):
        code, started, out = run(["--ticket", "42"], command("remote", die), quiet=False, terminals=40)
        case.assertEqual((code, started), (0, ["remote", "mac"]), out)
        case.assertIn("late worker check was not possible", out)

    with case.subTest("silent at the check of the remote start.sh"):
        (case.root / "spec").write_text("fix #42")
        (case.root / "projects.json").write_text(json.dumps({"projects": {"alpha": {
            "repo": "o/alpha", "orca_repo_id": "rid", "orca_repo_ids": {"PC2": "rid-pc2"}}}}))
        start = ["bash", str(START), "--project", "alpha", "--on", "PC2", "7", str(case.root / "spec"), "42", "42"]
        # The remote start.sh runs for real. PC2 stops to answer just before it.
        remote = ["bash", "-c", 'touch "$1"; shift; exec "$@"', "_", str(silent), *start]
        before = dict(case.env)
        case.env.update(PROJECTS_JSON=str(case.root / "projects.json"), BOT_HOME=str(case.root / "bot"))
        try:
            code, started, out = run(["--ticket", "42", "--repo", "o/alpha"], remote, quiet=False, terminals=40)
        finally:
            case.env = before
        case.assertEqual((code, started), (0, ["mac"]), out)
        case.assertEqual(case.calls("orchestration"), [], out)
        case.assertIn("#42: PC2 does not answer", out)
        case.assertIn("late worker check was not possible", out)
