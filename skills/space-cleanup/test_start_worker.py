"""Live-terminal pre-start clash and non-fallback tests for start_worker.py."""
import json
import shutil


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

    # 3. --lock-key clash on remote EG377 blocks with exit 10.
    def add_remote_lock():
        case.put("ws-EG377.json", [case.ws(
            case.root / "ops", hostId="EG377", state="running",
            agents=[{"state": "running", "address": "term_ops", "prompt": "Run [lock:sync-job]"}],
        )])

    code, started, out = case.start(extra=["--lock-key", "sync-job"], setup=add_remote_lock, terminals=40)
    case.assertEqual((code, started), (10, []), out)
    case.assertIn("--environment EG377", "\n".join(case.calls("worktree ps")))

    # 4. Verification failure (truncated=True) exits 11 without fallback.
    code, started, out = case.start(extra=["--ticket", "42"], setup=lambda: case.put("truncated.json", True))
    case.assertEqual((code, started), (11, []), out)
    case.assertEqual(case.ledger(), "")
    (case.fix / "truncated.json").unlink(missing_ok=True)
    (case.fix / "ws-EG377.json").unlink(missing_ok=True)

    # 5. Clean --ticket proceeds normally with placement.
    code, started, out = case.start(extra=["--ticket", "42", "--repo", "o/alpha"])
    case.assertEqual((code, started), (0, ["mac"]), out)

    # 6. A ticket with no Loop 1 PASS (with --repo) blocks before placement, and a PASS start is not blocked.
    code, started, out = case.start(extra=["--ticket", "42", "--repo", "o/alpha"], setup=lambda: case.put("verdict.json", [[]]))
    case.assertEqual((code, started), (2, []), out)
    case.assertIn("Loop 1", out)
    (case.fix / "verdict.json").unlink()

    # 7. Child exit 10 or 11 propagates immediately without falling back to --mac.
    for rc in (10, 11):
        code, started, out = case.start(case.command("eg377", f"sys.exit({rc})"), terminals=40)
        case.assertEqual((code, started), (rc, ["eg377"]), out)
        case.assertEqual(case.ledger(), "")

    run_late_worker_cases(case)


def run_late_worker_cases(case):
    """A failed EG377 start is checked for a late worker before the Mac starts."""
    def late(rows=(), put=None):
        """An EG377 command that leaves `put` (else live `rows` in the EG377 list) and exits 1."""
        name, value = put or ("ws-EG377.json", list(rows))
        return case.command("eg377", f"open({str(case.fix / name)!r}, 'w').write({json.dumps(value)!r}); sys.exit(1)")

    def run(eg377, extra=()):
        for name in ("ws-EG377.json", "truncated.json"):
            (case.fix / name).unlink(missing_ok=True)
        shutil.rmtree(case.root / "state", ignore_errors=True)
        return case.start(eg377, extra=extra, terminals=40)

    def worker(folder, **extra):
        return case.ws(case.root / folder, hostId="EG377", state="working", **extra)

    ticket = ["--ticket", "42", "--repo", "o/alpha"]
    by_ticket = worker("ws-late", repo="o/alpha", linkedIssue={"number": 42})
    for label, extra, rows, name in (("ticket", ticket, [by_ticket], []),
                                     ("--name x", [], [worker("loop-late")], ["--name", "loop-late"]),
                                     ("--name=x", [], [worker("loop-late")], ["--name=loop-late"])):
        with case.subTest(late_worker_by=label):
            code, started, out = run(late(rows) + name, extra)
            case.assertEqual((code, started), (10, ["eg377"]), out)
            case.assertIn("LIVE_CLASH:", out)
            case.assertIn("not started on the Mac", case.ledger())

    with case.subTest("no late worker"):
        code, started, out = run(late(), ticket)
        case.assertEqual((code, started), (0, ["eg377", "mac"]), out)
        case.assertEqual(sum("--environment EG377" in c for c in case.calls("worktree ps")), 2, "a second check")
        case.assertNotIn("check was not possible", out)

    with case.subTest("EG377 list cannot be trusted"):
        code, started, out = run(late(put=("truncated.json", True)), ticket)
        case.assertEqual((code, started), (0, ["eg377", "mac"]), out)
        case.assertIn("late worker check was not possible", out)

    with case.subTest("nothing to check"):
        code, started, out = run(late())
        case.assertEqual((code, started), (0, ["eg377", "mac"]), out)
        case.assertIn("no late worker check", out)
