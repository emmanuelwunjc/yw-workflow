#!/usr/bin/env python3
"""Self-test for the shell forms and PowerShell in hooks/no-write-guard.py (#922).

Run: python3 hooks/tests/no-write-guard-shell-selftest.py
"""
from no_write_testkit import (L, LISTED, O, OTHER_URL, OWNER, PLAIN, TOP, UNLISTED, URL, blocks, clone, expect,
                              finish, passes)

W = f"gh issue comment 1 -R {L} --body hi"

# Control words and prefixes.
blocks([f"if {W}; then :; fi", f"while {W}; do break; done", f"until {W}; do :; done",
        f"if true; then {W}; elif false; then :; else :; fi", f"for i in 1; do {W}; done",
        f"coproc {W}", f"coproc NAME {{ {W}; }}", f"time {W}", f"! {W}", f"{{ {W}; }}", f"f() {{ {W}; }}; f",
        f"case x in x) {W};; esac", f"command {W}", f"builtin command {W}", f"exec {W}", f"nohup {W} &",
        f"timeout 5 {W}", f"nice -n 5 {W}", f"sudo -u someone {W}", f"env A=1 {W}", f"A=1 B=2 {W}",
        f"/opt/bin/gh issue close 1 -R {L}", f"\\gh issue close 1 -R {L}", f"g'h' issue close 1 -R {L}",
        f"gh issue \\\n close 1 -R {L}", f"{W} > out.txt 2>&1", f">out.txt {W}"], PLAIN)

# A write that is not the first command, or sits inside another form.
blocks([f"cd /tmp\n{W}", f"gh issue view 1 -R {L}\n{W}", f"set -e\n{W}", f"echo ok && {W}", f"false || {W}",
        f"echo x | {W} -F -", f"sleep 1 & {W}", f"echo \"$({W})\"", f"x=$({W})", f"echo `{W}`",
        f'echo "`{W}`"', f"cat <<EOF\n$({W})\nEOF", f"cat <<EOF\n`{W}`\nEOF", f"diff <({W}) a",
        f"echo $(( $({W}) + 1 ))", f"echo ${{X:-$({W})}}", f"eval '{W}'", f"eval {W}", f"bash -c '{W}'",
        f"sh -lc '{W}'", f"zsh -x -c '{W}'", f"bash -c \"$(echo x)\" && {W}",
        f"echo $'it\\'s'; {W}", f"echo a#; {W}", f"echo 'x' #'\n{W}", f"echo \"<<EOF\"\n{W}",
        f"echo $((1<<2))\n{W}", f"((x<<=1))\n{W}", f"cat <<'EOF'\n)\"'\nEOF\n{W}",
        f"echo \"$(cat <<'EOF'\n)\" it's\nEOF\n)\"; {W}", f"x=$(case a in a) {W};; esac)",
        f"echo \"$(case a in a) {W};; esac)\""], PLAIN)

# Opaque forms and words that the guard cannot account for.
blocks([f"echo 1 | xargs {W}", "cat list | xargs gh issue close", "parallel gh issue close ::: 1 2",
        f"env -S '{W}'", f"env --split-string='{W}'", f"bash <<EOF\n{W}\nEOF", f"bash <<< '{W}'",
        f"echo '{W}' | bash", f"echo '{W}' | sh -s", f"source <(echo '{W}')", f"bash <(echo '{W}')",
        'eval "$CMD"; gh issue view 1', 'bash -c "$CMD" gh', 'eval "$(ssh-agent -s)" && git push',
        f"stdbuf -oL {W}", "stdbuf -oL git push", "find . -exec gh issue close 1 \\;",
        "brew install gh", f"ssh host \"{W}\"", f"trap \"{W}\" EXIT", "watch gh issue close 1",
        f"su -c '{W}'", "git rebase -x 'git push' HEAD~1", "git rebase --exec='gh issue close 1' HEAD~1",
        "git submodule foreach 'git push'", f"ssh host <<EOF\n{W}\nEOF", f"echo 'unclosed; {W}",
        f"{W} \"unclosed", f"echo $(unclosed; {W}", f"cat <<EOF\n{W}", "man git push"], UNLISTED)
# Text that must not split or hide a command.
blocks([f"((echo a) && ({W}))", f"echo ${{x:-\"}}\"}}; {W}; echo ok", f"echo ${{x:-'}}'}}; {W}",
        f"export GH_REPO={O} && export -n GH_REPO && gh issue comment 1 -b hi"], LISTED)
# A line end inside a word, and other quotes that split a word.
blocks([f"g\\\nh issue close 1 -R {L}", f"gh is\\\nsue close 1 -R {L}", f"g\\\r\nh issue close 1 -R {L}",
        f"g$'h' issue close 1 -R {L}", f"echo a\\\\\ngh issue close 1 -R {L}"], PLAIN)
blocks(["git p\\\nush", "g\\\nit push", "git \\\npush"], LISTED)
# What stands before a shell or `eval` counts for the commands inside it.
C = "gh issue comment 1 -b hi"
for run_text in ("bash -c", "sh -c", "eval"):
    blocks([f"GH_REPO={L} {run_text} '{C}'", f"GH_REPO=$R {run_text} '{C}'", f"GIT_DIR=x/.git {run_text} 'git push'",
            f"GH_REPO={L} {run_text} 'echo ok && {C}'"], UNLISTED)
    blocks([f"export GH_REPO={O} && GH_REPO= {run_text} '{C}'"], LISTED)
    passes([f"GH_REPO={O} {run_text} '{C}'"], LISTED)
blocks([f"env GH_REPO={L} bash -c '{C}'", f"env -C {LISTED} bash -c 'git push'", f"env -C {LISTED} bash -c '{C}'",
        f"env --chdir={LISTED} sh -c 'git push'", f"env -C{LISTED} bash -c 'git push'", "env -C \"$D\" bash -c 'git push'",
        f"env GIT_DIR=x/.git bash -c 'git push'", f"GH_REPO={L} bash -c 'bash -c \"{C}\"'",
        f"A=1 eval 'cd {LISTED}' && git push", f"A=1 eval 'export GH_REPO={L}' && {C}"], UNLISTED)
blocks([f"export GH_REPO={O} && env {flags} bash -c '{C}'" for flags in ("-u GH_REPO", "-uGH_REPO", "-i")], LISTED)
passes([f"env -C {UNLISTED} bash -c 'git push'", f"env GH_REPO={O} bash -c '{C}'"], LISTED)
# The options of a wrapper, and a wrapper name in capitals, do not hide the shell after it.
T = f"bash -c '{W}'"
blocks([f"{wrapper} {T}" for wrapper in (
            "ENV", "SUDO", "/usr/bin/ENV A=1", "NOHUP", "NICE -n 5", "COMMAND", "env -vu FOO", "env -vuFOO", "env --unset FOO",
            "env --unset=FOO", "env --unset echo", "env -u sh", "env --", "env -P /bin", "env -iP/bin", "env --chdir .",
            "env --frobnicate", "env $OPTS", "env -$OPTS", "command -p", "command --", "command -p --", "exec -c",
            "exec -a sh", "exec -cla sh", "exec -l", "exec --", "nohup --", "builtin -- command", "nice -5",
            "nice --adjustment=5", "nice --adjustment 5", "timeout -k 5 -s KILL 5", "timeout -k5 5", "timeout --signal KILL 5",
            "timeout --foreground 5", "time -p", "sudo -n", "sudo -Eu someone", "sudo -s", "sudo --user someone",
            "env -v nice -n 5 nohup", "stdbuf -oL", "coproc NAME", "find . -exec")], PLAIN)
blocks([f"ENV -S '{W}'", f"env -vS '{W}'", f"env -vS'{W}'", f"stdbuf -oL env -S '{W}'", f"stdbuf -oL bash <<EOF\n{W}\nEOF",
        f"function f {{ {T}; }}; f"], PLAIN)
blocks([f"export GH_REPO={O} && {wrapper} bash -c '{C}'" for wrapper in (
            "env -iu GH_REPO", "env -vu GH_REPO", "env --unset GH_REPO", "ENV -u GH_REPO", "exec -c", "SUDO")], LISTED)
blocks([f"ENV GH_REPO={L} bash -c '{C}'", f"ENV -C {LISTED} bash -c 'git push'", f"env -vC {LISTED} git push",
        f"env --chdir {LISTED} git push", f"GH_REPO+=x bash -c '{C}'"], UNLISTED)
# One `env` uses only its last folder option, from the folder before it. A second `env` starts from the first.
clone("unlisted/listed", OTHER_URL)
clone("unlisted/sub", OTHER_URL)
clone("listed/sub", URL)
for tail in ("git push", "bash -c 'git push'", f"bash -c '{C}'"):
    blocks([f"env {flags} {tail}" for flags in (
                "-C unlisted -C listed", "-Cunlisted -Clisted", "--chdir=unlisted --chdir=listed",
                "--chdir unlisted --chdir listed", "-C unlisted --chdir listed", "--chdir=unlisted -vC listed",
                "-C unlisted -u FOO -C listed", "-C unlisted -C unlisted -C listed", f"-C {UNLISTED} -C listed",
                "-C \"$D\" -C unlisted", "-C unlisted -C \"$D\"", "-C listed env -C unlisted -C sub")], TOP)
    passes([f"env {flags} {tail}" for flags in (
                "-C listed -C unlisted", "-C nowhere --chdir=unlisted", "-C unlisted env -C listed",
                "-C unlisted env -C nowhere -C sub")], TOP)
blocks([f"COMMAND cd {UNLISTED} && git push", f"env cd {UNLISTED} && git push"], LISTED)  # the shell does not move
passes([f"{wrapper} bash -c 'gh issue comment 1 -R {O} -b hi'" for wrapper in (
            "ENV", "env -vu FOO", "env --unset FOO", "env -P /bin", "command -p", "command --", "exec -c", "exec -a sh",
            "nohup --", "nice -5", "timeout -k 5 5", "time -p", "sudo -n")], PLAIN)
passes([f"env -C{UNLISTED} git push", f"command cd {UNLISTED} && git push", "git commit -m 'gh fix' -- bash",
        "echo bash 'gh issue close 1'", "command -pv gh", "env -v ls && gh issue view 1"], LISTED)
# bash and zsh read a single quote in "${...}" in two ways, so only a plain pair is accepted.
blocks([f"echo \"${{x:-'}}\" && {W} && echo \"'}}\"", f"echo \"${{x#'}}\" && {W} && echo \"'}}\"",
        f"echo \"${{x:-${{y:-'}}}}\" && {W} && echo \"'}}}}\"", f"echo \"${{x:-'$({W})'}}\"",
        f"echo \"${{x#'}}'}}\"; {W}", f"echo \"${{x:-'a'}}\"; {W}", f"cat <<EOF\n${{x:-'$({W})'}}\nEOF",
        f"echo $(( ${{x:-'$({W})'}} ))", f"echo ${{x:-$'\\''}} && {W} && echo \"'}}\" '\"'"], PLAIN)
passes([f"gh issue comment 1 -R {O} -b \"${{x:-'a'}} ${{y:-b}}\"", f"gh issue comment 1 -R {O} -b ${{x:-'}}'}}"], PLAIN)
blocks([f'gh issue comment 1 -b "}}" -R {L}', f"gh issue comment 1 -b '{{' -R {L}"], UNLISTED)
blocks([f"iex '{W}'", f"Invoke-Expression '{W}'", f"pwsh -c '{W}'", f"cmd /c '{W}'"], UNLISTED, tool="PowerShell")
passes([f'gh issue comment 1 -R {O} -b "https://github.com/{L}/issues/2 is related"'], PLAIN)

# Deeper than the scanner reads.
blocks(["echo " + "$(echo " * 12 + "gh" + ")" * 12], PLAIN)

# Text that only mentions gh, in a listed clone.
passes(["echo gh", "grep -rn gh docs", "rg 'gh issue comment' docs", "which gh", "type gh", "command -v gh",
        "command -V git gh", "ls /usr/bin/gh", "cat notes/gh", "printf '%s\\n' 'git push'", "cd gh || true",
        'git commit -m "fix gh call"', "git commit -m 'do not git push'", "git stash push",
        "# gh issue close 1", "echo ok # then gh issue close 1", "echo 'gh issue close 1'",
        "cat <<'EOF'\ngh issue close 1\n$(gh issue close 1)\nEOF", "cat <<EOF > notes.md\nrun gh later\nEOF",
        "git commit -m \"$(cat <<'EOF'\nfix: the gh call (it's \"done\")\n\n# gh pr merge\nEOF\n)\"",
        "echo \\$\\(gh issue close 1\\)", "echo '$(gh issue close 1)'", "git log --grep gh", "git diff -- gh",
        f"gh issue view 1 -R {L} | grep -c gh", "ls && echo \"see gh docs\"", "test -f x || echo gh",
        "eval \"$(ssh-agent -s)\"", "xargs rm < list", "echo 'unclosed"], LISTED)
passes([f"gh pr comment 1 --body 'see gh docs' -R {O}", f"gh issue create -R {O} -t x -b \"$(cat <<'EOF'\ngh\nEOF\n)\""],
       PLAIN)

# A disk that ignores letter case also finds `GH`, `GIT` and `BASH` in Bash.
blocks([f"GH issue close 1 -R {L}", f"GIT push {URL}", f"BASH -c '{W}'"], UNLISTED)
blocks([f"CD {UNLISTED} && git push"], LISTED)  # a program, so this shell stays in its folder

# PowerShell: the tool, and the mark of the agy adapter on Windows.
PS_TOOL = {"tool": "PowerShell"}
PS_MARK = {"extra": {"command_shell": "powershell"}}
for label, shell in (("the PowerShell tool:", PS_TOOL), ("command_shell:", PS_MARK)):
    blocks([W, f"& {W}", f"if ($?) {{ {W} }}", f"Set-Location {LISTED}; git push",
            f"$b = @'\nit's done\n'@\ngh issue comment 1 -R {L} --body $b",
            f"$env:GH_REPO='{O}'; gh issue comment 1 --body hi", f"${{env:GIT_DIR}} = 'x'; git push",
            f"Set-Item env:GH_REPO {O}; gh issue comment 1 -b hi",
            f"[Environment]::SetEnvironmentVariable('GH_REPO', '{O}'); gh issue comment 1 -b hi"],
           UNLISTED, label=label, **shell)
    passes([f"gh issue view 1 -R {L}", "git status; & git log", f"gh issue comment 1 -R {O} -b hi",
            "$env:FOO='x'; git push"], UNLISTED, label=label, **shell)
    blocks([f"GH issue close 1 -R {L}", f"& Gh.exe issue close 1 -R {L}", f"C:\\bin\\GH issue close 1 -R {L}",
            f"GIT push {URL}", f"Git.EXE -C {LISTED} push", f"CD {LISTED}; GIT push", "xargs GH issue close",
            f"PWSH -c 'GH issue close 1 -R {L}'"], UNLISTED, label=label, **shell)
    passes([f"GH issue view 1 -R {L}", "GIT status", f"GH issue comment 1 -R {O} -b hi", "GIT push", "echo GH"],
           UNLISTED, label=label, **shell)
    expect("blocks", f"NO_WRITE_OWNER_YES=1 gh issue comment 1 -R {L}", OWNER, label=f"owner yes, {label}",
           CLAUDE_PROJECT_DIR=str(OWNER), **shell)

finish("no-write-guard-shell")
