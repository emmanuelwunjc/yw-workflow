#!/usr/bin/env python3
"""Move an agent whose terminal stopped at a usage limit to the failover agent, in the same workspace.

usage: failover.py --worktree <path> [--item <n>] [--term <handle>] [--dispatch <id>] [--role <auto|worker|reviewer>] [--scope <all|role>]
Needs BOT_HOME. Prints one line per step. Exit 0 done (or ALREADY_RELAUNCHED), 1 failed, 3 brief unsent.
Order, so a failure leaves the work intact on disk:
  1. one lock per workspace ($BOT_HOME/locks/failover-<name>), then re-read `orca worktree ps`: an agent
     already working on the target failover spec prints ALREADY_RELAUNCHED and changes nothing
  2. `yw_models.py failover <all|role> --no-automations` flips ~/.yw-models.json first, so hooks/model-rule.py allows the launch
  3. `yw_models.py flags <role>` gives the launch flags (no agent or model id lives in this file)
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
for _p in (D, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import task_title  # noqa: E402
import yw_models  # noqa: E402
LOCK_SECS = 1800


class Fail(Exception):
    pass


def run(cmd, timeout=120):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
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


def write_resume(path, old, dispatch, role="worker"):
    name = os.path.basename(path.rstrip("/"))
    fallback = "\n".join(str(old.get(k)).strip() for k in ("taskTitle", "prompt") if old.get(k))[:4000]
    prior = old_spec(dispatch) or fallback or "(unavailable)"
    if role == "reviewer":
        header = (
            "RESUME REVIEWER: the previous reviewer in this workspace stopped at an agent usage limit.\n"
            "Inspect existing review files on disk and existing GitHub PR reviews (`gh pr view` / `gh api`) first "
            "so you avoid double-posting an already submitted review, then finish the task below."
        )
        tail = ""
    else:
        header = (
            "RESUME: the previous worker in this workspace stopped at an agent usage limit. Its files are on disk.\n"
            "Read them, do not start over. Check git status first, then finish the task below."
        )
        with open(os.path.join(D, "worker-rules.txt"), encoding="utf-8") as fh:
            tail = "\n\n" + fh.read().replace("~/.orca/bots/<bot>", os.environ["BOT_HOME"])
    text = f"""{header}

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
{prior}{tail}"""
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


def relaunch(path, flags, spec, item, title=""):
    res = orca("agent", "launch", "--worktree", f"path:{path}", *flags)
    outcome = (res.get("launch") or res).get("outcome") or {}
    term = outcome.get("handle") or ""
    if outcome.get("kind") != "terminal" or not term.startswith("term_"):
        raise Fail(f"agent launch opened no agent terminal (outcome {outcome}); resume spec stays at {spec}")
    cmd = ["orca", "orchestration", "worker-start", "--terminal", term, "--spec-file", spec]
    cmd += ["--item", str(item)] if item else []
    out = run(cmd + (["--task-title", title] if title else []))
    did = re.search(r"dispatchId=(\S+)", out.stdout + out.stderr)
    if out.returncode or not did:
        raise Fail(f"worker-start failed in {path}: {(out.stdout + out.stderr).strip()[-300:]}")
    return term, did.group(1)


def _find_stopped(agents, term="", dispatch=""):
    if term:
        return next((a for a in agents if a.get("address") == term), {})
    if dispatch:
        return next((a for a in agents if a.get("dispatchId") == dispatch), {})
    non_working = [a for a in agents if a.get("state") != "working"]
    for agent_type in ("claude", "antigravity"):
        match = next((a for a in non_working if a.get("agentType") == agent_type), None)
        if match is not None:
            return match
    return non_working[0] if non_working else {}


def _resolve_role(role_arg, path, row, old):
    if role_arg != "auto":
        return role_arg
    base = os.path.basename(path.rstrip("/"))
    if base.startswith("review-"):
        return "reviewer"
    disp = row.get("displayName") or ""
    if re.match(r"review\b", disp, re.I):
        return "reviewer"
    said = task_title.is_review(old.get("taskTitle"))
    if said is False:  # the worker word: the prompt and the name say nothing more
        return "worker"
    if said or any(task_title.is_review(t) for t in (old.get("prompt"), disp)):
        return "reviewer"
    return "worker"


def _target_spec(role, quota=None):
    catalog = yw_models.load_catalog()
    effective = yw_models.load_effective()
    return yw_models.failover_spec(catalog, effective, role, quota=quota) or yw_models.pick_role_spec(effective, role)


def _reviewer_override():
    """The reviewer override in force, or None."""
    effective = yw_models.load_effective()
    return effective["roles"]["reviewer"] if "reviewer" in effective["overrides"] else None


def _is_target_working(agent, target, term_arg=""):
    if agent.get("state") != "working":
        return False
    if term_arg and agent.get("address") == term_arg:
        return False
    if agent.get("agentType") != target["agent"]:
        return False
    model = agent.get("model") or ""
    return not model or model == target["model"]


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--worktree", required=True)
    ap.add_argument("--item", type=int)
    ap.add_argument("--term", default="")
    ap.add_argument("--dispatch", default="")
    ap.add_argument("--role", choices=("auto", "worker", "reviewer"), default="auto")
    ap.add_argument("--scope", choices=("all", "role"), default="all")
    ap.add_argument("--quota", choices=("anthropic", "third-party", "agy"), default=None)
    args = ap.parse_args(argv)
    if not os.environ.get("BOT_HOME"):
        raise Fail("BOT_HOME is not set")
    lock = take_lock(args.worktree)
    try:
        row = find_row(args.worktree)
        wpath = row.get("path") or args.worktree
        agents = agents_of(row)
        old = _find_stopped(agents, args.term, args.dispatch)
        role = _resolve_role(args.role, wpath, row, old)
        quota = args.quota
        if not quota and old.get("agentType") == "antigravity":
            old_model = old.get("model") or ""
            quota = "third-party" if yw_models.is_third_party({"agent": "antigravity", "model": old_model}) else "agy"
        target = _target_spec(role, quota=quota)
        if any(_is_target_working(a, target, args.term) for a in agents):
            print("ALREADY_RELAUNCHED")
            return 0
        old_term, dispatch = args.term or old.get("address") or "", args.dispatch or old.get("dispatchId") or ""
        from_spec = yw_models.pick_role_spec(yw_models.load_effective(), role)
        from_str = f"{from_spec['agent']}/{from_spec['model']}"
        to_str = f"{target['agent']}/{target['model']}"
        reason = f"{quota or 'auto'}-quota-exhausted"
        failover_target = "all" if args.scope == "all" else role
        quota_args = ["--quota", quota] if quota else []
        reviewer_before = _reviewer_override()
        print(models("failover", failover_target, *quota_args, "--no-automations").strip())
        reviewer = _reviewer_override()
        reviewer_field = (f" reviewer_override={reviewer['agent']}/{reviewer['model']}"
                          if reviewer and reviewer != reviewer_before else "")
        flags = [f for f in models("flags", role).split() if f]
        if not flags:
            raise Fail(f"empty model flags for {role}")
        spec_file = os.path.join(os.environ["BOT_HOME"], "failover", os.path.basename(wpath.rstrip("/")) + ".txt")
        if not old and not dispatch and os.path.isfile(spec_file) and os.path.getsize(spec_file) > 0:
            spec = spec_file
        else:
            spec = write_resume(wpath, old, dispatch, role=role)
        if dispatch:
            orca("orchestration", "worker-stop", "--dispatch", dispatch, check=False)
        if old_term.startswith("term_"):
            orca("terminal", "close", "--terminal", old_term, check=False)
        print(f"settled {dispatch or '(no dispatch)'}, closed {old_term or '(no terminal)'}")
        title = ""
        try:  # A title never stops a restart.
            title = task_title.resumed(role, old.get("taskTitle"))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            task_title.warn(f"the worker starts without one: {exc}")
        term, did = relaunch(wpath, flags, spec, args.item, title)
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
                     f"path={wpath} item={args.item or '-'} old={old_term or '-'} new={term} dispatch={did} brief={state} "
                     f"role={role} from={from_str} to={to_str} reason={reason}\n")
        print(f"FAILOVER_REPORT: time={now:%Y-%m-%dT%H:%M:%SZ} role={role} from={from_str} to={to_str} reason={reason}{reviewer_field} path={wpath} dispatch={did} brief={state}")
        print(f"brief: {state}")
        return 0 if state == "sent" else 3
    finally:
        shutil.rmtree(lock, ignore_errors=True)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    try:
        sys.exit(main(sys.argv[1:]))
    except Fail as exc:
        print(f"failover: {exc}")
        sys.exit(1)
