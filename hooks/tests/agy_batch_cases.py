#!/usr/bin/env python3
"""Parity cases for agy-pre-dispatch-selftest.py: one call, with the shared worker and with one process for each guard.

The rows in REAL get the second way from the off switch: each guard is a new Python. The other rows get it
from agy_fork_worker.py: each guard is a fork of a warm Python, which is much faster. Windows has no fork,
so there each row uses the off switch.

The hooks folder is a copy of the real one. Each Python guard in the copy gets one
more line that writes its name and process ID to a log. HOME, the repos, `gh` and
`orca` are fakes. All names are invented. No network.
"""
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agy_plain_copy import ROOT

sys.path.insert(0, str(ROOT / "agy"))
import installed  # noqa: E402

GUARDS = {  # each Python guard that mode `pre` starts from the hooks folder
    "bot-delegation-guard.py", "model-rule.py", "no-write-guard.py", "no-ai-attribution.py", "branch-name-guard.py",
    "require-code-review.py", "slack-language.py", "zsh-trap-guard.py", "tmp-body-guard.py",
    "issue-template-guard.py", "pr-template-guard.py", "pii-env-guard.py", "bot-handover.py", "loop1-plan-guard.py",
    "bot-relay-sync-guard.py", "needs-you-atomicity-guard.py", "no-email-send.py", "light-mode-only.py",
    "memory-write-guard.py", "run-length-guard.py", "chrome-keychain-guard.py"}
REAL = {  # the rows that start each guard as a new Python. Together they start each guard of the list
    "a text outside ASCII", "a fork", "a dark theme", "a bad memory line", "a Slack post, the repo turns the rule on",
    "a bundled needs-you card"}
FORK_WORKER = Path(__file__).resolve().with_name("agy_fork_worker.py")
MAIN = '\nif __name__ == "__main__":\n'
LOG = """    import os
    with open(os.environ['YW_TEST_LOG'], 'a') as _log:
        _log.write('%s %%d\\n' %% os.getpid())
"""
LISTED = "example-org/public-tool"
EMAIL = "bob.smith" + "@" + "sampleorg.edu"
FOOTER = "x\n\nCo-Authored-By: Claude <noreply" + "@" + "anthropic.com>"
HAN = "\u4f60\u597d\u4e16\u754c"


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                    "-c", "core.hooksPath=", *args], check=True, capture_output=True)


class World:
    """The folders and the environment that each case uses."""

    def __init__(self, tmp):
        self.tmp, self.home, self.repo, self.strict = tmp, tmp / "home", tmp / "repo", tmp / "strict"
        self.bot, self.boss = (self.home / ".orca" / "bots" / name for name in ("helper", "chief"))
        self.tree, self.plugin = tmp / "tree", tmp / "plugin"
        for part in ("hooks", "tools", "skills/orca-bot"):
            shutil.copytree(ROOT / part, self.tree / part, ignore=shutil.ignore_patterns("tests", "__pycache__"))
        for name in GUARDS:
            path = self.tree / "hooks" / name
            code = path.read_text(encoding="utf-8")
            if MAIN not in code:
                raise AssertionError(f"{name} has no main block to put the log line in")
            put(path, code.replace(MAIN, MAIN + LOG % name))
        for name in installed.COPIED:
            put(self.plugin / name, (ROOT / "agy" / name).read_text(encoding="utf-8"))
        put(self.plugin / "paths.json", json.dumps({
            "hooks": str(self.tree / "hooks"), "claude_hooks_dir": str(tmp / "none"), "english_only": None,
            "state": str(tmp / "state")}))
        self._files()

    def _files(self):
        for repo in (self.repo, self.strict):
            repo.mkdir()
            git(repo, "init", "-q", "-b", "main")
            git(repo, "remote", "add", "origin", "https://github.com/acme/demo.git")
            git(repo, "commit", "-q", "--allow-empty", "-m", "base")
            git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
            git(repo, "checkout", "-q", "-b", "feat/x")
        put(self.repo / ".env", "A=1\n")
        put(self.repo / "msg.txt", FOOTER)
        put(self.strict / ".handrail.toml", "[rules]\nslack_language = true\nodd_name = true\n")
        put(self.home / ".handrail.toml", '[orca_bot]\nboss_bot = "chief"\n'
            f'[no_write]\nrepos = ["{LISTED}"]\n')
        for folder in (self.bot, self.boss):
            put(folder / "bot.json", json.dumps({"name": folder.name}))
            put(folder / "SOUL.md", "soul\n")
            put(folder / "MEMORY.md", "# Memory\n\n- [FACT] first\n")
        (self.bot / "link.md").symlink_to(self.bot / "MEMORY.md")
        put(self.home / "code" / "demo-repo" / "a.py", "x = 1\n")
        put(self.tmp / "turn.jsonl", "".join(json.dumps(line) + "\n" for line in (
            {"type": "user", "uuid": "u1", "message": {"role": "user", "content": "look"}},
            {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}})))
        put(self.tmp / "bin" / "gh", "#!/bin/sh\nexit 1\n").chmod(0o755)
        items = {"result": {"items": [{"number": 7, "title": "t", "status": "needs_you"}], "nextCursor": None}}
        put(self.tmp / "bin" / "orca", f"#!/bin/sh\necho '{json.dumps(items)}'\n").chmod(0o755)

    def environment(self, folder, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(
            ("ORCA_", "YW_", "AGY_", "ANTIGRAVITY_", "GH_", "GIT_", "CLAUDE_", "SKIP_"))}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home), YW_TEST_LOG=str(folder / "log"),
                   AGY_STATE=str(folder / "state"), GH_HOST="invalid.invalid", GH_TOKEN="x",
                   ORCA_CLI_COMMAND=str(self.tmp / "bin" / "orca"), YW_ISSUE_TEMPLATE_NO_REMOTE="1",
                   YW_PR_TEMPLATE_NO_REMOTE="1", PATH=str(self.tmp / "bin") + os.pathsep + env.get("PATH", ""))
        return dict(env, **extra)

    def forks(self):
        """The command of mode `pre` with agy_fork_worker.py as its worker."""
        hook, worker = str(self.plugin / "hook.py"), [sys.executable, str(FORK_WORKER), str(self.tmp / "bytecode")]
        return [sys.executable, "-c", f"import runpy, sys; sys.path[0] = {str(self.plugin)!r}; import pre_dispatch; "
                f"pre_dispatch.WORKER = {worker!r}; sys.argv = [{hook!r}, 'pre']; "
                f"runpy.run_path({hook!r}, run_name='__main__')"]

    def run(self, folder, call, cwd, command=None, **extra):
        """One run of mode `pre`: (what it answers, the log of the guards, the ID of the adapter)."""
        shutil.rmtree(folder, ignore_errors=True)  # the state of a bot chat is new in each run
        folder.mkdir(parents=True)
        data = {"conversationId": "t", "cwd": str(cwd), "toolCall": call,
                "transcriptPath": str(self.tmp / "turn.jsonl")}
        command = command or [sys.executable, str(self.plugin / "hook.py"), "pre"]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=self.environment(folder, **extra), cwd=str(self.tmp)) as adapter:
            out, err = adapter.communicate(json.dumps(data).encode("utf-8"), timeout=90)
        log = folder / "log"
        started = [line.split() for line in log.read_text().splitlines()] if log.exists() else []
        return (adapter.returncode, out, err), started, adapter.pid


def shell(command, cwd=None):
    return {"name": "run_command", "args": dict({"CommandLine": command}, **({"Cwd": str(cwd)} if cwd else {}))}


def write(path, text):
    return {"name": "write_file", "args": {"Path": str(path), "Content": text}}


def workflow(script):
    return {"name": "run_workflow", "args": {"Script": script}}


def cases(w):
    """(label, the guard that must deny or None for an allow, the call, its folder)."""
    repo, bot = w.repo, w.bot
    footer, pii = "no-ai-attribution.py", "pii-env-guard.py"
    in_repo = [
        ("a plain echo", None, shell("echo hi")),
        ("git status", None, shell("git status")),
        ("a text outside ASCII", None, shell(f"echo {HAN} \U0001f389")),
        ("a folder that does not exist", None, shell("echo hi", w.tmp / "missing")),
        ("a plain commit", None, shell('git commit -m "x"')),
        ("a tool with no guard of its own", None, {"name": "view_file", "args": {"Path": "a.py"}}),
        ("a mail search", None, {"name": "mcp__gmail__search_threads", "args": {"q": "x"}}),
        ("a plain workflow", None, workflow("print(1)")),
        ("a plain file", None, write(repo / "a.py", "x = 1\n")),
        ("a plain style file", None, write(repo / "a.css", f"/* {HAN} */")),
        ("a fork", "model-rule.py", {"name": "invoke_subagent", "args": {"TypeName": "fork", "Prompt": HAN}}),
        ("a footer", footer, shell(f'git commit -m "{FOOTER}"')),
        ("a footer in a file, split program name", footer, shell("g''it commit -F msg.txt")),
        ("a footer, split subcommand", footer, shell(f"git c''ommit -m '{FOOTER}'")),
        ("a footer in a workflow", footer, workflow(f"git commit -m '{FOOTER}'")),
        ("a workflow that runs git status", None, workflow("import subprocess\nsubprocess.run(['git', 'status'])")),
        ("a forced push in a workflow", "git-safety-guard.sh",
         workflow("import os\nos.system('git push --force origin main')")),
        ("a worker start in a workflow", "model-rule.py",
         workflow("import os\nos.system('orca orchestration worker-start --agent claude --spec x')")),
        ("a branch with no plan in a workflow", "loop1-plan-guard.py",
         workflow("import subprocess as s\ns.run(['git', 'checkout', '-b', 'fix/6-short-branch-name'])")),
        ("a forced push", "git-safety-guard.sh", shell("git push --force origin main")),
        ("a forced push on line two", "git-safety-guard.sh", shell("git status\ngit push --force origin main")),
        ("a bad branch name", "branch-name-guard.py", shell("git checkout -b Bad_Name")),
        ("a bad worktree name", "branch-name-guard.py", shell("$ORCA_CLI_COMMAND worktree create --name x")),
        ("a merge in an unknown folder", "require-code-review.py", shell('cd "$DIR" && gh pr merge 1')),
        ("a Slack post, the rule is off", None, shell(f"orca slack post '#general' --text '{HAN}'")),
        ("a zsh trap", "zsh-trap-guard.py", shell("for v in $VAR; do :; done")),
        ("a loop over seeds", "run-length-guard.py", shell("for s in 1 2 3; do ./run_test --seed $s; done")),
        ("a shared body file", "tmp-body-guard.py", shell("gh pr create --body-file /tmp/b.md")),
        ("an issue with no body", "issue-template-guard.py", shell("gh issue create -t x")),
        ("a pull request with no body", "pr-template-guard.py", shell("gh pr create -t x")),
        ("a secret file", pii, shell("git add -f .env")),
        ("an email address, split program name", pii, shell(f"g''it commit -m {EMAIL}")),
        ("an email address in a file", pii, write("/yw-none/a.md", f"mail {EMAIL}\n")),  # /tmp is exempt
        ("a branch with no plan", "loop1-plan-guard.py", shell("git checkout -b fix/6-short-branch-name")),
        ("mail by curl", "no-email-send.py", shell("curl smtp://smtp.gmail.com")),
        ("mail by a tool", "no-email-send.py", {"name": "mcp__gmail__send_message", "args": {"to": "x"}}),
        ("a dark theme", "light-mode-only.py",
         write(repo / "a.css", f"/* {HAN} */ @media (prefers-color-scheme: dark) {{}}")),
        ("a bundled needs-you card", "needs-you-atomicity-guard.py",
         shell("orca bot item set 7 --status needs-you --ask 'Keep A? Or pick B?'")),
    ]
    return [(*row, repo) for row in in_repo] + [
        ("a Slack post, the repo turns the rule on", "slack-language.py",
         shell(f"orca slack post '#general' --text '{HAN}'"), w.strict),
        ("a repo config with an odd name", None, shell("echo hi"), w.strict),
        ("a bot writes in a code repo", "bot-delegation-guard.py",
         write(w.home / "code" / "demo-repo" / "a.py", "x"), bot),
        ("a write to a listed repo", "no-write-guard.py", shell(f"gh issue comment 1 -R {LISTED} --body hi"), bot),
        ("a new chat with a reply owed", "bot-handover.py", shell("orca bot new-chat"), bot),
        ("a bad memory line", "memory-write-guard.py", write(bot / "MEMORY.md", "- no tag\n"), bot),
        ("a bad memory line through a link", "memory-write-guard.py", write(bot / "link.md", "- no tag\n"), bot),
        ("a message with an open item", "bot-relay-sync-guard.py",
         shell("orca orchestration send --to bot:peer --type handoff --subject s"), w.boss),
    ]


def wanted(guard, run):
    """True when `run` is an allow (guard None), or a deny that `guard` gave."""
    (status, out, _), started, _ = run
    if guard is None:
        return (status, out) == (0, b"")
    answer = json.loads(out) if out.strip() else {}
    last = "no-ai-attribution.py" if guard.endswith(".sh") else guard  # only the Python guards write the log
    return (status == 0 and answer.get("decision") == "deny" and "adapter failed" not in answer["reason"]
            and bool(started) and started[-1][0] == last)


def parity(tmp, check):
    """Each case: the same bytes both ways, one process with the worker, then one process for each guard."""
    world = World(tmp)
    table = cases(world)

    def one(numbered):
        """Check one row: (the guards that ran, those of them that had a real start of their own)."""
        number, (label, guard, call, cwd) = numbered
        folder = tmp / f"case-{number}"
        batch = world.run(folder, call, cwd)
        off = label in REAL or os.name == "nt"
        if off:
            alone = world.run(folder, call, cwd, YW_AGY_SUBPROCESS_GUARDS="1")
        else:
            alone = world.run(folder, call, cwd, command=world.forks())
        check(f"parity, {label}: {'allow' if guard is None else 'deny by ' + guard}", wanted(guard, alone), alone)
        check(f"parity, {label}: the same status and bytes", batch[0] == alone[0], (batch[0], alone[0]))
        names, ids = [name for name, _ in batch[1]], {pid for _, pid in batch[1]}
        check(f"parity, {label}: the same guards in the same order", names == [name for name, _ in alone[1]],
              (batch[1], alone[1]))
        check(f"parity, {label}: the guards share one process", len(ids) == 1 and str(batch[2]) not in ids, batch[1])
        check(f"parity, {label}: {'with the off switch ' if off else ''}each guard has its own process",
              len({pid for _, pid in alone[1]}) == len(alone[1]) > 0, alone[1])
        return set(names), {name for name, _ in alone[1]} if off else set()

    with ThreadPoolExecutor(os.cpu_count() or 4) as pool:
        rows = list(pool.map(one, enumerate(table)))
    seen, real = (set().union(*names) for names in zip(*rows))
    check("parity: at least 25 cases", len(table) >= 25, len(table))
    check("parity: each guard of the list ran", seen == GUARDS, GUARDS ^ seen)
    check("parity: each guard of the list had a real start of its own", real == GUARDS, GUARDS ^ real)
