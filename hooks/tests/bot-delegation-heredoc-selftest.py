#!/usr/bin/env python3
"""Self-test: bot-delegation-guard reads quoted inner commands and dollar tags as bash 3.2 and dash do.

Each row gives the verdict that matches what the shell runs. The commands are only text here.
"""
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from bot_delegation_lex import read_command  # noqa: E402
from bot_delegation_rules import (  # noqa: E402
    bot_home, classify_tool_call, extract_subshells, mask_process_subs, tokenize_shell,
)
from bot_delegation_testkit import EnvFixture  # noqa: E402

WRITE, READ, OTHER = "deny_write", "repo_read", "other"
EDIT = "touch ~/code/demo-repo/t.txt"
END_PAREN = 'echo "$(true # )\n)"'  # the `)` in the comment ends the command when bash 3.2 reads the line


def two(line, between):
    """Two quoted inner commands with `line` in a heredoc body, and `between` after the first one."""
    return f"$(cat <<'N'\n{line}\n){between}$(cat <<N\n{line}\nN\n)"


def around(line, write=f"$({EDIT})"):
    """A string with the two inner commands, and `write` between two strings."""
    return 'echo "' + two(line, f'"; {write}; echo "') + '"'


def dollar(op, close, before=""):
    """A heredoc that dash ends at `close`, with a command after it that only dash runs."""
    return f"{before}cat <<{op}\n'\n{close}\n{EDIT}\n# '\nE\n"


def split_tag(op, close="$E"):
    """A dollar tag over two lines, after a dollar string that dash closes sooner."""
    return f"echo $'x\\'\ncat {op}\n' ; cat <<'N'\n{close}\n{EDIT}\n# '\nN\n"


def nested(body, before='echo "$(', after=')"'):
    """An inner command with an expansion in an expansion in its body, and a write after it."""
    return f"{before}cat <<'N'\n{body}\n{after}; {EDIT}; {before}cat <<N\nN\n{after}"


NOTE = "## Don't stop\n1) read it\n- it's `x` (a, b)\n### The reader's part (1\n# )\nSee: $(touch) and '\"'."

# (label, command, wanted verdict)
CASES = [
    # bash 3.2 starts a comment in a quoted inner command when it runs it, and not when it reads the line
    ("comment with a quote", around("# '"), WRITE),
    ("comment with a quote, backticks", around("# '", f"`{EDIT}`"), WRITE),
    ("comment with a backtick", around("# `"), WRITE),
    ("comment with a dollar quote", around("# $'"), WRITE),
    ("comment after blanks", around("  # '"), WRITE),
    ("comment after a word", around("foo # '"), WRITE),
    ("comment that ends in a backslash", around("# '\\"), WRITE),
    ("comment in an inner command of an inner command", f"x=$({around(chr(35) + ' ' + chr(39))})", WRITE),
    ("comment two strings deep", f'echo "$(echo "$({around(chr(35) + " " + chr(39))})")"', WRITE),
    ("comment in an expansion", f'echo "${{x:-$({around(chr(35) + " " + chr(39))})}}"', WRITE),
    ("comment in a body", f"cat <<EOF\n$({around(chr(35) + ' ' + chr(39))})\nEOF", WRITE),
    ("one command ends early, the next one late", f"{END_PAREN}; {around(chr(35) + ' ' + chr(39))}", WRITE),
    ("one command ends late, the next one early", f"{around(chr(35) + ' ' + chr(39))}; {END_PAREN}; {EDIT}", WRITE),
    ("a note in a quoted heredoc", f"echo \"$(cat <<'EOF'\n{NOTE}\nEOF\n)\"", OTHER),
    ("a note in an inner command of a string", f"x=$(echo \"$(cat <<'EOF'\n## Don't\nit's `{EDIT}`\nEOF\n)\")", OTHER),
    ("comment in a quoted command, then a read", "echo \"$(echo a # it's a read\n)\"; git status", OTHER),
    ("comment with a bracket, only text", 'echo "$( # 1)\n)"; echo done', OTHER),
    ("comment over two lines, then a read", "echo \"$(\n# don't\ncat ~/code/demo-repo/app.py\n)\"", READ),
    # bash 3.2 counts each `${` and `$[` in quotes, also one in another one
    ("expansion in an expansion", nested('"${x:-${y:-a}"\'"}"'), WRITE),
    ("expansion in an expansion, no quotes", nested('"${x:-${y:-a}"\'"}"', "echo $(", ")"), WRITE),
    ("expansion in an expansion, over two lines", nested('"$\\\n{x:-$\\\n{y:-a}"\'"}"'), WRITE),
    ("expansion in an expansion, three deep", nested('"${x:-${y:-${z:-a}}"\'"}"'), WRITE),
    ("older arithmetic in older arithmetic", nested('"$[1+$[2]+\'x]")\'+3]"'), WRITE),
    ("index in older arithmetic", nested('"$[1+a[2]+\'x]")\'+3]"'), WRITE),
    ("sign of older arithmetic in an expansion", nested('"${x:-\'\'$[}"'), WRITE),
    ("expansion in older arithmetic", nested('"$[1+${y:-2}+\'x]")\'+3]"'), WRITE),
    ("expansion in an expansion, only text", "echo \"$(cat <<'N'\n\"${x:-${y:-a}}\"\nN\n)\"; echo done", OTHER),
    ("expansion in an expansion, then a read", 'echo "$(echo "${x:-${y:-a}}")"; cat ~/code/demo-repo/app.py', READ),
    # dash has no `$'...'`, so the `$` is a part of a heredoc tag
    ("dollar tag, dash", dollar("$'E'", "$E"), WRITE),
    ("dollar tag with a number, dash", dollar("$'\\x45'", "$\\x45"), WRITE),
    ("dollar tag that ends in a backslash, dash", dollar("$'E\\'", "$E\\"), WRITE),
    ("dollar tag after a part of a word, dash", dollar("a$'E'", "a$E"), WRITE),
    ("two dollar parts in a tag, dash", dollar("$'a'$'b'", "$a$b"), WRITE),
    ("dollar tag with tabs, dash", dollar("-$'E'", "$E"), WRITE),
    ("dollar tag on the next line, dash", dollar("\\\n$'E'", "$E"), WRITE),
    ("dollar tag after a dollar string, dash", dollar("$'E'", "$E", "echo $'x\\'\n"), WRITE),
    ("tag that ends in a backslash, after a dollar string", dollar("$'E\\'", "$E\\", "echo $'x\\'\n"), WRITE),
    ("split tag", split_tag("<<\\\n$'E'"), WRITE),
    ("split tag, double quotes", split_tag('<<\\\n$"E"'), WRITE),
    ("split tag, tabs", split_tag('<<-\\\n$"E"'), WRITE),
    ("split tag, after a part of a word", split_tag('<<a\\\n$"E"', "a$E"), WRITE),
    ("split tag, after the dollar sign", split_tag('<<$\\\n"E"'), WRITE),
    ("split operator", split_tag("<\\\n<$'E'"), WRITE),
    ("split before the dash of the operator", split_tag("<<\\\n-$'E'"), WRITE),
    ("split tag in an inner command", "x=$(" + split_tag("<<\\\n$'E'") + ")", WRITE),
    ("dollar string over two lines, only text", "echo $'a\\'b' \\\n'c'; cat <<E\nd\nE", OTHER),
    ("dollar tag, body that is only text", "cat <<$'E'\nit's\nE\ngit status", OTHER),
    ("dollar string next to a heredoc, only text", "cat <<E | grep $'it\\'s'\nit's\nE", OTHER),
]

TIME_LIMIT = 2.0  # seconds
# About 100 to 200 KB each. A search that starts again from the same place takes much longer on these.
LONG = {
    "quoted commands with a comment bracket": 'echo "$( # ( )"\n' * 9000,
    "quoted commands with a comment quote": 'echo "$(cat <<N\n# \'\nN\n)"\n' * 5000,
    "many comment quotes in one command": 'echo "$(\n' + "# '\n" * 40000 + ')"',
    "many dollar tags": "cat <<$'E'\nx\nE\n" * 9000,
    "heredoc signs and no tag": "<<" * 100000,
    "quoted commands that a comment closes": 'echo "' + "$( # (\n)" * 4000 + ")" * 4000 + '"',
    "one long tag with dollar signs": "<<" + "a$" * 100000,
}


def check_time():
    """Read each long command one time, in all its readings. The limit is processor time."""
    failures = []
    for label, text in LONG.items():
        start = time.process_time()
        try:
            read_command(text, extract_subshells, mask_process_subs, tokenize_shell)
        except ValueError:
            pass  # the guard refuses what it cannot read
        seconds = time.process_time() - start
        if seconds >= TIME_LIMIT:
            failures.append(f"{label}: {seconds:.1f} s")
    return failures


def main():
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        fx = EnvFixture(tmp)
        with fx.environ():  # direct classifier calls read HOME from os.environ
            bot = bot_home(str(fx.bot))
            for label, command, wanted in CASES:
                got = classify_tool_call("Bash", {"command": command}, bot, str(fx.bot))[0]
                if got != wanted:
                    failures.append(f"{label}: wanted {wanted}, got {got}")
    failures += check_time()
    total = len(CASES) + len(LONG)
    for failure in failures:
        print(f"FAIL {failure}")
    if failures:
        print(f"bot-delegation-heredoc-selftest: {len(failures)} of {total} checks failed")
        return 1
    print(f"bot-delegation-heredoc-selftest: all {total} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
