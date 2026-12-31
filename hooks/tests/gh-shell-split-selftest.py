#!/usr/bin/env python3
"""Self-test for the shell command reader behind gh_shell_lib.iter_gh_commands.

BASH_ROWS is a parity case table for bash 5.3, the first reading of the text. Each row holds
the calls that bash makes: the folder, GH_REPO and the arguments of each `gh`. The values are written out, so
the test needs no live bash and runs on Windows too.
"""
from pathlib import Path
import re
import sys
import time
import unittest
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR.parent))

import gh_shell_lib  # noqa: E402
from gh_shell_split import split_commands  # noqa: E402

G = "gh pr create -t t -b b"
N = "gh pr list"
ARGS = ("pr", "create", "-t", "t", "-b", "b")
SPEED_BYTES = 200_000
SPEED_SECONDS = 2.0


def call(folder="", args=ARGS, repo=None):
    return folder, repo, list(args)


def body(text):
    return call(args=("pr", "create", "-t", "t", "-b", text))


HERE, OTHER, SUB = call(), call("other"), call("sub")
LIST, LIST_OTHER = call(args=("pr", "list")), call("other", ("pr", "list"))

BASH_ROWS = (
    # One command, and the quoting inside it.
    ("one call", G, [HERE]),
    ("cd then semicolon", f"cd sub; {G}", [SUB]),
    ("quoted newline in a body", "gh pr create -t t -b 'a\ncd sub\nb'", [body("a\ncd sub\nb")]),
    ("brace group keeps cd", f"{{ cd other; }}; {G}", [OTHER]),
    ("comment holds a call", f"true # {G}", []),
    ("trailing backslash", f"{G} \\", [call(args=(*ARGS, "\\"))]),
    ("escaped blank", "gh pr create -t t -b a\\ b", [body("a b")]),
    ("escapes in double quotes", 'gh pr create -t t -b "a\\"b\\$c\\d"', [body('a"b$c\\d')]),
    # Lines.
    ("second line", f"true\n{G}", [HERE]),
    ("CRLF lines", f"cd sub\r\n{G}", [SUB]),
    ("line after cd", f"cd sub\n{G}", [SUB]),
    ("line after export", f"export GH_REPO=a/b\n{G}", [call(repo="a/b")]),
    ("line after a comment", f"true # it's a note\n{G}", [HERE]),
    ("continuation in a call", "gh pr create -t t \\\n-b b", [HERE]),
    ("continuation before a call", f"true && \\\n{G}", [HERE]),
    ("operator split by a continuation", f"cd other &\\\n& {G}", [OTHER]),
    ("body operator split by a continuation", f"cat <\\\n<B >/dev/null\nit's\nB\n{G}", [HERE]),
    ("newline after &&", f"true &&\n{G}", [HERE]),
    ("newline after a pipe", f"cd other |\ntrue\n{G}", [HERE]),
    ("if block on lines", f"if true\nthen\n{G}\nfi", [HERE]),
    ("for block on lines", f"for x in 1\ndo\n  {G}\ndone", [HERE]),
    ("mid-word hash", f"true a#b; {G}", [HERE]),
    ("substitution then semicolon", f"X=$(true); {G}", [HERE]),
    ("substitution then newline", f"X=$(true)\n{G}", [HERE]),
    ("subshell then semicolon", f"(true); {G}", [HERE]),
    ("array", f"a=(1 '2 )' 3)\n{G}", [HERE]),
    ("process substitution", f"cat <(true) >/dev/null\n{G}", [HERE]),
    ("here-string", f"cat <<<x >/dev/null\n{G}", [HERE]),
    # ANSI-C quotes.
    ("ANSI-C quote before a call", f"x=$'it\\'s'; {G}", [HERE]),
    ("ANSI-C quote after a call", f"{G}; x=$'it\\'s'", [HERE]),
    ("ANSI-C quotes around a call", f"x=$'a\\'b'; {G}; y=$'c\\'d'", [HERE]),
    ("ANSI-C body", "gh pr create -t t -b $'## ELI5\\nit\\'s fine\\x21\\101'", [body("## ELI5\nit's fine!A")]),
    # Each subshell has its own folder and variables.
    ("subshell cd then &&", f"(cd other) && {G}", [HERE]),
    ("subshell cd then semicolon", f"(cd other); {G}", [HERE]),
    ("subshell pushd", f"(pushd other >/dev/null) && {G}", [HERE]),
    ("subshell export", f"(export GH_REPO=a/b) && {G}", [HERE]),
    ("call inside, then outside", f"(cd other && {G}) && {G}", [OTHER, HERE]),
    ("cd in a pipeline", f"cd other | true; {G}", [HERE]),
    ("cd in a background job", f"cd other & wait; {G}", [HERE]),
    ("background list", f"cd other && true & wait; {G}", [HERE]),
    ("background list with braces", f"{{ cd other; }} && true & wait; {G}", [HERE]),
    ("cd in a substitution", f"X=$(cd other && pwd); {G}", [HERE]),
    ("cd in a quoted substitution", f'X="$(cd other; pwd)"; {G}', [HERE]),
    # Here-documents.
    ("here-document holds a call", f"cat <<'EOF' >/dev/null\n{G}\nEOF\ntrue", []),
    ("here-document after an apostrophe", f"echo \"it's\" >/dev/null && cat <<'EOF' >/dev/null\n{G}\nEOF\ntrue", []),
    ("here-document body argument", "gh pr create -t t -b \"$(cat <<'EOF'\n## ELI5\nit's ) fine\nEOF\n)\"",
     [body("## ELI5\nit's ) fine")]),
    ("tab-stripped body argument", "gh pr create -t t -b \"$(cat <<-'EOF'\n\thello\n\tEOF\n)\"", [body("hello")]),
    ("unquoted tab-stripped body argument", "gh pr create -t t -b $(cat <<-'EOF'\n\thello\n\tEOF\n)", [body("hello")]),
    ("operator, then one in a comment", f"cat <<'EOF' >/dev/null # see <<NOTE\nhello\nEOF\n{G}", [HERE]),
    ("quoted operator, then a real one", f"echo \"<<X\" >/dev/null && cat <<'EOF' >/dev/null\nhello\nEOF\n{G}", [HERE]),
    ("real operator, then a quoted one", f"cat <<'EOF' >/dev/null; echo '<<X' >/dev/null\nhello\nEOF\n{G}", [HERE]),
    ("ANSI-C operator, then a real one", f"x=$'<<X'; cat <<EOF >/dev/null\nhello\nEOF\n{G}", [HERE]),
    ("two bodies on one line", f"cat <<A <<B >/dev/null\n{G}\nA\n{G}\nB\n{G}", [HERE]),
    ("tab-stripped body", f"cat <<-EOF >/dev/null\n\t{G}\n\tEOF\n{G}", [HERE]),
    ("body with a paren in a substitution", f"x=$(cat <<'EOF'\n) it's <<NOTE\nEOF\n)\n{G}", [HERE]),
    # Arithmetic, and two subshells that open together.
    ("arithmetic command", f"(( 1 > 0 )) && {G}", [HERE]),
    ("arithmetic shift", f"(( x = 1 << 2 ))\n{G}", [HERE]),
    ("arithmetic shift in a value", f"x=$((1<<2))\n{G}", [HERE]),
    ("arithmetic shift with a base", f"(( x = 16#ff << 2 ))\n{G}", [HERE]),
    ("arithmetic after an apostrophe in a body", f"cat <<EOF >/dev/null\nit's\nEOF\n(( x = 1 << 2 ))\n{G}", [HERE]),
    ("arithmetic after an apostrophe in a comment", f"# it's\n(( x = 1 << 2 ))\n{G}", [HERE]),
    ("arithmetic for loop", f"for ((i = 1 << 2; i < 1; i++)); do :; done\n{G}", [HERE]),
    ("two subshells", f"((cd other); true) && {G}", [HERE]),
    ("two subshells, double-quoted parens", f'((echo "))" >/dev/null && {G}); true)', [HERE]),
    ("two subshells, single-quoted parens", f"((echo '))' >/dev/null && {G}); true)", [HERE]),
    ("two subshells, ANSI-C parens", f"((echo $'\\'))' >/dev/null && {G}); true)", [HERE]),
    ("two subshells, escaped parens", f"((echo \\)\\) >/dev/null && {G}); true)", [HERE]),
    ("two subshells, nested quotes", f'((echo "$(echo ")" )" "))" >/dev/null && {G}); true)', [HERE]),
    ("two subshells, paren in an expansion", f"((x=a; echo ${{x%)}} >/dev/null); {G})", [HERE]),
    ("two subshells in a substitution", f'x=$((echo "))" >/dev/null; {G}); true)', [HERE]),
    ("two subshells in quotes", f'x="$( ((echo "))" >/dev/null; {G}); true) )"', [HERE]),
    # Commands inside an arithmetic value or an expansion.
    ("substitution in an arithmetic command", f"(( $({G}; echo 1) ))", [HERE]),
    ("substitution in an arithmetic value", f"x=$(( $({G}; echo 1) + 1 )); {G}", [HERE, HERE]),
    ("substitution in a quoted arithmetic value", f'x="$(( $({G}; echo 1) ))"', [HERE]),
    ("substitution in an arithmetic for loop", f"for ((i=0; i<$({G}; echo 0); i++)); do :; done", [HERE]),
    ("cd in an arithmetic substitution", f"(( $(cd other; {G}; echo 1) )); {G}", [OTHER, HERE]),
    ("quotes in an arithmetic substitution", f'(( x = $(echo "))" >/dev/null; {G}; echo 1) ))', [HERE]),
    ("nested arithmetic substitutions", f"(( $(( $({G}; echo 1) )) )); {G}", [HERE, HERE]),
    ("substitution in an expansion", f"x=${{y:-$({G})}}; {G}", [HERE, HERE]),
    ("substitution in a quoted expansion", f'x="${{y:-$({G})}}"', [HERE]),
    ("two subshells, call in a substitution", f'((x=$({G}); true); {G})', [HERE, HERE]),
    ("two subshells, case in a substitution", f"(( {G} && echo $(case x in x) echo hi;; esac)); true)", [HERE]),
    ("case in an arithmetic substitution", f"(( $(case x in x) echo 1;; esac) )); {G}", [HERE]),
    # Quotes and blanks inside an expansion.
    ("quoted expansion with an inner quote", f'echo "${{x:-"it\'s"}}"; {G}', [HERE]),
    ("quoted expansion holds a cd", f'echo "${{x:-";cd other;"}}"; {G}', [HERE]),
    ("quoted expansion holds an export", f'echo "${{x:-";export GH_REPO=a/b;"}}"; {G}', [HERE]),
    ("quoted expansion holds a call", f'echo "${{x:-"; {G};"}}"', []),
    ("quoted expansion with single quotes", f"echo \"${{x:-'}}'}}\" \"${{x:-'\"'}}\"; {G}", [HERE]),
    ("nested quoted expansions", f'echo "${{x:-"${{y:-"a;b"}}"}}"; {G}', [HERE]),
    ("expansion with a blank", f"echo ${{x:-a ; cd other}}; {G}", [HERE]),
    ("expansion with quotes", f"echo ${{x:-'}}' \"}}\"}}; {G}", [HERE]),
    ("two subshells, quoted parens in an expansion", f'(( {G} && echo "${{x:-"a))"}}" ); true)', [HERE]),
    ("quoted expansion, quoted brace after a letter", f"echo \"${{x:-a'}}\"'}}\"; {G}", [HERE]),
    ("quoted expansion, quoted cd after a letter", f"echo \"${{x:-a'}}\";cd other;echo \"'}}\"; {G}", [HERE]),
    ("quoted expansion, quoted text after a letter", f"echo \"${{x:-a'b'c}}\"; {G}", [HERE]),
    ("quoted expansion, quoted backslash", f"echo \"${{x:-a'\\'}}\"; {G}", [HERE]),
    # `${ list; }` runs in the same shell, and a `}` closes it only as a first word.
    ("command brace", f"x=${{ {G}; }}; {N}", [HERE, LIST]),
    ("command brace on lines", f"x=${{\n{G}\n}}\n{N}", [HERE, LIST]),
    ("command brace after a continuation", f"x=${{\\\n {G}; }}; {N}", [HERE, LIST]),
    ("command brace keeps cd", f"x=${{ cd other; }}; {G}", [OTHER]),
    ("command brace, pipe form", f"x=${{| {G}; }}; {N}", [HERE, LIST]),
    ("command brace, pipe form keeps cd", f"x=${{|cd other; }}; {G}", [OTHER]),
    ("command brace, brace as an argument", f"x=${{ echo }} ; {G}; }}; {N}", [HERE, LIST]),
    ("command brace after a group", f"x=${{ ({G}) }}; {N}", [HERE, LIST]),
    ("command brace holds a block", f"x=${{ {{ {G}; }}; }}; {N}", [HERE, LIST]),
    ("command brace closes after a block", f"x=${{ {{ {G}; }}}}; {N}", [HERE, LIST]),
    ("quoted command brace", f'echo "${{ {G}; }}"; {N}', [HERE, LIST]),
    ("quoted command brace, then a call", f'x="${{ true; }}" && {G}', [HERE]),
    ("quoted command brace, pipe form", f'x="${{|REPLY=ok; }}" && {G}', [HERE]),
    ("command brace in a quoted expansion", f'echo "${{x:-${{ true; }}}}" && {G}', [HERE]),
    ("body in a command brace, then an outer body", f"cat <<A >/dev/null; x=${{ cat <<B\nb\nB\n}}\n{G}\nA\n{N}", [LIST]),
    # A named block: the words before it are no command.
    ("function keyword", f"function f {{ {G}; }}; f", [HERE]),
    ("function keyword with parens", f"function f() {{ {G}; }}; f", [HERE]),
    ("function keyword, body on lines", f"function f\n{{\n{G}\n}}\nf", [HERE]),
    ("function keyword, keyword as a name", f"function case {{ {G}; }}; 'case'", [HERE]),
    ("function keyword, if body", f"function f if {G}; then :; fi; f", [HERE]),
    ("function keyword, case body", f"function f case x in x) {G};; esac; f", [HERE]),
    ("coprocess block", f"coproc {{ {G}; }}; wait", [HERE]),
    ("named coprocess block", f"coproc MY {{ {G}; }}; wait", [HERE]),
    ("coprocess case", f"coproc case x in x) {G};; esac; wait", [HERE]),
    ("coprocess command", "coproc gh pr create -t if -b b; wait", [call(args=("pr", "create", "-t", "if", "-b", "b"))]),
    ("function as an argument", f"echo function f {{ {G}; echo }}", []),
    # A substitution has its own here-documents.
    ("body in a substitution, then an outer body", f"cat <<A >/dev/null && x=$(cat <<B\nbody\nB\n)\n{G}\nA\n{G}", [HERE]),
    ("newline in a substitution before an outer body", f"cat <<A >/dev/null && x=$(\ntrue\n)\n{G}\nA\n{G}", [HERE]),
    ("outer body in a subshell", f"cat <<A >/dev/null; (cat <<B >/dev/null)\n{G}\nA\n{G}\nB\n{G}", [HERE]),
    ("body argument next to an outer body",
     "gh pr create -t t -b \"$(cat <<B\nhello\nB\n)\" <<A\nouter\nA\n" + G, [body("hello"), HERE]),
    # bash 5.3 moves a late body into its substitution. Two subshells are read again from that text.
    ("two subshells, late body in a comment", f"(( true # $(cat <<'true')\n); x=${{ {G}; }}\ntrue\n)", [HERE]),
    ("two subshells, late cd in a comment", f"(( true # $(cat <<B)\ncd other\nB\n{G}\n)\n{N}", [HERE, LIST]),
    ("two subshells, late cd in a body", f"(( true $(cat <<B)\ncd other\nB\n{G}); {N})", [HERE, LIST]),
    ("two subshells, call after a late body", f"(( true <(cat <<B) $({G})\nit is b\nB\n); {N})", [HERE, LIST]),
    ("arithmetic shift after a late body", f"(( true <(cat <<B); (( 1 << true\n);(\nB\n))\n{G}\ntrue\n); true)", [HERE]),
    ("open paren kept past a late body", "gh pr create -t t -b bad\n(( x # it's\n); (( (y $(cat <<B)))) ) # that's all\nB", [body("bad")]),
    # Shell keywords count only as a bare first word.
    ("quoted keyword as a value", 'gh pr edit 5 -t "then" -b b', [call(args=("pr", "edit", "5", "-t", "then", "-b", "b"))]),
    ("bare keywords as arguments", "gh pr create -t then -b do else elif { } fi done",
     [call(args=("pr", "create", "-t", "then", "-b", "do", "else", "elif", "{", "}", "fi", "done"))]),
    ("quoted operators as values", 'gh pr create -t ">" -b "<<" -l ";" -l "&&" -l "(" -l ")"',
     [call(args=("pr", "create", "-t", ">", "-b", "<<", "-l", ";", "-l", "&&", "-l", "(", "-l", ")"))]),
    ("quoted keyword as a command", f"'do' 2>/dev/null; {G}", [HERE]),
    ("if condition", f"if {G}; then :; fi", [HERE]),
    ("while condition", f"while {G}; do break; done", [HERE]),
    ("negation", f"! {G}", [HERE]),
    ("function header", f"f() {{ true; }}; f; {G}", [HERE]),
    # `case` patterns close no group.
    ("case in a subshell, call inside", f"(cd other; case x in a) true;; esac; {G})", [OTHER]),
    ("case in a subshell, call after", f"(cd other; case x in a) true;; esac); {G}", [HERE]),
    ("case pattern with an open paren", f"(cd other; case x in (a) true;; (*) true;; esac; {G}); {G}", [OTHER, HERE]),
    ("case alternation", f"(cd other; case b in a|b) true;; esac; {G}); {G}", [OTHER, HERE]),
    ("last arm without an end mark", f"(cd other; case x in x) true\nesac; {G}); {G}", [OTHER, HERE]),
    ("empty arm", f"(cd other; case x in x) ;; esac; {G}); {G}", [OTHER, HERE]),
    ("call in an arm", f"(cd other; case x in x) {G};; esac); {G}", [OTHER, HERE]),
    ("nested case", f"(cd other; case x in x) case y in y) true;; esac;; esac; {G}); {G}", [OTHER, HERE]),
    ("case on lines", f"(cd other\ncase x in\n  # a) note\n  x)\n    true\n    ;;\nesac\n{G}\n)\n{G}", [OTHER, HERE]),
    ("case in a substitution", f"y=$(cd other; case x in x) echo;; esac); {G}", [HERE]),
    ("case end, then a continuation", f"case x in x) true;; esac\\\n&& {G}", [HERE]),
    ("case end, split by a continuation", f"case x in x) true;; e\\\nsa\\\nc; {G}", [HERE]),
    ("case end, continuation before a paren", f"(cd other; case x in x) true;; esac\\\n); {G}", [HERE]),
    ("case with split words", f"(cd other; ca\\\nse x i\\\nn x) true;; esac); {G}", [HERE]),
    ("case as an argument", f"(cd other; echo case in >/dev/null); {G}", [HERE]),
    ("expansion with a paren", f"(cd other; x=a; y=${{x%)}}; {G})", [OTHER]),
)

# The callers know these forms. A substitution is never run, so bash is no reference here.
READER_ROWS = (
    ("unquoted substitution reads as $", "gh pr create -t t -b $(echo hi)", [body("$")]),
    ("quoted substitution keeps its text", 'gh pr create -t t -b "$(echo hi)"', [body("$(echo hi)")]),
    ("arithmetic value keeps its text", 'gh pr create -t t -b "$((1<<2))"', [body("$((1<<2))")]),
    ("plain assignment counts as set", f"GH_REPO=a/b; {G}", [call(repo="a/b")]),
    # Other shells than bash 5.3 run these.
    ("apostrophe in a quoted expansion", f"echo \"${{x:-it's}}\"; {G}", [HERE]),
    ("function keyword with two names", f"function a b {{ {G}; }}; a", [HERE]),
    ("function keyword without a name", f"function {{ {G}; }}", [HERE]),
    ("call before an unterminated quote", f"{G}; echo 'open", [HERE]),
)

# bash 5.3, bash 3.2 and zsh read these in different ways. Each call that one of them makes is here.
SHELL_ROWS = (
    ("body after a substitution", f"x=$(cat <<B)\n{G}\nB\n{N}", [LIST, HERE]),
    ("body after a substitution, same line", f"x=$(cat <<B); {G}\n{N}\nB", [HERE, LIST]),
    ("apostrophe in a body after a substitution", f"x=$(cat <<B)\nit's\nB\n{G}", [HERE]),
    ("cd in a body after a substitution", f"x=$(cat <<B)\ncd other\nB\n{G}", [HERE, OTHER]),
    ("body after nested substitutions", f"x=$(y=$(cat <<B))\n{G}\nB\n{N}", [LIST, HERE]),
    ("bodies after two substitutions", f"x=$(cat <<B) y=$(cat <<C)\n{G}\nB\ncd other\nC\n{N}", [LIST, HERE, LIST_OTHER]),
    ("body after a substitution and an outer body", f"cat <<A && x=$(cat <<B)\nb\nA\n{G}\nB\n{N}", [HERE, LIST]),
    ("body from a newline in quotes", f"x=$(cat <<B) y=\"a\n\"; cd other; echo \"\nB\n\"; {G}", [HERE, OTHER]),
    ("body from a newline in a substitution", f"x=$(cat <<B) y=$(true\n); cd other; y=$(true\nB\n); {G}", [HERE, OTHER]),
    ("quoted cd after a letter", f"echo \"${{x:-a'}}\";cd other;echo \"'}}\"; {G}", [HERE, OTHER]),
    *((f"late body after {flag}", f"gh {lead} {flag}\"$(cat <<'B')\"\ntext\nB",
       [call(args=(*lead.split(), *(flag + text).split(" "))) for text in ("text", "")])
      for lead, flag in (("pr create -t t", "--body="), ("pr create -t t", "-b"), ("pr create -t t", "-b "),
                         ("api repos/a/b/pulls", "-f body="), ("api repos/a/b/pulls", "-F body="))),
    ("apostrophe, then quotes", f"echo \"${{x:-it's}}\"; {G}; echo 'x'", [HERE]),
    ("apostrophe, then an apostrophe", f"echo \"${{x:-it's}}\"; {G}; echo \"it's\"", [HERE]),
    ("substitution in quotes in an expansion", f"echo \"${{x:-'$({G})'}}\"", [HERE]),
    ("brace expansion with a blank, next line", f'echo "${{ x }}"\n{G}', [HERE]),
)

SPEED_ROWS = (
    ("word", "echo " + "a" * SPEED_BYTES),
    ("quoted word", "echo '" + "a" * SPEED_BYTES + "'"),
    ("commands", "true;" * (SPEED_BYTES // 5)),
    ("lines", "true\n" * (SPEED_BYTES // 5)),
    ("open parens", "(" * SPEED_BYTES),
    ("open paren pairs", "((echo x;" * (SPEED_BYTES // 9)),
    ("closed paren pairs", "((echo x); true);" * (SPEED_BYTES // 17)),
    ("nested quoted pairs", '((echo "$( ' * (SPEED_BYTES // 11)),
    ("nested closed pairs", '((echo "$( ' * 40 + "true;" * (SPEED_BYTES // 6) + ' )" ); true)' * 40),
    ("nested open quotes", '((echo "$( ' * 40 + "true;" * (SPEED_BYTES // 6) + "'"),
    ("open quoted expansions", '"${x:-' * (SPEED_BYTES // 6)),
    ("nested substitutions", "$( " * (SPEED_BYTES // 5) + ") " * (SPEED_BYTES // 5)),
    ("nested quoted substitutions", 'echo "$( ' * (SPEED_BYTES // 12) + ')" ' * (SPEED_BYTES // 12)),
    ("nested quoted expansions", '"${x:-' * (SPEED_BYTES // 8) + '}"' * (SPEED_BYTES // 8)),
    ("nested subshells", "( " * (SPEED_BYTES // 4) + G + " )" * (SPEED_BYTES // 4)),
    ("nested pairs", "((echo $( " * (SPEED_BYTES // 20) + ")); true)" * (SPEED_BYTES // 20)),
    ("bodies after substitutions", "x=$(cat <<B)\nb\nB\n" * (SPEED_BYTES // 17)),
    ("late bodies in open pairs", "((x <(cat <<B) $( " * (SPEED_BYTES // 200) + "\nB" * (SPEED_BYTES // 200)),
    ("open quotes in pairs", "((echo ' \" " * (SPEED_BYTES // 11)),
    ("open expansions", "${" * (SPEED_BYTES // 2)),
    ("ANSI-C quotes", "((echo $'\\'" * (SPEED_BYTES // 11)),
)


def calls(command):
    """The `gh` calls the reader finds, with each folder relative to the start folder."""
    base = gh_shell_lib.join_cwd(str(TESTS_DIR), ".")
    return [(cwd[len(base):].lstrip("/"), env.get("GH_REPO"),
             [re.sub(r"__HEREDOC_\d+__", lambda m: heredocs[m[0]], a) for a in args])
            for args, env, cwd, heredocs, *_ in gh_shell_lib.iter_gh_commands(command, base, env_vars={})]


class GhShellSplitTests(unittest.TestCase):
    def check_rows(self, rows):
        for label, command, want in rows:
            with self.subTest(label):
                self.assertEqual(calls(command), want, repr(command))

    def test_bash_parity(self):
        with mock.patch.object(gh_shell_lib, "split_commands", lambda text: split_commands(text)[:1]):
            self.check_rows(BASH_ROWS)

    def test_other_shells_hide_no_bash_call(self):
        for label, command, want in BASH_ROWS:
            with self.subTest(label):
                self.assertEqual(calls(command)[:len(want)], want, repr(command))

    def test_reader_forms(self):
        self.check_rows(READER_ROWS)

    def test_each_shell_family(self):
        self.check_rows(SHELL_ROWS)

    def test_deep_nesting_keeps_state(self):
        for depth in (100, 300, 331, 332, 1050, 5000):
            for label, lead, opener, middle, closer, want in (
                    ("subshells", "", "( ", f"cd other; {G}", " )", [OTHER, LIST]),
                    ("substitutions", "x=", "$( ", f"cd other; {G}", " )", [OTHER, LIST]),
                    ("quoted substitutions", "", 'echo "$( ', f"cd other; {G}", ' )"', [OTHER, LIST]),
                    ("quoted expansions", "echo ", '"${x:-', ";cd other;", '}"', [LIST]),
                    ("pairs", "", "((echo $( ", f"cd other; {G}", " )); true)", [OTHER, LIST]),
                    ("outer body", "cat <<A >/dev/null; x=", "$( ", "true", " )", [LIST])):
                tail = f"\n{G}\nA\n{N}" if label == "outer body" else f"\n{N}"
                command = lead + opener * depth + middle + closer * depth + tail
                with self.subTest(label, depth=depth):
                    self.assertEqual(calls(command), want)

    def test_deep_nesting_keeps_the_outer_call(self):
        found = calls(f"gh pr create -t t -b b {'$( ' * 3000}{N}{' )' * 3000}")
        self.assertEqual(found, [LIST, call(args=(*ARGS, "$"))])

    def test_piped_body_reaches_the_call(self):
        for label, command in (("plain", "echo text | gh pr create -F -"),
                               ("with a substitution", 'echo text | gh pr create -t "$(date)" -F -')):
            with self.subTest(label):
                found = list(gh_shell_lib.iter_gh_commands(command, str(TESTS_DIR), env_vars={}))
                self.assertEqual([row[5] for row in found], ["text"])

    def test_long_input_is_read_in_time(self):
        for label, command in SPEED_ROWS:
            with self.subTest(label):
                start = time.process_time()  # CPU time: other work on the machine does not count
                calls(f"{command}\n{G}")
                self.assertLess(time.process_time() - start, SPEED_SECONDS)


if __name__ == "__main__":
    unittest.main()
