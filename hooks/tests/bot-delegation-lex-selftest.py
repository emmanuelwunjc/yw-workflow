#!/usr/bin/env python3
"""Self-test: bot-delegation-guard reads command text and options as the shell reads them.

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

WRITE, OTHER, ALLOWED = "deny_write", "other", "allowlist"
FILE = "~/code/demo-repo/t.txt"
EDIT = "touch ~/code/demo-repo/t.txt"
BRANCH = 'echo "$(case a in a) echo " # " ;; esac)"'
END = f'echo " # "; {EDIT}'
PY_EDIT = 'open("t.txt", "w").write("x")'

TIME_LIMIT = 2.0  # seconds
# About 200 KB each. A slow search for the closing line takes minutes on these.
LONG = {
    "many open heredocs": "".join(f"cat <<E{n}\n" for n in range(16500)),
    "a word with case in it": "lowercase " * 20000,
    "case in case": "case a in a) " * 15000,
    "one long tag": f"cat <<{'a' * 200000}\n",
    "blank lines": "cat <<E\n" + "\n" * 200000,
    "continued lines": "a \\\n" * 50000,
    "heredoc in heredoc": "".join(f"cat <<E{n}\n$(" for n in range(14000)) + "\n",
    "quoted separators": "';' " * 50000,
    "quoted tags with no end": "x\\\ny; " + "cat <<\"a " * 22000,
    "comments before a body": "cat <<E # \\\nE\n" * 14000,
    "words over two lines": "echo $\\\n'a\\' # '; " * 990 + "echo a; " * 22500,
}
# (label, command, wanted verdict)
CASES = [
    # options that take a value, in front of an inline program
    ("python, warning option", f"cd ~/code/demo-repo && python3 -W ignore -c '{PY_EDIT}'", WRITE),
    ("python, implementation option", f"cd ~/code/demo-repo && python3 -X utf8 -c '{PY_EDIT}'", WRITE),
    ("python, joined value", f"cd ~/code/demo-repo && python3 -Wignore -c '{PY_EDIT}'", WRITE),
    ("python, script path", "python3 -W ignore run.py -c x", OTHER),
    ("bash, joined options", f"bash -euo pipefail -c '{EDIT}'", WRITE),
    ("bash, two options", f"bash -e -o pipefail -c '{EDIT}'", WRITE),
    ("bash, option after -c", f"bash -c -o pipefail '{EDIT}'", WRITE),
    ("bash, shell option", f"bash -O extglob -c '{EDIT}'", WRITE),
    ("bash, startup file", f"bash --rcfile /dev/null -c '{EDIT}'", WRITE),
    ("zsh, joined value", f"zsh -oerrexit -c '{EDIT}'", WRITE),
    ("zsh, long option with a plus sign", f"zsh +-evallineno -c '{EDIT}'", WRITE),
    ("zsh, plus sign, script path", f"zsh +-evallineno run.sh '{EDIT}'", OTHER),
    ("zsh, plus sign, option with a value", f"zsh +-emulate sh -c '{EDIT}'", WRITE),
    ("zsh, plus sign, letter c in the name", f"zsh +-caseglob run.sh '{EDIT}'", OTHER),
    ("bash, script path", f"bash -euo pipefail run.sh -c '{EDIT}'", OTHER),
    # heredocs
    ("operator in single quotes", f"echo '<<E'\n{EDIT}\nE", WRITE),
    ("operator in double quotes", f'echo "<<E"\n{EDIT}\nE', WRITE),
    ("operator in inline code", f"cd ~/code/demo-repo && python3 -c 'E = 1\nx = 1 <<E\n{PY_EDIT}\nE\n'", WRITE),
    ("arithmetic shift", f"echo $((1<<2))\n{EDIT}\n2", WRITE),
    ("here-string", f"cat <<<E\n{EDIT}\nE", WRITE),
    ("heredoc body", f"cat <<E\n{EDIT}\nE", OTHER),
    ("command after a heredoc", f"cat <<E\nit's\nE\n{EDIT}", WRITE),
    ("heredoc for a shell", f"bash <<E\n{EDIT}\nE", WRITE),
    ("heredoc in a substitution", f"echo \"$(cat <<'E'\nit's\n{EDIT}\nE\n)\"", OTHER),
    # the closing line of a heredoc
    ("backslash in single quotes", f"cat <<'a\\b'\nx\na\\b\n{EDIT}\nab", WRITE),
    ("backslash in double quotes", f'cat <<"a\\b"\nx\na\\b\n{EDIT}\nab', WRITE),
    ("quotes in a part of the tag", f"cat <<a'\\b'\nx\na\\b\n{EDIT}\nab", WRITE),
    ("double quote in single quotes", f"cat <<'a\"b'\nx\na\"b\n{EDIT}\nab", WRITE),
    ("single quote in double quotes", f"cat <<\"a'b\"\nx\na'b\n{EDIT}\nab", WRITE),
    ("escaped double quote", f'cat <<"a\\"b"\nx\na"b\n{EDIT}\nab', WRITE),
    ("escaped dollar sign", f'cat <<"a\\$b"\nx\na$b\n{EDIT}\nab', WRITE),
    ("backslash outside quotes", f"cat <<a\\b\nx\nab\n{EDIT}\na\\b", WRITE),
    ("carriage return in the tag", f"cat <<E\r\nx\nE\r\n{EDIT}\nE", WRITE),
    # the newline that starts a heredoc body
    ("substitution closes first", f"echo $(cat <<'E F')\n{EDIT}\nE F", WRITE),
    ("quoted substitution closes first", f"echo \"$(cat <<E)\"\n{EDIT}\nE", WRITE),
    ("substitution closes first, bash 5", f"echo $(cat <<E)\nit's\nE\n{EDIT}", WRITE),
    ("newline of an inner command", f"cat <<E; echo $(echo a\n{EDIT}\nE\n)\nx\nE", WRITE),
    ("subshell closes first", f"(cat <<E)\n{EDIT}\nE", OTHER),
    ("two open brackets, subshells", f"((cat <<E\nit's\nE\n); {EDIT})", WRITE),
    ("substitution ends on the tag line", f"echo $(cat <<E\nit's\nE)\n{EDIT}\nE", WRITE),
    # backticks, with one level of backslashes
    ("escaped quotes in quoted backticks", f"echo \"`echo \\\"<<'E F' \\\"\n{EDIT}\nE F\n`\"", WRITE),
    ("escaped quotes, plain tag", f"echo \"`echo \\\"<<E \\\"\n{EDIT}\nE\n`\"", WRITE),
    ("backticks in backticks", f"echo \"`echo \\`echo \\\"<<'E F' \\\"\\`\n{EDIT}\nE F\n`\"", WRITE),
    ("escaped quotes, number sign", f"echo \"`echo \\\" #\\\"; {EDIT}`\"", WRITE),
    ("comment in backticks", f"echo `echo a # b`; {EDIT}", WRITE),
    ("text in quoted backticks", f"echo \"`echo \\\"{EDIT}\\\"`\"", OTHER),
    # case patterns in a substitution
    ("pattern, quoted operator", f"echo \"$(case a in a) echo \"<<'E F' \" ;; esac)\"\n{EDIT}\nE F", WRITE),
    ("pattern, then a heredoc", f"echo $(case a in a) echo a;; esac; cat <<'E F')\n{EDIT}\nE F", WRITE),
    ("pattern, quoted number sign", f"echo \"$(case a in a) echo \" # \" ;; esac)\"; {EDIT}", WRITE),
    ("pattern, command", f"echo \"$(case a in a) {EDIT};; esac)\"", WRITE),
    ("pattern with two brackets", f"echo \"$(case a in (a) echo \" # \" ;; esac)\"; {EDIT}", WRITE),
    ("no pattern", f"echo \"$(case a in esac; echo \" # \")\"; {EDIT}", WRITE),
    ("esac as a pattern", f"echo \"$(case x in a|esac) echo \" # \" ;; esac)\"; {EDIT}", WRITE),
    ("case as a pattern", f"echo a#b; echo \"$(case x in a|case) echo 1 ;; b|case) echo 2 ;; esac)\"; {END}", WRITE),
    ("keyword arguments", f"echo a#b; echo \"$(echo if case; echo if case)\"; {END}", WRITE),
    ("pattern, then keyword arguments", f"{BRANCH}; echo \"$(echo if case)\"; {END}", WRITE),
    ("pattern, then another keyword argument", f"{BRANCH}; echo \"$(echo in case)\"; {END}", WRITE),
    ("pattern, then arguments with a word", f"{BRANCH}; echo \"$(echo if case x)\"; {END}", WRITE),
    ("case pattern with a space", f"{BRANCH}; echo \"$(case x in a|case ) echo 1 ;; esac)\"; {END}", WRITE),
    ("case after a sign argument", f"{BRANCH}; echo \"$(echo ! case x)\"; {END}", WRITE),
    ("case after a substitution", f"{BRANCH}; echo \"$(echo $(true) case x)\"; {END}", WRITE),
    ("case after an escaped separator", f"{BRANCH}; echo \"$(echo \\; case x)\"; {END}", WRITE),
    ("esac after a group", f"echo a#b; echo \"$(case a in a) {{ echo \" # \"; }} esac)\"; {END}", WRITE),
    ("esac after a subshell", f"echo a#b; echo \"$(case a in a) (echo \" # \") esac)\"; {END}", WRITE),
    ("case in a case", f"echo a#b; echo \"$(case a in a) case b in b) echo \" # \";; esac esac)\"; {END}", WRITE),
    ("case after a keyword", f"echo a#b; echo \"$(if ! case a in a) echo \" # \";; esac; then :; fi)\"; {END}", WRITE),
    ("case with no write", f"{BRANCH}; echo \"$(case x in a|esac) echo b ;; esac)\"; echo '{EDIT}'", OTHER),
    ("case as an argument", f"echo \"$(echo case)\"; echo ' # '; {EDIT}", WRITE),
    # comments
    ("number sign inside a word", f"echo a#b\n{EDIT}", WRITE),
    ("number sign in an expansion", f"echo ${{x#y}}\n{EDIT}", WRITE),
    ("number sign after a substitution", f"echo $(echo a)#b; {EDIT}", WRITE),
    ("number sign after backticks", f"echo `echo a`#b; {EDIT}", WRITE),
    ("number sign after arithmetic", f"echo $((1))#b; {EDIT}", WRITE),
    ("number sign after an escaped space", f"echo a\\ #b; {EDIT}", WRITE),
    ("number sign, then an open quote", f"echo a#b; {EDIT}\necho 'c", WRITE),
    ("expansion, then an open quote", f"echo ${{x#y}}; {EDIT}\necho \"c", WRITE),
    ("quote in a quoted substitution", f"echo \"$(echo '\"')\"; {EDIT}", WRITE),
    ("comment after a subshell", f"(echo a)#b; {EDIT}", OTHER),
    ("comment, then a command", f"echo a # b\n{EDIT}", WRITE),
    ("comment with a quote", f"echo a # it's\n{EDIT}", WRITE),
    ("command before an open quote", f"echo a # )\n{EDIT}\n\"", WRITE),
    ("command before an open substitution", f"{EDIT}\ncat <(", WRITE),
    ("command text in a comment", f"echo a # {EDIT}", OTHER),
    # a line that continues on the next line
    ("continued arguments", f"touch \\\n  {FILE}", WRITE),
    ("continued word", f"tou\\\nch {FILE}", WRITE),
    ("continued arguments, inner shell", f"bash -c 'touch \\\n  {FILE}'", WRITE),
    ("continued dollar sign", f"echo \"$\\\n({EDIT})\"", WRITE),
    ("continued line, then a number sign", f"echo a\\\n#b; {EDIT}", WRITE),
    ("continued line, then a comment", f"echo a \\\n# {EDIT}", OTHER),
    ("two backslashes", f"echo a\\\\\n{EDIT}", WRITE),
    ("continued closing line", f"cat <<E\nx\nE\\\n\n{EDIT}\nE", WRITE),
    ("comment that ends in a backslash", f"echo a # b \\\n{EDIT}", WRITE),
    ("sign over two lines", f"echo $\\\n'a\\' # '; {EDIT}", WRITE),
    ("sign over two lines, two times", f"echo $\\\n'a\\' # '; echo $\\\n'b\\' # '; {EDIT}", WRITE),
    ("sign over two lines, two times, in quotes", f"echo \"$(echo $\\\n'a\\' # '; echo $\\\n'b\\' # '; {EDIT})\"", WRITE),
    ("escaped quote in a substitution in quotes", f"echo \"$(echo $'a\\' # '; {EDIT})\"", WRITE),
    ("escaped quote in a substitution in a body", f"cat <<E\n$(echo $'a\\' # '; {EDIT})\nE", WRITE),
    ("escaped quote and a separator, only text", f"echo \"$(echo $'a\\'; {EDIT}')\"", OTHER),
    ("sign over two lines, then a comment", f"echo $\\\n'a\\' # '; echo b # c \\\n{EDIT}", WRITE),
    ("sign over two lines, more than the limit", "echo $\\\n'a\\' # '; " * 1100 + EDIT, WRITE),
    ("keyword over two lines", f"echo \"$(ca\\\nse a in a) echo \" # \" ;; es\\\nac)\"; {EDIT}", WRITE),
    ("tag over two lines", f"cat <<E\\\nF\nit's\nEF\n{EDIT}", WRITE),
    ("quoted tag over two lines", f"cat <<\"E\\\nF\"\nit's\nEF\n{EDIT} # '", WRITE),
    ("quoted tag over two lines, separator", f"cat <<\"E\\\nF\"\nit's\nEF\ntouch \";\" {FILE}", WRITE),
    ("quoted tag over two lines, tabs", f"cat <<-\"E\\\nF\"\nit's\n\tEF\n{EDIT} # '", WRITE),
    ("quoted part of a tag over two lines", f"cat <<a\"E\\\nF\"\nit's\naEF\n{EDIT} # '", WRITE),
    ("quoted tag with an escaped quote", f"cat <<a\"E\\\"\\\nF\"\nit's\naE\"F\n{EDIT} # '", WRITE),
    ("string that ends in a sign, two strings", f"echo \"a<<\" # \"\\\ntouch \";\" {FILE}", WRITE),
    ("string that ends in a sign, then a comment", f"echo \"a<<\" # b\\\ntouch \";\" {FILE}", WRITE),
    ("comment before a body, separator", f"cat <<E # \\\nE\ntouch \";\" {FILE}\necho '\nE\n'", WRITE),
    ("comment before a body, escaped quote", f"cat <<E # \\\nE\necho $'a\\' # '; {EDIT}\necho '\nE\n'", WRITE),
    ("comment before a body, quoted path", f"cat <<E # \\\nE\ntouch $'{FILE}'\necho '\nE\n'", WRITE),
    ("comment before a body, three backslashes", f"cat <<E # \\\\\\\nE\ntouch \";\" {FILE}\necho '\nE\n'", WRITE),
    ("comment before a body, tabs", f"cat <<-E # \\\n\tE\ntouch \";\" {FILE}\necho '\nE\n'", WRITE),
    ("comment before a body, joined closing line", f"cat <<EF # \\\nE\\\nF\ntouch \";\" {FILE}\necho '\nEF\n'", WRITE),
    ("closing line over two lines", f"cat <<E\nit's\nx\\\nE\nE\n{EDIT}", WRITE),
    ("continued line in a quoted body", f"cat <<'E'\nit's \\\nE\n{EDIT}", WRITE),
    ("continued line in single quotes", f"bash -c 'echo a # b \\\n{EDIT}'", WRITE),
    # commands in a heredoc body
    ("substitution in a body", f"cat <<E\n$({EDIT})\nE", WRITE),
    ("backticks in a body", f"cat <<E\n`{EDIT}`\nE", WRITE),
    ("substitution after a quote in a body", f"cat <<E\nit's $({EDIT})\nE", WRITE),
    ("substitution in an expansion in a body", f"cat <<E\n${{x:-$({EDIT})}}\nE", WRITE),
    ("body in a body", f"cat <<E\n$(cat <<F\n$({EDIT})\nF\n)\nE", WRITE),
    ("body with a quoted tag", f"cat <<'E'\n$({EDIT})\nE", OTHER),
    ("body with an escaped tag", f"cat <<\\E\n$({EDIT})\nE", OTHER),
    ("escaped substitution in a body", f"cat <<E\n\\$({EDIT})\nE", OTHER),
    # separators that are only text
    ("quoted semicolon", f"touch ';' {FILE}", WRITE),
    ("quoted operator", f'touch "&&" {FILE}', WRITE),
    ("escaped bracket", f"touch \\( {FILE}", WRITE),
    ("quoted newline", f"touch '\n' {FILE}", WRITE),
    ("arithmetic argument", f"touch $((1)) {FILE}", WRITE),
    ("arithmetic argument with brackets", f"touch $((2*(1+1))) {FILE}", WRITE),
    ("arithmetic argument with a name", f"touch $((${{x}}+1)) {FILE}", WRITE),
    ("arithmetic argument, older form", f"touch $[1|2] {FILE}", WRITE),
    ("separator in an expansion", f"touch ${{x:-;}} {FILE}", WRITE),
    ("quote over two lines, then an open quote", f"echo 'a\n'; {EDIT}\necho 'b", WRITE),
    ("quoted semicolon in an allowed command", "orca bot item set 5 --note 'a; b'", ALLOWED),
    # quotes with a dollar sign
    ("escaped quote", f"echo $'a\\' # '; {EDIT}", WRITE),
    ("quoted path", f"touch $'{FILE}'", WRITE),
    ("path with a character number", f"touch $'\\x7e/code/demo-repo/t.txt'", WRITE),
    ("quoted program", f"bash -c $'echo a\\n{EDIT}'", WRITE),
    ("control character, bash", f"bash -c $'echo a\\cJ{EDIT}'", WRITE),
    ("control character between words, bash", f"bash -c $'touch\\cI{FILE}'", WRITE),
    ("control character in a substitution", f"echo $(bash -c $'echo a\\cJ{EDIT}')", WRITE),
    ("control character, zsh", f"zsh -c $'echo a\\C-J{EDIT}'", WRITE),
    ("control character between words, zsh", f"zsh -c $'touch\\C-I{FILE}'", WRITE),
    ("control character without a dash, zsh", f"zsh -c $'echo a\\CJ{EDIT}'", WRITE),
    ("control character from a number, zsh", f"zsh -c $'echo a\\C-\\x4a{EDIT}'", WRITE),
    ("character number in braces, bash", f"touch $'\\x{{7e}}/code/demo-repo/t.txt'", WRITE),
    ("text after a zero byte, bash", f"touch$'\\0x' {FILE}", WRITE),
    ("unknown escape, zsh", f"touch $'~/c\\ode/demo-repo/t.txt'", WRITE),
    ("control character in a text", f"echo $'a\\cJ{EDIT}'", OTHER),
    ("command text after an escaped quote", f"echo $'\\'{EDIT}'", OTHER),
    # more places where a case can start
    ("function without brackets", f"echo \"$(function f {{ case a in a) echo \" # \" ;; esac; }}; f)\"; {EDIT}", WRITE),
    ("coprocess", f"echo \"$(coproc case a in a) echo \" # \" ;; esac)\"; {EDIT}", WRITE),
    ("named coprocess", f"echo \"$(coproc N {{ case a in a) echo \" # \" ;; esac; }})\"; {EDIT}", WRITE),
    ("repeated case", f"echo \"$(repeat 1 case a in a) echo \" # \" ;; esac)\"; {EDIT}", WRITE),
    ("bracket, then a newline in a pattern", f"echo \"$(case x in\n(\nesac) echo \" # \" ;; esac)\"; {EDIT}", WRITE),
    ("newline between two patterns", f"echo \"$(case x in (a|\nesac) echo \" # \" ;; esac)\"; {EDIT}", WRITE),
    ("two brackets with a case", f"echo \"$((case a in a) echo \" # \" ;; esac); echo \" # \")\"; {EDIT}", WRITE),
    # the name of the orca command
    ("orca name with a default", "${ORCA_CLI_COMMAND:-orca} bot status", ALLOWED),
    ("orca name with a short default", "${ORCA_CLI_COMMAND-orca} bot status", ALLOWED),
]


def check_time():
    """Read each long command one time, in all its readings. The limit is processor time."""
    failures = []
    for label, text in LONG.items():
        start = time.process_time()
        read_command(text, extract_subshells, mask_process_subs, tokenize_shell)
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
        event = {"session_id": "lex", "cwd": str(fx.bot), "tool_name": "Bash",
                 "tool_input": {"command": f"bash -euo pipefail -c '{EDIT}'"}}
        denied, reason = fx.run_guard(event, real=True)
        if not (denied and "Rule 1" in reason):
            failures.append("guard CLI: wanted a Rule 1 refusal")
    failures += check_time()
    total = len(CASES) + len(LONG) + 1
    for failure in failures:
        print(f"FAIL {failure}")
    if failures:
        print(f"bot-delegation-lex-selftest: {len(failures)} of {total} checks failed")
        return 1
    print(f"bot-delegation-lex-selftest: all {total} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
