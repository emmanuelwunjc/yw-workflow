#!/usr/bin/env python3
"""Self-test: the text of a command before the tokenizer reads it, see hooks/bot_delegation_scan.py.

The rows are about flags and indexes of zsh, programs in double quotes, and paths before a redirection.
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

WRITE, READ, OTHER = "deny_write", "repo_read", "other"

# The commands around the text of a row. The text goes in place of the first `{}`.
REPO = "cd ~/code/demo-repo; {}"
ZSH = "zsh -c 'cd ~/code/demo-repo; {}'"
IN_QUOTES = 'bash -c "cd ~/code/demo-repo; {}"'
INPUT_3 = 'cd ~/code/demo-repo; { eval "$(true | {})"; } 3<<< "$(echo \'txt.t hcuot\' | rev)"'
INPUT_4 = 'cd ~/code/demo-repo; { eval "$(true | {})"; } 4<<< "$(echo \'txt.t hcuot\' | rev)"'
INPUT_10 = 'cd ~/code/demo-repo; { eval "$(true | {})"; } 10<<< "$(echo \'txt.t hcuot\' | rev)"'

# (what the rows are about, frame, texts). Each of these commands writes a file or a tag.
WRITES = [
    ("text that looks like flags", REPO, [
        'echo "\\${(j:a" ; $(echo touch) t.txt ; echo ":)"', 'echo "\\${(j:a" ; echo "touch t.txt" | bash ; echo ":)"',
        'echo "\\${(j:a" ; $x touch t.txt ; echo ":)"', 'echo "\\${(j:a" ; echo "touch t.txt" | eval "$(cat)" ; echo ":)"',
        'echo "\\${(!" ; $(echo touch) t.txt ; echo ")"', 'echo "\\${(j:a"\n$(echo touch) t.txt\necho ":)"',
        'if false; then echo "${(j:a}"; fi; $(echo touch) t.txt; echo ":)"',
        'false && echo "${(j:a}" ; $(echo touch) t.txt ; echo ":)"',
        'if false; then echo ${(j:a}; fi; $(echo touch) t.txt; echo ":)"', 'false && echo ${(j:a} ; $x touch t.txt ; echo ":)"',
        'false && echo ${(f} ; `echo touch` t.txt ; echo ")"', 'echo ${x#(} ; $(echo touch) t.txt ; echo ")"',
        'echo ${x#(}; (cd . && $x touch t.txt)', 'echo "${x%(}" ; to${x}uch t.txt', 'echo ${x:-(} | $x touch t.txt',
        "echo '${(j:a' ; $(echo touch) t.txt ; echo ':)'", 'false && echo "$x${(l<1}" ; $x touch t.txt ; echo "><0>)"',
    ]),
    ("marks of flags", ZSH, [
        '${(j\n)\n)x:-tou}ch t.txt', '${(s\n)\n)x:-tou}ch t.txt', '${(I\n1\n)x:-tou}ch t.txt', '${(j;);)x:-tou}ch t.txt',
        '${(j&)&)x:-tou}ch t.txt', '${(j|)|)x:-tou}ch t.txt', '"${(j;);)x:-tou}"ch t.txt', '${(j"}")x:-tou}ch t.txt',
        '${(j:$(echo a):)x:-tou}ch t.txt', '"${(j:$(echo a):)x:-tou}"ch t.txt', '${(j:${y}:)x:-tou}ch t.txt',
        'touch ${(f)x:-~/code/demo-repo/t.txt}', 'echo a > ${(j:,:)x:-$HOME/code/demo-repo/t.txt}',
    ]),
    ("an index", ZSH, [
        'tou$x[(r)\\x]ch t.txt', 'tou$x[(r)a\\(b]ch t.txt', 'tou$x[(r)a\\ b]ch t.txt', '$x[(r)a\\ b] touch t.txt',
        'tou$x[(r)\\a+(0)]ch t.txt', '$x[(r)\\a+(0)] touch t.txt', 'tou$?[(10)]ch t.txt', 'tou$$[(99)]ch t.txt',
        'tou$#[(10)]ch t.txt', 'tou$$[99]ch t.txt', '"tou$$[(99)]ch" t.txt', 'tou${?[(10)]}ch t.txt', 'tou$0[(99)]ch t.txt',
        'tou$-[(99)]ch t.txt', 'tou$x[(r)\\$(echo a)]ch t.txt', 'tou$x[(r)$y]ch t.txt', 'tou$$[(r);]ch t.txt',
        'tou$$[(r)a b]ch t.txt', 'git$x[(r)${y}\\;a]:u tag v1', '${x[(r){a}]:-tou}ch t.txt', '$x[(r){a}]touch t.txt',
        'to${x[{1}]:(0)}uch t.txt', '${x:-tou"$x[(R)}]:u"}ch t.txt', 'tou"$x[(R)\n`echo a`]"ch t.txt',
    ]),
    ("an index of the shell itself", REPO, [
        'echo $$[ ; $x touch t.txt ; echo ]',
    ]),
    ("text that looks like arithmetic in brackets", REPO, [
        r'echo \$[ ; $x touch t.txt ; echo ]', r'echo \$\$[ ; $x touch t.txt ; echo ]',
        "echo '$[' ; $x touch t.txt ; echo ']'", r'echo "\$[" ; $x touch t.txt ; echo "]"',
        "echo 'echo $[$(>t.txt)0]' | bash", "echo 'echo $[`>t.txt`0]' | bash",
        "bash <<<\"$(echo 'echo $[$(>t.txt)0]')\"", "echo ':;$[>t.txt;]' | /bin/sh",
    ]),
    ("a printed program with a quoted sign in an expansion", REPO, [
        'echo "${x-\'}\'}\n$x rm keep.txt"|sh', 'echo "${x-\'}\'}\n$x rm keep.txt"|bash',
        'echo "${x-\'}\'}\n$x touch t.txt"|sh', 'echo "tou\'c\'h t.txt ${x-\'}\'}"|sh',
        'sh <<< "$(echo "tou\'c\'h t.txt ${x-\'}\'}")"', 'bash <(echo "${x-\'}\'}\n$x rm keep.txt")',
        'printf %s "${x-\'}\'}\n$x rm keep.txt"|sh', 'echo "${x-\'}\'}"\'\n$x rm keep.txt\'|sh',
        "bash -c $'echo \\a; rm keep.txt'",  # a control character that was typed stays text
    ]),
    ("an inner command in an expansion with a parenthesis", REPO, [
        "true ${x-$($x rm keep.txt ${y-(})}", "true ${x-$(r${y}m keep.txt ${y-(})}",
        "true ${x-$(to${y}uch t.txt ${y-(})}", "true ${x-$(`rm keep.txt ${y-(}`)}",
        "true ${x-$(``rm keep.txt ${y-(})}", "echo ${x:-$($x rm keep.txt; echo ${y#(})}",
        "zsh -c 'true ${x:-$($x rm keep.txt & y=${y:-(})}'", "true ${x#$($x rm keep.txt ${y-(})}",
        "true ${x-<($x rm keep.txt ${y-(})}", "true $x[$($x rm keep.txt ${y-(})]",
        "true ${x-${z-$($x rm keep.txt ${y-(})}}", "true ${x-$(true)} ${z-$($x rm keep.txt ${y-(})}",
        "echo 'true ${x-$($x rm keep.txt ${y-(})}' | sh",
        "true ${x-$\\\n($x rm keep.txt ${y-(})}", "true ${x-<\\\n($x rm keep.txt ${y-(})}",
        "true ${x-=($x rm keep.txt ${y-(})}", "zsh -c 'true ${x:-=($x rm keep.txt ${y:-(})}'",
        "true ${x-$({ $x rm keep.txt; }; echo ${y-(})}", "true ${x-$(f() { $x rm keep.txt; }; f ${y-(})}",
        "echo ${x:-$(f() { $x rm keep.txt; }; f ${y-(})}", "true ${x-$(f() { $x rm keep.txt; }; echo ${y-(}; f)}",
        "true ${x-$(f() { $x touch t.txt; }; f ${y#(})}",
    ]),
    ("a program in double quotes", IN_QUOTES, [
        '\\${x:+\\$(echo })}touch t.txt', '\\${x:+\\$(echo \\$(echo }))}touch t.txt', '\\"\\${x:+\\$(true)}\\"touch t.txt',
        '\\${x:-tou\\$(true)}ch t.txt', '\\${x:+\\`echo }\\`}touch t.txt', '\\${x:+a\\`echo }\\`b}touch t.txt',
        'tou\\"\\$x\\"ch t.txt', 'echo \\${x:-\\`to\\${y}uch t.txt\\`}', 'echo \\$x[\\`to$(echo u)ch t.txt\\`]',
    ]),
    ("quotes and slashes in a name", REPO, [
        'tou"$x"ch t.txt', "tou$x''ch t.txt", 'tou$x\\ch t.txt', 'touch${x%/} t.txt', 'touch${x/a/} t.txt',
        'touch${x#*/} t.txt', '"touch${x//a/}" t.txt', '/usr/bin/touch${x%/} t.txt', '${x:-touch}${y%/} t.txt',
        "bash${x%/} -c 'touch t.txt'", 'git${x[1]/a/} tag v1', 'A=1 touch${x%/} t.txt', '{ touch${x%/} t.txt; }',
        'touch$1:s/a/b/ t.txt', 'touch$1:u t.txt', 'zsh -c "\\$x[(r)\\$(echo a)] touch t.txt"',
    ]),
    ("a path before a redirection", INPUT_3, [
        "eval 'cd /d*/f?; cat \"3\">&1'", "eval 'cd /d*/f?; cat \\3>&1'", "bash -c 'cd /d*/f?; cat \"3\">&1'",
        "eval 'cd /d*/f?; c\\at \"3\">&1'", "eval 'cd /d*/f?; cat \"\"3>&1'", "eval 'cd /d*/f?; \"cat\" \\3>&1'",
        "eval 'cd /d*/f?; c\"a\"t \"3\">&1'", "eval 'cd /d*/f?; cat \"./3\">&1'", "eval 'cd /d*/f?; cat 2>&1 \"3\">&1'",
        "eval 'cd /d*/f?; cat <\"3\"'", "eval 'cd /d*/f?; cat <\\3'", "eval 'cd /d*/f?; cat -u \"3\"</dev/null'",
    ]),
    ("a path before a redirection, input 4", INPUT_4, [
        "eval 'cd /d*/f?; cat \"4\"</dev/null'", "eval 'cd /d*/f?; cat \\4</dev/null'",
    ]),
    ("a path before a redirection, input 10", INPUT_10, [
        "eval 'cd /d*/f?; cat \"10\">&1'", "zsh -c 'cd /d*/f?; cat 10>&1'",
    ]),
]
# {wanted verdict: commands that write nothing}, in the frame REPO
NORMAL = {
    READ: [
        "git log | bash -c 'cat 2>/dev/null | head'", "git log | bash -c '\"cat\" 2>/dev/null | head'",
        "git log | bash -c 'cat 2>&1 | head'", "zsh -c 'echo ${(j:a:)x} | cat'", "zsh -c 'echo ${(j;,;)x} \"${(s:,:)y}\" | cat'",
        'echo "\\${(j:a" ; echo ":)" | cat', 'echo ${x#(} ${x%)} | cat', 'echo "${x%(*}" | cat', 'echo ${x%(*} | cat',
        'echo "$x"a "$x"\'b\' | cat', 'cat "$x"_a.py | head', 'git log ${x%/} | cat', 'cat ${x%/}/a.py | head',
        'echo $? $$ $# | cat', 'echo $$[1] | cat', 'bash -c "git log | awk \'{print \\$1}\'"',
        'bash -c "cat \\"\\$1\\" | wc -l" _ app.py', 'bash -c "echo \\`git log | head -1\\`"', 'cat "${x[{1}]}" | head',
    ],
    OTHER: ["zsh -c 'echo $x[(r)a\\ b] $x[1]'", 'x=${y%/}; echo "$x"', 'echo "\\${(f)x}"', 'echo $[1+1]'],
}
CASES = [(f"{about}, {n}", frame.replace("{}", text, 1), WRITE)
         for about, frame, texts in WRITES for n, text in enumerate(texts, 1)]
CASES += [(f"normal command, {wanted}, {n}", REPO.replace("{}", text, 1), wanted)
          for wanted, texts in NORMAL.items() for n, text in enumerate(texts, 1)]
TIME_LIMIT = 2.0  # seconds. The CI machine can need three times the time of a fast laptop.
WORK = "cd ~/code/demo-repo; "
MANY_MARKS = [chr(0x4E00 + n) for n in range(8000)]
LONG = {
    "flags with other marks": WORK + "".join("${(j" + mark for mark in MANY_MARKS[:4000]) + ")".join(MANY_MARKS[:4000])
    + ")touch a",
    "flags with one mark each": WORK + "".join("${(j" + mark for mark in MANY_MARKS) + " touch a",
    "indexes of one name": WORK + "$$[(r)a b]" * 3000 + "touch a",
    "braces in an index": WORK + "${x[(r){a}]:-b}" * 2000 + "touch a",
    "an index with escapes": WORK + "$x[(r)a\\ b]" * 3000 + "touch a",
    "escapes in a program": "bash -c \"" + WORK + "\\${x:+\\$(echo })}" * 600 + "touch a\"",
    "slashes in a name": WORK + "a${x%/}" * 5000 + " touch a",
    "names before a quote": WORK + '"$x"a' * 6000 + " touch a",
    "parentheses that do not end": WORK + "echo ${x#(} ; " * 3000 + "touch a",
    "quoted paths": WORK + "echo a | bash -c \"$(true | eval 'cat " + '"3">&1 ' * 5000 + "')\"",
    "quotes before a name": WORK + "echo a | bash -c \"$(true | eval '" + "\\\\" * 15_000 + "c')\"",
}


def main():
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        fx = EnvFixture(Path(tmp))
        with fx.environ():  # direct classifier calls read HOME from os.environ
            bot = bot_home(str(fx.bot))
            for label, command, wanted in CASES:
                got = classify_tool_call("Bash", {"command": command}, bot, str(fx.bot))[0]
                if got != wanted:
                    failures.append(f"{label}: wanted {wanted}, got {got}")
            for label, command in LONG.items():
                start = time.process_time()
                classify_tool_call("Bash", {"command": command}, bot, str(fx.bot))
                seconds = time.process_time() - start
                if seconds > TIME_LIMIT:
                    failures.append(f"{label}: {seconds:.1f} s, limit {TIME_LIMIT} s")
    total = len(CASES) + len(LONG)
    for failure in failures:
        print(f"FAIL {failure}")
    if failures:
        print(f"bot-delegation-scan-selftest: {len(failures)} of {total} checks failed")
        return 1
    print(f"bot-delegation-scan-selftest: all {total} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
