#!/usr/bin/env python3
"""Mandatory live-terminal pre-start clash check across local and paired Orca hosts.

Queries `orca worktree ps --json --limit 100000` across a FIFO queue seeded by
`--envs` (default `local`) and expands `hostScope.omittedHostSelectors`.
Exits 0 when clean, 10 on a live-terminal clash (also when a later host then fails),
and 11 when verification fails and no clash was found.

`--allow-unreachable-remote` passes a paired computer that does not answer, with one WARNING line. A list that
it answers and that cannot be trusted still gives 11. With `--require-env <name>` (it repeats), a passed computer of
that name gets an `UNSEEN_ENV: <env>` line on stderr, and gives 14 when all that was read is clean.
"""
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections import deque

EXIT_CLEAN, EXIT_CLASH, EXIT_FAIL, EXIT_UNSEEN = 0, 10, 11, 14
FINISHED_STATES = frozenset({"done", "idle", "stopped", "finished", "closed", "exited", "completed"})


def norm_path(path):
    return (path or "").replace("\\", "/").rstrip("/")


def parse_env_selector(selector):
    """Extract `--environment <name>` (or `--environment=<name>`) from a selector entry."""
    raw = selector.get("selector") if isinstance(selector, dict) else selector
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        toks = shlex.split(raw)
    except ValueError:
        return None
    found, i = None, 0
    while i < len(toks):
        tok = toks[i]
        low = tok.lower()
        if low == "--environment":
            if i + 1 >= len(toks):
                return None
            val = toks[i + 1]
            i += 2
        elif low.startswith("--environment="):
            val = tok.split("=", 1)[1]
            i += 1
        else:
            i += 1
            continue
        if any(ord(c) < 32 for c in val):
            return None
        val = val.strip()
        if not val or val.startswith("-") or found is not None:
            return None
        found = val
    return found


def iter_agents(agent):
    yield agent
    for child in agent.get("children") or []:
        if isinstance(child, dict):
            yield from iter_agents(child)


def agent_state(agent):
    raw = agent.get("state") or agent.get("status") or ((agent.get("mainAgent") or {}).get("state") if isinstance(agent.get("mainAgent"), dict) else "")
    return raw.strip().lower() if isinstance(raw, str) else ""


def matches_repo(w, want_repo, want_repo_ids):
    if not want_repo and not want_repo_ids:
        return True
    w_repo = (w.get("repo") or "").strip()
    w_repo_id = (w.get("repoId") or "").strip()
    if not w_repo and not w_repo_id:
        return True
    explicit_ids = {r.strip().lower().removeprefix("id:") for r in want_repo_ids if r}
    full = (want_repo or "").strip().lower().removeprefix("id:").removeprefix("github.com/")
    if w_repo_id and w_repo_id.lower() in (explicit_ids | ({full} if full else set())):
        return True
    if explicit_ids and w_repo_id and w_repo_id.lower() not in explicit_ids:
        return bool(w_repo and full and w_repo.lower().removeprefix("github.com/") == full)
    if w_repo and full:
        w_low = w_repo.lower().removeprefix("github.com/")
        return w_low == full if "/" in w_low else w_low == full.split("/")[-1]
    return False


def _linked_num(obj):
    num = obj.get("number") if isinstance(obj, dict) else obj
    if isinstance(num, int) and not isinstance(num, bool):
        return str(num)
    return num.strip() if isinstance(num, str) and num.strip().isdigit() else None


def matches_target(w, agents, ticket, pr, lock_key):
    branch = (w.get("branch") or "").removeprefix("refs/heads/")
    path_base = norm_path(w.get("path")).rsplit("/", 1)[-1]
    ws_names = [x for x in (w.get("name"), w.get("displayName"), path_base) if isinstance(x, str) and x]
    texts = [t for a in agents for t in (a.get("taskTitle"), a.get("prompt"), a.get("displayName"), a.get("conversationName")) if isinstance(t, str) and t]
    items = [li for li in (w.get("linkedItems") or []) if isinstance(li, dict) and li.get("provider") in (None, "github")]
    if ticket and (
        _linked_num(w.get("linkedIssue")) == ticket
        or any(li.get("type") in (None, "issue") and _linked_num(li) == ticket for li in items)
        or re.search(rf"(?:^|/)(?:(?:ticket|issue)[-_]?|#)?{ticket}(?:[-_/]|$)", branch, re.I)
        or any(not re.search(r"(?:^|[^A-Za-z0-9])(?:pr|review)[-_# ]*$", n[:m.start()], re.I) for n in ws_names for m in re.finditer(rf"(?<![A-Za-z0-9]){ticket}(?![A-Za-z0-9])", n))
        or any(not re.search(r"(?:^|\b)pr\s*$", t[:m.start()], re.I) for t in texts for m in re.finditer(rf"(?<![A-Za-z0-9])#{ticket}\b", t))
    ):
        return True
    if pr and (
        _linked_num(w.get("linkedPR")) == pr
        or any(li.get("type") == "pr" and _linked_num(li) == pr for li in items)
        or re.search(rf"(?:^|/)(?:pr[-_]?)?{pr}(?:[-_/]|$)", branch, re.I)
        or any(re.search(rf"(?<![A-Za-z0-9])(?:pr|review)[-_# ]*{pr}(?![A-Za-z0-9])", n, re.I) for n in ws_names)
        or any(re.search(rf"(?<![A-Za-z0-9])pr[-_# ]*{pr}\b", t, re.I) for t in texts)
    ):
        return True
    if lock_key:
        ek = re.escape(lock_key)
        pat = re.compile(rf"(?:\[lock:{ek}\]|(?<![A-Za-z0-9_.-])lock:{ek}(?![A-Za-z0-9_.-]))", re.I)
        pool = ws_names + [branch, w.get("comment") or ""] + texts
        return (w.get("lockKey") == lock_key or any(a.get("lockKey") == lock_key for a in agents)
                or any(n == lock_key for n in ws_names) or any(pat.search(s) for s in pool if isinstance(s, str) and s))
    return False


def live_status(w, agents):
    """Return (terminal_handle, status) when a workspace holds a live agent or untracked live PTY."""
    has_finished = False
    for a in agents:
        st = agent_state(a)
        if not st:
            continue
        if st not in FINISHED_STATES:
            return (a.get("address") or w.get("terminalHandle") or a.get("paneKey") or "unknown-terminal"), st
        has_finished = True
    if not has_finished:
        live_count = w.get("liveTerminalCount") or 0
        verdict = str(w.get("terminalVerdict") or "").strip().lower()
        if (isinstance(live_count, (int, float)) and live_count > 0) or verdict == "live" or w.get("hasLivePty") is True:
            handle = (w.get("terminalHandle") or next((a.get("address") or a.get("paneKey") for a in agents if a.get("address") or a.get("paneKey")), None) or "untracked-pty")
            detail = verdict or (f"liveTerminalCount={live_count}" if live_count > 0 else "hasLivePty=true")
            return handle, f"live-pty({detail})"
    return None


def inspect_host_scope(host_scope, env, seen, queue):
    """Validate hostScope and queue newly discovered omitted paired environments."""
    if host_scope is None:
        return None
    if not isinstance(host_scope, dict):
        return f"hostScope on {env} is not an object"
    omitted_ids = [] if host_scope.get("omittedHostIds") is None else host_scope.get("omittedHostIds")
    if not isinstance(omitted_ids, list):
        return f"hostScope.omittedHostIds on {env} is not a list"
    raw_sel = host_scope.get("omittedHostSelectors")
    if raw_sel is not None and not isinstance(raw_sel, list):
        return f"hostScope.omittedHostIds on {env} has non-list omittedHostSelectors" if omitted_ids else None
    parsed = [parse_env_selector(sel) for sel in (raw_sel or [])]
    if any(not p for p in parsed):
        return f"unparseable omittedHostSelector on {env}"
    if len(omitted_ids) > len(parsed):
        return f"{len(omitted_ids)} omittedHostIds on {env} lack parseable --environment selectors"
    for new_env in parsed:
        if new_env.lower() not in seen:
            seen.add(new_env.lower())
            queue.append(new_env)
    return None


def query_host(env, timeout):
    cmd = [shutil.which("orca") or "orca", "worktree", "ps", "--json", "--limit", "100000"] + ([] if env.lower() == "local" else ["--environment", env])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, True, f"orca worktree ps on {env} failed: {exc}"
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        return None, True, f"orca worktree ps on {env} exited {proc.returncode}: {detail[-1] if detail else 'no output'}"
    try:
        payload = json.loads(proc.stdout)
    except ValueError as exc:
        return None, False, f"orca worktree ps on {env} returned invalid JSON: {exc}"
    if not isinstance(payload, dict):
        return None, False, f"orca worktree ps on {env} returned JSON that is not an object"
    if payload.get("ok") is False:
        return None, True, f"orca worktree ps on {env} returned error: {payload.get('error')}"
    result = payload.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("worktrees"), list):
        return None, False, f"orca worktree ps on {env} missing result.worktrees"
    if result.get("truncated") is not False:
        return None, False, f"orca worktree ps on {env} returned truncated={result.get('truncated')!r}"
    return result, False, None


def parse_args(argv):
    p = argparse.ArgumentParser(description="Pre-start live-terminal clash check across Orca hosts.")
    for flag in ("--ticket", "--pr", "--lock-key", "--repo"):
        p.add_argument(flag, default="")
    for flag in ("--repo-id", "--exclude-path"):
        p.add_argument(flag, action="append", default=[])
    p.add_argument("--envs", default="local")
    p.add_argument("--timeout", type=float, default=float(os.environ.get("LIVE_CLASH_TIMEOUT") or 20))
    p.add_argument("--allow-unreachable-remote", action="store_true")
    p.add_argument("--require-env", action="append", default=[])
    try:
        return p.parse_args(argv)
    except SystemExit as exc:
        sys.exit(EXIT_CLEAN if exc.code == 0 else EXIT_FAIL)


def _fail(msg):
    print(f"VERIFICATION_FAILED: {msg}", file=sys.stderr)
    return EXIT_FAIL


def main(argv=None):
    args = parse_args(argv if argv is not None else sys.argv[1:])
    ticket, pr, lock_key = args.ticket.lstrip("#").strip(), args.pr.lstrip("#").strip(), args.lock_key.strip()
    if (ticket and not ticket.isdigit()) or (pr and not pr.isdigit()) or not (ticket or pr or lock_key):
        return _fail("provide valid --ticket, --pr, or --lock-key")
    excluded = {norm_path(p) for p in args.exclude_path if p}
    required = {e.lower() for e in args.require_env}
    queue, seen = deque(), set()
    for raw in [e.strip() for e in (args.envs or "local").split(",") if e.strip()] or ["local"]:
        if raw.lower() not in seen:
            seen.add(raw.lower())
            queue.append(raw)
    target = "/".join(x for x in (ticket and f"#{ticket}", pr and f"PR #{pr}", lock_key and f"lock:{lock_key}") if x)
    local_ok, remote_errs, clashes, failure, unseen = False, [], [], None, False
    while queue:
        env = queue.popleft()
        is_local = env.lower() == "local"
        result, retryable, err = query_host(env, args.timeout)
        if err:
            if not is_local and retryable and args.allow_unreachable_remote:
                remote_errs.append(err)
                print(f"WARNING: {env} does not answer. Live workers there are not checked for {target}.", file=sys.stderr)
                if env.lower() in required:
                    unseen = True
                    print(f"UNSEEN_ENV: {env}", file=sys.stderr)
                continue
            failure = err
            break
        local_ok = local_ok or is_local
        scope_err = inspect_host_scope(result.get("hostScope"), env, seen, queue)
        if scope_err:
            failure = scope_err
            break
        for w in result["worktrees"]:
            if not isinstance(w, dict) or w.get("botHome") or w.get("isArchived"):
                continue
            if norm_path(w.get("path")) in excluded or not matches_repo(w, args.repo, args.repo_id):
                continue
            agents = [a for top in (w.get("agents") or []) if isinstance(top, dict) for a in iter_agents(top)]
            if not matches_target(w, agents, ticket, pr, lock_key):
                continue
            live = live_status(w, agents)
            if live:
                ws_name = w.get("name") or w.get("displayName") or w.get("path") or w.get("worktreeId") or "<unknown>"
                host_label = w.get("hostId") or (w.get("environment") or {}).get("name") or env
                clashes.append(f"LIVE_CLASH: {target} active on host={host_label} workspace={ws_name} path={w.get('path') or '-'} terminal={live[0]} status={live[1]}")
    if clashes:
        print("\n".join(clashes), file=sys.stderr)
        if failure:
            _fail(failure)
        return EXIT_CLASH
    if failure:
        return _fail(failure)
    if remote_errs and not local_ok:
        return _fail("; ".join(remote_errs))
    return EXIT_UNSEEN if unseen else EXIT_CLEAN


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    sys.exit(main())
