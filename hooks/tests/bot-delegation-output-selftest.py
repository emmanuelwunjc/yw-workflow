#!/usr/bin/env python3
"""Self-test: bot-delegation-guard reads the text that inner commands, heredocs and here-strings give to a program.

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

# (label, command, wanted verdict)
CASES = [
    # a heredoc in a substitution gives the text of a program
    ('shell', 'cd ~/code/demo-repo && eval "$(cat <<\'E\'\ntouch t.txt\nE\n)"', WRITE),
    ('shell, path in the body', 'bash -c "touch $(cat <<\'E\'\n$HOME/code/demo-repo/t.txt\nE\n)"', WRITE),
    ('shell, two bodies', 'bash -c "$(cat <<\'A\'\ncd ~/code/demo-repo\nA\n)\n$(cat <<\'E\'\ntouch t.txt\nE\n)"', WRITE),
    ('shell, text before', 'cd ~/code/demo-repo; sh -ec "true && $(cat <<\'E\'\ntouch t.txt\nE\n)"', WRITE),
    ('shell, a word', 'cd ~/code/demo-repo; bash -c "$(cat <<\'E\'\ntou\nE\n)ch t.txt"', WRITE),
    ('shell, a word, plain tag', 'cd ~/code/demo-repo; bash -c "$(cat <<E\ntouch\nE\n) t.txt"', WRITE),
    ('shell, no quotes', "cd ~/code/demo-repo; eval $(cat <<'E'\ntouch\na\nt.txt\nE\n)", WRITE),
    ('shell, three substitutions', 'cat <<\'A\' >/dev/null\ncd /tmp\nA\nbash -c "$(echo true); cd ~/code/demo-repo; $(echo true); $(cat <<\'E\'\ntouch t.txt\nE\n)"', WRITE),
    ('shell, backticks', 'bash -c "cd ~/code/demo-repo; $(cat <<\'A\' >/dev/null\ncd /tmp\nA\necho true); `cat <<\'E\'\ntouch t.txt\nE\n`"', WRITE),
    ('shell, comment before', '# $(cat <<FAKE\nbash -c "$(cat <<\'B\'\ncd ~/code/demo-repo\nB\n); $(cat <<\'A\' >/dev/null\ncd /tmp\nA\necho true); $(cat <<\'E\'\ntouch t.txt\nE\n)"', WRITE),
    ('shell, quoted text before', 'echo \'$(cat <<FAKE\'\nbash -c "$(cat <<\'B\'\ncd ~/code/demo-repo\nB\n); $(cat <<\'A\' >/dev/null\ncd /tmp\nA\necho true); $(cat <<\'E\'\ntouch t.txt\nE\n)"', WRITE),
    ('shell, input number', 'bash -c "$(cat <<\'B\'\ncd ~/code/demo-repo\nB\n); $(cat <<\'A\' >/dev/null\ncd /tmp\nA\necho true); $(cat 0<<\'E\'\ntouch t.txt\nE\n)"', WRITE),
    ('shell, errors away', 'bash -c "$(cat <<\'B\'\ncd ~/code/demo-repo\nB\n); $(cat <<\'A\' >/dev/null\ncd /tmp\nA\necho true); $(cat <<\'E\' 2>/dev/null\ntouch t.txt\nE\n)"', WRITE),
    ('shell, group', 'bash -c "$(cat <<\'B\'\ncd ~/code/demo-repo\nB\n); $(cat <<\'A\' >/dev/null\ncd /tmp\nA\necho true); $({ cat; } <<\'E\'\ntouch t.txt\nE\n)"', WRITE),
    ('shell, tabs', 'bash -c "cd ~/code/demo-repo; $(cat <<\'A\' >/dev/null\ncd /tmp\nA\necho true); $(cat <<-\'E\'\n\ttouch t.txt\n\tE\n)"', WRITE),
    ('shell, default value', 'bash -c "cd ~/code/demo-repo; $(cat <<\'A\' >/dev/null\ncd /tmp\nA\necho true); ${x:-$(cat <<\'E\'\ntouch t.txt\nE\n)}"', WRITE),
    ('shell, in a substitution', 'echo $(bash -c "cd ~/code/demo-repo; $(cat <<\'A\' >/dev/null\ncd /tmp\nA\necho true); $(cat <<\'E\'\ntouch t.txt\nE\n)")', WRITE),
    ('shell, case', 'bash -c "cd ~/code/demo-repo; $(cat <<\'A\' >/dev/null\ncd /tmp\nA\necho true); $(case a in a) cat <<\'E\'\ntouch t.txt\nE\n;; esac)"', WRITE),
    ('python', 'cd ~/code/demo-repo; python3 -c "from os import rename\n$(cat <<\'E\'\nrename(chr(97)+chr(112)+chr(112)+chr(46)+chr(112)+chr(121), chr(98))\nE\n)"', WRITE),
    ('python, comment before', '# $(cat <<FAKE\npython3 -c "import os; os.chdir(\'$HOME/code/demo-repo\')\nx = \'$(echo a)\'\n$(cat <<\'E\'\nfrom pathlib import Path; m=\'w\'; Path(\'t.txt\').open(m).write(\'x\')\nE\n)"', WRITE),
    ('python, part of a call', 'cd ~/code/demo-repo; python3 -c "x=\'$(echo a)\'\nopen(\'t.txt\', \'$(cat <<\'E\'\nw\nE\n)\')"', WRITE),
    ('python, backticks', 'python3 -c "import os; os.chdir(\'$HOME/code/demo-repo\')\nx=\'$(echo a)\'\n`cat <<\'E\'\nfrom pathlib import Path; m=\'w\'; Path(\'t.txt\').open(m).write(\'x\')\nE\n`"', WRITE),
    ('body on the next lines', 'bash -c "cd ~/code/demo-repo; $(cat <<E)"\ntouch t.txt\nE\n', WRITE),
    ('two bodies on the next lines', 'bash -c "cd ~/code/demo-repo; $(cat <<E)$(cat <<F) t.txt"\ntou\nE\nch\nF\n', WRITE),
    ('program in a program', 'bash -c \'bash -c "cd ~/code/demo-repo; $(cat <<E\ntouch t.txt\nE\n)"\'', WRITE),
    ('program after cd in a substitution', 'x=$(cd ~/code/demo-repo; echo $(bash -c "$(cat <<\'E\'\ntouch t.txt\nE\n)"))', WRITE),
    ('program in a file substitution', 'cd ~/code/demo-repo; cat <(bash -c "$(cat <<\'E\'\ntouch t.txt\nE\n)")', WRITE),
    ('substitution in a body', 'bash -c "cd ~/code/demo-repo; $(cat <<E\n$(echo touch) t.txt\nE\n)"', WRITE),
    ('heredoc in a body', 'bash -c "cd ~/code/demo-repo; $(cat <<E\n$(cat <<F\ntouch\nF\n) t.txt\nE\n)"', WRITE),
    ('echo of a heredoc', 'bash -c "cd ~/code/demo-repo; $(echo "$(cat <<\'E\'\ntouch t.txt\nE\n)")"', WRITE),
    ('echo of a heredoc, python', 'cd ~/code/demo-repo; python3 -c "$(echo "$(cat <<\'E\'\nfrom pathlib import Path; m=\'w\'; Path(\'t.txt\').open(m).write(\'x\')\nE\n)")"', WRITE),
    ('echo of two heredocs', 'bash -c "cd ~/code/demo-repo; $(echo "$(cat <<\'E\'\ntou\nE\n)$(cat <<\'F\'\nch\nF\n)") t.txt"', WRITE),
    ('body with escapes', 'bash -c "cd ~/code/demo-repo; $(cat <<E\nto\\\\\\\\uch t.txt\nE\n)"', READ),
    ('two heredocs, one cat', 'bash -c "cd ~/code/demo-repo; $(cat <<\'A\' <<\'E\'\ncd /tmp\nA\ntouch t.txt\nE\n)"', WRITE),
    ('zsh, all heredocs', 'zsh -c "cd ~/code/demo-repo; $(cat <<\'A\' <<\'E\'\ntouch t.txt\nA\ntrue\nE\n)"', WRITE),
    ('zsh, no command', 'zsh -c "cd ~/code/demo-repo; $(<<\'E\'\ntouch t.txt\nE\n)"', WRITE),
    # a heredoc that does not go to the program, or goes through another command
    ('one away and one through cat, shell', 'bash -c "cd ~/code/demo-repo; $(cat <<\'A\' >/dev/null\ncd /tmp\nA\n)$(cat <<\'E\' | cat\ntou\nE\n)$(cat <<\'F\' | cat\nch\nF\n) t3.txt"', WRITE),
    ('one away and one through cat, eval', 'eval "cd ~/code/demo-repo; $(cat <<\'A\' >/dev/null\ncd /tmp\nA\necho true); $(cat <<\'E\' | cat\ntou\nE\n)$(cat <<\'F\' | cat\nch\nF\n) t3.txt"', WRITE),
    ('one away and one through cat, python', 'python3 -c "$(cat <<B\nimport os; os.chdir(\'$HOME/code/demo-repo\')\nB\n)\n$(cat <<\'A\' >/dev/null\n:::\nA\n)\nopen(\'ta2.txt\', mode=\'$(cat <<\'E\' | cat\nw\nE\n)\')"', WRITE),
    ('away, folder', 'bash -c "cd ~/code/demo-repo; $(cat <<\'E\' >/dev/null\ncd /tmp\nE\n)touch t.txt"', WRITE),
    ('away, both outputs', 'bash -c "cd ~/code/demo-repo; $(cat <<\'E\' &>/dev/null\ncd /tmp\nE\n)touch t.txt"', WRITE),
    ('through tr', 'bash -c "cd ~/code/demo-repo; $(tr a-y b-z <<\'E\'\nsntbg t.txt\nE\n)"', WRITE),
    ('through rev', 'bash -c "cd ~/code/demo-repo; $(cat <<\'E\' | rev\ntxt.t hcuot\nE\n)"', WRITE),
    ('through sed, python', 'cd ~/code/demo-repo; python3 -c "$(sed s/Q/w/ <<\'E\'\nopen(\'t.txt\',\'Q\')\nE\n)"', WRITE),
    ('through a group', 'bash -c "cd ~/code/demo-repo; $({ head -1; } <<\'E\'\ntouch t.txt\nE\n)"', WRITE),
    ('to another output', 'bash -c "cd ~/code/demo-repo; $(exec 3>&1; cat <<\'E\' >&3\ntouch t.txt\nE\n)"', WRITE),
    ('away, only read', 'bash -c "cd ~/code/demo-repo; ls; $(cat <<\'E\' >/dev/null\ntouch t.txt\nE\n)"', READ),
    # a heredoc with no closing line ends with its command. bash 3.2 also ends it at the `)`
    ('no closing line', 'bash -c "cd ~/code/demo-repo; $(cat <<NOPE\ntouch t.txt\n)"', WRITE),
    ('no closing line, quoted tag', 'eval "cd ~/code/demo-repo; $(cat <<\'NOPE\'\ntouch t.txt\n)"', WRITE),
    ('no closing line, tag with backslashes', 'bash -c "cd ~/code/demo-repo; $(cat <<\\"E\\"\ntouch t.txt\nE\n)"', WRITE),
    ('no closing line, tag with backslashes, eval', 'eval "cd ~/code/demo-repo; $(cat <<\\"E\\"\ntouch t.txt\nE\n)"', WRITE),
    ('no closing line, tag with backslashes, python', 'cd ~/code/demo-repo && python3 -c "$(cat <<\\"E\\"\nfrom pathlib import Path; m=\'w\'; Path(\'t.txt\').open(m).write(\'x\')\nE\n)"', WRITE),
    ('no closing line, tabs', 'bash -c "cd ~/code/demo-repo; $(cat <<-NOPE\n\ttouch t.txt\n)"', WRITE),
    ('no closing line, same line', 'bash -c "cd ~/code/demo-repo; $(cat <<NOPE\ntouch t.txt)"', WRITE),
    ('no closing line, backticks', 'bash -c "cd ~/code/demo-repo; `cat <<NOPE\ntouch t.txt\n`"', WRITE),
    ('no closing line, two words', 'bash -c "cd ~/code/demo-repo; $(cat <<\\"E\\"\ntou\n)$(cat <<\\"F\\"\nch\n) t.txt"', WRITE),
    ('no closing line, two heredocs', 'bash -c "cd ~/code/demo-repo; $(cat <<A - <<B\ntouch t.txt\nA\ntouch t.txt\n)"', WRITE),
    ('no closing line, python input', 'cd ~/code/demo-repo; echo "$(python3 - <<\\"E\\"\nopen(\'t.txt\',\'w\')\nE\n)"', WRITE),
    ('no closing line, python input at the end', "cd ~/code/demo-repo; python3 - <<NOPE\nopen('t.txt','w')\n", WRITE),
    ('no closing line, shell input', 'cd ~/code/demo-repo; echo "$(env bash <<NOPE\ntouch t.txt\n)"', WRITE),
    ('closing line after the substitution', 'bash -c "cd ~/code/demo-repo; $(cat <<N\ntouch t.txt\n)"\ncat <<N\nother\nN\n', WRITE),
    ('closing line after the substitution, python', 'cd ~/code/demo-repo; echo "$(python3 - <<N\nopen(\'t.txt\',\'w\')\n)"\ncat <<N\nN\n', WRITE),
    # text of echo and printf
    ('echo', 'bash -c "$(echo touch ~/code/demo-repo/t.txt)"', WRITE),
    ('echo, folder', 'bash -c "$(echo cd ~/code/demo-repo); touch t.txt"', WRITE),
    ('echo, parts', 'bash -c "cd ~/code/demo-repo; $(echo -n tou)$(echo -n ch) t.txt"', WRITE),
    ('echo, escapes', 'sh -c "cd ~/code/demo-repo; $(echo \'tou\\0143h t.txt\')"', WRITE),
    ('echo, separator', 'bash -c "cd ~/code/demo-repo$(echo \';\')touch t.txt"', WRITE),
    ('echo, python', 'cd ~/code/demo-repo; python3 -c "$(echo \'open("t.txt","w")\')"', WRITE),
    ('echo, mode', 'cd ~/code/demo-repo; python3 -c "open(\'t.txt\', \'$(echo w)\')"', WRITE),
    ('echo, path in python', 'python3 -c "open(\'$(echo $HOME/code/demo-repo)/t.txt\', \'w\')"', WRITE),
    ('echo, backticks', 'bash -c "cd ~/code/demo-repo; `echo \\`echo touch\\` t.txt`"', WRITE),
    ('echo after true', 'bash -c "cd ~/code/demo-repo; $(true && echo touch t.txt)"', WRITE),
    ('echo after false', 'bash -c "cd ~/code/demo-repo; $(false || echo touch t.txt)"', WRITE),
    ('echo or echo', 'bash -c "cd ~/code/demo-repo; $(echo touch || echo x) t.txt"', WRITE),
    ('echo through sed', 'bash -c "cd ~/code/demo-repo; $(echo touch t.txt | sed s/x/x/)"', WRITE),
    ('echo in a group', 'bash -c "cd ~/code/demo-repo; $( (echo touch t.txt) )"', WRITE),
    ('printf', 'bash -c "cd ~/code/demo-repo; $(printf \'%s %s\' touch t.txt)"', WRITE),
    ('printf, layout used again', 'bash -c "cd ~/code/demo-repo; $(printf \'%s\' tou ch \' t.txt\')"', WRITE),
    ('printf, escapes', 'bash -c "cd ~/code/demo-repo; $(printf \'tou\\143h t.txt\')"', WRITE),
    ('printf, separator', 'bash -c "cd ~/code/demo-repo$(printf \'%s\' \';\')touch t.txt"', WRITE),
    ('printf, width', 'bash -c "cd ~/code/demo-repo; $(printf \'%.5s\' touchXX) t.txt"', WRITE),
    ('no output in a word', 'bash -c "to$(true)uch ~/code/demo-repo/t.txt"', WRITE),
    ('unknown output in a word', 'bash -c "to$(false)uch ~/code/demo-repo/t.txt"', WRITE),
    # the text is the command, a folder or a path
    ('command', '$(echo touch) ~/code/demo-repo/t.txt', WRITE),
    ('command, heredoc', "cd ~/code/demo-repo; $(cat <<'E'\ntouch t.txt\nE\n)", WRITE),
    ('command in a loop', 'for i in a; do $(echo touch) ~/code/demo-repo/t.txt; done', WRITE),
    ('folder', 'bash -c "$(echo cd ~/code/demo-repo); $(cat <<\'E\'\ntouch t.txt\nE\n)"', WRITE),
    ('path', 'touch $(echo ~/code/demo-repo/t.txt)', WRITE),
    ('path of a redirection', 'echo a > "$(echo ~/code/demo-repo/t.txt)"', WRITE),
    ('name of the shell', '$(echo bash) -c "$(echo touch ~/code/demo-repo/t.txt)"', WRITE),
    ('git command', 'cd ~/code/demo-repo; git $(echo tag) v1', WRITE),
    ('git folder', 'git -C $(echo ~/code/demo-repo) tag v1', WRITE),
    ('default value', '${x:-touch} ~/code/demo-repo/t.txt', WRITE),
    ('default value in a program', 'bash -c "cd ~/code/demo-repo; ${x:-touch} t.txt"', WRITE),
    ('other value', 'x=1; ${x:+touch} ~/code/demo-repo/t.txt', WRITE),
    ('empty variable', '$x touch ~/code/demo-repo/t.txt', WRITE),
    ('empty variable after a wrapper', 'env $x touch ~/code/demo-repo/t.txt', WRITE),
    ('eval, end of options', 'cd ~/code/demo-repo && eval -- touch t.txt', WRITE),
    ('eval, end of options, heredoc', 'cd ~/code/demo-repo; eval -- "$(cat <<\'E\'\ntouch\nE\n)" t.txt', WRITE),
    ('eval, separator', "eval true ';' touch ~/code/demo-repo/t.txt", WRITE),
    # a program from standard input
    ('here-string', "bash <<< 'touch ~/code/demo-repo/t.txt'", WRITE),
    ('here-string, folder', "cd ~/code/demo-repo; env bash <<< 'touch t.txt'", WRITE),
    ('here-string, python', 'cd ~/code/demo-repo; python3 - <<< \'open("t.txt","w")\'', WRITE),
    ('here-string, escapes', "cd ~/code/demo-repo; bash <<<$'touch\\x20t.txt'", WRITE),
    ('here-string, heredoc', 'cd ~/code/demo-repo; bash <<< "$(cat <<\'E\'\ntouch t.txt\nE\n)"', WRITE),
    ('here-string in a program', 'bash -c "$(cat <<< \'touch ~/code/demo-repo/t.txt\')"', WRITE),
    ('echo and a pipe', "echo 'touch ~/code/demo-repo/t.txt' | bash", WRITE),
    ('echo and a pipe, python', 'cd ~/code/demo-repo && echo \'open("t.txt","w")\' | python3', WRITE),
    ('group and a pipe', '{ echo cd ~/code/demo-repo; echo touch t.txt; } | bash', WRITE),
    ('two pipes', "echo 'touch ~/code/demo-repo/t.txt' | cat | bash", WRITE),
    ('printf and a pipe', "printf '%s\\n' 'cd ~/code/demo-repo' 'touch t.txt' | bash", WRITE),
    ('file substitution', 'bash <(echo touch ~/code/demo-repo/t.txt)', WRITE),
    ('source, file substitution', 'cd ~/code/demo-repo; source <(echo touch t.txt)', WRITE),
    ('output to a file substitution', 'cd ~/code/demo-repo; echo touch t.txt > >(bash); sleep 0.2', WRITE),
    ('cat in a program', 'echo \'touch ~/code/demo-repo/t.txt\' | bash -c "$(cat)"', WRITE),
    # tags, numbers and arguments
    ("tag $'E'", "cat <<$'E'\nit's\nE\ntouch ';' ~/code/demo-repo/t.txt; rm -f ';' # '", WRITE),
    ("tag $'E', escape", "cat <<$'\\x45'\nit's\nE\ntouch ';' ~/code/demo-repo/t.txt; rm -f ';' # '", WRITE),
    ('tag $"E"', 'cat <<$"E"\nit\'s\nE\ntouch \';\' ~/code/demo-repo/t.txt; rm -f \';\' # \'', WRITE),
    ('tag $"E", zsh', 'cat <<$"E"\nit\'s\n$E\ntouch \';\' ~/code/demo-repo/t.txt; rm -f \';\' # \'', WRITE),
    ('number on two lines', 'touch $[1+\n2] ~/code/demo-repo/t.txt; rm -f 3', WRITE),
    ('zero byte', "touch ~/code/demo-repo/t.txt $'\\0'", WRITE),
    ('python, file as an argument', 'python3 -c \'import sys; open(sys.argv[1],"w")\' ~/code/demo-repo/t.txt', WRITE),
    ('typed name of a part', 'echo \ue10099w\ue101 \ue1007h\ue101 | cat; touch ~/code/demo-repo/t.txt', WRITE),
    # more than one echo in a word
    ('two echo in a word', 'bash -c "cd ~/code/demo-repo; $(echo -n tou; echo ch t.txt)"', WRITE),
    ('three echo in a word', 'bash -c "cd ~/code/demo-repo; $(echo -n tou; echo -n ch; echo \' t.txt\')"', WRITE),
    ('echo -ne in a word', 'bash -c "cd ~/code/demo-repo; $(echo -ne \'tou\'; echo \'ch t.txt\')"', WRITE),
    ('two echo in a word, python', 'cd ~/code/demo-repo; python3 -c "$(echo -n \'op\'; echo \'en("t.txt","w")\')"', WRITE),
    # a pipe into a program. The text can go through more commands
    ('pipe, echo -e', "cd ~/code/demo-repo && echo -e 'tou\\x63h t.txt' | bash", WRITE),
    ('pipe, octal, sh', "cd ~/code/demo-repo && echo 'tou\\0143h t.txt' | sh", WRITE),
    ('pipe, hex, zsh', "cd ~/code/demo-repo && echo 'tou\\x63h t.txt' | zsh", WRITE),
    ('pipe, echo -e, python', 'cd ~/code/demo-repo && echo -e \'open("t.txt",\\x27w\\x27)\' | python3', WRITE),
    ('pipe, format with a size', "cd ~/code/demo-repo && printf '%.5s %s\\n' touchXX t.txt | bash", WRITE),
    ('pipe, format c', "cd ~/code/demo-repo && printf '%c%s %s\\n' t ouch t.txt | bash", WRITE),
    ('pipe through rev', "cd ~/code/demo-repo && echo 'txt.t hcuot' | rev | bash", WRITE),
    ('pipe through tr', "cd ~/code/demo-repo && echo 'sntbg t.txt' | tr a-y b-z | bash", WRITE),
    ('pipe, assignment before echo', "cd ~/code/demo-repo && x=1 echo 'touch t.txt' | bash", WRITE),
    ('pipe, env before echo', "cd ~/code/demo-repo && env -u FOO echo 'touch t.txt' | bash", WRITE),
    ('pipe, echo in echo', 'cd ~/code/demo-repo && echo -e "$(echo \'tou\\x63h t.txt\')" | bash', WRITE),
    ('group before a pipe', 'cd ~/code/demo-repo; { echo touch t.txt; } | bash', WRITE),
    ('loop before a pipe', 'cd ~/code/demo-repo; for i in t.txt; do echo touch $i; done | bash', WRITE),
    ('pipe into a loop', "cd ~/code/demo-repo; echo 'touch t.txt' | while true; do bash; break; done", WRITE),
    ('pipe into tee', "cd ~/code/demo-repo; echo 'touch t.txt' | tee >(bash) >/dev/null; sleep 0.2", WRITE),
    ('rev into a file substitution', "cd ~/code/demo-repo; echo 'txt.t hcuot' | rev > >(bash); sleep 0.2", WRITE),
    ('here-string for a group', "cd ~/code/demo-repo; { bash; } <<< 'touch t.txt'", WRITE),
    ('here-string for a group, rev', "cd ~/code/demo-repo; { rev | bash; } <<< 'txt.t hcuot'", WRITE),
    ('input from a file substitution, rev', "cd ~/code/demo-repo; bash < <(echo 'txt.t hcuot' | rev)", WRITE),
    ('cat of a pipe through rev', 'cd ~/code/demo-repo; echo \'txt.t hcuot\' | rev | eval "$(cat)"', WRITE),
    ('pipe, name of the shell from echo', "cd ~/code/demo-repo; echo 'touch t.txt' | $(echo bash)", WRITE),
    ('here-string through base64', 'cd ~/code/demo-repo; base64 -d <<< dG91Y2ggdC50eHQK | bash', WRITE),
    # a quoted name, a group or `<(...)` in an inner command
    ('quoted echo through rev', 'bash -c "cd ~/code/demo-repo; $(\'e\'cho \'txt.t hcuot\' | rev)"', WRITE),
    ('escaped echo through rev', 'bash -c "cd ~/code/demo-repo; $(e\\cho \'txt.t hcuot\' | rev)"', WRITE),
    ('quoted echo in a group', 'bash -c "cd ~/code/demo-repo; $( (\'e\'cho touch t.txt) )"', WRITE),
    ('quoted printf through cat', 'bash -c "cd ~/code/demo-repo; $(\'p\'rintf \'%.5s %s\' touchXX t.txt | cat)"', WRITE),
    ('quoted echo through sed, python', 'cd ~/code/demo-repo; python3 -c "$(\'e\'cho \'open("t.txt","w")\' | sed s/x/x/)"', WRITE),
    ('cat of a file substitution', 'bash -c "cd ~/code/demo-repo; $(cat <(echo touch t.txt))"', WRITE),
    ('cat of a file substitution, heredoc', 'eval "cd ~/code/demo-repo; $(cat <(cat <<\'E\'\ntouch t.txt\nE\n))"', WRITE),
    ('cat of a file substitution, python', 'cd ~/code/demo-repo; python3 -c "$(cat <(echo \'open("t.txt","w")\'))"', WRITE),
    ('cat of a file substitution, backticks', 'bash -c "cd ~/code/demo-repo; `cat <(echo touch t.txt)`"', WRITE),
    ('cat of two file substitutions', 'cd ~/code/demo-repo; bash -c "$(cat <(echo -n tou) <(echo ch t.txt))"', WRITE),
    ('print through rev', 'cd ~/code/demo-repo; zsh -c "$(print txt.t hcuot | rev)"', WRITE),
    # each text that an inner command can print counts
    ('one of two commands', '$(test -f /nonexistent_zz && echo ls || echo touch) ~/code/demo-repo/t.txt', WRITE),
    ('name of the shell, hex', '$(echo -e \'ba\\x73h\') -c "touch ~/code/demo-repo/t.txt"', WRITE),
    ('command, octal', "$(echo 'tou\\0143h') ~/code/demo-repo/t.txt", WRITE),
    ('command, hex', "$(echo -e 'tou\\x63h') ~/code/demo-repo/t.txt", WRITE),
    ('one of two paths', 'touch "$(test -f /nonexistent_zz && echo /tmp/ok_zz || echo ~/code/demo-repo/t.txt)"', WRITE),
    ('one of two redirections', 'echo a > "$(test -f /nonexistent_zz && echo /tmp/ok_zz || echo ~/code/demo-repo/t.txt)"', WRITE),
    ('no closing line in a body', 'bash -c "cd ~/code/demo-repo; $(cat <<E\n$(cat <<N\ntouch t.txt\n)\ncat <<N\nN\nE\n)"', WRITE),
    ('zsh print', 'zsh -c "cd ~/code/demo-repo; $(print -r -- touch t.txt)"', WRITE),
    ('command through rev', "$(echo 'hcuot' | rev) ~/code/demo-repo/t.txt", WRITE),
    ('one of many paths', 'touch "$(for i in 1; do true; done; test -f /zz0 && echo /tmp/a0 || test -f /zz1 && echo /tmp/a1 || test -f /zz2 && echo /tmp/a2 || test -f /zz3 && echo /tmp/a3 || test -f /zz4 && echo /tmp/a4 || test -f /zz5 && echo /tmp/a5 || test -f /zz6 && echo /tmp/a6 || test -f /zz7 && echo /tmp/a7 || test -f /zz8 && echo /tmp/a8 || test -f /zz9 && echo /tmp/a9 || test -f /zz10 && echo /tmp/a10 || test -f /zz11 && echo /tmp/a11 || test -f /zz12 && echo /tmp/a12 || test -f /zz13 && echo /tmp/a13 || test -f /zz14 && echo /tmp/a14 || test -f /zz15 && echo /tmp/a15 || test -f /zz16 && echo /tmp/a16 || test -f /zz17 && echo /tmp/a17 || test -f /zz18 && echo /tmp/a18 || test -f /zz19 && echo /tmp/a19 || test -f /zz20 && echo /tmp/a20 || test -f /zz21 && echo /tmp/a21 || test -f /zz22 && echo /tmp/a22 || test -f /zz23 && echo /tmp/a23 || test -f /zz24 && echo /tmp/a24 || test -f /zz25 && echo /tmp/a25 || test -f /zz26 && echo /tmp/a26 || test -f /zz27 && echo /tmp/a27 || test -f /zz28 && echo /tmp/a28 || test -f /zz29 && echo /tmp/a29 || test -f /zz30 && echo /tmp/a30 || test -f /zz31 && echo /tmp/a31 || test -f /zz32 && echo /tmp/a32 || test -f /zz33 && echo /tmp/a33 || test -f /zz34 && echo /tmp/a34 || test -f /zz35 && echo /tmp/a35 || test -f /zz36 && echo /tmp/a36 || test -f /zz37 && echo /tmp/a37 || test -f /zz38 && echo /tmp/a38 || test -f /zz39 && echo /tmp/a39 || echo ~/code/demo-repo/t.txt)"', WRITE),
    ('one of many commands', '$(false && echo ls || echo tou)$(false && echo a || echo ch) ~/code/demo-repo/t.txt', WRITE),
    ('one of two folders', 'cd "$(true && echo ~/code/demo-repo || echo /tmp)"; touch t.txt', WRITE),
    ('one of two folders in a program', 'bash -c "cd $(false && echo /tmp || echo ~/code/demo-repo); touch t.txt"', WRITE),
    ('git command through rev', 'cd ~/code/demo-repo; git $(echo gat | rev) v1', WRITE),
    ('redirection through sed', 'echo a > "$(echo $HOME/code/demo-repo/t.txt | sed s/x/x/)"', WRITE),
    ('one of two commands in a body', 'cd ~/code/demo-repo; bash <<E\n$(false && echo ls || echo touch) t.txt\nE', WRITE),
    ('zsh print -rn', 'cd ~/code/demo-repo; zsh -c "$(print -rn -- tou; print ch t.txt)"', WRITE),
    ('zsh print, other flag', 'cd ~/code/demo-repo; zsh -c "$(print -P \'touch t.txt\')"', WRITE),
    ('printf, number with no value', 'cd ~/code/demo-repo; bash -c "$(printf \'touch %d%s\' \'\' x)"', WRITE),
    ('printf, date format', 'cd ~/code/demo-repo; bash -c "$(printf \'%(touch)T t.txt\')"', WRITE),
    ('printf, code of a letter', 'cd ~/code/demo-repo; bash -c "$(printf \'\\u0074ouch t.txt\')"', WRITE),
    # an expansion in an expansion, in a body
    ('nested expansion, in quotes', 'echo "$(cat <<\'N\'\n"${x:-${y:-a}"\'"}"\n)"; touch ~/code/demo-repo/t.txt; echo "$(cat <<N\nN\n)"', WRITE),
    ('nested expansion, no quotes', 'echo $(cat <<\'N\'\n"${x:-${y:-a}"\'"}"\n); touch ~/code/demo-repo/t.txt; echo $(cat <<N\nN\n)', WRITE),
    ('nested expansion over two lines', 'echo "$(cat <<\'N\'\n"$\\\n{x:-$\\\n{y:-a}"\'"}"\n)"; touch ~/code/demo-repo/t.txt; echo "$(cat <<N\nN\n)"', WRITE),
    ('nested older arithmetic', 'echo "$(cat <<\'N\'\n"$[1+$[2]+\'x]")\'+3]"\n)"; touch ~/code/demo-repo/t.txt; echo "$(cat <<N\nN\n)"', WRITE),
    ('nested expansion, three deep', 'echo "$(cat <<\'N\'\n"${x:-${y:-${z:-a}}"\'"}"\n)"; touch ~/code/demo-repo/t.txt; echo "$(cat <<N\nN\n)"', WRITE),
    # nothing is written
    ('text for a pull request', 'cd ~/code/demo-repo && gh issue create --body "$(cat <<\'EOF\'\nrun `bash -c "$(cat <<E)"` :)\nEOF\n)"', OTHER),
    ('text through sed', 'cd ~/code/demo-repo; gh issue create --body "$(sed s/a/b/ <<\'E\'\ntouch t.txt\nE\n)"', OTHER),
    ('text for an echo', 'echo "$(cat <<\'E\'\ntouch ~/code/demo-repo/t.txt\nE\n)"', OTHER),
    ('own note', 'echo "$(echo \'touch ~/code/demo-repo/t.txt\')" > memory/n.md', OTHER),
    ('python that reads', 'cd ~/code/demo-repo && python3 -c "$(cat <<\'E\'\nprint(open(\'app.py\').read().replace(\'a\',\'b\'))\nE\n)"', OTHER),
    ('python with data', 'python3 -c "import json; print(json.loads(\'\'\'$(cat <<\'E\'\n{"a": 1}\nE\n)\'\'\'))"', OTHER),
    ('shell that reads', 'bash -c "cd ~/code/demo-repo; git log --since=$(date +%F); $(echo ls)"', READ),
    ('many values with a default', 'cd ~/code/demo-repo; v0=$(git config a.b0 || echo none); v1=$(git config a.b1 || echo none); v2=$(git config a.b2 || echo none); v3=$(git config a.b3 || echo none); v4=$(git config a.b4 || echo none); v5=$(git config a.b5 || echo none); v6=$(git config a.b6 || echo none); v7=$(git config a.b7 || echo none)', READ),
    ('values in a program', 'bash -c "cd ~/code/demo-repo; echo $(git config a.b || echo none) $(git config a.c || echo none)"', READ),
    ('input of python -c', 'cd ~/code/demo-repo; python3 -c \'import sys; print(len(sys.stdin.read()))\' <<< \'open("t.txt","w")\'', OTHER),
    ('input of a script', "echo 'touch ~/code/demo-repo/t.txt' | python3 ~/code/demo-repo/app.py", OTHER),
    ('echo to wc', "echo 'rm ~/code/demo-repo/app.py' | wc -c", OTHER),
    ('copy to a variable', 'cp ~/code/demo-repo/app.py $x /tmp/copy', READ),
    ('folder in a substitution', 'x=$(cd ~/code/demo-repo && git log --oneline | head -1); y=$(touch /tmp/copy); echo $x $y', READ),
    ('input of bash -c', "bash -c 'cat' <<< 'touch ~/code/demo-repo/t.txt'", OTHER),
    ('python, read an argument', 'python3 -c \'import sys; print(open(sys.argv[1]).read().replace("a","b"))\' ~/code/demo-repo/app.py', OTHER),
    ('words for a loop', 'for i in $(echo touch ~/code/demo-repo/t.txt); do echo $i; done', OTHER),
    ('words of a value', 'x=$(echo a touch ~/code/demo-repo/t.txt)', OTHER),
    ('default command', '${ORCA_CLI_COMMAND:-orca} bot list', ALLOWED),
    ('empty variable, read', '$PAGER ~/code/demo-repo/app.py', OTHER),
    ('program with no repo', 'bash -c "cd /tmp; $(cat <<\'A\' >/dev/null\ncd /tmp\nA\necho true); $(cat <<\'E\'\nls\nE\n)"', OTHER),
    ('program that reads', 'cd ~/code/demo-repo; bash -c "$(cat <<\'A\' >/dev/null\ncd /tmp\nA\necho true); $(cat <<\'E\'\ngit status\nE\n)"', READ),
    ('pipe of data to python -c', 'echo "$x" | jq . | python3 -c \'import sys; print(len(sys.stdin.read()))\'', OTHER),
    ('pipe of data to a python script', 'echo "$x" | jq .name | python3 $script', OTHER),
    ('pipe of data to a shell script', 'cd ~/code/demo-repo; echo y | sed s/y/n/ | bash tools/run.sh', READ),
    ('pipe of data to python -m', 'cd ~/code/demo-repo; echo \'{"a": 1}\' | sed s/a/b/ | python3 -m json.tool', READ),
    ('here-string for a loop', 'while read -r l; do echo "$l" | sed s/a/b/; done <<< "$(cat memory/a)"', OTHER),
    ('text through sed for a comment', 'gh issue comment 5 --body "$(echo a | sed s/a/b/)"', OTHER),
    ('path through sed, read', 'cat "$(echo ~/code/demo-repo/app.py | sed s/a/a/)"', OTHER),
    ('one of two paths, read', 'cat "$(test -f a && echo a || echo ~/code/demo-repo/app.py)"', OTHER),
    ('program that prints two times', 'bash -c "echo $(echo -n a; echo b)"', OTHER),
    ('long program that reads', "cd ~/code/demo-repo; bash -c \"$(cat <<'E'\n" + 'git status\n' * 2000 + 'E\n)"', READ),
]
TIME_LIMIT = 2.0  # seconds. The CI machine can need three times the time of a fast laptop.
# Long commands. Without the limits in the guard, the time grows with the square of the length.
LONG = {
    "substitutions with a heredoc": "".join(f"echo $(cat <<E{n}\nx{n}\nE{n}\n)\n" for n in range(3000)),
    "echo in echo": "echo $(echo " * 14000 + "a" + ")" * 14000,
    "echo in echo, as many as are read": "echo $(echo " * 1950 + "a " * 500 + ")" * 1950,
    "many substitutions": "".join(f"echo $(echo {'b ' * 20}{n}); " for n in range(1000)),
    "printf, layout used many times": 'bash -c "$(printf \'' + "a" * 1000 + "%s' " + "x " * 1000 + ')"',
    "programs that print one input": "{ " + "".join(f"bash -c 'eval \"$(cat); a{n}\"'; " for n in range(400))
    + "} <<E\n" + "echo a\n" * 600 + "E\n",
    "no closing lines": "$(cat <<A\n" * 10000 + ")" * 10000,
    "echo and pipes": "".join(f"echo a{n} | bash; " for n in range(1200)),
    "here-strings": "".join(f"bash <<< a{n}; " for n in range(1200)),
    "variables as a command": "$x a; " * 9000,
    "one long text": "cd ~/code/demo-repo && gh pr create --body \"$(cat <<'E'\n" + "- a (b) `c` $x\n" * 13000 + "E\n)\"",
    "one long program": "bash -c \"true; $(cat <<'E'\n" + "echo a\n" * 20000 + "E\n)\"",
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
        print(f"bot-delegation-output-selftest: {len(failures)} of {total} checks failed")
        return 1
    print(f"bot-delegation-output-selftest: all {total} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
