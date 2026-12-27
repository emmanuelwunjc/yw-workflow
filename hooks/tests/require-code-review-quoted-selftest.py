#!/usr/bin/env python3
"""Self-test: quoted text in a `gh pr merge` command does not hide it (#1085).

A quoted flag value or a quoted PR number used to make both merge patterns miss
the command, so the review check and the listed-repo refusal let it run. The
hook runs in this process through require_review_testkit.py, with a fake `gh`.

Run: ./hooks/tests/require-code-review-quoted-selftest.py
"""

import json
import os
import pathlib
import shutil
import sys
import tempfile
import time

from require_review_testkit import in_process, load

HOOKS = pathlib.Path(__file__).resolve().parent.parent
HOOK = HOOKS / "require-code-review.py"
TOOL = HOOKS.parent / "tools" / "local_review.py"

# One 36-line PR in any repo. It has a bot PASS only when VERDICT is set. A
# command with no -R and no URL resolves to sess/repo. Each lookup is logged.
FAKE_GH = r'''
import json, os, re, sys
args = sys.argv[1:]
repo, rest, field, i = None, [], "", 0
while i < len(args):
    if args[i] in ("-R", "--repo"):
        repo = args[i + 1]; i += 2
    elif args[i] in ("--json", "--jq"):
        field = args[i + 1] if args[i] == "--json" else field
        i += 2
    else:
        rest.append(args[i]); i += 1
kind = None
if rest[0] == "api":
    repo, num, kind = re.match(r"repos/([^/]+/[^/]+)/pulls/(\d+)(?:/(\w+))?$", rest[1]).groups()
else:
    num = rest[2] if len(rest) > 2 else "current"
    url = re.match(r"https://github\.com/([^/]+/[^/]+)/pull/(\d+)", num)
    if url:
        repo, num = url.groups()
    repo = repo or "sess/repo"
with open(os.environ["GH_LOG"], "a") as log:
    log.write("%s#%s\n" % (repo, num))
if rest[0] == "api":
    bot = {"id": 1, "state": "COMMENTED", "body": "PASS", "commit_id": "h1", "submitted_at": "t",
           "user": {"login": "yiming-reviewer[bot]"}}
    out = {"files": [{"filename": "src/thing.py", "additions": 30, "deletions": 6}],
           "reviews": [bot] if os.environ.get("VERDICT") else [],
           None: {"base": {"ref": "main"}, "head": {"sha": "h1"}, "changed_files": 1}}[kind]
    print(json.dumps([out] if "--slurp" in args else out))
elif field == "url":
    print("https://github.com/%s/pull/%s" % (repo, num))
'''

URL = "https://github.com/acme/demo/pull/24"
# (command, the one repo#pr the hook must ask about). Unreviewed: blocked.
# Reviewed: allowed, so the word walk ties the same merge and nothing is left over.
QUOTED = [
    ("gh pr merge 24", "sess/repo#24"),
    ('gh pr merge --squash --subject "Merge PR" 24', "sess/repo#24"),
    ('gh pr merge --body "LGTM" 24', "sess/repo#24"),
    ('gh pr merge -t "Title" 24', "sess/repo#24"),
    ('gh pr merge -t"Title" 24', "sess/repo#24"),
    ("gh pr merge -b'LGTM' 24", "sess/repo#24"),
    ('gh pr merge --body="three word body" 24', "sess/repo#24"),
    (r'gh pr merge --body "say \"ok\"" 24', "sess/repo#24"),
    ("gh pr merge --body 'it'\\''s fine' 24", "sess/repo#24"),
    ('gh pr merge --subject=Merge" it now" 24', "sess/repo#24"),
    ('gh pr merge --body "line one\nline two" 24', "sess/repo#24"),
    ('gh pr merge --body "" 24', "sess/repo#24"),
    (r"gh pr merge --body two\ words 24", "sess/repo#24"),
    (r"gh pr merge --body $'it\'s' 24", "sess/repo#24"),
    ('gh pr merge "24"', "sess/repo#24"),
    ("gh pr merge '24'", "sess/repo#24"),
    ('gh pr merge --squash "24" --delete-branch', "sess/repo#24"),
    ('gh pr merge "%s"' % URL, "acme/demo#24"),
    ("gh pr merge '%s'" % URL, "acme/demo#24"),
    ('gh pr merge https://github.com/"acme"/demo/pull/24', "acme/demo#24"),
    ('gh pr merge https://github.com/acme/demo"/pull/24"', "acme/demo#24"),
    ('gh -R "acme/demo" pr merge 24', "acme/demo#24"),
    ('gh -R"acme/demo" pr merge 24', "acme/demo#24"),
    ('gh --repo="acme/demo" pr merge "24"', "acme/demo#24"),
    ('gh pr merge -R"acme/demo" 24', "acme/demo#24"),
    ('gh pr merge 24 -R "acme/demo"', "acme/demo#24"),
    ('bash -c "gh pr merge \'24\'"', "sess/repo#24"),
    ("bash -c 'gh pr merge --body \"a b\" \"24\"'", "sess/repo#24"),
]
# Unquoted shell text the older pattern already read. It stays blocked.
STILL_BLOCKED = [
    "gh pr merge --subject=$(cat title.txt) 24",
    "gh pr merge --body=`cat notes` 24",
    r"gh pr merge --body=$'it\'s' 24",
    r'bash -c "gh pr merge --body=\"a b\" 24"',
]
# No PR number is named here, so nothing is looked up.
NOT_A_MERGE_OF_A_NUMBER = [
    'grep -rn "gh pr merge" hooks/',
    'gh pr view -R "acme/demo" "24"',
    "gh pr merge --help",
    'echo "gh pr merge --squash"',
    'gh pr merge --squash --subject "3 fixes"',
    'gh pr merge --squash --body "24 hour timeout"',
    'gh pr merge --squash -t "2 nits"',
    'gh pr merge --body "5 items" my-branch',
    "gh pr merge --squash --subject '3 fixes'",
    'gh pr merge --squash --subject="3 fixes"',
    "gh pr merge --squash # 3 fixes",
    "gh pr merge --squash > 24",
]
LISTED = [
    'gh -R "acme/secret" pr merge 1',
    'gh -R"acme/secret" pr merge 1',
    'gh pr -R"acme/secret" merge 1',
    'gh pr -R "acme/secret" merge 1',
    'gh pr --repo="acme/secret" merge 1',
    'gh pr merge -t"two words" -R"acme/secret" 1',
    'gh pr merge --body "two words" my-branch -R "acme/secret"',
]
# Repeated 40 times. With two ways to read a flag this never comes back.
SLOW_FLAGS = ['--a="x y"', '--a "x y"', '-t"x y"', r'--a "say \"ok\""', "--a 'it'\\''s'",
              '--a=x" y"', r"--a=$'it\'s'", "--a=x y", "-a"]


def run_cases(run, base: pathlib.Path, failures: list) -> int:
    log = base / "gh.log"
    env = dict(os.environ, HOME=str(base), USERPROFILE=str(base), GH_LOG=str(log))
    for key in ("GH_REPO", "GH_HOST", "SKIP_REVIEW_GATE", "VERDICT"):
        env.pop(key, None)

    def check(command, verdict, code, asked=None, says=""):
        log.write_text("", encoding="utf-8")
        event = json.dumps({"tool_name": "Bash", "cwd": str(base), "tool_input": {"command": command}})
        out = run(event, str(base), dict(env, VERDICT=verdict))
        got = set(log.read_text(encoding="utf-8").split())
        if out.returncode != code or (asked is not None and got != asked) or says not in out.stderr:
            failures.append("  %r verdict=%r: exit %s (want %s), asked %s\n    %s"
                            % (command, verdict, out.returncode, code, sorted(got),
                               out.stderr.strip().split("\n")[0][:200]))

    for command, asked in QUOTED:
        check(command, "", 2, {asked})
        check(command, "PASS", 0, {asked})
    for command in STILL_BLOCKED:
        check(command, "", 2)
    for command in NOT_A_MERGE_OF_A_NUMBER:
        check(command, "", 0, set())
    (base / ".handrail.toml").write_text('[local_review]\n"acme/secret" = "%s"\n'
                                         % (base / "reports").as_posix(), encoding="utf-8")
    for command in LISTED:
        check(command, "PASS", 2, says="merged only with its own tool")
    return 2 * len(QUOTED) + len(STILL_BLOCKED) + len(NOT_A_MERGE_OF_A_NUMBER) + len(LISTED)


def run_timing(failures: list) -> int:
    gate, tool = load("gate_timing", HOOK), load("local_review_timing", TOOL)
    cases = 0
    for flag in SLOW_FLAGS:
        flags = " ".join([flag] * 40)
        for command in ("gh %s end" % flags, "gh pr merge %s end" % flags,
                        "gh %s pr view" % flags, 'gh pr merge %s "open' % flags):
            for name, pattern in (("DETECT", gate.DETECT), ("ANY_MERGE", tool.ANY_MERGE)):
                cases += 1
                started = time.perf_counter()
                pattern.search(command)
                took = time.perf_counter() - started
                if took > 0.5:
                    failures.append("  %s took %.1fs on 40 of %r" % (name, took, flag))
    # A long body is one word, so it costs one pass.
    command = 'gh pr merge --body "%s" 24' % ("word " * 40000)
    started = time.perf_counter()
    found = gate.DETECT.search(command)
    if not found or time.perf_counter() - started > 1:
        failures.append("  a 200,000 character body was not read in 1 second")
    # Two files hold the grammar, so they must not drift apart.
    if gate._SKIP_FLAGS != tool._FLAGS:
        failures.append("  _SKIP_FLAGS in the hook and _FLAGS in tools/local_review.py differ")
    return cases + 2


def main() -> int:
    failures: list = []
    base = pathlib.Path(tempfile.mkdtemp()).resolve()
    try:
        total = run_cases(in_process(HOOK, FAKE_GH), base, failures)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    total += run_timing(failures)
    if failures:
        print(f"FAIL: {len(failures)} failures in {total} cases", file=sys.stderr)
        print("\n".join(failures), file=sys.stderr)
        return 1
    print(f"ok: {total} cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
