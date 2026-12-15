#!/usr/bin/env python3
"""Offline check of the cross-bot duplicate check in skills/needs-you/ask.sh.

A fake `orca` on PATH serves canned JSON and logs each call, so nothing touches
Orca. A missing JSON file makes that read fail.

Run: python3 skills/needs-you/test_dedup.py
"""
import concurrent.futures
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ASK = pathlib.Path(__file__).resolve().parent / "ask.sh"
BASH = "/bin/bash" if pathlib.Path("/bin/bash").exists() else shutil.which("bash")
URL = "https://github.com/Acme/Widget/pull/12"
REF = "acme/widget#12"

# $5 is the bot name. The list call must match the cross-bot contract exactly.
FAKE = """#!/bin/sh
echo "$*" >> "$FAKE_DIR/calls"
case "$1 $2 $3" in
  "bot list --json") exec cat "$FAKE_DIR/bots.json" ;;
  "bot item show") exec cat "$FAKE_DIR/show.json" ;;
  "bot item list")
    [ "$4 $6 $7 $8 $9 ${10}" = "--bot --status needs_you --json --limit 100" ] || exit 2
    page="page-$5"
    [ "${11:-}" != "--cursor" ] || page="$page-${12}"
    exec cat "$FAKE_DIR/$page.json" ;;
esac
"""


def item(number, title="Pick a design", links=()):
    return {"uid": f"item_{number}", "number": number, "title": title,
            "description": None, "links": list(links)}


def page(*items, cursor=None):
    return {"ok": True, "result": {"items": list(items), "nextCursor": cursor}}


def run(args, show=item(7), bots=("alpha", "beta"), pages=None, drop=()):
    """Run ask.sh in its own fake Orca. Return (result, logged calls)."""
    if pages is None:
        # The duplicate sits on the second page of the second bot.
        pages = {"page-alpha": page(item(1)),
                 "page-beta": page(item(2), cursor="c1"),
                 "page-beta-c1": page(item(3, "Merge " + URL + "?"))}
    files = {"bots": {"ok": True, "result": {"bots": [{"name": b} for b in bots]}},
             "show": {"ok": True, "result": {"item": show}}, **pages}
    with tempfile.TemporaryDirectory() as d:
        tmp = pathlib.Path(d)
        (tmp / "orca").write_text(FAKE, encoding="utf-8", newline="\n")
        (tmp / "orca").chmod(0o755)
        for name, body in files.items():
            if name not in drop:
                (tmp / f"{name}.json").write_text(json.dumps(body), encoding="utf-8")
        env = dict(os.environ, FAKE_DIR=tmp.as_posix(),
                   PATH=f"{tmp}{os.pathsep}{os.environ['PATH']}")
        res = subprocess.run([BASH, str(ASK), *args], env=env, capture_output=True,
                             text=True, encoding="utf-8")
        log = tmp / "calls"
        calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return res, calls


def sent(calls):
    return [c for c in calls if c.startswith("bot item set")]


def blocked(out, number=3, bot="beta"):
    res, calls = out
    wanted = (f"item {number} of bot {bot}", REF, "--allow-duplicate", '"')
    return res.returncode == 1 and not sent(calls) and all(w in res.stderr for w in wanted)


def passed(out, warning=None):
    res, calls = out
    return res.returncode == 0 and len(sent(calls)) == 1 and (warning is None or warning in res.stderr)


NEEDS = ["7", "--status", "needs-you"]
ASKS = NEEDS + ["--comment", "See " + URL]
PR_LINK = {"kind": "dispatch", "ref": "ctx_1", "pr": {"ref": "Acme/Widget#12", "url": URL}}

CASES = {
    "1 blocks a ref from --comment, found on page two of another bot":
        (lambda: run(ASKS), blocked),
    "1 blocks a ref from the target item's links":
        (lambda: run(NEEDS, show=item(7, links=[PR_LINK])), blocked),
    "1 blocks an owner/repo#N ref in --ask with --id":
        (lambda: run(["--id", "7", "--status=needs-you", "--ask", "Merge ACME/widget#12?"]), blocked),
    "2 allows an update of the same item number":
        (lambda: run(["3", "--status", "needs-you", "--comment", URL], show=item(3)), passed),
    "3 allows a distinct PR":
        (lambda: run(NEEDS + ["--comment", "See acme/widget#13"]), passed),
    "3 --allow-duplicate skips every read and is stripped":
        (lambda: run(ASKS + ["--allow-duplicate"]),
         lambda o: o[0].returncode == 0 and o[1] == ["bot item set " + " ".join(ASKS)]),
    "3 --allow-duplicate as a --title value is kept and does not bypass":
        (lambda: run(ASKS + ["--title", "--allow-duplicate"]), blocked),
    "3 --allow-duplicate as a --title value is forwarded":
        (lambda: run(NEEDS + ["--title", "--allow-duplicate"]),
         lambda o: passed(o) and sent(o[1])[0].endswith("--title --allow-duplicate")),
    "4 a clicks-only refusal makes no orca call":
        (lambda: run(ASKS + ["--ask", "Run it?"]),
         lambda o: o[0].returncode == 1 and o[1] == []),
    "5 fails open when bot list fails":
        (lambda: run(ASKS, drop=("bots",)), lambda o: passed(o, "bot list failed")),
    "5 fails open when item list fails":
        (lambda: run(ASKS, drop=("page-alpha", "page-beta")), lambda o: passed(o, "item list failed")),
    "5 fails open when show fails":
        (lambda: run(NEEDS, drop=("show",)), lambda o: passed(o, "item show failed")),
    "5 still checks incoming text when show fails":
        (lambda: run(ASKS, drop=("show",)), blocked),
    "forwards --environment to every read":
        (lambda: run(ASKS + ["--environment", "lab"]),
         lambda o: len(o[1]) == 5 and all(c.endswith("--environment lab") for c in o[1])),
}

failures = []
with concurrent.futures.ThreadPoolExecutor(8) as pool:
    outs = {name: pool.submit(case[0]) for name, case in CASES.items()}
for name, (_, ok) in CASES.items():
    out = outs[name].result()
    good = ok(out)
    print(("  ok   " if good else "  FAIL ") + name
          + ("" if good else f"  exit={out[0].returncode} {out[0].stderr.strip()} calls={out[1]}"))
    if not good:
        failures.append(name)
print("RESULT: " + ("FAIL" if failures else "duplicate checks pass"))
sys.exit(1 if failures else 0)
