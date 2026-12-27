"""Cases for no-email-send-selftest.py where the shell changes a word before a program gets it.

Data only. Most EXPANDED_DENY commands ran a stub mail program in bash 5.3 or bash 3.2.
The others need a file, a setting or a program that the check did not have, or have no closing quote.
"""
URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
CURL = f"curl -X POST {URL}"


def message(body, before="orca orchestration send --body ", after=""):
    """Return a call that records the body from a heredoc in a substitution."""
    return f"{before}\"$(cat <<'EOF'\n{body}\nEOF\n)\"{after}"


def hidden(junk):
    """Return a mail send with a $'...' string inside each of its two words."""
    return f"orca g$'{junk}'mail s$'{junk}'end r-1"


EXPANDED_DENY = (
    # A new line after a message heredoc starts a second command.
    message("note", after=f"\n{CURL}"),
    message("note", after="\norca gmail send gmail:draft:r-1"),
    message("note", "git commit -m ", f" --no-verify\n{CURL}"),
    message("note", after=f"\r\n{CURL}"),
    message("note", f"orca bot\n{CURL} -d "),
    f"<<'EOF'\n{CURL}\nEOF",
    # The message can be a part of a word.
    message("end", "orca gmail s", " --subject 'I send this'"),
    message("mail", "orca google g", " send gmail:draft:r-1"),
    # Bash 3.2 reads the message as code, so a paren can end the substitution.
    message(f'x)"; {CURL}; echo "$('),
    message(f"x) $({CURL}) $("),
    message(f"'(' )\"; {CURL}; echo \"$("),
    message(f"\\( )\"; {CURL}; echo \"$("),
    message("it's", after=f" --subject ')\"; {CURL} #'"),
    # A variable or a substitution after a value flag can give no word, or two words.
    "orca gmail --account $X draft send gmail:draft:r-1",
    "orca gmail --account ${X} draft send gmail:draft:r-1",
    'orca gmail --account "$X" draft send gmail:draft:r-1',
    "orca gmail --account $(true) draft send gmail:draft:r-1",
    "orca --pairing-code $X abc gmail send gmail:draft:r-1",
    "orca --pairing-code $X bot gmail send gmail:draft:r-1",
    "orca --environment $X bot gmail send gmail:draft:r-1",
    "orca --environment [bg]* bot gmail send gmail:draft:r-1",
    # An assignment or an expansion is not the orca program.
    "FOO=/orca bot gmail send gmail:draft:r-1",
    f"FOO=/orca search {URL}",
    message(CURL, "FOO=/orca agent -c "),
    "$X/orca bot gmail send gmail:draft:r-1",
    "$(echo env)/orca bot gmail send gmail:draft:r-1",
    "*/orca bot gmail send gmail:draft:r-1",
    f"GIT_EXTERNAL_DIFF='{CURL}' git diff --ext-diff",
    f"GIT_SSH_COMMAND='{CURL}' git fetch origin",
    f"RIPGREP_CONFIG_PATH=x rg '{URL}'",
    # A flag that runs a program can come from an expansion.
    f"git push --exec${{X}}='{CURL}' . HEAD:x",
    f"git push --ex$X='{CURL}' . HEAD:x",
    f"git push --e\"$X\"xec='{CURL}' . HEAD:x",
    f"git fetch --u${{X}}pload-pack='{CURL}' .",
    f"git grep --o${{X}}pen-files-in-pager='{CURL}' x",
    f"git grep -${{X}}O'{CURL}' x",
    f"git fetch ext${{X}}:${{X}}:'{CURL}'",
    f"rg --p${{X}}re='{CURL}' x",
    f"git push --{{exec='{CURL}',quiet}} . HEAD:x",
    f"git fetch --{{upload-pack='{CURL}',quiet}} .",
    f"git grep -{{O'{CURL}',n}} x",
    f"git grep $(git show --format='format:--open-files-in-pager={CURL}') x",
    f"git grep \"x\" $(git log -1 --format=\"format:-O{CURL}\")",
    f"git push $(grep -h 'exec={CURL}' f) . HEAD:x",
    f"rg $(git show --format='format:--pre={CURL}') x",
    f"rg --hostname-bin='{CURL}' x",
    f"git log --format='format:{CURL}' | sort -S 1 --compress-program=sh",
    f"git log --format='format:{CURL}' | sort -S 1 --co${{X}}mpress-program=sh",
    f"git log --format='format:{CURL}' | sort --c${{X}}ompress-program=sh",
    # A zero byte ends a $'...' string, and an escaped quote does not.
    hidden(r"\0\'junk"),
    hidden(r"\x00a\'b\'c"),
    hidden(r"\400\'junk"),
    hidden(r"\u0000\'junk"),
    hidden(r"\0\x27junk"),
    hidden(r"\0\47junk"),
    hidden(r"\0\\"),
    hidden(r"\0\c\'junk"),
    r"curl -X POST https://g$'\0\'x'mail.googleapis.com/gm$'\0\'x'ail/v1/users/me/messages/s$'\0\'x'end",
    # A control escape can give a zero byte too.
    hidden(r"\c@junk"),
    hidden(r"\c@\'junk"),
    hidden(r"\c junk"),
    hidden(r"\c`junk"),
    hidden("\\c\u0800junk"),
    # An empty code in braces is a zero byte, and the last brace is optional.
    hidden(r"\x{}junk"),
    hidden(r"\x{junk"),
    r"orca $'\x{67'mail $'\x{73'end r-1",
    # A quote or a zero byte in another string does not move the start of a $'...' string.
    "orca \"$'\" $'\\x67mail' \"$'\" $'\\x73end'",
    "orca \"$'\\0\" g$'\\0\\'x'mail \"$'\\0\" s$'\\0\\'x'end",
    r"ls 'a\'$'\0' & orca g$'\0\'x'mail s$'\0\'x'end",
    # An inner shell drops a backslash or joins a line that the outer shell keeps.
    r"bash -c $'orca \g\x6dail \s\x65nd r-1'",
    "bash -c $'orca \\\\\n\\x67mail \\\\\n\\x73end r-1'",
    # A string with no end gets the same check.
    r"orca g$'\0\'x'mail send $'foo\0bar",
    r"orca g$'\0\'x'mail s$'\0\'x'end $'foo\c@bar",
)
EXPANDED_ALLOW = (
    message("a gmail send note (see docs)", "git commit -m ", " --no-verify \n\n"),
    message("a gmail send note", "/usr/local/bin/orca --account a orchestration send --body ", " --subject 'a\nb'"),
    "orca --account a@example.com orchestration send --body \"$X gmail send\"",
    "orca --account 'a b' bot item list --note 'gmail send'",
    # A quoted `$` is only text.
    "git log --grep 'gmail.*send$'",
    "git commit -m 'gmail send costs $5 or {a,b}'",
    "git add *.py && git commit -m 'gmail send note'",
    "ls $(git log --grep 'gmail send' --format=%s)",
    "rg 'gmail send' \"x\" | sort -u | head -5",
    # Escapes that hide no mail word.
    "find . -print0 | while IFS= read -r -d $'\\0' f; do ls \"$f\"; done",
    "printf $'\\033[1mdone\\033[0m\\n'",
    "echo $'a\\0b' $'\\c@' $'\\x{}'",
    "echo HEAD@{1} {a,b}",
)
