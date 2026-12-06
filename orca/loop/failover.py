#!/usr/bin/env python3
"""Move a worker whose Claude terminal stopped at a usage limit to the failover agent, in the same workspace.

usage: failover.py --worktree <path> [--item <n>] [--term <handle>] [--dispatch <id>]
Needs BOT_HOME. Prints one line per step. Exit 0 done (or ALREADY_RELAUNCHED), 1 failed, 3 brief unsent.
Order, so a failure leaves the work intact on disk:
  1. one lock per workspace ($BOT_HOME/locks/failover-<name>), then re-read `orca worktree ps`: a non-Claude
     agent already working there prints ALREADY_RELAUNCHED and changes nothing
  2. `yw_models.py failover worker` flips ~/.yw-models.json first, so hooks/model-rule.py allows the launch
  3. `yw_models.py flags worker` gives the launch flags (no agent or model id lives in this file)
  4. git state and the old task go into a resume spec ($BOT_HOME/failover/<name>.txt)
  5. the old dispatch is settled (worker-stop) and ONLY the old terminal closes, never --all
  6. `orca agent launch --worktree path:<path>` opens the new terminal, worker-start sends it the resume spec
  7. close_done.py watches the new dispatch, the brief gets Enter again up to 3 times, and a line with UTC
     and ET time goes to $BOT_HOME/logs/failover.log
Rerun after a failure at step 6 or later: the old terminal is gone, so it launches again from the spec.
Test: bash tests/test-failover.sh (a fake orca, no network).
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

D = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.environ.get("FAILOVER_TOOLS") or os.path.join(D, "..", "..", "tools")
LOCK_SECS = 1800


class Fail(Exception):
    pass


def run(cmd, timeout=120):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Fail(f"{' '.join(cmd[:4])} failed: {exc}")


def orca(*args, check=True):
    out = run(["orca", *args, "--json"])
    try:
        reply = json.loads(out.stdout)
    except ValueError:
        reply = {}
    if check and (out.returncode or reply.get("ok") is False):
        raise Fail(f"orca {' '.join(args[:2])} failed: {(out.stderr or out.stdout).strip()[-300:]}")
    return reply.get("result") or {}


def models(*args):
    out = run([sys.executable, "-I", os.path.join(TOOLS, "yw_models.py"), *args])
    if out.returncode:
        raise Fail(f"yw_models.py {' '.join(args)} failed: {(out.stderr or out.stdout).strip()[-300:]}")
    return out.stdout


def agents_of(row):
    def walk(a):
        yield a
        for c in a.get("children") or []:
            yield from walk(c)
    return [x for top in row.get("agents") or [] for x in walk(top)]


def find_row(path):
    want = os.path.realpath(path)
    for w in orca("worktree", "ps", "--limit", "100000").get("worktrees") or []:
        if not w.get("isArchived") and os.path.realpath(w.get("path") or "") == want:
            return w
    raise Fail(f"no workspace at {path} in orca worktree ps")


def take_lock(path):
    lock = os.path.join(os.environ["BOT_HOME"], "locks", "failover-" + os.path.basename(path.rstrip("/")))
    os.makedirs(os.path.dirname(lock), exist_ok=True)
    for _ in range(2):
        try:
            os.mkdir(lock)
            return lock
        except FileExistsError:
            if time.time() - os.path.getmtime(lock) < LOCK_SECS:
                raise Fail(f"BUSY: another failover holds {lock}")
            shutil.rmtree(lock, ignore_errors=True)
    raise Fail(f"could not take {lock}")


def git(path, *args):
    return run(["git", "-C", path, *args], 30).stdout.strip()


def old_spec(dispatch):
    """The task text of the old dispatch when worker-show has it, else ''."""
    if not dispatch:
        return ""
    try:
        data = orca("orchestration", "worker-show", "--dispatch", dispatch, check=False)
    except Fail:
        return ""
    stack = [data]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if isinstance(cur.get("spec"), str) and cur["spec"].strip():
                return cur["spec"]
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return ""


def write_resume(path, old, dispatch):
    name = os.path.basename(path.rstrip("/"))
    with open(os.path.join(D, "worker-rules.txt"), encoding="utf-8") as fh:
        rules = fh.read().replace("~/.orca/bots/<bot>", os.environ["BOT_HOME"])
    fallback = "\n".join(str(old.get(k)).strip() for k in ("taskTitle", "prompt") if old.get(k))[:4000]
    prior = old_spec(dispatch) or fallback or "(unavailable)"
    text = f"""RESUME: the previous worker in this workspace stopped at an agent usage limit. Its files are on disk.
Read them, do not start over. Check git status first, then finish the task below.

Workspace: {path}
Branch: {git(path, 'rev-parse', '--abbrev-ref', 'HEAD') or '(unavailable)'}
HEAD: {git(path, 'rev-parse', 'HEAD') or '(unavailable)'}
Recent commits:
{git(path, 'log', '--oneline', '-5') or '(none)'}
Uncommitted changes (git status --short):
{git(path, 'status', '--short') or '(none)'}
Last words of the previous worker:
{str(old.get('lastAssistantMessage') or '(none)')[:1500]}

Original task:
{prior}

{rules}"""
    out = os.path.join(os.environ["BOT_HOME"], "failover", name + ".txt")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(text)
    return out


def brief(term):
    """sent, unsent or unknown, from the rendered screen: the last input line starts with a prompt mark."""
    t = (orca("terminal", "read", "--terminal", term, "--screen", check=False) or {}).get("terminal") or {}
    prompts = [x for x in t.get("tail") or [] if isinstance(x, str) and (x.startswith("❯") or x == ">" or x.startswith("> "))]
    if t.get("source") != "screen" or not prompts or re.match(r"\s*\d+\.", prompts[-1][1:]):
        return "unknown"
    return "unsent" if prompts[-1][1:].strip() else "sent"


def relaunch(path, flags, spec, item):
    res = orca("agent", "launch", "--worktree", f"path:{path}", *flags)
    outcome = (res.get("launch") or res).get("outcome") or {}
    term = outcome.get("handle") or ""
    if outcome.get("kind") != "terminal" or not term.startswith("term_"):
        raise Fail(f"agent launch opened no agent terminal (outcome {outcome}); resume spec stays at {spec}")
    cmd = ["orca", "orchestration", "worker-start", "--terminal", term, "--spec-file", spec]
    out = run(cmd + (["--item", str(item)] if item else []))
    did = re.search(r"dispatchId=(\S+)", out.stdout + out.stderr)
    if out.returncode or not did:
        raise Fail(f"worker-start failed in {path}: {(out.stdout + out.stderr).strip()[-300:]}")
    return term, did.group(1)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--worktree", required=True)
    ap.add_argument("--item", type=int)
    ap.add_argument("--term", default="")
    ap.add_argument("--dispatch", default="")
    args = ap.parse_args(argv)
    if not os.environ.get("BOT_HOME"):
        raise Fail("BOT_HOME is not set")
    lock = take_lock(args.worktree)
    try:
        row = find_row(args.worktree)
        wpath = row.get("path") or args.worktree
        agents = agents_of(row)
        if any(a.get("state") == "working" and a.get("agentType") != "claude" for a in agents):
            print("ALREADY_RELAUNCHED")
            return 0
        old = next((a for a in agents if a.get("agentType") == "claude" and (not args.term or a.get("address") == args.term)), {})
        old_term, dispatch = args.term or old.get("address") or "", args.dispatch or old.get("dispatchId") or ""
        print(models("failover", "worker").strip())
        flags = [f for f in models("flags", "worker").split() if f]
        if not flags:
            raise Fail("empty model flags for worker")
        spec_file = os.path.join(os.environ["BOT_HOME"], "failover", os.path.basename(wpath.rstrip("/")) + ".txt")
        if not old and not dispatch and os.path.isfile(spec_file) and os.path.getsize(spec_file) > 0:
            spec = spec_file
        else:
            spec = write_resume(wpath, old, dispatch)
        if dispatch:
            orca("orchestration", "worker-stop", "--dispatch", dispatch, check=False)
        if old_term.startswith("term_"):
            orca("terminal", "close", "--terminal", old_term, check=False)
        print(f"settled {dispatch or '(no dispatch)'}, closed {old_term or '(no terminal)'}")
        term, did = relaunch(wpath, flags, spec, args.item)
        print(f"dispatchId={did}\nterminal={term}")
        if run([sys.executable, "-I", os.path.join(D, "close_done.py"), "start", did, term]).returncode:
            print(f"close: no watcher for {term}, close it by hand after worker_done")
        state = "unknown"
        tries = int(os.environ.get("SUBMIT_TRIES", "3"))
        for i in range(tries + 1):
            time.sleep(float(os.environ.get("SUBMIT_WAIT_SECS", "5")))
            state = brief(term)
            if state == "sent":
                break
            if state == "unsent" and i < tries:
                if run(["orca", "terminal", "send", "--terminal", term, "--text", "\r"]).returncode == 0:
                    print(f"brief: unsent in {term}, sent Enter again ({i + 1})")
        now = datetime.datetime.now(datetime.timezone.utc)
        log = os.path.join(os.environ["BOT_HOME"], "logs", "failover.log")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(f"{now:%Y-%m-%dT%H:%M:%SZ} {now.astimezone(ZoneInfo('America/New_York')):%Y-%m-%d %H:%M:%S %Z} "
                     f"path={wpath} item={args.item or '-'} old={old_term or '-'} new={term} dispatch={did} brief={state}\n")
        print(f"brief: {state}")
        return 0 if state == "sent" else 3
    finally:
        shutil.rmtree(lock, ignore_errors=True)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Fail as exc:
        print(f"failover: {exc}")
        sys.exit(1)
