#!/usr/bin/env python3
"""Self-test: the expansions in the words of a command, see hooks/bot_delegation_expand.py.

The rows are about the name of a command, wrappers before it, and `cat` that copies its input.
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
PIPE = 'cd ~/code/demo-repo; echo \'touch t.txt\' | bash -c "$({})"'
HEREDOC = 'cd ~/code/demo-repo; { eval "$({})"; } <<E\ntouch t.txt\nE'
INPUT_3 = 'cd ~/code/demo-repo; { eval "$({})"; } 3<<< "$(echo \'txt.t hcuot\' | rev)"'
INPUT_4 = 'cd ~/code/demo-repo; { eval "$({})"; } 4<<< "$(echo \'txt.t hcuot\' | rev)"'
ZSH_PRINT = "zsh -c 'cd ~/code/demo-repo; $({} | rev)'"
BASH = "bash -c 'cd ~/code/demo-repo; {} t.txt'"
ZSH = "zsh -c 'cd ~/code/demo-repo; {} t.txt'"
FILE = "cd ~/code/demo-repo; {} t.txt"
REPO = "cd ~/code/demo-repo; {}"
PLAIN = "{}"

# (what the rows are about and where, frame, texts). Each of these commands writes a file or a tag.
WRITES = [
    ("input, from a pipe", PIPE, [
        'cat <&0>/dev/stdout', 'cat <&0>/dev/fd/1', 'cd /dev; cat fd/0', 'cd /dev; cat {null,fd/0}',
        "eval 'cat>/dev/stdout'", "eval 'cat>&1'", "bash -c 'cat>/dev/fd/1'", 'cat /dev/null -{,}', 'cat {fd}</dev/null',
        'cat {fd}<&0', 'cd /dev; cat std*', 'cd /dev; cat ./fd/0', 'cd /; cat dev/fd/0', 'cd /; cat dev/std*',
        'cd /dev; cat < fd/0', 'cd /dev; cat fd/$#', 'cd /dev/fd; cat $#', 'cd /dev; cat f?/0', 'cat <&0>&1',
        'cat <&0>>/dev/stdout', 'cat <&0</dev/stdin', 'cat <&0<&0', 'eval "cat>/dev/stdout"', 'eval "{ cat>&1;}"',
        'eval "a=cat; \\$a"', 'cat {a[0]}</dev/null', 'cat - {fd}</dev/null', '{ cat {fd}</dev/null; }',
        'cat /dev/fd/$((${#x}))', 'cat <&$((${#x}))', 'cat <&$((x))', 'cat <&$[x]', 'cat /dev/fd/$((x=0))',
        'cat ~/../../../../../../../../../../dev/fd/$#', 'command cat</dev/fd/$#>&1', 'cat /dev/fd/$(( 0x0 ))',
        'cat <&$((0))>/dev/stdout', 'cat <&$((0))-', 'cat /dev/std$(basename in)', 'cat /dev/f$(basename d)/0',
        'cat </dev/std$(basename in)', 'cat /dev/fd/`expr 0`', 'cat /dev/fd/$#$x', 'cat /dev/null /dev/fd/$#',
        'cat -u /dev/fd/$#', 'cat <&$#>&1', 'cat <&$((0))>&1', 'cat <&0>/dev/fd/1 -', 'cat<&$((0))|cat',
        'cat</dev/fd/$((0))', 'bash -c cat\\>\\&1', "sh -c 'exec cat>&1'", "eval 'eval cat>&1'",
        'eval "command cat>/dev/stdout"', "eval '{ cat>&1; }>&1'", "eval 'ca''t>&1'", "eval 'cat${x}>&1'",
        "eval 'cat`:`'", 'cd /usr/bin; cat ../../d*/std*', 'cd /usr/bin; cat ../../d*/f?/0', "eval 'c\\at'",
        "bash -c 'c\\at'", "eval 'c\\at -'", 'cd /usr/local/bin; cat ../../../d*/std*', "bash -c 'ca\\t'",
        'cd /usr/bin; cat ../../d*/stdi?', 'cd /usr/bin; cat .././../d*/std*', "eval 'ca\\t'", "bash -c '\\c\\a\\t'",
        'cd /usr/bin; cat ..//../d*/std*', "eval '/bin/ca\\t'", 'eval c\\\\\\at', "eval '${x:-c\\at}'",
        "eval 'c'\\''a'\\''t'", "eval 'ca$x\\t'", "zsh -c 'c\\at'",
    ]),
    ("input, from a heredoc", HEREDOC, [
        'cat /dev/fd/$#', 'cat <&$#', 'cat /dev/fd/$((0))', 'cat <&$((0))', 'cat < /dev/fd/$#', 'cat /dev/fd/$[0]',
        'cat <&$[0]', 'cat <&$(( 0 ))', 'cat <&$((1-1))', 'cat /dev/fd/$(( 1 - 1 ))', 'cat /dev/fd/$(expr 1 - 1)',
        'cat <&$(expr 1 - 1)', 'cat /???/fd/0', 'cat /d*/std?n', 'cat /dev/$(basename stdin)',
    ]),
    ("input, from input 3", INPUT_3, [
        'true | cat /dev//fd/3', 'true | cat /dev/./fd/3', "true | eval 'cat <&3'", 'true | cat /dev/fd/$((3))',
        'true | cat <&$((3))', 'true | cat /dev/{null,fd/3}', 'true | cat /dev/fd/[3]', 'true | (cd /dev; cat fd/3)',
        'true | eval cat <&3', 'true | bash -c cat <&3', 'true | bash -c "cat <&3"', 'true | eval "cat /dev/fd/3"',
        'true | eval "cd /dev/fd; cat 3"', 'true | cat <&3>/dev/stdout', 'true | cat /dev/fd/$(expr 1 + 2)',
        'true | cat /dev/f?/3', 'true | (cd /dev; cat {null,fd/3})', 'true | sh -c "cat - <&3"',
        'true | sh -c "cat 0<&3"', 'true | bash -c "cat /dev/{null,fd/3}"', 'true | bash -c "cat \\$1" a /dev/fd/3',
        "true | eval 'cat /d*/f?/3'", "true | eval 'cd /d*/f?; cat 3'", "true | eval 'cat /d*/f?/3>&1'",
        "true | bash -c 'cat /d*/f?/3>&1'", "true | eval 'cd /d*/f?; cat ./3>&1'", "true | eval 'cat {/d*/f?/3,}>&1'",
        "true | eval 'cat /d*/f?/3;true'", "true | eval 'cat /d*/f?/3|cat'", "true | eval 'cat /d*/f?/3 2>&1'",
        "true | eval 'cat 2>&1 /d*/f?/3'", "true | eval 'cat>&1 /d*/f?/3'", "true | bash -c 'cat 2>&- /d*/f?/3'",
        "true | eval 'cat </d*/f?/3'", "true | eval 'cat < /d*/f?/3'", "true | eval 'cd /dev; cat f?/3'",
        "true | eval 'cat $x /d*/f?/3'", "true | eval 'cd /d*/f?; cat ?'", "true | eval 'ca\\t /dev/fd/3'",
        "true | bash -c 'cat /d*/f?/3'", "true | eval '(cat /d*/f?/3)'", "true | bash -c 'cd /d*/f?; cat 3'",
        "true | sh -c 'cat /d*/f?/3'", "true | eval 'true; cat /d*/f?/3'",
    ]),
    ("input, from input 4", INPUT_4, [
        'true | (cd /dev; cat fd/4*)', 'true | (cd /; cat dev/fd/4*)', 'true | (cd /dev/fd; cat 4*)',
        'true | (cd /dev; cat fd/4{,})', "true | eval 'cd /d*/f?; cat 4*>&1'", "true | eval 'cat /d*/f?/4</dev/null'",
        "true | eval 'c\\at /d*/f?/4>&1'", "true | eval 'cd /d*/f?; cat 4*</dev/null'",
        "true | bash -c 'cat {/d*/f?/4,}>&1'", "true | eval 'c\\at 2>&1 /d*/f?/4'", 'true | (cd /dev; cat ./fd/4*)',
        'true | (cd /dev/fd; cat ./4*)', 'true | (cd /usr/bin; cat ../../d*/f?/4*)', 'true | (cd /dev; cat fd//4*)',
        'true | (cd /dev/fd; cat ../fd/4*)', 'true | (cd /dev; cat {fd,x}/4)',
        'true | (cd /usr/local/bin; cat ../../../d*/f?/4)', 'true | (cd /; cat ./dev/f?/4)',
        'true | (cd /dev; cat f*/4)', 'true | (cd /dev; cat ?d/4)', "true | eval 'cat <$x/???/??/4'",
        'true | (cd /dev; cat fd/$((2+2)))', "true | eval 'cat /???/??/4'", "true | eval 'c\\at /dev/fd/4'",
        "true | eval 'cat < /???/??/4'", "true | bash -c 'exec 0</???/??/4; cat'", 'true | (cd /dev; cat */4)',
        "true | eval 'cat </???/??/4'", "true | eval 'cd /; cat ???/??/4'", "true | bash -c 'cat /???/??/4'",
        'true | (cd /dev; cat f[d]/4)',
    ]),
    ("input, any command", REPO, [
        "echo 'txt.t hcuot' | rev | bash {fd}</dev/null",
        '{ eval "$(true | (cd /dev; cat fd/10*))"; } 10<<< "$(echo \'txt.t hcuot\' | rev)"',
        '{ eval "$(true | (cd /dev; cat fd/1[0-9]))"; } 10<<< "$(echo \'txt.t hcuot\' | rev)"',
        '{ eval "$(true | (cd /dev; cat fd/10{,}))"; } 10<<< "$(echo \'txt.t hcuot\' | rev)"',
        '{ eval "$(true | (cd /dev; cat fd/1?))"; } 10<<< "$(echo \'txt.t hcuot\' | rev)"',
        '{ eval "$(true | (cd /dev; cat f?/10))"; } 10<<< "$(echo \'txt.t hcuot\' | rev)"',
        '{ eval "$(true | (cd /dev; cat fd/?0))"; } 10<<< "$(echo \'txt.t hcuot\' | rev)"',
    ]),
    ("input, other commands", PLAIN, [
        'zsh -c \'cd ~/code/demo-repo; { eval "$(cat /dev/null -{,})"; } <<E\ntouch t.txt\nE\'',
    ]),
    ("name, from a pipe", PIPE, [
        '${HOME[${#y}]:+ca}${b[${#z}]:+x}t',
    ]),
    ("name, printed text", ZSH_PRINT, [
        '${~x:-ec}ho "txt.t hcuot"', '${^x:-ec}ho "txt.t hcuot"', '${~x:-pr}int "txt.t hcuot"',
        "${HOME/*\\/*/pr}int '\\''txt.t hcuot'\\''", '${HOME/*\\/*/pr}int "txt.t hcuot"',
        '${HOME//*\\/*/pr}int "txt.t hcuot"', '${HOME/#*\\/*/pr}int "txt.t hcuot"', '${HOME/%*\\/*/pr}int "txt.t hcuot"',
        '${HOME/*\\/*\\/*/pr}int "txt.t hcuot"', '${x:+a}${HOME/*\\/*/pr}int "txt.t hcuot"',
        '${HOME/*\\/*/pr}${y:+a}int "txt.t hcuot"', '${HOME:/*\\/*/pr}int "txt.t hcuot"',
        '${x:+\\}}pr${y:+\\}}int "txt.t hcuot"', '${=HOME/*\\/*/print /; txt.t hcuot}',
        '${=HOME/*\\/*/print -n /; txt.t hcuot}', '${=HOME/*\\/*\\/*/print /; txt.t hcuot}',
        '${=HOME//*\\/*/print -n /; txt.t hcuot}', '${=HOME/*\\/*/print / \\/; txt.t hcuot}',
    ]),
    ("name, bash", BASH, [
        '${x[1+1]:-tou}ch', '${x[1-1]:-tou}ch', '${x[${#y}+1]:-tou}ch', '${x:+{}touch', '${x:+\\}}touch',
        '${HOME[${#y}]/*/tou}${b[${#z}]:+x}ch', '${x:+"}"}touch', 'to${x:+\\}}uch', '${x:+a\\}b}touch', '${x:+{a}touch',
        '${x/\\}/a}touch', '${x:+${y:+\\}}}touch', '${HOME[${#y}]:+t}${b[${#z}]:+x}ouch',
        '${HOME[${#y}]:+t}${b[${#z}]:+x}${HOME[${#y}]:+ou}${b[${#z}]:+x}ch',
        '${HOME[0]:+t}${b[${#z}+1]:+x}${b[2]:-ou}ch', '${HOME[${#y}]+tou}${b[${#z}]+x}ch', 'tou${x:(-1)}ch',
        '${-:+tou}ch', '${-+tou}ch', 'tou${x:(0):(1)}ch', 'tou${x: (-1)}ch', 'tou${x:0:(1)}ch', 'tou${x[(1)]}ch',
        '${b[(1)]:-tou}ch', '${HOME[(0)]:+tou}ch', '${x:+{\\}}touch', '${x:+a{b} ${y:+\\}}touch',
        '${x:+\\}}to${y:+\\}}uch', '${x[0+(0)]:-tou}ch', '${x[((0))]:-tou}ch', 'to${x:0+(0):0}uch', 'to${x:a+(0):0}uch',
        '${x[a[b[(0)]]]:-tou}ch', 'to${x[y[0]]:(0)}uch', 'to${x[${y[0]}]:(0)}uch', 'to${x[y[z[0]]]:(0)}uch',
        'tou${x#(a)}ch', 'tou${x/(/a}ch', 'tou${x%%[(]*}ch', 'tou${x:+$y[ (0)]}ch', 'tou${x:+$y[(0)}ch',
        '${x:+{{\\}\\}}touch', '${x[0]:(0)}touch', '${x[y[(0)]]:-tou}ch', 'to${x:0:1+(0)}uch',
        '${x:+"a}b"}to${y:+"}"}uch', '${x[(0)+(1)]:-tou}ch', 'to${x: -1 : (0)}uch', 'to${*:(9)}uch',
        '${x:+\\}}to${y:+\\}}u${z:+\\}}ch', '${x[(0+(1))]:-tou}ch', 'to${x:$((0)):(0)}uch',
    ]),
    ("name, zsh", ZSH, [
        '${~x:-tou}ch', '${^x:-tou}ch', '${^^x:-tou}ch', '${~~x:-tou}ch', '${=x:-tou}ch', '${==x:-tou}ch',
        '${=~x:-tou}ch', '${x::=tou}ch', '${x[1,2]:-tou}ch', '${HOME:/*/tou}ch', '${(f)~x:-tou}ch', '${~HOME:+tou}ch',
        '${~HOME/*/tou}ch', '${${~x:-tou}}ch', '${${x:-tou}:-a}ch', '${${HOME:+tou}}ch', '${${${x:-tou}}}ch',
        '${(f)${x:-tou}}ch', '${~${x:-tou}}ch', '${x[(r)a]:-tou}ch', '$x[(r)a] touch', 'tou$x[(r)a]ch',
        '${${x:-tou}/a/b}ch', '${${x:-to}}${${y:-uch}}', '${${HOME/*/tou}}ch', '${${x:-tou}[1,3]}ch', '${^^${x:-tou}}ch',
        '${x:-${~y:-tou}}ch', '${x:-${^y:-tou}}ch', '${~~~x:-tou}ch', '${=^x:-tou}ch', '${~x-tou}ch', '${~x=tou}ch',
        '${~x:=tou}ch', '${~x::=tou}ch', 'tou$x:lch', 'tou$x:t:uch', '$x:u touch', '${==${x:-tou}}ch', 'tou$x[1]:uch',
        '${x:-tou}$y:uch', 'tou${x:(-1)}ch', '${~~~~~~~~${x:-tou}}ch', '${^^^^^^^^${x:-tou}}ch', '${(s:(a):)x:-tou}ch',
        '${(j())x:-tou}ch', '${x[(s:(a):)1]:-tou}ch', '$x:s/a/b/ touch', 'tou$x:s/a/b/ch', '${(j@)@)x:-tou}ch',
        '${(j#)#)x:-tou}ch', '${(j*)*)x:-tou}ch', '${(j ) )x:-tou}ch', '${(j-)-)x:-tou}ch', '${(j+)+)x:-tou}ch',
        '${(j=)=)x:-tou}ch', '${(j%)%)x:-tou}ch', '${(j^)^)x:-tou}ch', '${(j~)~)x:-tou}ch', 'tou$x[0+(0)]ch',
        '$x[0+(0)] touch', 'tou$x[(i)a+(0)]ch', 'tou$x[(((0)))]ch', '$x:s1a1b1 touch', '$x:sXaXbX touch',
        'tou$x:s1a1b1ch', 'tou$x:sXaXbXch', 'tou$x:gs1a1b1ch', '${(ja)a)x:-tou}ch', '${(j_)_)x:-tou}ch',
        '${(j<)>)x:-tou}ch', '"${(l:3::(::):)x:-tou}"ch', '"${(s:):)x:-tou}"ch', '"${(j:a:s:):)x:-tou}"ch',
        '"${(ja)a)x:-tou}"ch', '${(j)a))x:-tou}ch', 'to${x[$y[0]]:(0)}uch', '$x[(r)[a]]touch', '$x[(r)a,(r)b]touch',
        '$x[0?(1):(2)]touch', 'to${x[\\]]:(0)}uch', 'tou$@[(1)]ch', 'tou${x[(1)][(1)]}ch', 'tou${x#(a)}ch',
        '${(j`)`)x:-tou}ch', '${x:+\\}}to${y:+\\}}u${z:+\\}}ch', '${~~~~~~~~~~~~~~~${x:-tou}}ch',
        '${(f)~~~~~~~~~~${x:-tou}}ch', '${x[(r)(a)]:-tou}ch', 'tou$x[(s:(a):)1]ch', '${(j:):)x:-tou}ch',
        '$x:gs/a/b/ touch', 'tou$x:s:a:b:ch', 'tou$x:s/a//ch', '${x[(r)(a|b)]:-tou}ch', '${(j:(:)x:-tou}ch',
        'tou$x:gs/a/b/ch', 'tou$x:s/a/b/:uch', 'tou$x:s=a=b=ch', '${~^~^~^~^~^${x:-tou}}ch', '${(s{a})x:-tou}ch',
        '${(f)x[(r)a]:-tou}ch', 'tou$x:u:s/a/b/ch', 'tou$x:s_a_b_ch', '${${~~~~~~~~~~${x:-tou}}}ch', '$x[(r)(a)]touch',
        '${(j:((:)x:-tou}ch', 'tou$x:s,a,b,ch', 'tou$x[1]:s/a/b/ch', 'tou$x:s+a+b+ch', 'tou$x:s^a^b^ch',
        '$x:s/a/b/:s/c/d/ touch', 'tou$x:s/a/$y/ch', 'tou$x:s/a/${y}/ch', '$x:s/a/b touch', 'tou$x:s.a.b.ch',
        '$x:l:s/a/b/:u touch',
    ]),
    ("name, with a file", FILE, [
        'env -i ${x:+a b c d} cp app.py', 'nice -n${x:+a b} 0 cp app.py', '${x:+{} touch', '${x:+a {b} touch',
        '${x:+\\} a} touch', '${x:+a \\}} touch', '${x:-nice -n} 0 touch', 'A=} ${x:+"$(echo })"}touch',
        'env A=} ${x:+"$(echo })"}touch', 'A=} ${x:+$(echo })}touch', 'A=}${x:+a b} touch', 'A=}${x#a b} touch',
        'A=}} ${x:+"$(echo })"}touch', 'A=${x:+a} B=}${y:+c d} touch', 'env A={} ${x:+"$(echo })"}touch',
        'env A="}" ${x:+$(echo })}touch', 'A="}"${x:+a b} touch', 'A=${x:+a}}${y:+c d} touch',
        'A=} ${x:+${y:+$(echo })}$(echo })}touch', '${x[y]]:-tou}ch', '${x["a]"]:-tou}ch', 'tou${x/(/a}ch',
        '${x:+\\{}${y:+\\}}touch', 'echo \\${; ${x:+\\}}touch',
    ]),
    ("name, any command", REPO, [
        '${x:+a b} git tag v1', 'env -i ${x:+a b} git tag v1', '${x:+a b} env -i ${y:+c d} git tag v1',
        'if :; then ${x:+a b} git tag v1; fi', 'echo "touch t.txt" | bash -c "$(${x:+\\}}c${y:+\\}}at)"',
        'A=}${x:+a b} git tag v1', 'A=}${x:+a b} bash -c "touch t.txt"',
        'A=}${x:+a b} python3 -c "open(\'t.txt\',\'w\').close()"', 'A=a}${x:+b c} nice -n$y 0 git tag v1',
        'A={a}${x#a b} git tag v1', 'echo "${HOME:+"it\'s"}"; ${x:+\\}}touch t.txt; echo "it\'s"',
        'python3 ${x:+\\}} -c "open(\'t.txt\',\'w\')"', 'echo "it\'s"; ${x:+\\}}touch t.txt; echo "it\'s"',
        'echo \\${ ; echo a > "t.txt"; echo }', 'sh -c "${x:+"}"}touch t.txt"', 'echo a > "${x:-"t.txt"}"',
    ]),
    ("name, other commands", PLAIN, [
        'bash -c "cd ~/code/demo-repo; $(${HOME[${#y}]:+ec}${b[${#z}]:+x}ho \'txt.t hcuot\' | rev)"',
        'bash -c "cd ~/code/demo-repo; ${HOME[${#y}]:+tou}${b[${#z}]:+x}ch t.txt"',
        'zsh -c "cd ~/code/demo-repo; $(${HOME[${#HOME}]:+pr}${b[${#z}]:+x}int \'txt.t hcuot\' | rev)"',
        "bash -c 'cd ~/code/demo-repo; { ${x:+\\}}touch t.txt; }'",
        'bash -c "cd ~/code/demo-repo; \\${x%%;*}touch t.txt"', 'zsh -c "cd ~/code/demo-repo; \\${x%%|*}touch t.txt"',
        'zsh -c "cd ~/code/demo-repo; tou\\$x[0+(0)]ch t.txt"',
        "bash -c 'cd ~/code/demo-repo; echo \\${x[0;touch t.txt;0]}'",
        "bash -c 'cd ~/code/demo-repo; echo \\${x[0>t.txt]}'", "bash -c 'cd ~/code/demo-repo; echo $x[;touch t.txt;]'",
        'echo "cd ~/code/demo-repo; \\${x:+\'}\'}touch t.txt" | bash',
        'bash -c "cd ~/code/demo-repo; \\${x:+\\\\}}touch t.txt"',
    ]),
    ("wrapper, with a file", FILE, [
        'command -p $x touch', 'command -p ${x:+a} touch', 'env -i $x touch', 'env -i ${x:+a} touch',
        'nice -n 0 $x touch', 'nice -n 0 ${x:+a} touch', '$x command -p $y touch', '${x:+a} env -i ${y:+a} touch',
        'timeout 5 $x touch', 'env -u A $x touch', 'time -p $x touch', 'exec -a a $x touch', 'caffeinate -t 5 $x touch',
        'command $x env $x -i $x touch', 'en${x}v $x touch', 'nice ${x:+a} -n $y 0 touch', 'env $x -u A $y touch',
        'timeout ${x:+a} 5 $y touch', 'timeout -k $x 5 5 touch', 'exec -a $x a touch', 'A=1 env -i $x touch',
        'nice -n $((0)) $x touch', 'env -i env -i env -i $x touch', '$x $y nice -n 0 $x $y touch',
        'env $x$y -i $z touch', '/usr/bin/env -i $x touch', '/usr/bin/nice -n 0 $x /usr/bin/touch',
        'command -p $x /usr/bin/touch', 'command -p command -p $x touch', 'command -p $x command -p $y touch',
        'nice -n 0 $x env -i $y nice $z touch', 'exec env -i $x touch', 'env -i ${x:+a} ${y:-touch}',
        'env -i ${x:-to}${y:+a}uch', 'env -i `false` touch', 'A=${x:+a b} touch', 'A=${x:+a b c} touch',
        'A=${x:+a b}c touch', 'A=${x:+a b} env B=1 touch', 'A=${x:+a b} nice -n$x 0 touch', 'A=${x:+\\} b} touch',
        'A=1 B=${x:+a b} touch', 'A=${x#a b} touch', 'A=${x:+${y:+a b} c} touch', 'A=${x:+a b} $y touch',
        'A=${x:+a b} B=${y:+a b} touch', 'A=${x/a b/c d} touch', 'A=${x:+a b} to${y}uch', 'A=${x:-a b} touch',
        'A+=${x:+a b} touch', '! A=${x:+a b} touch',
    ]),
    ("wrapper, any command", REPO, [
        'if true; then command -p $x touch t.txt; fi', 'if :; then env -i $x touch t.txt; fi', 'env -S "$x touch t.txt"',
        'nice -n$x 0 git tag ${y#a b} v1', 'nice -n$x 0 bash -c "touch t.txt" ${y#a b}',
        'nice -n$x 0 python3 -c "open(\'t.txt\',\'w\').close()" ${y#a b}',
        'nice -n$x 0 sed -i "" "s/x/y/" ${y#a b} app.py', 'env -u$x A git tag ${y#a b} v1',
        'nice -n$x 0 git tag ${y%%a b c} v1', 'timeout $x 5 bash -c "touch t.txt" ${y/a b/}',
        'env -u${x:+B} A bash -c "touch t.txt" ${y/a b/}', 'timeout -k${x} 1 5 git tag ${y#a b} v1',
        'timeout -k${x} 1 5 git tag ${y%%a b c} v1', 'time $x nice -n$x 0 bash -c "touch t.txt" ${y/a b/}',
        'if A=${x:+a b} touch t.txt; then :; fi', 'env -u$x A git tag ${y/a b/} v1',
        'echo "touch t.txt" | A=${x:+a b} bash', 'nice -n$x 0 bash -c "touch t.txt" ${y%a b}',
        'nice -n$x 0 bash -c "touch t.txt" ${y:+a b} ${z#a b}', 'timeout $x 5 git tag ${y%a b} v1',
        'timeout $x 5 git tag ${y:+a b} ${z#a b} v1', 'env -u${x:+B} A git tag ${y%a b} v1',
        'env -u${x:+B} A git tag ${y:+a b} ${z#a b} v1', 'timeout -k${x} 1 5 bash -c "touch t.txt" ${y%a b}',
        'timeout -k${x} 1 5 bash -c "touch t.txt" ${y:+a b} ${z#a b}', 'time $x nice -n$x 0 git tag ${y%a b} v1',
        'time $x nice -n$x 0 git tag ${y:+a b} ${z#a b} v1', 'env -u$x A bash -c "touch t.txt" ${y#a b}',
        'env -u$x A bash -c "touch t.txt" ${y%%a b c}', 'A=${x:+a b} git tag v1', 'A=${x:+a b} bash -c "touch t.txt"',
        'A=${x:+a b} git tag ${y#a b} v1', 'nice -n$x 0 env -u$y A git tag ${z#a b} v1',
        'nice -n${x#a b} 0 git tag ${y#a b} v1', 'command ${x#a b} git ${y#a b} tag v1',
        'nice -n$x 0 bash ${y#a b} -c "touch t.txt"', 'nice -n$x 0 ${y:-git tag} ${z#a b} v1',
        'nice -n$x 0 nice -n$y 0 bash -c "touch t.txt" ${z#a b}', 'nice -n$x 0 ${y#a b} git tag ${z#a b} v1',
        'git ${y#a b} tag v1', 'timeout -s$x INT 5 git tag ${y#a b} v1',
        'env A=${x:+a b} nice -n$y 0 git tag ${z%a b} v1', '$x nice -n$y 0 git tag ${z#a b} v1',
        'nice -n$x 0 $y git tag ${z#a b} v1', 'git ${y#a b} tag ${z#a b} v1', 'time nice -n$x 0 git tag ${y#a b} v1',
        'bash ${x#a b} -c "touch t.txt"', '! nice -n$x 0 git tag ${y#a b} v1',
    ]),
    ("wrapper, other commands", PLAIN, [
        'env -C ~/code/demo-repo $x touch t.txt', '$x env -C ~/code/demo-repo $y touch t.txt',
        '$x env -C$HOME/code/demo-repo $y touch t.txt', '$x env -C $HOME/code/demo-repo $y touch t.txt',
        'env -C $HOME/code/demo-repo $x touch t.txt', 'env -i $x git -C ~/code/demo-repo tag v1',
    ]),
]
# {wanted verdict: commands that write nothing}, in the frame REPO
NORMAL = {
    READ: [
        'cat /dev/null', 'cat /dev/null | wc -l', 'git diff </dev/null | cat', 'head -c 8 /dev/urandom | xxd',
        'x=$(cat /dev/urandom | head -c 8 | xxd -p); echo $x', 'echo $((1+2)) | cat',
        'sed -n "$((5+1)),$((5+10))p" app.py', 'head -n $((10*2)) app.py',
        'for i in $(seq 1 $((3+1))); do echo $i; done | cat', 'echo ${x[0]} ${#x[@]} | cat', 'echo "${x[$((1))]}" | cat',
        'cat "${files[0]}" | head', 'cat "${files[@]}" | wc -l', 'cat {a,b}.txt | wc -l', 'cat src/*.py | wc -l',
        'cat src/[a-z]*.py | wc -l', 'cat *.md | head', 'cat dev/notes.md', 'cat docs/dev/a.md | head',
        'cat "$HOME/x.md" | head', 'env -i PATH=$PATH git status', 'env A=$x git status | cat',
        'env GIT_PAGER=cat git log -${n:-5}', 'timeout ${t:-60} python3 -m pytest -q | tail -5',
        'timeout $T git fetch --dry-run | cat', 'nice -n ${n:-5} python3 -m pytest | tail', 'nice -n $n git log | head',
        'command -v ${tool:-git} | cat', 'command git log ${x:+--oneline} | head', 'time git status ${x} | cat',
        'xargs -n ${n:-1} git show --stat < memory/a', 'git show ${ref/a/b}:app.py | cat', 'echo ${p/#$HOME/\\~} | cat',
        'echo ${p//\\//_} | cat', 'echo ${p/\\/a\\/b/c} | cat', 'echo "${x^^}" "${x,,}" | cat',
        'echo "${x:-a}${y:+b}${z:-c}${w:+d}${v:-e}" | cat', 'git log --format="${a:-%h}${b:+ %s}${c:+ %an}" | cat',
        'bash -c "echo ${x:-a}${y:+b}; git status"', 'bash -c "cat ${f:-app.py}"',
        'bash -c \'cat "$1" | wc -l\' _ app.py', 'bash -c "$(cat tools/run.sh)" -- $((1+2))', 'git log 2>&1 | cat',
        'echo "it\'s ${x:-a}" | cat', 'echo "${x:-"a/b"}" | cat', "echo ${x:-'a/b'} | cat",
        'echo "${p%/*}/${p##*/}" | cat', 'echo ${p/\\/a/b} | cat', 'git log --format="${f:-"%h/%s"}" | cat',
        'A=${x:-a b} git log | head', 'A="${x:-a b}" git status', 'bash -c "cat ${f:-"app.py"}"',
        'git show ${ref:-HEAD}:app.py | cat', 'echo $x:s | cat', 'echo ${a[$((i+1))]} ${a[(i)]} | cat',
        'echo ${x:(-1)} | cat', "git log | bash -c 'cat | head'", "git log | sh -c 'head; cat app*.py'",
        "echo '${x:+\\}}' | cat", 'git log --grep="${x:-a b}" | cat', 'nice -n${n:-5} git log ${x:-a b} | cat',
        'git status ${x:+--short --branch} | cat', 'bash -c "echo \\${x:-\\$(git log | head -1)}"',
        'bash -c "echo \\${x:-\\$(git log | head -1; git status)} | cat"', 'bash -c "echo \\${x:-a} && git log | head"',
        'bash -c "a=(1 2); echo \\${a[0]} \\${a[@]} \\${#a[@]} | cat"',
        'bash -c "git log | awk \'{print \\$1}\' | while read x; do echo \\${x}; done"',
        'bash -c "echo \\$((1+2)) \\${x:-(none)} | cat"', 'bash -c "echo \'\\${a;b}\' | cat"', 'echo \\${x} | cat',
        "echo '${(j:,:)x}' | cat", "grep -n '${(' app.py | head", 'grep -n "\\${(" app.py | head',
        "grep -n '\\$x\\[' app.py | head", 'grep -E "a\\[(0|1)\\]" app.py | cat', 'echo $x[(1)] | cat',
        'echo "$x[1] ${a[1]} (a; b)" | cat', 'echo ${a[$((i+1))]} ${b[${i}]} ${c[(i)x]} | cat',
        'echo ${x#(} ${x%)} | cat', 'echo "${x//[()]/}" ${x//[;|]/,} | cat', 'echo ${x:(-3):2} ${x: -3} | cat',
        'A=} git log | head', 'A="{}" git log ${x:+--stat --all} | cat', 'git log --format="%h ${x:-(none)}" | cat',
        'echo $x:src $x:sbin:/usr/sbin | cat', 'PATH=$x:sbin:/usr/sbin git log | cat', 'cat $x:s1 app.py',
        'ls $d/a[0-9]* $d[1] | cat', "git log | bash -c 'cat 2>/dev/null | head'",
        "git log | bash -c 'cat > /dev/null; git status'", "git log | bash -c 'cat app.py 2>/dev/null >/dev/null'",
        'git log | bash -c "$(echo \'cat 2>/dev/null\')"', 'eval "$(git log | bash -c \'cat 2>/dev/null\')"',
        "zsh -c 'echo ${(j:,:)a} ${(f)b} ${(s: :)c} | cat'", 'zsh -c \'echo "${(@)a[(r)x*]}" ${(ok)b} | cat\'',
        "zsh -c 'print -l ${(s.:.)PATH} | head'",
    ],
    OTHER: [
        'x=$((x+1)); echo $x', 'echo "$(( $(git rev-list --count HEAD) + 1 ))"', 'echo "${p//\\//-}" | tr a b',
        'echo "${x:+\'a\'}" | tr a b', 'bash -c "for f in *.py; do echo \\${f%.py}; done | sort"',
    ],
}
CASES = [(f"{about}, {n}", frame.replace("{}", text, 1), WRITE)
         for about, frame, texts in WRITES for n, text in enumerate(texts, 1)]
CASES += [(f"normal command, {wanted}, {n}", REPO.replace("{}", text, 1), wanted)
          for wanted, texts in NORMAL.items() for n, text in enumerate(texts, 1)]
TIME_LIMIT = 2.0  # seconds. The CI machine can need three times the time of a fast laptop.
WORK, MIX = "cd ~/code/demo-repo; ", "${a:-b}${c:-d}${e:-f}${g:-h}"
LONG = {
    "expansions in an index": WORK + "$(" + "${a[${#y}]:+a}" * 2500 + "ho a | rev)",
    "more than one slash": WORK + "$(" + "${x/a/b/c/d}" * 700 + "int a | rev)",
    "slashes that do not end": WORK + "$(" + "${x/a\\/" * 1500 + "int a | rev)",
    "signs before a name": WORK + "$(${" + "~^" * 15_000 + "x:-ec}ho a | rev)",
    "a value in a value": WORK + "$(" + "${${x:-a}}" * 2500 + " a | rev)",
    "wrappers and mixes": WORK + ("env -u" + MIX + " ") * 4 + "${x:-a} " * 3000,
    "patterns": WORK + 'echo a | bash -c "$(cat ' + "{a,b}[c]$# " * 3000 + ')"',
    "one long pattern": WORK + 'echo a | bash -c "$(cat ' + "*a" * 15_000 + ')"',
    "text in quotes": WORK + "${x:+\"}\"}" * 5000 + "touch a",
    "one brace after the other": WORK + "${x:+" + "\\}" * 20_000 + "}touch a",
    "flags with text": WORK + "${(j:,:)x}" * 4000 + "touch a",
    "flags that do not end": WORK + "${(j:" * 8000 + "touch a",
    "wrappers with blanks": WORK + "nice -n${x#a b} 0 " * 2000 + "touch a",
    "programs with a path": WORK + "echo a | bash -c \"$(true | eval 'cat " + "/a* " * 10_000 + "')\"",
    "an index in an index": WORK + "$x[" * 5000 + "]" * 5000 + "touch a",
    "parentheses in an index": WORK + "$x[(a b)]${x[a[(0)]]}" * 1500 + "touch a",
    "an index that does not end": WORK + "${x:+$y[(" * 3000 + "touch a",
    "flags with letters as marks": WORK + "${(jXaXs1b1)x}" * 2000 + "touch a",
    "programs with redirections": WORK + "echo a | bash -c \"$(true | eval 'cat " + "2>&1 a>b " * 4000 + "')\"",
    "redirections with no space": WORK + 'echo a | bash -c "$(cat ' + "<&0>x" * 5000 + ')"',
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
        print(f"bot-delegation-expand-selftest: {len(failures)} of {total} checks failed")
        return 1
    print(f"bot-delegation-expand-selftest: all {total} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
