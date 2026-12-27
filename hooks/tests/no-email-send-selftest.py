#!/usr/bin/env python3
"""Self-test for hooks/no-email-send.py."""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "no-email-send.py"
PYCACHE = sys.pycache_prefix = tempfile.mkdtemp()  # set before the imports, so hooks/ gets no __pycache__
atexit.register(shutil.rmtree, PYCACHE, True)  # a fork ends with os._exit, so only the test process does this
sys.path.insert(0, str(HOOK.parent))
from bot_delegation_rules import tokenize_shell  # noqa: E402
from fork_run import forker  # noqa: E402
from inprocess_hook_testkit import load  # noqa: E402
from no_email_send_cases import CURL, EXPANDED_ALLOW, EXPANDED_DENY, URL  # noqa: E402

FORK = forker(PYCACHE) if hasattr(os, "fork") else None  # Windows has no fork
WORKERS = min(8, os.cpu_count() or 1)
NOTE = "it's a note on gmail send"


def run_hook(payload, home, cwd, hook=HOOK, start=subprocess.run):
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), PYTHONPYCACHEPREFIX=PYCACHE)
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    done = start([sys.executable, str(hook)], input=raw, capture_output=True, text=True, cwd=str(cwd), env=env)
    done.check_returncode()  # a fork takes no `check=True`
    return json.loads(done.stdout) if done.stdout.strip() else None


def is_denied(out):
    return ((out or {}).get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"


def bash(command):
    return {"tool_name": "Bash", "tool_input": {"command": command}}


def wrong_answers(cases, home, cwd):
    """Run each (payload, must_deny) case. Return a line per wrong answer.

    The first case is a real start, and each later one is a fork. The pool is only for
    a system with no fork, because a fork beside a thread can hang."""
    def wrong(case, start=subprocess.run):
        payload, must_deny = case
        out = run_hook(payload, home, cwd, start=start)
        return not is_denied(out) if must_deny else out is not None
    if FORK:
        bad = [wrong(case, FORK if number else subprocess.run) for number, case in enumerate(cases)]
    else:
        with ThreadPoolExecutor(WORKERS) as pool:
            bad = list(pool.map(wrong, cases))
    return [f"must_deny={case[1]}: {case[0]!r}" for case, is_bad in zip(cases, bad) if is_bad]


def nest(command, levels):
    return "ls $(" * levels + command + ")" * levels


def orca_send_forms(path):
    """Return each way to write one mail send path that the guard must deny."""
    first, last, draft = " ".join(path[:-1]), path[-1], "gmail:draft:r-1"
    return [
        f"orca {first} {last} {draft}",
        f"/usr/local/bin/orca {first} {last} {draft}",
        f'"${{ORCA_CLI_COMMAND:-orca}}" {first} {last} {draft}',
        f"orca --environment local {first} {last} {draft}",
        f"orca --pairing-code abc {first} --account a@example.com {last} {draft}",
        f"orca {first} --json {last} {draft}",
        f"orca --unknown {first} {last} {draft}",
        f"orca $FLAGS {first} {last} {draft}",
        f"orca {first} \\\n{last} {draft}",
        f"ls # it's\norca {first} {last} {draft} # it's",
    ]


MUST_DENY = (
    # Chains and nested commands.
    CURL,
    "orca gmail send gmail:draft:r-1",
    "orca google gmail send --to a@example.com --subject hi --body test",
    f"ls & {CURL}",
    f"ls $({CURL})",
    f"ls `{CURL}`",
    f"ls <({CURL})",
    f'git commit -m "$({CURL})"',
    f'git commit -m "`{CURL}`"',
    "git send''-email --smtp-server gmail x.patch",
    # The reader cannot split an unclosed quote, so nothing is exempt.
    f"ls & curl {URL} -d 'abc",
    f"git log 'abc & curl {URL}",
    "orca orchestration send --body 'abc & orca gmail send gmail:draft:r-1",
    # A comment, a line join or an ANSI-C quote hides no command.
    f"ls # note\ncurl {URL}",
    f"ls a#b & curl {URL}",
    f"ls # it's\nls & {CURL} # it's",
    f"ls # a \\\nls & {CURL}",
    f"ls $'\\'' & {CURL} # '",
    # A value flag with no value, or a word the shell expands, ends the exemption.
    "orca gmail --account > send",
    "orca gmail {send,read} gmail:draft:r-1",
    # Heredocs that run, or that the guard cannot prove to be a message.
    f"cat <<'EOF' | bash\nls & {CURL}\nEOF",
    f"bash -c \"$(cat <<'EOF'\nls & {CURL}\nEOF\n)\"",
    f"bash <<'EOF'\nls & {CURL}\nEOF",
    f'git commit -m "$(cat <<EOF\nls $({CURL})\nEOF\n)"',
    f"git commit -F - <<'EOF'\n{CURL}",
    f"git commit -F - <<'EOF'\n{CURL}\n EOF",
    f"git commit -m \"$(cat <<'EOF'\nnote\nEOF)\"\n{CURL}\nEOF",
    f"git commit # <<'EOF'\n{CURL}\nEOF",
    f"git commit -m \"a <<'EOF'\n$({CURL})\nEOF\n\"",
    f"(bash; git commit) <<'EOF'\n{CURL}\nEOF",
    f"(grep . <<'EOF'\n{CURL}\nEOF\n) | bash",
    f"tee x <<END\ngit commit -F - <<'EOF'\nEND\n{CURL}\nEOF",
    # A command after a message heredoc, and the SMTP host in a message.
    f"git commit -m \"$(cat <<'EOF'\n{NOTE}\nEOF\n)\" & {CURL}",
    f"git commit -F - <<'EOF'\n{NOTE}\nEOF\nls & {CURL}",
    f"git commit -F - <<'EOF' & {CURL}\n{NOTE}\nEOF",
    "git commit -F - <<'EOF'\nuse smtp.gmail.com\nEOF",
    # At the fixed depth nothing is exempt.
    nest("grep 'gmail send' f", 7),
    # A heredoc inside an open substitution belongs to the inner command.
    f"git commit -m `bash <<'EOF'\n{CURL}\nEOF\n`",
    f"git commit -m \"`bash <<'EOF'\n{CURL}\nEOF\n`\"",
    f"git commit -m `sh -c \"$(cat <<'EOF'\n{CURL}\nEOF\n)\"`",
    f"git commit -m $(bash <<'EOF'\n{CURL}\nEOF\n)",
    # A shell joins a line inside double quotes too.
    'orca gmail "se\\\nnd" gmail:draft:r-1',
    'orca "gm\\\nail" send gmail:draft:r-1',
    'git "send-\\\nemail" --smtp-server gmail x.patch',
    f'{CURL[:-2]}"\\\nnd"',
    f'ls & curl "{URL[:-2]}\\\nnd"',
    # A paren that closes nothing does not end a substitution.
    f'ls "$(case x in x) {CURL} ;; esac)"',
    f'ls "$(ca\\\nse x in x) {CURL} ;; esac)"',
    f'ls "$(# )\nls & {CURL}\n)"',
    f'ls "$(ls "$(ls ")") ls "; {CURL})"',
    f'ls "$(ls ${{x/)/}}; {CURL})"',
    # Nested backticks are escaped inside the outer pair.
    f'ls "`ls \\`{CURL}\\``"',
    f"ls `ls \\`{CURL}\\``",
    f'ls "`ls \\`ls \\\\\\`{CURL}\\\\\\`\\``"',
    # A substitution can hold a part of the send command.
    "orca gmail $(echo send) gmail:draft:r-1",
    f'ls & curl "{URL[:-4]}$(echo send)"',
    # A heredoc body does not open a quote, and a message cannot go to a pipe.
    f"ls <<'A'\n'\nA\nls & {CURL} # '",
    f"git tag -l --format \"$(cat <<'EOF'\n{CURL}\nEOF\n)\" | bash",
    f"git stripspace commit <<'EOF'\n{CURL}\nEOF",
    f"orca gmail <<'EOF'\n{CURL}\nEOF",
    f"git -c core.editor=bash commit -e -F - <<'EOF'\n{CURL}\nEOF",
    # A `#` inside a word starts no comment, and arithmetic has no comment.
    f"ls <(echo a)#`{CURL}`",
    f"ls >(cat)#`{CURL}`",
    f"ls \r#`{CURL}`",
    f"ls <(echo a)#'\nls '$({CURL}) # '",
    f"ls \r#'\nls '$({CURL}) # '",
    f"ls $(( ls #`{CURL}`\n))",
    f"ls & a[ & ls #`{CURL}`\n]=1",
    f"ls $(( '$({CURL})' ))",
    f"ls $[ '$({CURL})' ]",
    # Operators in an expansion, a quote or an escape split no command.
    "orca ${x:+&ls<} gmail send gmail:draft:r-1",
    f"ls & ${{x:+&ls<}} {CURL}",
    f"ls $(${{x:+&ls<}} {CURL})",
    f"ls & curl '&' ls {URL}",
    f'ls & curl "&" ls {URL}',
    f"ls & curl \\& ls {URL}",
    f"ls & curl '(' ls {URL}",
    f"ls & a=(ls {URL}) && curl $a",
    # A line join can split an opener, and `$$` opens no ANSI-C quote.
    f'ls "$\\\n(\nls & {CURL})"',
    'ls "$\\\n(\nls & orca gmail send gmail:draft:r-1)"',
    'ls "$\\\n(\nls & gws gmail +send --to user@example.com)"',
    f"ls $\\\n'\\'' & {CURL} # '",
    f"ls $$'\\' & {CURL} '\\'",
    f"ls & git $'send\\x2demail' --smtp-server gmail x.patch",
    "ls & orca gmail $'\\163end' gmail:draft:r-1",
    # zsh reads one redirect here.
    f"ls & curl >>| ls {URL}",
    f"ls & curl &>| ls {URL}",
    # Text that the reader cannot follow is one piece.
    "orca google gmail --account 'a;b' send --to a@example.com \"${x:-\"test\"}\"",
    "orca google gmail --account 'a|b' send --to a@example.com \"${x:-\"test\"}\"",
    "orca google gmail --account 'a\nb' send --to a@example.com \"${x:-\"test\"}\"",
    # A redirect is not simple, so no word around it gets an exemption.
    "ls & orca --account <&0>/dev/null ls gmail send gmail:draft:r-1",
    f"ls & curl -A <&0>/dev/null ls -X POST {URL}",
    f"ls $(curl -A <&0>/dev/null ls -X POST {URL})",
    f"ls & curl -A 2>&1>/dev/null ls {URL}",
    "git log --grep 'a & (b) gmail send' > /tmp/log",
    # Bash keeps the low byte of an ANSI-C code, and a zero byte ends the string.
    "ls & orca gmail $'send\\400x' gmail:draft:r-1",
    "orca gmail $'\\563end' gmail:draft:r-1",
    f"curl -X POST {URL[:-4]}$'\\563end'",
    f"curl -X POST {URL[:-4]}$'send\\400zz'",
    f"curl -X POST {URL[:-4]}$'\\x{{173}}end'",
    "ls <(ls) && git commit -m $'gmail\\nsend'",
    # An error in the reader keeps each view of the text.
    f"curl -X POST {URL[:-4]}$'\\x73end' # it's",
    "orca gmail $'\\x73end' gmail:draft:r-1 # it's",
    "orca gmail se$'\\156d' gmail:draft:r-1 \"${x:-\"test\"}\"",
    f"curl \"${{x:-\"test\"}}\" {URL[:-4]}se''nd",
    # A message heredoc is the full call: one git or orca command that opens no editor.
    f"git tag -l --format \"$(cat <<'EOF'\n{CURL}\nEOF\n)\" > /tmp/run.sh && bash /tmp/run.sh",
    f"export GIT_EDITOR=bash; git commit --allow-empty -e -F - <<'EOF'\n{CURL}\nEOF",
    f"EDITOR=bash git commit --edit -F - <<'EOF'\n{CURL}\nEOF",
    f"git commit -eF - <<'EOF'\n{CURL}\nEOF",
    f"git commit --edi -F - <<'EOF'\n{CURL}\nEOF",
    f"git commit -F - <<'EOF'\n{CURL}\nEOF\nbash .git/COMMIT_EDITMSG",
    f"git commit -m \"$(cat <<'EOF'\n{CURL}\nEOF\n)\" && bash .git/COMMIT_EDITMSG",
    f"git add x && git commit -F - <<'EOF'\n{NOTE}\nEOF",
    # An exempt program that runs its text, or a call that can change what a name runs.
    f"alias ls=curl\nls -X POST {URL}",
    f"git -c alias.x='!{CURL}' x",
    f"git config alias.x '!{CURL}' && git x",
    f"git rebase --exec '{CURL}' HEAD~1",
    f"git grep -O'{CURL}' x",
    f"git grep -nO'{CURL}' x",
    f"git push --ex='{CURL}' .",
    "ls & orca gmail se$\\\n''nd gmail:draft:r-1",
    f"orca terminal send --text '{CURL}' --enter",
)
MUST_ALLOW = (
    "ls",
    "ls 'abc",
    "git status",
    "grep -rn 'gmail.*send' .",
    "grep -rn 'gmail send' . 2>&1 | head",
    "git commit -m 'docs & gmail send note'",
    "git commit -m 'fix #1088: gmail send note'",
    nest("grep 'gmail send' f", 2),
    "orca gmail draft --to a@example.com --subject hi --body test",
    "orca gmail draft --reply-to gmail:msg:1 --body test",
    "orca gmail draft --forward gmail:msg:1 --to a@example.com",
    "orca --json gmail --account a@example.com draft --reply-to gmail:msg:1",
    "orca gmail search 'send reply'",
    "orca gmail read gmail:msg:1",
    "orca bot item list",
    "orca orchestration send --body 'mention gmail send'",
    f"git commit -m \"$(cat <<'EOF'\n{NOTE}\nEOF\n)\"",
    f"git commit -F - <<-'EOF'\n\t{NOTE}\n\tEOF",
    f"orca orchestration send --body-file - <<'EOF'\n{NOTE}\nEOF",
    f"git -C x commit -q -m \"$(cat <<'EOF'\n{NOTE}\n\n- `x` & $(y) | \"z\"\nEOF\n)\" --no-verify\n",
    f"orca orchestration send --to t --body \"$(cat <<'EOF'\n{NOTE}\nEOF\n)\" --json",
    "orca orchestration send --to t --body $'done\\nnext'",
    'git commit -m "docs \\"gmail\\" send for \\$5 and \\`y\\`"',
    "cd x && git add y && git commit -m 'gmail send note'",
    'grep -rn "gmail.*send$" "$HOME/f" "${X}" 2>/dev/null | sort | head -5',
    "gh pr view 1 | grep gmail; orca orchestration send --to t --body done",
    "git push -u origin feat/gmail-send",
    "python3 - <<'PY'\nprint(\"it's\", '$(')\nPY",
)

# Import the guard before the first case, so each fork inherits its standard modules and patterns.
path = list(sys.path)  # the guard adds its folder
guard = load("no_email_send", HOOK)
sys.path[:] = path

with tempfile.TemporaryDirectory() as tmp_str:
    tmp = Path(tmp_str)
    home, repo = tmp / "home", tmp / "repo"
    home.mkdir()
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)

    # Blocked MCP mail send tools and Bash Gmail send commands.
    known = [({"tool_name": tool_name, "tool_input": {}}, True) for tool_name in (
        "mcp__gmail__send_email",
        "mcp__claude_ai_Gmail__send_message",
        "mcp__mail__reply_message",
        "mcp__gmail__forward_message",
    )]
    known += [(bash(cmd), True) for cmd in (
        "gws gmail +send --to user@example.com",
        "gws gmail +reply --id 123",
        "curl -X POST https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
        "python3 -c 'import smtplib; smtplib.SMTP(\"smtp.gmail.com\", 587)'",
    )]

    # Allowed draft/read tools and read-only git/grep commands.
    known += [({"tool_name": tool_name, "tool_input": {}}, False) for tool_name in (
        "mcp__gmail__create_draft",
        "mcp__gmail__update_draft",
        "mcp__gmail__search_messages",
    )]
    known += [(bash(cmd), False) for cmd in (
        "git commit -m 'mention gmail send in commit note'",
        "grep -rn 'gmail.*send' .",
        "echo hello",
    )]

    # Malformed payload fails closed.
    known += [("{bad json", True)]
    known += [({"tool_name": "Bash", "tool_input": bad}, True) for bad in ("text", [1], 123, True, False, None)]
    known += [({"tool_name": "mcp__gmail__create_draft", "tool_input": bad}, True) for bad in ("x", None)]
    known += [({"tool_name": bad, "tool_input": {}}, True) for bad in (123, ["Bash"], None)]
    known += [({"tool_name": "Bash"}, False)]
    wrong = wrong_answers(known, home, repo)
    assert not wrong, "\n".join(wrong)

    # Shell reading. Collect every wrong answer, so one run shows them all.
    send_paths = getattr(guard, "ORCA_MAIL_SEND", ())
    failures = [] if send_paths else ["ORCA_MAIL_SEND is missing"]
    cases = [(bash(cmd), True) for path in send_paths for cmd in orca_send_forms(path)]
    cases += [(bash(cmd), True) for cmd in MUST_DENY + EXPANDED_DENY]
    cases += [(bash(cmd), False) for cmd in MUST_ALLOW + EXPANDED_ALLOW]
    failures += wrong_answers(cases, home, repo)

    # The strict reader reports an unclosed quote. The default answer does not change.
    try:
        tokens = tokenize_shell("ls 'abc", strict=True)
        failures.append(f"the strict reader accepted an unclosed quote: {tokens}")
    except ValueError:
        pass
    except TypeError as err:
        failures.append(str(err))
    assert tokenize_shell("ls 'abc") == ["ls", "'abc"]
    assert tokenize_shell("ls # note\ncurl x") == ["ls", "curl", "x"]

    # A missing reader module denies a Bash call and leaves the other tools alone.
    for missing in ("bot_delegation_rules.py", "shell_text.py"):
        lone = tmp / missing
        shutil.copytree(HOOK.parent, lone, ignore=shutil.ignore_patterns(missing, "tests", "__pycache__"))
        if not is_denied(run_hook(bash("ls"), home, repo, lone / HOOK.name)):
            failures.append(f"a missing {missing} must deny a Bash call")
        draft = {"tool_name": "mcp__gmail__create_draft", "tool_input": {}}
        assert run_hook(draft, home, repo, lone / HOOK.name) is None, missing
    assert not failures, f"{len(failures)} wrong answers\n" + "\n".join(failures)

    # User ~/.handrail.toml can disable no_email_send; repo cannot disable it.
    (repo / ".handrail.toml").write_text("[rules]\nno_email_send = false\n", encoding="utf-8")
    assert is_denied(run_hook({"tool_name": "mcp__gmail__send_email", "tool_input": {}}, home, repo))
    (repo / ".handrail.toml").unlink()

    (home / ".handrail.toml").write_text("[rules]\nno_email_send = false\n", encoding="utf-8")
    assert run_hook({"tool_name": "mcp__gmail__send_email", "tool_input": {}}, home, repo) is None

    # Repo ratchet turns it back on.
    (repo / ".handrail.toml").write_text("[rules]\nno_email_send = true\n", encoding="utf-8")
    assert is_denied(run_hook({"tool_name": "mcp__gmail__send_email", "tool_input": {}}, home, repo))

print("no-email-send self-test passed")
