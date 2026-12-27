#!/usr/bin/env python3
"""Self-test for the shell forms and PowerShell in hooks/no-write-guard.py (#922).

Run: python3 hooks/tests/no-write-guard-shell-selftest.py
"""
from no_write_testkit import L, LISTED, O, OWNER, PLAIN, UNLISTED, blocks, expect, finish, passes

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
    expect("blocks", f"NO_WRITE_OWNER_YES=1 gh issue comment 1 -R {L}", OWNER, label=f"owner yes, {label}",
           CLAUDE_PROJECT_DIR=str(OWNER), **shell)

finish("no-write-guard-shell")
