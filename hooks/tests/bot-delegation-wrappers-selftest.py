#!/usr/bin/env python3
"""Self-test: bot-delegation-guard finds the command behind a wrapper, its folder, and a program in a heredoc.

Each row gives the verdict that matches what the shell runs. The commands are only text here.
"""
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from bot_delegation_rules import bot_home, classify_tool_call  # noqa: E402
from bot_delegation_testkit import EnvFixture  # noqa: E402

WRITE, READ, OTHER, ALLOWED = "deny_write", "repo_read", "other", "allowlist"
REPO = "~/code/demo-repo"
EDIT = f"touch {REPO}/t.txt"
NEAR = "touch t.txt"  # a write only when it runs in the repo folder
PY_EDIT = 'open("t.txt", "w").write("x")'
PY_FAR = f'import os\nopen(os.path.expanduser("{REPO}/t.txt"), "w").write("x")'
PY_ARG = 'import sys; open(sys.argv[1], "w").write("x")'
PY_READ = 'print(open("app.py").read().replace("a", "b"))'

# (label, command, wanted verdict)
CASES = [
    # options of a wrapper
    ("command, end of options", f"command -- {EDIT}", WRITE),
    ("command, default path", f"command -p {EDIT}", WRITE),
    ("command, only prints", f"command -v touch {REPO}/t.txt", OTHER),
    ("builtin, end of options", f"cd {REPO} && builtin -- eval '{NEAR}'", WRITE),
    ("exec, name", f"exec -a name {EDIT}", WRITE),
    ("exec, joined letters", f"exec -ca name /usr/bin/{EDIT}", WRITE),
    ("nohup, end of options", f"nohup -- {EDIT}", WRITE),
    ("nice, value", f"nice -n 5 {EDIT}", WRITE),
    ("nice, joined value", f"nice -n5 {EDIT}", WRITE),
    ("nice, number", f"nice -5 {EDIT}", WRITE),
    ("time, option", f"/usr/bin/time -p {EDIT}", WRITE),
    ("time, output file", f"/usr/bin/time -o /dev/null {EDIT}", WRITE),
    ("caffeinate, value", f"caffeinate -i -t 5 {EDIT}", WRITE),
    ("xargs, values", f"echo a | xargs -n 1 -I X {EDIT}", WRITE),
    ("env, empty environment", f"env -i /usr/bin/{EDIT}", WRITE),
    ("env, single dash", f"env - /usr/bin/{EDIT}", WRITE),
    ("env, name to remove", f"env -u NAME {EDIT}", WRITE),
    ("env, then a variable", f"env -u NAME A=1 {EDIT}", WRITE),
    ("env, text to split", f"env -S '{EDIT.replace('~', '${HOME}')}'", WRITE),
    ("env, joined text to split", f"env -iS '/usr/bin/{NEAR} ' ../../home/code/demo-repo/t.txt", WRITE),
    ("env, text to split, blank as an escape", "env -S 'touch\\_${HOME}/code/demo-repo/t.txt'", WRITE),
    ("env, text to split, escape in quotes", f"env -S 'bash -c \"true\\n{EDIT}\"'", WRITE),
    ("env, text to split, early end", f"env -S 'touch\\c a' {REPO}/t.txt", WRITE),
    ("env, text to split, comment", f"env -S 'touch # a' {REPO}/t.txt", WRITE),
    ("sudo, login", f"sudo --login {EDIT}", WRITE),
    ("sudo, login class", f"sudo --login-class staff {EDIT}", WRITE),
    ("command, only prints, two options", f"command -p -v touch {REPO}/t.txt", OTHER),
    ("wrapper in a wrapper", f"nice -n 5 env -u NAME command -- {EDIT}", WRITE),
    ("wrapper, script path", f"nice -n 5 ls {REPO}", READ),
    ("wrapper, no repo", "nice -n 5 touch /dev/null", OTHER),
    ("timeout, unit", f"timeout 10s {EDIT}", WRITE),
    ("timeout, part of a second", f"timeout .5 {EDIT}", WRITE),
    ("timeout, blank before the number", f"timeout ' 10s' {EDIT}", WRITE),
    ("timeout, options", f"timeout -k 5 --signal=INT 10s {EDIT}", WRITE),
    ("timeout, separate long value", f"timeout --signal INT 10 {EDIT}", WRITE),
    ("timeout, variable", f"T=5; timeout $T {EDIT}", WRITE),
    # the folder of a wrapper
    ("env, folder", f"env -C {REPO} {NEAR}", WRITE),
    ("env, joined folder", f'env -C"$HOME/code/demo-repo" {NEAR}', WRITE),
    ("env, last folder counts", f"env -C {REPO} -C /tmp test -f {NEAR[6:]}", OTHER),
    ("env, folder, git", f"env -C {REPO} git tag v1", WRITE),
    ("env, folder, git variable", f"GIT_DIR=.git env -C {REPO} git tag v1", WRITE),
    ("env, folder, shell", f"env -C {REPO} bash -c '{NEAR}'", WRITE),
    ("env, folder, python", f"env -C {REPO} python3 -c '{PY_EDIT}'", WRITE),
    ("env, folder ends with the command", f"env -C {REPO} true; {NEAR}", OTHER),
    ("env, folder change in a program", f"cd {REPO}; env -i sh -c 'cd /tmp'; {NEAR}", WRITE),
    ("env, cd as a program", f"cd {REPO}; env -i cd /tmp; {NEAR}", WRITE),
    ("command, cd in the shell", f"command -- cd {REPO} && {NEAR}", WRITE),
    # a command in a substitution runs in the folder of its line
    ("substitution after cd", f'cd {REPO} && echo "$({NEAR})"', WRITE),
    ("substitution after cd, git", f'cd {REPO} && echo "$(git tag v1)"', WRITE),
    ("backticks after cd", f"cd {REPO} && echo `{NEAR}`", WRITE),
    ("process substitution after cd", f"cd {REPO} && cat <({NEAR})", WRITE),
    ("substitution after pushd", f"pushd {REPO} && x=$({NEAR})", WRITE),
    ("substitution after two folders", f'cd ~/code; cd demo-repo; echo "$({NEAR})"', WRITE),
    ("substitution in a substitution", f'cd {REPO} && echo "$(echo "$({NEAR})")"', WRITE),
    ("cd in a substitution", f'echo "$(cd {REPO} && echo "$({NEAR})")"', WRITE),
    ("substitution in a heredoc body", f"cd {REPO} && cat <<E\n$({NEAR})\nE", WRITE),
    ("substitution in another folder", f'cd /tmp && echo "$(cat {REPO}/app.py)"', READ),
    ("substitution that reads", f'cd {REPO} && echo "$(git log -1)"', OTHER),
    ("text for a pull request", f"cd {REPO} && gh pr create --body \"$(cat <<'E'\n{EDIT}\nE\n)\"", OTHER),
    ("substitution, no repo", 'cd /tmp && echo "$(date)"', OTHER),
    # a heredoc body that Python runs
    ("python heredoc", f"python3 <<'E'\n{PY_FAR}\nE", WRITE),
    ("python heredoc, dash", f"python3 - <<'E'\n{PY_FAR}\nE", WRITE),
    ("python heredoc, plain tag", f"python3 <<E\nopen('$HOME/code/demo-repo/t.txt', 'w').write('x')\nE", WRITE),
    ("python heredoc, options", f"python3 -W ignore -I - <<'E'\n{PY_FAR}\nE", WRITE),
    ("python heredoc, device", f"python3 /dev/stdin <<'E'\n{PY_FAR}\nE", WRITE),
    ("python heredoc, folder", f"cd {REPO} && python3 - <<'E'\n{PY_EDIT}\nE", WRITE),
    ("python heredoc, folder on its own line", f"cd {REPO}\npython3 - <<'E'\n{PY_EDIT}\nE", WRITE),
    ("python heredoc, argument", f"python3 - {REPO}/t.txt <<'E'\nimport sys\nopen(sys.argv[1], 'w').write('x')\nE", WRITE),
    ("python heredoc, wrapper", f"env -C {REPO} python3 <<'E'\n{PY_EDIT}\nE", WRITE),
    ("python heredoc, pipe", f"cd {REPO} && cat <<'E' | python3 -\n{PY_EDIT}\nE", WRITE),
    ("python heredoc in a substitution", f"cd {REPO} && x=$(python3 - <<'E'\n{PY_EDIT}\nE\n)", WRITE),
    ("python heredoc, mode in a variable", f"cd {REPO} && python3 - <<'E'\nfrom pathlib import Path\nm = 'w'\nPath('t.txt').open(m)\nE", WRITE),
    ("python heredoc, read", f"cd {REPO} && python3 - <<'E'\n{PY_READ}\nE", OTHER),
    ("python heredoc, file name in a call", f"cd {REPO} && python3 - <<'E'\nimport os\nopen(os.path.join('.', 'app.py'))\nE", OTHER),
    ("python heredoc, no repo", f"cd /tmp && python3 - <<'E'\nopen('/dev/null', 'w').write('x')\nE", OTHER),
    ("python heredoc, repo only in a note", f"python3 - <<'E'\nopen('/dev/null', 'w').write('see {REPO}')\nE", OTHER),
    ("python script, heredoc as data", f"cd {REPO} && python3 app.py <<'E'\n{PY_EDIT}\nE", OTHER),
    ("python module, heredoc as data", f"cd {REPO} && python3 -m json.tool <<'E'\n{PY_EDIT}\nE", OTHER),
    ("python -c, heredoc as data", f"cd {REPO} && python3 -c 'import sys' <<'E'\n{PY_EDIT}\nE", OTHER),
    # a heredoc body that a shell runs
    ("shell heredoc after cd", f"cd /tmp && bash <<'E'\n{EDIT}\nE", WRITE),
    ("shell heredoc in the folder", f"cd {REPO} && bash <<'E'\n{NEAR}\nE", WRITE),
    ("shell heredoc, wrapper", f"env bash <<'E'\n{EDIT}\nE", WRITE),
    ("shell heredoc, option", f"env bash -s a b <<'E'\n{EDIT}\nE", WRITE),
    ("shell heredoc, pipe", f"cat <<'E' | bash\n{EDIT}\nE", WRITE),
    ("shell heredoc, group", f"{{ bash\n}} <<'E'\n{EDIT}\nE", WRITE),
    ("python heredoc, path from a command", f"cd {REPO} && python3 /dev/$(echo stdin) <<'E'\n{PY_EDIT}\nE", WRITE),
    ("shell heredoc, path from a command", f"cd {REPO} && env bash /dev/$(echo stdin) <<'E'\n{NEAR}\nE", WRITE),
    ("shell heredoc, path in a variable", f"d=/dev; cd {REPO} && env bash $d/stdin <<'E'\n{NEAR}\nE", WRITE),
    ("shell heredoc, path with a pattern", f"cd {REPO} && env bash /dev/std?n <<'E'\n{NEAR}\nE", WRITE),
    ("shell heredoc, path from its folder", f"cd /dev && env bash stdin <<'E'\n{EDIT}\nE", WRITE),
    ("shell heredoc, other number", f"cd {REPO} && env bash /dev/fd/3 3<<'E'\n{NEAR}\nE", WRITE),
    ("source heredoc", f"cd {REPO} && . /dev/stdin <<'E'\n{NEAR}\nE", WRITE),
    ("source heredoc, path from a command", f"cd {REPO} && source /dev/$(echo stdin) <<'E'\n{NEAR}\nE", WRITE),
    ("source heredoc, no repo", "source /dev/stdin <<'E'\ntouch /dev/null\nE", OTHER),
    ("shell heredoc, path with more slashes", f"cd {REPO} && env bash //dev/./stdin <<'E'\n{NEAR}\nE", WRITE),
    ("python heredoc with an inner command", f"cd {REPO}; python3 - <<E\nx = $(echo 1)\nfrom pathlib import Path; m = 'w'; Path('t.txt').open(m)\nE", WRITE),
    ("shell heredoc, not run", f"cat <<'E'\n{EDIT}\nE\ntrue", OTHER),
    ("shell script, heredoc as data", f"env bash run.sh <<'E'\n{EDIT}\nE", OTHER),
    ("shell inline, heredoc as data", f"env bash -c 'cat' <<'E'\n{EDIT}\nE", OTHER),
    # `eval` drops a first `--`, and zsh also a first `-`
    ("eval, end of options", f"eval -- '{EDIT}'", WRITE),
    ("eval, end of options, words", f"eval -- {EDIT}", WRITE),
    ("eval, end of options, no quotes", f"eval \\-- '{EDIT}'", WRITE),
    ("eval, single dash", f"eval - '{EDIT}'", WRITE),
    ("eval, end of options, wrapper", f"command eval -- '{EDIT}'", WRITE),
    ("eval, end of options two times", f"eval -- -- '{EDIT}'", OTHER),
    ("eval, dashes in the text", f"eval '-- {EDIT}'", OTHER),
    ("eval, end of options, read", f"eval -- 'cat {REPO}/app.py'", READ),
    ("eval, end of options, no command", "eval --", OTHER),
    ("eval, end of options, no write", "eval -- echo ok", OTHER),
    # a file that `python3 -c` gets as an argument
    ("python -c, argument", f"python3 -c '{PY_ARG}' {REPO}/t.txt", WRITE),
    ("python -c, argument, short name", f"python -c '{PY_ARG}' {REPO}/t.txt", WRITE),
    ("python -c, argument, options", f"python3 -u -W ignore -c '{PY_ARG}' {REPO}/t.txt", WRITE),
    ("python -c, argument, joined letters", f"python3 -Bc '{PY_ARG}' {REPO}/t.txt", WRITE),
    ("python -c, argument, joined program", f"python3 -c'{PY_ARG}' {REPO}/t.txt", WRITE),
    ("python -c, second argument", f"python3 -c '{PY_ARG.replace('[1]', '[2]')}' a {REPO}/t.txt", WRITE),
    ("python -c, argument, in a shell", f"bash -c \"python3 -c '{PY_ARG.replace(chr(34), chr(92) + chr(34))}' {REPO}/t.txt\"", WRITE),
    ("python -c, argument, no write", f"python3 -c 'print(1)' {REPO}/app.py", OTHER),
    ("python -c, argument, read", f"python3 -c 'import sys; print(open(sys.argv[1]).read().replace(\"a\", \"b\"))' {REPO}/app.py", OTHER),
    ("python -c, argument, no repo", f"python3 -c '{PY_ARG}' /dev/null", OTHER),
    # no system call takes a path with a zero byte, so the guard refuses the command
    ("zero byte in a path", "touch a\0b", WRITE),
    ("zero byte in a path, then a write", f"cat a\0b; {EDIT}", WRITE),
    ("zero byte in a folder", "cd a\0b", WRITE),
    ("zero byte in a script path", "bash a\0b", WRITE),
    ("zero byte in a program", "python3 -c 'a\0b'", WRITE),
    ("half of a character in a path", "cat \ud800", WRITE),
    # normal commands of a bot
    ("bot command", "orca bot item list --json", ALLOWED),
    ("note with a heredoc", f"orca bot item set 5 --note \"$(cat <<'E'\n{EDIT}\nE\n)\"", OTHER),
    ("own note", f"cat > memory/note.md <<'E'\n{EDIT}\nE", ALLOWED),
]
TIME_LIMIT = 2.0  # seconds
# About 200 KB each. Without a limit on repeats, the time grows with the square of the length.
LONG = {
    "folders and heredocs": "".join(f"cd /a{n}; python3 - <<E{n}\nprint({n})\nE{n}\n" for n in range(4500)),
    "arguments and heredocs": "".join(f"python3 - a{n} <<E{n}\nprint({n})\nE{n}\n" for n in range(4800)),
    "one long program": f"cd {REPO}; python3 - <<'E'\n" + "x = a.replace('b', 'c')\n" * 8300 + "E\n",
    "open brackets": f"cd {REPO}; python3 - <<'E'\n" + "open(" * 40000 + "\nE\n",
    "folder in folder": "env" + " env -C a" * 22000 + " b",
    "text to split": "env" + " -S -i" * 33000,
}


def main():
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "real").mkdir()
        (Path(tmp) / "link").symlink_to("real")  # so the home folder has a second, real path
        fx = EnvFixture(Path(tmp) / "link")
        with fx.environ():  # direct classifier calls read HOME from os.environ
            bot = bot_home(str(fx.bot))
            real = str((fx.home / "code").resolve())
            link = ("python heredoc, real path", f"python3 - <<'E'\nopen('{real}/demo-repo/t.txt', 'w')\nE", WRITE)
            for label, command, wanted in [*CASES, link]:
                got = classify_tool_call("Bash", {"command": command}, bot, str(fx.bot))[0]
                if got != wanted:
                    failures.append(f"{label}: wanted {wanted}, got {got}")
            for label, command in LONG.items():
                start = time.process_time()
                classify_tool_call("Bash", {"command": command}, bot, str(fx.bot))
                seconds = time.process_time() - start
                if seconds > TIME_LIMIT:
                    failures.append(f"{label}: {seconds:.1f} s, limit {TIME_LIMIT} s")
    total = len(CASES) + 1 + len(LONG)
    for failure in failures:
        print(f"FAIL {failure}")
    if failures:
        print(f"bot-delegation-wrappers-selftest: {len(failures)} of {total} checks failed")
        return 1
    print(f"bot-delegation-wrappers-selftest: all {total} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
