"""In-process world for the quota watchdog cases: a fake `orca` and real Python entry points.

`World` holds what the fake Orca reports (worktrees, terminals, bots, chats, items) and replaces
`subprocess.run` for one scenario: `orca` is answered from memory (logged to orca.log, same
failure env knobs), yw_models.py and failover.py run their main() in this process, close_done.py
(a detached watcher) is not started, and anything else (`git`, `bash ask.sh`) really runs.
ask.sh's own `orca` calls hit the small stub written to <tmp>/bin/orca.
quota_watchdog.run_json, quota_watchdog_failover._run_cmd, patrol_quota._read and
yw_models_cli.subprocess.run all resolve to that one `subprocess.run`, so their own error
handling still runs. Python 3.9 stdlib only.
"""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

LOOP = Path(__file__).resolve().parent.parent
TOOLS = LOOP.parent.parent / "tools"
ROOT = Path(tempfile.mkdtemp())
HOME, BOT_HOME, BIN = ROOT / "user-home", ROOT / "home", ROOT / "bin"
for _d in (HOME, BOT_HOME, BIN, ROOT / "ws"):
    _d.mkdir(parents=True)

# Set before the imports: nothing here may read or write the real home or call the real Orca.
for _k in list(os.environ):
    if _k.startswith(("WATCHDOG_", "LOOP_", "PATROL_", "YW_")) or _k in ("FAILOVER_TOOLS", "ORCA_CLI_COMMAND"):
        del os.environ[_k]
os.environ.update(
    HOME=str(HOME), USERPROFILE=str(HOME), BOT_HOME=str(BOT_HOME), T=str(ROOT),
    PROJECTS_JSON=str(ROOT / "projects.json"), SUBMIT_WAIT_SECS="0", CLOSE_POLL_SECS="60",
    PATH=str(BIN) + os.pathsep + os.environ["PATH"],
)
(ROOT / "projects.json").write_text('{"projects": {}}', encoding="utf-8")
# Only ask.sh reaches this file: it shells out to `orca` itself.
(BIN / "orca").write_text("""#!/bin/sh
printf '%s\\n' "$*" >> "$T/orca.log"
case "$1 $2 $3" in
  "bot item set") [ -z "$BOT_ITEM_SET_FAIL" ] || { echo "bot item set failed" >&2; exit 1; } ;;
  "bot item show") exec cat "$T/item-show.json" ;;
esac
echo '{"ok":true,"result":{"items":[],"bots":[]}}'
""", encoding="utf-8", newline="\n")
(BIN / "orca").chmod(0o755)

sys.path[:0] = [str(LOOP), str(TOOLS)]
import failover  # noqa: E402
import quota_watchdog  # noqa: E402
import quota_watchdog_failover  # noqa: E402
import yw_models_cli  # noqa: E402

_REAL_RUN, OK = subprocess.run, '{"ok":true,"result":{}}'


def _done(cmd, rc=0, out="", err=""):
    return subprocess.CompletedProcess(cmd, rc, out, err)


def _flag(args, name):
    return args[args.index(name) + 1] if name in args else ""


def _call(entry, argv):
    """Run a script's main(argv) like a child process: (returncode, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = entry(argv) or 0
        except SystemExit as exc:
            rc = exc.code if isinstance(exc.code, int) else int(exc.code is not None)
            if exc.code is not None and not isinstance(exc.code, int):
                print(exc.code, file=sys.stderr)
        except failover.Fail as exc:
            print(f"failover: {exc}")
            rc = 1
        except Exception:  # noqa: BLE001 - a child process would die with a traceback
            traceback.print_exc()
            rc = 1
    return rc, out.getvalue(), err.getvalue()


class World:
    """Fresh fake Orca and fresh bot home for one scenario."""

    def __init__(self):
        self.now_ms = int(time.time() * 1000)
        for name in ("failover", "closing", "logs", "locks"):
            shutil.rmtree(BOT_HOME / name, ignore_errors=True)
        (BOT_HOME / "locks").mkdir()
        (BOT_HOME / "logs").mkdir()
        (BOT_HOME / "bot.json").write_text('{"name": "Test Bot"}', encoding="utf-8")
        self.log_file = ROOT / "orca.log"
        self.clear_log()
        self.yw_config({"preset": "claude"})
        self.worktrees = [{
            "path": self.ws("w1"), "branch": "refs/heads/feat/w1", "displayName": "W1",
            "linkedItems": [{"provider": "github", "type": "issue", "number": 10}],
            "agents": [{"state": "idle", "children": [{"state": "working", "taskTitle": "active item"}]}],
        }]
        self.truncated = None
        self.terms, self.chats, self.bots, self.automations = {}, {}, [], []
        self.item_add = 501
        self.item_status(501, "needs_you")

    def ws(self, name):
        return (ROOT / "ws" / name).as_posix()

    def yw_config(self, data):
        (HOME / ".yw-models.json").write_text(json.dumps(data), encoding="utf-8")

    def item_status(self, number, status):
        reply = {"ok": True, "result": {"item": {"number": number, "status": status}}}
        (ROOT / "item-show.json").write_text(json.dumps(reply), encoding="utf-8")

    # -- results --
    def clear_log(self):
        self.log_file.write_text("", encoding="utf-8")

    def log(self):
        return self.log_file.read_text(encoding="utf-8")

    def count(self, pattern, text=None):
        """Like `grep -c`: lines of text (default orca.log) that match pattern."""
        return sum(1 for line in (self.log() if text is None else text).splitlines() if re.search(pattern, line))

    def state(self):
        path = BOT_HOME / "logs" / "quota-watchdog-state.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def config(self):
        return json.loads((HOME / ".yw-models.json").read_text(encoding="utf-8"))

    def agent_count(self):
        return len(self.worktrees[0].get("agents") or [])

    # -- fake orca --
    def orca(self, cmd):
        args, env = cmd[1:], os.environ
        with self.log_file.open("a", encoding="utf-8") as fh:
            fh.write(" ".join(args) + "\n")
        verb = " ".join(args[:2])

        def fail(knob, message):
            return _done(cmd, 1, "", message + "\n") if env.get(knob) else None

        def reply(result):
            return _done(cmd, 0, json.dumps({"ok": True, "result": result}))

        if verb == "worktree ps":
            extra = {"truncated": False} if self.truncated is None else {"truncated": True, "totalCount": self.truncated}
            return fail("ORCA_FAIL", "orca down") or reply(dict(extra, worktrees=self.worktrees))
        if verb == "terminal read":
            handle = _flag(args, "--terminal")
            if handle == "term_new":
                return reply({"terminal": {"handle": handle, "source": "screen", "status": "running", "tail": ["> "]}})
            if handle not in self.terms:
                return _done(cmd, 1, "", f"no terminal {handle}\n")
            return reply({"terminal": {"handle": handle, "source": "screen", "status": "running",
                                       "tail": [self.terms[handle]]}})
        if verb == "bot list":
            return fail("BOT_LIST_FAIL", "bot list failed") or reply({"bots": self.bots})
        if verb == "bot chats":
            name = _flag(args, "--bot")
            if env.get("BOT_CHATS_FAIL"):
                return fail("BOT_CHATS_FAIL", "bot chats failed")
            if name in self.chats:
                return reply({"bot": name, "chats": self.chats[name]})
            error = {"id": "local", "ok": False, "_meta": {"runtimeId": None},
                     "error": {"code": "invalid_argument", "message": f"No bot named {name}"}}
            return _done(cmd, 1, json.dumps(error, indent=2))
        if verb == "automations list":
            return reply({"automations": self.automations})
        if verb == "automations edit":
            return fail("AUTOS_EDIT_FAIL", "automations edit failed") or _done(cmd, 0, OK)
        if verb == "bot item":
            if args[2] == "add":
                item = {"number": self.item_add, "status": "in_progress"}
                return fail("BOT_ITEM_ADD_FAIL", "bot item add failed") or reply({"item": item})
            if args[2] == "set":
                return fail("BOT_ITEM_SET_FAIL", "bot item set failed") or _done(cmd, 0, OK)
            if args[2] == "show":
                return _done(cmd, 0, (ROOT / "item-show.json").read_text(encoding="utf-8"))
        if verb == "agent launch":
            return reply({"launch": {"outcome": {"kind": "terminal", "handle": "term_new"}}})
        if verb == "terminal close":
            if env.get("CLOSE_REMOVES_AGENT") == "1":
                handle = _flag(args, "--terminal")
                for row in self.worktrees:
                    row["preview"] = ""
                    row["agents"] = [a for a in row.get("agents") or [] if a.get("address") != handle]
            return _done(cmd, 0, OK)
        if verb in ("terminal send", "orchestration worker-stop"):
            return _done(cmd, 0, OK)
        if verb == "orchestration worker-show":
            return reply({"dispatch": {"spec": "Resume task"}})
        if verb == "orchestration worker-start":
            return fail("START_FAIL", "worker-start error") or _done(
                cmd, 0, f"dispatchId=d_new workspace=id::{self.ws('w1')}\n")
        return _done(cmd, 99, "", "UNKNOWN: orca " + " ".join(args) + "\n")

    def run(self, cmd, **kwargs):
        """Stand-in for subprocess.run; see the module docstring."""
        if cmd[0] == "orca":
            return self.orca(cmd)
        script = next((os.path.basename(a) for a in cmd[1:] if str(a).endswith(".py")), "")
        if script == "close_done.py":
            return _done(cmd)
        entry = {"yw_models.py": yw_models_cli.main, "failover.py": failover.main}.get(script)
        if entry is None:
            return _REAL_RUN(cmd, **kwargs)
        argv = cmd[next(i for i, a in enumerate(cmd) if str(a).endswith(".py")) + 1:]
        saved = dict(os.environ)
        try:
            os.environ.update(kwargs.get("env") or {})
            return _done(cmd, *_call(entry, argv))
        finally:
            os.environ.clear()
            os.environ.update(saved)

    @contextlib.contextmanager
    def active(self, env=None):
        """Patch subprocess.run and apply env for one call, then restore both and the cwd."""
        saved_env, saved_run, cwd = dict(os.environ), subprocess.run, os.getcwd()
        try:
            os.environ.update(env or {})
            subprocess.run = self.run
            yield
        finally:
            subprocess.run = saved_run
            os.chdir(cwd)
            os.environ.clear()
            os.environ.update(saved_env)

    def precheck(self, **env):
        """quota_watchdog.py: (returncode, stripped stdout, stderr)."""
        with self.active(env):
            rc, out, err = _call(quota_watchdog.main, [])
        return rc, out.strip(), err

    def helper(self, **env):
        """quota_watchdog_failover.py: (returncode, stdout then stderr, stderr)."""
        with self.active(env):
            rc, out, err = _call(quota_watchdog_failover.main, [])
        return rc, out + err, err

    def yw_models(self, *argv):
        with self.active():
            return _call(yw_models_cli.main, list(argv))


def init_repo(path):
    """A git repo with one commit, so failover.py has git state to copy into its resume spec."""
    Path(path).mkdir(parents=True, exist_ok=True)
    git = ["git", "-C", path, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    _REAL_RUN(git + ["init", "-q", "-b", "feat/" + os.path.basename(path)], check=True)
    _REAL_RUN(git + ["commit", "--allow-empty", "-qm", "init"], check=True)


# -- shared fixtures and checks for the case files --
ANTHROPIC = "You've hit your limit · resets 11pm (America/New_York)"
THIRD_PARTY = "Third-party quota reached. Quota resets at 4pm."
CLAUDE_BOT = {"id": "b_claude", "name": "Claude Bot", "agent": "claude"}
AGY_BOT = {"id": "b_agy", "name": "Gemini Bot", "agent": "antigravity"}
AUTOMATIONS = [
    {"id": "a_new", "name": "Patrol", "agentId": "claude", "enabled": True, "bot": {"botId": "b_claude", "runsIn": "new"}},
    {"id": "a_chat", "name": "Daily Chat", "agentId": "claude", "enabled": True, "bot": {"botId": "b_claude", "runsIn": "chat"}},
    {"id": "a_qw", "name": "Quota watchdog", "agentId": "antigravity", "enabled": True,
     "bot": {"botId": "b_claude", "runsIn": "new",
             "agentSetup": {"agent": "antigravity", "launch": {"model": "gemini-pro-orchestrator-neon"}}}},
]
CASES, FAILED = [], []


def case(fn):
    """Register fn(world) as one scenario."""
    CASES.append(fn)
    return fn


def check(label, got, want):
    if got == want:
        print("ok   " + label)
    else:
        print(f"FAIL {label}: want {want!r}, got {got!r}")
        FAILED.append(label)


def chat(w, cid, said, ago_ms=60000, home=True, title="Home", **extra):
    entry = {"id": cid, "title": title, "home": home, "closed": False, "lastSaid": said}
    if ago_ms is not None:
        entry["lastActivityAt"] = w.now_ms - ago_ms
    entry.update(extra)
    return entry


def world():
    """Two healthy bots, three automations, no stopped terminal."""
    w = World()
    w.bots, w.automations = [CLAUDE_BOT, AGY_BOT], AUTOMATIONS
    w.chats = {"Claude Bot": [chat(w, "c_home", "All clear.")], "Gemini Bot": [chat(w, "g_home", "All clear.")]}
    return w


def hit_chat(w, bot="Claude Bot", cid="c_home", said=ANTHROPIC, **extra):
    w.chats[bot] = [chat(w, cid, said, **extra)]


def only_agy(w):
    w.bots, w.automations = [AGY_BOT], []


def row(w, name, preview, agent_type, term, dispatch, state="idle", label=None, **extra):
    agent = dict({"agentType": agent_type, "state": state, "address": term, "dispatchId": dispatch}, **extra)
    return {"path": w.ws(name), "branch": "refs/heads/feat/" + name, "displayName": label or name.upper(),
            "preview": preview, "agents": [agent]}


def stop_w1(w):
    """The worker in w1 sits at the Claude limit banner."""
    w.worktrees = [row(w, "w1", ANTHROPIC, "claude", "term_w1", "d_w1", taskTitle="Work #1")]
    w.terms["term_w1"] = ANTHROPIC


def stop_third_party(w):
    w.worktrees = [row(w, "w1", THIRD_PARTY, "antigravity", "term_tp", "d_tp", model="claude-sonnet-5-5-high")]
    w.terms["term_tp"] = THIRD_PARTY


def run_cases():
    """Run every registered case in a fresh world; exit status 1 when any check failed."""
    try:
        for name in ("w1", "review-10"):
            init_repo((ROOT / "ws" / name).as_posix())
        for fn in CASES:
            try:
                fn(world())
            except Exception:  # noqa: BLE001 - one broken scenario must not hide the others
                traceback.print_exc()
                check(fn.__name__ + " ran to the end", "raised", "completed")
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
    return 1 if FAILED else 0
