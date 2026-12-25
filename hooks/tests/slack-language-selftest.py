#!/usr/bin/env python3
"""Self-test for slack-language.py. Run it after any edit to that hook.

It runs with no `orca` on PATH, because the hook reads the command text and
never runs `orca` itself. CJK test text is made with chr() so this file stays
English.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HOOK = str(Path(__file__).resolve().parent.parent / "slack-language.py")
BLOCK, ALLOW = 2, 0
HAN = chr(0x4F60) + chr(0x597D)  # two Han characters
KANA = chr(0x3053) + chr(0x3093)  # two hiragana characters
HANGUL = chr(0xC548) + chr(0xB155)  # two Hangul syllables
ON = "[rules]\nslack_language = true\n"


def path_without_orca():
    """PATH with every directory that holds an `orca` left out."""
    dirs = [d for d in os.environ.get("PATH", "").split(os.pathsep)
            if d and not Path(d, "orca").exists()]
    return os.pathsep.join(dirs)


def run(command, home, cwd):
    payload = json.dumps({"tool_name": "Bash", "cwd": cwd,
                          "tool_input": {"command": command}})
    env = dict(os.environ, HOME=home, USERPROFILE=home, PATH=path_without_orca())
    return subprocess.run([sys.executable, HOOK], input=payload, env=env,
                          cwd=cwd, capture_output=True, text=True, timeout=5)


def main():
    failures = 0

    def expect(name, want, command, home, cwd, needle=""):
        nonlocal failures
        got = run(command, home, cwd)
        if (got.returncode != want or needle not in got.stderr
                or "Traceback" in got.stderr):
            failures += 1
            print(f"FAIL want={want} got={got.returncode}  {name}  "
                  f"stderr={got.stderr.strip()!r}")

    with tempfile.TemporaryDirectory() as on_home, \
            tempfile.TemporaryDirectory() as off_home, \
            tempfile.TemporaryDirectory() as work:
        Path(on_home, ".handrail.toml").write_text(ON)
        Path(work, "cjk.md").write_text("hello " + HAN + "\n", encoding="utf-8")
        Path(work, "en.md").write_text("hello team\n", encoding="utf-8")
        Path(work, "flip.md").write_text(HAN + "\n", encoding="utf-8")
        Path(work, "huge_en.md").write_text("a" * 45000 + HAN + "\n",
                                            encoding="utf-8")
        Path(work, "huge_cjk.md").write_text("a" * 10000 + HAN + "a" * 35000,
                                             encoding="utf-8")
        sub = Path(work, "sub")
        sub.mkdir()
        Path(sub, "sub_cjk.md").write_text(HAN + "\n", encoding="utf-8")
        Path(sub, "flip.md").write_text("hello from sub\n", encoding="utf-8")

        cases = [
            # (name, expected exit, command, text the block message must hold)
            ("CJK argument", BLOCK,
             'orca slack post "#general" "' + HAN + '"', "cjk"),
            ("CJK in --text", BLOCK,
             "orca slack post '#general' --text '" + KANA + "'", "cjk"),
            ("Hangul argument", BLOCK,
             'orca slack post @demo-user "' + HANGUL + '"', "U+C548"),
            ("CJK text file", BLOCK,
             "orca slack post '#general' --text-file cjk.md", "cjk.md"),
            ("CJK text file, = form", BLOCK,
             "orca slack post '#general' --text-file=cjk.md", "cjk.md"),
            ("text file read from stdin", BLOCK,
             "orca slack post '#general' --text-file - <<'EOF'\nhi\nEOF",
             "stdin"),
            ("text file /dev/stdin", BLOCK,
             "orca slack post '#general' --text-file /dev/stdin", "stdin"),
            ("text file /dev/stdin, = form", BLOCK,
             "orca slack post '#general' --text-file=/dev/stdin", "stdin"),
            ("text file /dev/fd/0", BLOCK,
             "orca slack post '#general' --text-file /dev/fd/0", "stdin"),
            ("text file /dev/fd/0, = form", BLOCK,
             "orca slack post '#general' --text-file=/dev/fd/0", "stdin"),
            ("full path to orca", BLOCK,
             '/usr/local/bin/orca slack post "#g" "' + HAN + '"', "cjk"),
            ("post after another command", BLOCK,
             'cd . && orca slack post "#g" "' + HAN + '"', "cjk"),
            ("cd sub reads relative --text-file from sub", BLOCK,
             "cd sub && orca slack post '#g' --text-file sub_cjk.md",
             "sub_cjk.md"),
            ("cd sub ignores work's same-named CJK file", ALLOW,
             "cd sub && orca slack post '#g' --text-file flip.md", ""),
            ("subshell cd does not stick for later post", BLOCK,
             "(cd sub && echo ok) && orca slack post '#g' --text-file flip.md",
             "flip.md"),
            ("adjacent subshell )&&( restores cwd", BLOCK,
             "(cd sub)&&(orca slack post '#g' --text-file flip.md)",
             "flip.md"),
            ("adjacent subshell )|( restores cwd", BLOCK,
             "(cd sub)|(orca slack post '#g' --text-file flip.md)",
             "flip.md"),
            ("adjacent subshell );( restores cwd", BLOCK,
             "(cd sub);(orca slack post '#g' --text-file flip.md)",
             "flip.md"),
            ("pushd and popd track cwd", BLOCK,
             "pushd sub && popd && orca slack post '#g' --text-file flip.md",
             "flip.md"),
            ("dynamic cd skips relative --text-file", ALLOW,
             'cd "$DYNAMIC" && orca slack post \'#g\' --text-file flip.md', ""),
            ("/dev/zero does not hang and passes", ALLOW,
             "orca slack post '#g' --text-file /dev/zero", ""),
            ("huge file past 40k cap passes", ALLOW,
             "orca slack post '#g' --text-file huge_en.md", ""),
            ("huge file with CJK inside 40k cap blocks", BLOCK,
             "orca slack post '#g' --text-file huge_cjk.md", "huge_cjk.md"),
            ("non-shell quoted heredoc mention passes", ALLOW,
             "cat <<'EOF'\norca slack post '#g' " + HAN + "\nEOF", ""),
            ("non-shell unquoted heredoc mention passes", ALLOW,
             "cat <<EOF\norca slack post '#g' " + HAN + "\nEOF", ""),
            ("non-shell heredoc with tab strip passes", ALLOW,
             "cat <<-EOF\n\torca slack post '#g' " + HAN + "\n\tEOF", ""),
            ("post after non-shell heredoc still blocks", BLOCK,
             "cat <<'EOF'\nhi\nEOF\norca slack post '#g' '" + HAN + "'", "cjk"),
            ("shell heredoc running post still blocks", BLOCK,
             "sh <<'EOF'\norca slack post '#g' '" + HAN + "'\nEOF", "cjk"),
            ("double-quoted <<EOF in post arg still blocks", BLOCK,
             'orca slack post \'#g\' "hello <<EOF\n' + HAN + '\nEOF\n"', "cjk"),
            ("unquoted mention after echo passes", ALLOW,
             "echo orca slack post '#g' '" + HAN + "'", ""),
            ("shell comment mentioning post passes", ALLOW,
             "# orca slack post '#g' '" + HAN + "'\necho ok", ""),
            ("env assignment before post still blocks", BLOCK,
             "FOO=1 orca slack post '#g' '" + HAN + "'", "cjk"),
            ("PATH expansion env assignment before post blocks", BLOCK,
             "PATH=/usr/local/bin:$PATH orca slack post '#g' '" + HAN + "'",
             "cjk"),
            ("variable env assignment before post blocks", BLOCK,
             "FOO=$BAR orca slack post '#g' '" + HAN + "'", "cjk"),
            ("fd redirection before post blocks", BLOCK,
             "2>/dev/null orca slack post '#g' '" + HAN + "'", "cjk"),
            ("redirection inside post args blocks", BLOCK,
             "orca slack post >/dev/null '#g' '" + HAN + "'", "cjk"),
            ("input redirection before post blocks", BLOCK,
             "<input orca slack post '#g' '" + HAN + "'", "cjk"),
            ("dup fd redirection before post blocks", BLOCK,
             "2>&1 orca slack post '#g' '" + HAN + "'", "cjk"),
            ("subshell leading &>/dev/null blocks", BLOCK,
             "(&>/dev/null orca slack post '#g' '" + HAN + "')", "cjk"),
            ("redirection keeps && boundary separate", ALLOW,
             "orca slack post '#g' 'hi' >/dev/null && echo '" + HAN + "'", ""),
            ("redirection keeps | boundary separate", ALLOW,
             "orca slack post '#g' 'hi' >/dev/null | echo '" + HAN + "'", ""),
            ("redirection keeps ; boundary separate", ALLOW,
             "orca slack post '#g' 'hi' >/dev/null; echo '" + HAN + "'", ""),
            ("redirection keeps & boundary separate", ALLOW,
             "orca slack post '#g' 'hi' >/dev/null & echo '" + HAN + "'", ""),
            ("process substitution <( keeps enclosing subshell cwd", BLOCK,
             "(cd sub && cat <(echo hi) && orca slack post '#g' --text-file sub_cjk.md)",
             "sub_cjk.md"),
            ("process substitution 2>( keeps enclosing subshell cwd", BLOCK,
             "(cd sub && cmd 2>(cat) && orca slack post '#g' --text-file sub_cjk.md)",
             "sub_cjk.md"),
            ("cd inside <( does not leak to outer post", BLOCK,
             "cat <(true && cd sub) && orca slack post '#g' --text-file flip.md",
             "flip.md"),
            ("post inside <( process substitution blocks", BLOCK,
             "cat <(orca slack post '#g' '" + HAN + "')", "cjk"),
            ("env wrapper before post still blocks", BLOCK,
             "env FOO=1 orca slack post '#g' '" + HAN + "'", "cjk"),
            ("line continuation in post still blocks", BLOCK,
             "orca \\\n  slack post '#g' '" + HAN + "'", "cjk"),
            ("English passes", ALLOW,
             'orca slack post "#general" "hello team"', ""),
            ("English text file passes", ALLOW,
             "orca slack post '#general' --text-file en.md", ""),
            ("no orca command passes", ALLOW, 'echo "' + HAN + '"', ""),
            ("CJK in a later command passes", ALLOW,
             'orca slack post "#g" "hi"; echo "' + HAN + '"', ""),
            ("CJK on a later line passes", ALLOW,
             'orca slack post "#g" "hi"\necho "' + HAN + '"', ""),
            ("another orca slack verb passes", ALLOW,
             'orca slack find "' + HAN + '"', ""),
            ("missing text file passes (orca reports it)", ALLOW,
             "orca slack post '#g' --text-file nope.md", ""),
        ]
        for name, want, command, needle in cases:
            expect(name, want, command, on_home, work, needle)

        # A bad repo value must keep the user's switch and the default
        # ranges, and no config shape may crash the hook.
        bad_shapes = (
            "disallowed = 5",
            "disallowed = { cjk = [['1', '99999']] }",
            "disallowed = { cjk = [[1]] }",
            "disallowed = { cjk = 5 }",
            "disallowed = {}",
            "disallowed = { cjk = [] }",
            "disallowed = { cjk = [[0x9FFF, 0x4E00]] }",
            "disallowed = { cjk = [[-10, -1]] }",
            "disallowed = { cjk = [[0x110000, 0x200000]] }",
            "disallowed = { cjk = [[0x4E00, 0x110000]] }",
        )
        for n, shape in enumerate(bad_shapes):
            repo = Path(work, "repo-%d" % n)
            repo.mkdir()
            Path(repo, ".handrail.toml").write_text(
                "[slack_language]\n" + shape + "\n")
            expect("bad repo value %r keeps the rule on" % shape, BLOCK,
                   'orca slack post "#g" "' + HAN + '"', on_home, str(repo),
                   "cjk")
            expect("bad repo value %r passes English" % shape, ALLOW,
                   'orca slack post "#g" "hi"', on_home, str(repo))

        # A custom non-empty range still replaces the default.
        custom_repo = Path(work, "repo-custom")
        custom_repo.mkdir()
        Path(custom_repo, ".handrail.toml").write_text(
            "[slack_language]\ndisallowed = { latin_ext = [[0x0100, 0x017F]] }\n")
        expect("custom disallowed blocks matching script", BLOCK,
               'orca slack post "#g" "' + chr(0x0100) + '"', on_home,
               str(custom_repo), "latin_ext")
        expect("custom disallowed allows CJK", ALLOW,
               'orca slack post "#g" "' + HAN + '"', on_home, str(custom_repo))

        # A broken repo config must not switch off a user-enabled opt-in rule.
        for bname, fname, bad_cfg in (
            ("malformed toml", ".handrail.toml", "[rules\nnot toml\n"),
            ("malformed json", ".handrail.json", "{broken"),
            ("non-dict json root", ".handrail.json", "[]"),
            ("non-table rules", ".handrail.toml", "rules = 5\n"),
        ):
            brepo = Path(work, "broken-" + bname.replace(" ", "-"))
            brepo.mkdir()
            Path(brepo, fname).write_text(bad_cfg)
            expect("broken repo (%s) keeps user slack_language on" % bname,
                   BLOCK, 'orca slack post "#g" "' + HAN + '"', on_home,
                   str(brepo), "cjk")
            expect("broken repo (%s) passes English" % bname, ALLOW,
                   'orca slack post "#g" "hi"', on_home, str(brepo))
            expect("broken repo (%s) keeps rule off when user did not enable"
                   % bname, ALLOW, 'orca slack post "#g" "' + HAN + '"',
                   off_home, str(brepo))

        expect("rule off (the default) passes", ALLOW,
               'orca slack post "#general" "' + HAN + '"', off_home, work)
        expect("rule off passes stdin", ALLOW,
               "orca slack post '#g' --text-file -", off_home, work)

    for name, payload in (("non-Bash tool",
                           json.dumps({"tool_name": "Read", "tool_input": {}})),
                          ("empty stdin", ""),
                          ("malformed stdin", "{not json")):
        got = subprocess.run([sys.executable, HOOK], input=payload,
                             capture_output=True, text=True).returncode
        if got != ALLOW:
            failures += 1
            print(f"FAIL want={ALLOW} got={got}  {name}")

    print("slack-language: all checks pass" if not failures
          else f"slack-language: {failures} FAILED")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
