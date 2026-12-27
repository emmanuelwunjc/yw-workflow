#!/usr/bin/env python3
"""Self-test for hooks/run-length-guard.py (#1123).

The guard gets command text only. No command in this file runs.

Run: python3 hooks/tests/run-length-guard-selftest.py
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import guard_harness
from fork_run import forker
from guard_harness import FAILED, ROOT, check, drain, git
from stdin_fault import warm

sys.path.insert(0, str(ROOT / "agy"))
import installed  # noqa: E402

HOOKS = ROOT / "hooks"
PYCACHE = tempfile.mkdtemp()
atexit.register(shutil.rmtree, PYCACHE, True)  # a fork ends with os._exit, so only the test process does this
FORK = forker(PYCACHE) if hasattr(os, "fork") else None  # Windows has no fork
STARTED = set()  # the guard folders that had a real start
MARK = "BLOCKED: run-length rule."
SEEDS = "for s in $(seq 1 200); do python3 fuzz_parser.py --seed $s; done"
INLINE = "import subprocess\nfor seed in range(300):\n    subprocess.run(['python3', 'test_parser.py', '--seed', str(seed)])\n"

# (command, a word that the reason must hold)
REFUSED = [
    # the table of the ticket
    (SEEDS, "seed"),
    ("seq 1 50 | xargs -P 8 -I{} python3 test_parser.py --seed {}", "seed"),
    ("python3 test_parser.py --seed 1; python3 test_parser.py --seed 2", "seed"),
    ("while true; do ./fuzz_target; done", "fuzz"),
    (f'python3 -c "{INLINE}"', "Python"),
    (f"python3 - <<'PY'\n{INLINE}PY", "Python"),
    ("go test -fuzz=FuzzParse ./parser", "-fuzztime"),
    ("go test -fuzz=FuzzParse -fuzztime=5m ./parser", "60"),
    ("./fuzz_target -max_total_time=600", "60"),
    # other forms of a seed loop
    ("for s in {1..200}\ndo\n  python3 test_parser.py --seed=${s}\ndone", "seed"),
    ("for s in 1 2 3; do SEED=$s python3 test_parser.py; done", "seed"),
    ("for seed in 1 2 3; do python3 test_parser.py $seed; done", "seed"),
    ("for s in $(cat seeds.txt); do ./run_test --seed $s; done", "seed"),
    ("for ((i=0; i<200; i++)); do python3 test_parser.py --seed $i; done", "seed"),
    ("for i in $(seq 9); do python3 test_parser.py --seed $RANDOM; done", "seed"),
    ("for i in $(seq 9); do s=$((i * 7)); python3 test_parser.py --seed $s; done", "seed"),
    ("i=0; while [ $i -lt 200 ]; do python3 test_parser.py --seed $i; i=$((i+1)); done", "seed"),
    ("seq 1 200 | while read -r s; do python3 test_parser.py --seed $s; done", "seed"),
    ("for s in 1 2; do for f in a_test.py b_test.py; do python3 $f --seed $s; done; done", "seed"),
    ("for s in $(seq 1 200); do bash -c \"python3 test_parser.py --seed $s\"; done", "seed"),
    ("bash <<'SH'\n" + SEEDS + "\nSH", "seed"),
    ("cd parser && timeout 50 bash -c '" + SEEDS + "'", "seed"),
    ("seq 50 | xargs -n1 python3 test_parser.py --seed", "seed"),
    ("seq 50 | xargs -I% sh -c 'python3 test_parser.py --seed %'", "seed"),
    ("seq 50 | parallel -j 8 'python3 test_parser.py --seed {}'", "seed"),
    ("parallel python3 test_parser.py --seed {} ::: 1 2 3", "seed"),
    ("python3 test_parser.py --seed 1 & python3 test_parser.py --seed 2 &", "seed"),
    ("python3 test_parser.py --seeds 200", "seed"),
    ("python3 test_parser.py --seeds 1,2,3", "seed"),
    # what `echo` and `printf` print can be more than one value, also from one quoted argument
    ("echo '1 2 3' | xargs -n1 python3 test_parser.py --seed", "seed"),
    ('echo "1 2 3" | xargs -n1 -I{} python3 test_parser.py --seed {}', "seed"),
    ("printf '1\\n2\\n3\\n' | while read -r s; do python3 test_parser.py --seed $s; done", "seed"),
    ("echo -e '1\\n2' | while read -r s; do python3 test_parser.py --seed $s; done", "seed"),
    ("printf '1\n2\n' | xargs -n1 python3 test_parser.py --seed", "seed"),
    ("echo 1,2,3 | xargs -d, -n1 python3 test_parser.py --seed", "seed"),
    ("printf '1 2' | parallel python3 test_parser.py --seed {}", "seed"),
    ('echo "$SEEDS" | xargs -n1 python3 test_parser.py --seed', "seed"),
    ('echo "7 $(seq 1 1)" | xargs -n1 python3 test_parser.py --seed', "seed"),
    ("printf '%s\\n' 1 2 3 | xargs -n1 ./fuzz_target", "fuzz"),
    ("echo '1 2 3' | xargs -n1 ./fuzz_target", "fuzz"),
    ("for i in $(echo 1 2 3); do ./fuzz_target; done", "fuzz"),
    # `-c` in a group of flags or after a flag with a value, and an exported seed
    ("bash -ce '" + SEEDS + "'", "seed"),
    ("bash -o pipefail -c '" + SEEDS + "'", "seed"),
    ("for s in 1 2 3; do export SEED=$s; python3 test_parser.py; done", "seed"),
    # other fuzz loops
    ("for i in $(seq 1 200); do ./fuzz_target; done", "fuzz"),
    ("for i in $(seq 200); do go test -fuzz=FuzzParse -fuzztime=10s ./parser; done", "fuzz"),
    ("while :; do timeout 5 ./fuzz_target; done", "fuzz"),
    ("until false; do python3 fuzz_parser.py; done", "fuzz"),
    # inline Python that starts processes through a function or a pool
    ("python3 - <<'PY'\nimport os\ndef one(n):\n    os.system(f'./t --seed {n}')\nfor n in range(99):\n    one(n)\nPY", "Python"),
    ("python3 - <<'PY'\nimport subprocess\nfrom multiprocessing import Pool\ndef one(seed):\n"
     "    subprocess.run(['./t', str(seed)])\nwith Pool(8) as p:\n    p.map(one, range(99))\nPY", "Python"),
    ("python3 - <<'PY'\nimport subprocess\nwhile True:\n    subprocess.run(['./fuzz_target'])\nPY", "Python"),
    ("python3 -c 'import subprocess\n[subprocess.run([f, str(seed)]) for f in [\"./t\"] for seed in range(99)]'", "Python"),
    # time values that set no limit, or that the guard cannot read
    ("go test -fuzz=FuzzParse -fuzztime=0 ./parser", "limit"),
    ("go test -fuzz=FuzzParse -fuzztime=0s ./parser", "limit"),
    ("go test -fuzz=FuzzParse -fuzztime=-5s ./parser", "limit"),
    ("go test -fuzz=FuzzParse -fuzztime=soon ./parser", "limit"),
    ("go test -fuzz=FuzzParse -fuzztime=$LONG ./parser", "limit"),
    ("go test -fuzz=FuzzParse -fuzztime=1000000x ./parser", "count"),
    ("go test -fuzz FuzzParse -fuzztime 1h ./parser", "60"),
    ("go test -fuzz=FuzzParse -fuzztime=1m1s ./parser", "60"),
    ("./fuzz_target -max_total_time=0", "limit"),
    ("./fuzz_target -max_total_time=-1", "limit"),
    ("./fuzz_target -max_total_time=ten", "limit"),
    ("timeout 10m go test -fuzz=FuzzParse ./parser", "-fuzztime"),
    ("timeout 0 go test -fuzz=FuzzParse ./parser", "-fuzztime"),
    ("cargo fuzz run parse", "-max_total_time"),
    ("afl-fuzz -i in -o out ./target", "-V"),
    ("afl-fuzz -V600 -i in -o out ./target", "60"),
    ("env GOFLAGS=-v go test -fuzz=FuzzParse ./parser", "-fuzztime"),
    ("YW_ALLOW_LONG_RUN=1 go test -fuzz=FuzzParse ./parser", "-fuzztime"),
    ("export YW_ALLOW_LONG_RUN=1; " + SEEDS, "seed"),
]

ALLOWED = [
    # the table of the ticket
    "python3 test_parser.py --seed 7",
    'for f in a_test.py b_test.py; do python3 "$f"; done',
    "go test -fuzz=FuzzParse -fuzztime=30s ./parser",
    'grep -rn "fuzz" .',
    "cat fuzz_parser.py",
    "git log --grep seed",
    f"cat > stress.sh <<'SH'\n{SEEDS}\nSH",
    f"git commit -F - <<'MSG'\nfix: stop {SEEDS}\nMSG",
    # one seed
    "for s in 7; do python3 test_parser.py --seed $s; done",
    "for f in a_test.py b_test.py; do python3 $f --seed 7; done",
    'for f in *_test.py; do python3 "$f" --seed "$SEED"; done',
    "python3 a_test.py --seed 7 && python3 b_test.py --seed 7",
    "PYTHONHASHSEED=0 python3 a_test.py --seed 7",
    "ls *_test.py | xargs -n1 -I{} python3 {} --seed 7",
    "python3 test_parser.py --seeds 1",
    "while ! python3 test_parser.py --seed 7; do sleep 5; done",
    "echo 7 | xargs -n1 python3 test_parser.py --seed",
    "echo -n '7' | xargs -n1 python3 test_parser.py --seed",
    "printf '7\\n' | while read -r s; do python3 test_parser.py --seed $s; done",
    "printf '%s\\n' 7 | xargs -n1 python3 test_parser.py --seed",
    "for s in $(echo 7); do python3 test_parser.py --seed $s; done",
    "export SEED=7; python3 test_parser.py",
    # a seed of a database, and text about seeds
    "for seed in db/seeds/*.sql; do psql -f $seed; done",
    "for seed in 1 2 3; do echo $seed; done",
    "echo --seed 1; echo --seed 2",
    "gh issue create --title x --body 'run --seed 1, then --seed 2 and -max_total_time=600'",
    "npm run migrate -- --seed; npm run check -- --seed",
    # fuzz runs with a limit, and loops that run no fuzz
    "go test -fuzz=FuzzParse -fuzztime=1m ./parser",
    "go test -run=FuzzParse ./parser",
    "timeout 30 go test -fuzz=FuzzParse ./parser",
    "afl-fuzz -V30 -i in -o out ./target",
    "timeout 30 bash -c 'while true; do ./fuzz_target; done'",
    "./fuzz_target -max_total_time=60",
    "cargo fuzz run parse -- -max_total_time=30",
    "for t in FuzzA FuzzB; do go test -fuzz=$t -fuzztime=10s ./parser; done",
    "while pgrep fuzz_target; do sleep 5; done",
    "while true; do tail -n 1 fuzz.log; sleep 5; done",
    "for s in $(seq 1 200); do echo $s; done",
    # inline Python
    "python3 -c 'import random\nfor seed in range(300): random.seed(seed)'",
    "python3 - <<'PY'\nimport subprocess\nfor f in ['a', 'b']:\n    subprocess.run(['python3', f, '--seed', '7'])\nPY",
    "python3 - <<'PY'\nimport subprocess\nfor n in range(9):\n    subprocess.run(['git', 'show', f'HEAD~{n}'])\nPY",
    "python3 -c 'for seed in range(300) subprocess.run('",
    # text that the shell reader cannot follow
    "echo 'fuzz",
]
RULE_LINE = ("Local runs are short and serial. Run the tests near your change, one at a time. Use one fixed seed. "
             "Never loop over seeds, and never start a fuzz run without a time limit. Aim for 30 seconds. "
             "The limit is 60 seconds. Longer or multi-seed runs belong in CI: write the command in your report.")


def environment(home, **extra):
    """The environment without the variables of a live agent session. HOME is a folder of this test."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(
        ("ORCA_", "YW_", "AGY_", "ANTIGRAVITY_", "GH_", "GIT_", "CLAUDE_", "SKIP_"))}
    env.update(HOME=str(home), USERPROFILE=str(home), PYTHONDONTWRITEBYTECODE="1")
    return dict(env, **extra)


def bash(command, **extra):
    return dict({"tool_name": "Bash", "tool_input": {"command": command}}, **extra)


def later(judge, call, *args, **kw):
    """With forks, run the row at once: a fork beside a thread of the pool can hang."""
    if FORK:
        check(*judge(call(*args, **kw)))
    else:
        guard_harness.later(judge, call, *args, **kw)


def run(event, home, hooks=HOOKS, **env):
    """The first row of each guard folder is a real start. Each later row is a fork, where the system has one."""
    start = FORK if FORK and hooks in STARTED else subprocess.run
    STARTED.add(hooks)
    return start([sys.executable, str(hooks / "run-length-guard.py")], input=json.dumps(event),
                 env=environment(home, **env), cwd=str(home), capture_output=True, encoding="utf-8",
                 timeout=60)


def refuses(label, words, *args, **kw):
    """The guard exits 2. The message holds `words` and one command that is allowed."""
    def judge(done):
        reason, _, example = done.stderr.partition("Allowed: `")
        ok = done.returncode == 2 and MARK in reason and bool(example)
        return ok and all(w in reason for w in words), f"refused: {label} (got {done.returncode} {done.stderr!r})"
    later(judge, run, *args, **kw)


def passes(label, *args, note="", **kw):
    """The guard exits 0 with no output, or with only `note` on stderr."""
    def judge(done):
        said = note in done.stderr if note else not done.stderr
        return done.returncode == 0 and not done.stdout and said, f"allowed: {label} (got {done.returncode} {done.stderr!r})"
    later(judge, run, *args, **kw)


def folder(top, name, toml=None):
    path = top / name
    path.mkdir()
    if toml:
        (path / ".handrail.toml").write_text(toml, encoding="utf-8")
    return path


def rules_copy(top, name, change):
    """A copy of the guard and its modules, with the text that `change` makes from the rules file."""
    path = top / name
    shutil.copytree(HOOKS, path, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    rules = path / "run_length_rules.json"
    rules.write_text(change(rules.read_text(encoding="utf-8") if rules.exists() else "{}"), encoding="utf-8")
    return path


def with_value(**values):
    return lambda text: json.dumps(dict(json.loads(text), **values))


def switches(top, home):
    off = "[rules]\nrun_length_guard = false\n"
    passes("the user setting turns the guard off", bash(SEEDS), folder(top, "home-off", off))
    repo = folder(top, "repo-off", off)
    git("init", "-q", "-b", "main", str(repo))
    refuses("the repo setting cannot turn it off", ["seed"], bash(SEEDS, cwd=str(repo)), home)
    passes("the escape in the environment", bash(SEEDS), home, YW_ALLOW_LONG_RUN="1")
    refuses("another value of the escape", ["seed"], bash(SEEDS), home, YW_ALLOW_LONG_RUN="0")


def limits(top, home):
    short = rules_copy(top, "short", with_value(max_seconds=10))
    refuses("30 s with max_seconds 10", ["10"], bash("go test -fuzz=FuzzParse -fuzztime=30s ./p"), home, hooks=short)
    passes("10 s with max_seconds 10", bash("go test -fuzz=FuzzParse -fuzztime=10s ./p"), home, hooks=short)
    more = rules_copy(top, "more", with_value(max_seeds=3))
    passes("3 seeds with max_seeds 3", bash("for s in 1 2 3; do ./run_test --seed $s; done"), home, hooks=more)
    refuses("4 seeds with max_seeds 3", ["seed"], bash("for s in {1..4}; do ./run_test --seed $s; done"), home, hooks=more)
    for name, change in (("no JSON", lambda text: "{"), ("a list", lambda text: "[]"), ("no keys", lambda text: "{}"),
                         ("a text limit", with_value(max_seconds="60"))):
        passes(f"a broken rules file: {name}", bash(SEEDS), home, hooks=rules_copy(top, "broken " + name, change),
               note="run-length-guard: ")


def agy(top, home):
    plugin = folder(top, "plugin")
    for name in installed.COPIED:
        shutil.copy(ROOT / "agy" / name, plugin / name)
    (plugin / "paths.json").write_text(json.dumps({
        "hooks": str(HOOKS), "claude_hooks_dir": str(top / "none"), "english_only": None,
        "state": str(top / "state")}), encoding="utf-8")

    def pre(command):
        data = {"conversationId": "t", "cwd": str(home), "toolCall": {"name": "run_command", "args": {"CommandLine": command}}}
        return subprocess.run([sys.executable, str(plugin / "hook.py"), "pre"], input=json.dumps(data), cwd=str(home),
                              env=environment(home), capture_output=True, encoding="utf-8", timeout=90)

    later(lambda done: ('"deny"' in done.stdout and MARK in done.stdout, f"agy refuses a seed loop (got {done.stdout!r})"),
          pre, SEEDS)
    later(lambda done: (done.returncode == 0 and not done.stdout.strip(), f"agy allows one seed (got {done.stdout!r})"),
          pre, "python3 test_parser.py --seed 7")


def wiring():
    import handrail_config
    import sync_global

    groups = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    bash_hooks = [h["command"] for g in groups if g["matcher"] == "Bash" for h in g["hooks"]]
    check(any(c.endswith("/run-length-guard.py") for c in bash_hooks), "hooks.json runs the guard for Bash")
    check(handrail_config.DEFAULTS.get("run_length_guard") is True, "the rule is on by default")
    check("run-length-guard.py" in sync_global.PORTABLE_CLAUDE_HOOKS, "the guard is on the portable list")
    check(sync_global.CORE_BOT_HANDRAIL_RULES.get("run_length_guard") is True, "the core-bot profile names the rule")
    for name in ("worker-rules.txt", "worker-rules-no-gh.txt", "reviewer-adversarial.txt"):
        check(RULE_LINE in (ROOT / "orca" / "loop" / name).read_text(encoding="utf-8"), f"{name} holds the rule line")


def main():
    warm([str(HOOKS / "run-length-guard.py")], PYCACHE)
    sys.path.insert(0, str(HOOKS))
    wiring()
    with tempfile.TemporaryDirectory(prefix="run-length-") as tmp:
        top = Path(tmp).resolve()
        # A live agent session can hold this variable, and agy/hook.py then reads it before paths.json.
        os.environ["AGY_HOOKS"] = str(folder(top, "hooks-of-the-session"))
        home = folder(top, "home")
        for command, word in REFUSED:
            refuses(command, [word], bash(command), home)
        for command in ALLOWED:
            passes(command, bash(command), home)
        passes("no command", {"tool_name": "Bash", "tool_input": {}}, home)
        passes("another tool", {"tool_name": "Write", "tool_input": {"content": SEEDS}}, home)
        switches(top, home)
        limits(top, home)
        agy(top, home)
        drain()
    print(f"run-length-guard: {len(FAILED)} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
