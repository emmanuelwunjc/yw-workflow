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

WRITE, READ, OTHER, ALLOWED = "deny_write", "repo_read", "other", "allowlist"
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


def split_plain(tag, close="E"):
    """A plain tag over two lines, or one with an expansion, after a dollar string that dash closes sooner."""
    return split_tag("<<" + tag, close)


def later(tag="N", head="", tail="", split=None, last=EDIT):
    """An inner command where bash 3.2 finds another `)` when it runs it, and a tag over two lines after it."""
    return f"$(cat <<'{tag}'\n# )\n{head}{split or tag}\\\n\n{last}\n{tail}{tag}\n)"


def shift(tag, head="((x <<{}))", close=None):
    """A shift for most shells. dash reads two subshells, and a heredoc that ends at the tag, or at close."""
    return f"{head.format(tag)}\n: '\n{close or tag}\n{EDIT}\n# '\n"


QUOTE, ESCAPED = "'\n", "$$'x\\'"  # `$$` is a number, so the quote after it is a plain one
LATER_FIRST = f"$(cat <<'# N'\n# N\\\n\n# )\n{EDIT}\n# N\n)"  # the continued line comes before the bracket
SECOND = f"echo \"$(cat <<'# M'\n# )\n# M\\\n\n{EDIT}\n# '\n# M\n)\""
HIDES_QUOTE = "echo \"$(cat <<'N'\n# '\n# a\\\n)\n'\n)\"; "
HIDES_SLASHES = "echo \"$(cat <<'N'\n# )\n# \\\\\n'\n'\nN\n)\"; "
SLASHES = f"$(cat <<'N'\n# )\n# a\\\n'\n# b\\\\\n'\n)\nN\\\n\n{EDIT}\n'\nN\n)"
NOTE = "## Don't stop\n1) read it\n- it's `x` (a, b)\n### The reader's part (1\n# )\nSee: $(touch) and '\"'."

# (label, the word after `<<` in `((...))`, the line that closes it as a heredoc)
SHIFT_WORDS = [
    ("quoted blank", "'a '${y}", "a ${y}"),
    ("blank in double quotes", '"a "${y}', "a ${y}"),
    ("escaped blank", "\\ ${y}", " ${y}"),
    ("escaped blank in a word", "a\\ b${y}", "a b${y}"),
    ("quoted tab", "'a\t'${y}", "a\t${y}"),
    ("quoted bracket", "'a('${y}", "a(${y}"),
    ("quoted closing bracket", "'a)'${y}", "a)${y}"),
    ("escaped bracket", "\\(${y}", "(${y}"),
    ("quoted semicolon", "'a;'${y}", "a;${y}"),
    ("quoted greater sign", "'a>'${y}", "a>${y}"),
    ("quoted less sign", "'a<'${y}", "a<${y}"),
    ("quoted pipe", "'a|'${y}", "a|${y}"),
    ("quoted ampersand", "'a&'${y}", "a&${y}"),
    ("quoted blank, older arithmetic", "'a '$[y]", "a $[y]"),
    ("quoted blank, two lines", "'a '\\\n${y}", "a ${y}"),
    ("backticks", "`y`", "`y`"),
    ("backticks after a letter", "a`y`", "a`y`"),
    ("backticks after a quoted letter", "'a'`y`", "a`y`"),
    ("backticks after a quoted blank", '"a "`y`', "a `y`"),
    ("backticks with a quote", "`'y'`", "`y`"),
    ("backticks on the next line", "\\\n`y`", "`y`"),
    ("backticks over two lines", "`y\\\nz`", "`yz`"),
    ("quoted inner command", '"$(y)"${z}', "$(y)${z}"),
    ("quoted bracket, inner command", "'a('$(y)", "a($(y)"),
    ("bracket in an expansion", "${y:-a)b}", "${y:-a)b}"),
    ("bracket in an expansion, after a letter", "p${y:-a)b}", "p${y:-a)b}"),
    ("bracket in an expansion, after a quoted letter", "'p'${y:-a)b}", "p${y:-a)b}"),
    ("bracket in an expansion, two lines", "${y:-a)b}\\\n", "${y:-a)b}"),
    ("bracket in older arithmetic", "$[1)2]", "$[1)2]"),
]
# The same after a quoted bracket.
BRACKET_WORDS = [
    ("bracket in an expansion", "${y:-a)b}", "${y:-a)b}"),
    ("blank in an expansion", "${y:-a b}", "${y:-a b}"),
    ("semicolon in an expansion", "${y:-a;b}", "${y:-a;b}"),
    ("blank in older arithmetic", "$[1 + 2]", "$[1 + 2]"),
    ("dollar quote, expansion", "$'a'${y}", "a${y}"),
    ("dollar quote, older arithmetic", "$'a'$[y]", "a$[y]"),
    ("dollar quote, backticks", "$'a'`y`", "a`y`"),
    ("dollar quote with a number, backticks", "$'a\\x42'`y`", "aB`y`"),
    ("blank in backticks", "`y z`", "`y z`"),
    ("pipe in backticks", "`y|z`", "`y|z`"),
    ("quote in backticks", "`'y'`", "`'y'`"),
    ("double quote in backticks", '`"y"`', '`"y"`'),
    ("backslash in backticks", "`y\\az`", "`y\\az`"),
]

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
    # bash 3.2 can run an inner command up to a `)` after the one that it finds when it reads the line
    ("later bracket", f'echo "{later()}"', WRITE),
    ("later bracket, tag with a number sign", f'echo "{later("# N")}"', WRITE),
    ("later bracket, tag after a quote", f'echo "{later(head=QUOTE, tail=QUOTE)}"', WRITE),
    ("later bracket, tag after a dollar quote", f'echo "{later(head="$" + QUOTE, tail=QUOTE)}"', WRITE),
    ("later bracket, escaped quote in a string", f'echo "{later(head=ESCAPED + QUOTE, tail=QUOTE)}"', WRITE),
    ("continued line before the bracket", f'echo "{LATER_FIRST}"', WRITE),
    ("earlier command with a quote", HIDES_QUOTE + SECOND, WRITE),
    ("earlier command with two backslashes", HIDES_SLASHES + SECOND, WRITE),
    ("comment with two backslashes", f'echo "{SLASHES}"', WRITE),
    ("later bracket, in an inner command", f'x=$(echo "{later()}")', WRITE),
    ("later bracket, two strings deep", f'echo "$(echo "{later()}")"', WRITE),
    ("later bracket, in an expansion", f'echo "${{x:-{later()}}}"', WRITE),
    ("later bracket, in arithmetic", f'echo $(( 1 + "{later()}" ))', WRITE),
    ("later bracket, in a process substitution", f'cat <(echo "{later()}")', WRITE),
    ("later bracket, output of a program", f'cd ~/code/demo-repo; bash -c "{later(last="echo touch t.txt")}"', WRITE),
    ("later bracket, only text", f'echo "{later(last="echo done")}"', OTHER),
    ("two backslashes at the end of a line, only text", f'echo "{later(split="N" + chr(92) * 2)}"', OTHER),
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
    ("dash string, tag over two lines", split_plain("\\\n'E'"), WRITE),
    ("dash string, plain tag over two lines", split_plain("\\\nE"), WRITE),
    ("dash string, tag with a quoted sign", split_plain("\\\n\"$\"'E'", "$E"), WRITE),
    ("dash string, tag with an expansion", split_plain("${a}$'E'", "${a}$E"), WRITE),
    ("dash string, tag with backticks", split_plain("`a`$'E'", "`a`$E"), WRITE),
    ("dash string, tag with older arithmetic", split_plain("$[a]$'E'", "$[a]$E"), WRITE),
    ("dash string in a body", f"cat <<Z\n$(echo $'x\\'; {EDIT} # '\n)\nZ", WRITE),
    ("dash string, only text", "echo $'it\\'s done'", OTHER),
    ("dash string, then a read", "echo $'it\\'s' && cat ~/code/demo-repo/app.py", READ),
    ("dash string in an allowed command", "orca bot item set 5 --note $'it\\'s\\n; done'", ALLOWED),
    # dash has no `((...))` command
    ("shift, dash", shift("${y}"), WRITE),
    ("shift, older arithmetic, dash", shift("a$[y]"), WRITE),
    ("shift in brackets, dash", shift("${y}b", "(( (x << {}) ))"), WRITE),
    ("shift, then a command, dash", shift("${y}", "((cat <<{}; true))"), WRITE),
    ("shift, tag over two lines, dash", f"(( x = 1 << ${{y}}\\\n ))\n: '\n${{y}}\n{EDIT}\n# '\n", WRITE),
    ("shift, brackets over two lines, zsh", shift("$(y)", "(\\\n(x <<{}))"), WRITE),
    ("shift, then a read", "(( x = 1 << ${n} ))\ncat ~/code/demo-repo/app.py", READ),
    ("shifts, only arithmetic", "echo $'it\\'s'; (( x = 1 << ${n} )); (( y = 1 << (n + 1) ))\necho done", OTHER),
    ("shift by a number in brackets, only arithmetic", "(( x = 1 << (2) ))\necho done", OTHER),
    ("shift in a loop", "for (( i = 1 << ${n}; i > 0; i-- )); do echo $i; done\necho done", OTHER),
    *((f"shift by a word, {label}", shift(word, close=close), WRITE) for label, word, close in SHIFT_WORDS),
    *((f"shift after a bracket, {label}", shift(word, "((x '(' << {}))", close), WRITE)
      for label, word, close in BRACKET_WORDS),
    ("shift by an expansion, assignment", shift("${y:-a)b}", "(( x = 1 << {} ))"), WRITE),
    ("shift by an expansion, tabs", shift("${y:-a)b}", "((x <<-{}))", "\t${y:-a)b}"), WRITE),
    ("shift after a closing bracket", shift("$'a'${y}", "((x ')' << {}))", "a${y}"), WRITE),
    ("shift after a command", shift("$'a'`y`", "((echo '('; cat << {}))", "a`y`"), WRITE),
    ("shift after a bracket, tabs", shift("$'a'${y}", "((x '(' <<-{}))", "\ta${y}"), WRITE),
    ("shift by a word, tabs", shift("'a '${y}", "((x <<-{}))", "\ta ${y}"), WRITE),
    ("shift by backticks, tabs", shift("`y`", "((x <<-{}))", "\t`y`"), WRITE),
    ("shift by a word, assignment", shift("'a '${y}", "(( x = 1 << {} ))", "a ${y}"), WRITE),
    ("shift by a word, then a command", shift("'a '${y}", "((cat <<{}))", "a ${y}"), WRITE),
    ("shift by backticks, then a command", shift("`y`", "((cat <<{}))"), WRITE),
    ("shift by backticks, in an inner command", f"x=$( {shift('`y`')})", WRITE),
    ("shift by backticks, after a quoted bracket", shift("`y`", "((x '(' << {}))"), WRITE),
    ("shift by an inner command, after a quoted bracket", shift("$(y)", "((x '(' << {}))"), WRITE),
    ("shift by a sum, only arithmetic", "(( x = 1 << (n + 1) ))\necho done", OTHER),
    ("shift by an expansion, only arithmetic", "(( x = 1 << ${n} ))\necho done", OTHER),
    ("two shifts, only arithmetic", "(( x = 1 << 3 )); (( y = 1 << (n + 1) ))\necho done", OTHER),
    ("two shifts, expansion, only arithmetic", "(( x = 1 << ${n} )); (( y = 1 << (n + 1) ))\necho done", OTHER),
    ("shift by backticks on one line, only arithmetic", "(( x = 1 << `echo 3` )); echo done", OTHER),
    ("shift by a size, only arithmetic", "(( x = 1 << ${#a[@]} ))\necho done", OTHER),
    ("shift in a loop, then a read", "for (( i = 1 << ${n}; i > 0; i-- )); do :; done\ncat ~/code/demo-repo/app.py", READ),
    ("shift by an inner command, only arithmetic", "(( x = 1 << $(echo 3) ))\necho done", OTHER),
    ("shift in an assignment, only arithmetic", "(( x <<= ${n} ))\necho done", OTHER),
    ("shift over two lines, only arithmetic", "(( x = 1 <<\n n ))\necho done", OTHER),
    ("shift by backticks on one line, then a read", "(( x = 1 << `echo 3` )); cat ~/code/demo-repo/app.py", READ),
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
    "quoted commands with a later bracket": ("echo \"$(cat <<'N'\n# )\nN\\\n\na\nN\n)\"\n") * 3000,
    "continued lines in inner commands": 'echo "$(\\\n' * 3000 + "# '\n" + ')"' * 3000,
    "dollar strings with an escaped quote": "echo $'x\\'y' # '\n" * 5000,
    "shifts that dash reads as heredocs": "(( x = 1 << ${y} ))\n" * 5000,
    "shifts by backticks": "(( x = 1 << `y` ))\n" * 5000,
    "shifts by a word with a quoted blank": "((x << 'a '${y}))\n" * 5000,
    "one long shift by backticks": "((x <<" + "a`y`" * 10000 + "))",
    "sums that never close": "((x " * 40000,
    "shifts by a size that never close": "(( x = 1 << ${#y} " * 9000,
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
