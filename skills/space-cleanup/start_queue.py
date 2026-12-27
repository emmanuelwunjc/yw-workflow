#!/usr/bin/env python3
"""Wait notes for starts that find this computer busy while no remote host can take them.

usage: start_queue.py check|done [--repo <owner/name>] [--ticket <n|pr-<n>>] [--pr <n>] [--spec <file>]
                                 [--lock-key <key>] [--bot-home <folder>]
       start_queue.py list | drop <key>
`check` exits 0 when the start may continue and 13 when it must wait. A check that cannot be done continues
with a warning. A note holds no command: cleanup.py sends the bot a message, and the bot does the start.
Callers apply the limit on agents in work (live_limit.py, exit 12) first, and only for a start on this computer.
Settings: queue_* in config.json, with config.local.json over it. `queue_load_per_core` 0 turns the queue off.
A start waits when no enabled host of host_pool.py can take work: each is full, busy, silent or unreadable.
With no enabled host (`remote_hosts` and `queue_remote_environment`), `check` warns and continues, except after a
failed remote start.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "orca" / "loop")]
import host_pool  # noqa: E402
import live_limit  # noqa: E402
import state_io  # noqa: E402
from close_done import orca  # noqa: E402

WAIT = 13
LIVE_CLASH = HERE.parents[1] / "orca" / "loop" / "live_clash.py"


def settings(cfg=None):
    cfg = cfg or live_limit.read_object(Path(os.environ.get("SPACE_CLEANUP_CONFIG") or HERE / "config.json"))
    local = Path(os.path.expanduser(cfg["state_dir"])) / "config.local.json"
    return {**cfg, **live_limit.read_object(local)} if os.path.lexists(local) else cfg


def timeout(cfg):
    return cfg.get("agent_count_timeout_seconds", live_limit.DEFAULT_TIMEOUT_SECONDS)


def load():
    return os.getloadavg()[1] / os.cpu_count()  # the 5-minute load for each core


def identify(repo="", ticket="", pr="", spec="", lock_key=""):
    """(key, note fields). With a PR the key names the spec file too, so two reviewers keep two notes."""
    ticket = ticket.lstrip("#")
    if ticket.startswith("pr-"):
        ticket, pr = "", ticket[3:]
    spec = os.path.abspath(spec) if spec else ""
    key = (f"{repo} pr-{pr} {os.path.basename(spec)}".strip() if repo and pr else
           f"{repo}#{ticket}" if repo and ticket else f"lock:{lock_key}" if lock_key else "")
    return key, {"key": key, "repo": repo, "ticket": ticket, "pr": pr, "spec": spec, "lock_key": lock_key}


def note_path(cfg, key):
    return Path(os.path.expanduser(cfg["state_dir"])) / "queue" / f"{quote(key, safe='')}.json"


def notes(cfg):
    """Each note, oldest first. A broken file is skipped with a line."""
    found = []
    for path in Path(os.path.expanduser(cfg["state_dir"]), "queue").glob("*.json"):
        try:
            found.append(live_limit.read_object(path))
        except (OSError, ValueError) as why:
            print(f"queue note not read: {why}", file=sys.stderr)
    return sorted(found, key=lambda n: n.get("created") or 0)


def save(cfg, note):
    path = note_path(cfg, note["key"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.with_suffix(".tmp").write_text(json.dumps(note))
    path.with_suffix(".tmp").replace(path)


def drop(cfg, key):
    try:
        note_path(cfg, key).unlink()
        return True
    except FileNotFoundError:
        return False


def waiting(cfg):
    lines = []
    for n in notes(cfg):
        minutes = int((time.time() - n["created"]) // 60)
        lines.append(f"WAITING {n['key']} bot={n['bot']} age={minutes // 60}h{minutes % 60:02}m reason={n['reason']}")
    return "\n".join(lines)


def bot_name(bot_home):
    for folder in filter(None, (bot_home, ".")):
        try:
            return live_limit.read_object(Path(folder, "bot.json"))["name"]
        except (OSError, ValueError, KeyError):
            continue
    return None


def silent(cfg):
    """Why no remote host can take work, or "" when one can."""
    if os.environ.get("YW_REMOTE_FAILED") == "1":  # first: no host is asked again
        return f"{cfg.get('queue_remote_environment') or 'the remote host'} does not answer"
    return host_pool.all_remotes_unavailable(cfg, timeout(cfg))


def _check(writer, bot_home, fields):
    cfg = settings()
    limit = cfg.get("queue_load_per_core", 0)
    if not limit:
        return 0
    if os.environ.get("YW_REMOTE_FAILED") != "1" and not host_pool.enabled_hosts(cfg):
        print(f"WARNING: {host_pool.no_hosts(cfg)}, so no wait for a busy computer. Set a host in {cfg['state_dir']}/config.local.json.")
        return 0
    repo = fields.get("repo") or os.environ.get("GH_REPO") or ""
    exempt = {e.lower() for e in cfg.get("exempt_projects", [])}
    if repo.lower() in exempt or (exempt and not repo):
        return 0
    try:
        alive = float((state_io.state_dir(cfg) / "last_precheck").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        alive = 0
    if time.time() - alive > cfg["queue_drain_max_age_minutes"] * 60:
        print("WARNING: Space cleanup is off or old. No queue. The start continues.")
        if waiting(cfg):
            print(waiting(cfg))
        return 0
    busy = load()
    why = silent(cfg) if busy > limit else ""
    if not why:
        return 0
    key, note = identify(**fields)
    if not key:
        print("WARNING: no key for a wait. The start continues.")
        return 0
    reason = f"load {busy:.1f} for each core (limit {limit}) and {why}"
    bot = bot_name(bot_home)
    if not bot:
        print(f"REFUSED (exit {WAIT}): {reason}. No note is kept and nothing starts this by itself. Start it again later.")
        return WAIT
    if not note_path(cfg, key).exists():
        save(cfg, {**note, "bot": bot, "writer": writer, "reason": reason, "created": time.time(), "sent": None})
    print(f"WAIT {key}: {reason}. You get a message when there is room.\n{waiting(cfg)}")
    return WAIT


def check(writer="helper", bot_home="", **fields):
    if os.environ.get("YW_WAIT_CHECKED") == "1":
        return 0
    try:
        return _check(writer, bot_home or os.environ.get("BOT_HOME") or "", fields)
    except Exception as why:  # a broken check must never stop a start
        print(f"WARNING: the wait check failed: {why}. The start continues.")
        return 0
    finally:
        sys.stdout.flush()


def done(**fields):
    """A start of this key succeeded."""
    try:
        key = identify(**fields)[0]
        if key:
            drop(settings(), key)
    except Exception as why:
        print(f"queue note not removed: {why}", file=sys.stderr)


def gh(*args):
    out = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=True)
    return json.loads(out.stdout)


def stale(cfg, note):
    """Why this note has nothing left to wait for, or None. A failed read keeps the note."""
    repo, ticket, pr = note["repo"], note["ticket"], note["pr"]
    try:
        if pr:  # no live_clash.py here: it matches each worker on the PR, not one spec
            return "PR is closed" if gh("pr", "view", pr, "-R", repo, "--json", "state")["state"] != "OPEN" else None
        flags = [x for flag, value in (("--ticket", ticket), ("--lock-key", note["lock_key"]), ("--repo", repo))
                 if value for x in (flag, value)]
        clash = subprocess.run([sys.executable, str(LIVE_CLASH), "--allow-unreachable-remote", *flags],
                               capture_output=True, timeout=timeout(cfg) * 3)
        if clash.returncode == 10:
            return "a live worker has it"
        if ticket and repo:
            if gh("issue", "view", ticket, "-R", repo, "--json", "state")["state"] == "CLOSED":
                return "ticket is closed"
            # A helper note stays with an open PR: the helper does not know a fix from a review.
            if note["writer"] == "start.sh":
                prs = gh("pr", "list", "-R", repo, "--state", "open", "--limit", str(cfg["pr_list_limit"]), "--json", "closingIssuesReferences")
                if any(str(i["number"]) == ticket for p in prs for i in p.get("closingIssuesReferences") or []):
                    return "ticket has an open PR"
    except Exception as why:
        print(f"queue note {note['key']} not checked: {why}", file=sys.stderr)
    return None


def room(cfg):
    if load() > cfg["queue_load_per_core"]:
        return False
    limit = cfg.get("live_agents_max", 0)
    try:
        return not limit or live_limit.agents_in_work(timeout(cfg)) < limit
    except Exception:  # as live_limit.py: a broken count does not stop a start
        return True


def due(cfg):
    """The notes that may get a message, oldest first."""
    cfg = settings(cfg)
    if not cfg.get("queue_load_per_core", 0):
        return []
    again = time.time() - cfg["queue_resend_hours"] * 3600
    return [n for n in notes(cfg) if not n.get("sent") or n["sent"] < again]


def ready(cfg):
    cfg = settings(cfg)
    again = time.time() - cfg.get("queue_resend_hours", 0) * 3600  # a failed send does not wake a run again before this
    return any((n.get("failed") or 0) < again for n in due(cfg)) and room(cfg)


def message(cfg, note):
    lines = [f"Room now, start {note['key']}", f"Repo: {note['repo'] or '-'}"]
    lines += [f"{label}: {prefix}{note[field]}" for field, label, prefix in
              (("ticket", "Ticket", "#"), ("pr", "PR", "#"), ("lock_key", "Lock key", "")) if note[field]]
    if note["spec"]:
        lines.append(f"Spec file: {note['spec']}" + ("" if os.path.isfile(note["spec"]) else " (the file is gone)"))
    return "\n".join(lines + [waiting(cfg)])


def _issue_labels(repo, ticket):
    data = gh("issue", "view", str(ticket), "-R", repo, "--json", "labels")
    return {lbl["name"] for lbl in (data.get("labels") or []) if isinstance(lbl, dict) and lbl.get("name")}


def priority_rank(note, labels):
    """Index in labels for a note, or len(labels) when unlabelled, without repo/ticket, or unreadable."""
    repo, ticket, pr = note.get("repo"), note.get("ticket"), note.get("pr")
    if not repo or (not pr and not ticket):
        return len(labels)
    try:
        if pr:
            refs = gh("pr", "view", pr, "-R", repo, "--json", "closingIssuesReferences").get("closingIssuesReferences") or []
            names = set()
            for ref in refs:
                if ref.get("number"):
                    home = ref.get("repository")
                    names |= _issue_labels(f"{home['owner']['login']}/{home['name']}" if home else repo, ref["number"])
        else:
            names = _issue_labels(repo, ticket)
    except Exception as why:
        print(f"queue note {note['key']} priority not read: {why}", file=sys.stderr)
        return len(labels)
    return min((labels.index(name) for name in names if name in labels), default=len(labels))


def notice(cfg):
    """Drop what no longer waits, then send one message, for the highest-priority oldest due note, so the load can settle.
    A note whose message failed goes behind the others, so one bot that is gone does not stop the queue."""
    cfg = settings(cfg)
    if not cfg.get("queue_load_per_core", 0):
        return
    for note in notes(cfg):
        why = stale(cfg, note)
        if why and drop(cfg, note["key"]):
            print(f"QUEUE drop {note['key']}: {why}")
    due_notes = due(cfg)
    if not due_notes or not room(cfg):
        return
    labels = cfg.get("queue_priority_labels") or []
    if labels and len(due_notes) >= 2:
        order = sorted(due_notes, key=lambda n: (n.get("failed") or 0, priority_rank(n, labels), n.get("created") or 0))
        if not room(cfg):  # the label reads take time, so the load can be high by now
            return
    else:
        order = sorted(due_notes, key=lambda n: n.get("failed") or 0)
    note = order[0]
    try:  # the sender is this session, so keep its Orca variables
        orca("orchestration", "send", "--to", f"bot:{note['bot']}", "--type", "handoff",
             "--subject", f"Room now, start {note['key']}", "--body", message(cfg, note), env=None)
    except Exception as why:
        print(f"FAILED queue message {note['key']}: {why}")
        save(cfg, {**note, "failed": time.time()})
        return
    save(cfg, {**note, "sent": time.time(), "failed": None})
    print(f"QUEUE sent {note['key']} to {note['bot']}")


def main(argv):
    parser = argparse.ArgumentParser(description="Wait notes for starts on a busy computer.")
    parser.add_argument("action", choices=("check", "done", "list", "drop"))
    parser.add_argument("key", nargs="?")
    for flag in ("--repo", "--ticket", "--pr", "--spec", "--lock-key", "--bot-home"):
        parser.add_argument(flag, default="")
    parser.add_argument("--writer", default="start.sh")
    args = parser.parse_args(argv)
    fields = {"repo": args.repo, "ticket": args.ticket, "pr": args.pr, "spec": args.spec, "lock_key": args.lock_key}
    if args.action == "check":
        return check(args.writer, args.bot_home, **fields)
    if args.action == "done":
        done(**fields)
        return 0
    if args.action == "list":
        print(waiting(settings()))
        return 0
    return 0 if args.key and drop(settings(), args.key) else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    sys.exit(main(sys.argv[1:]))
