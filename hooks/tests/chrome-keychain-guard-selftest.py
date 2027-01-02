#!/usr/bin/env python3
"""Self-test of chrome-keychain-guard.py. It starts no browser.

Each fault string is assembled from parts, so the guard does not refuse this file.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "chrome-keychain-guard.py"
HL = "--head" + "less"
FLAG = "--use-mock-" + "keychain"
SWITCH = FLAG[2:]
IGN = "ignore" + "Default"
IGN_PY = "ignore_default" + "_args"
APP = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
BIN = f'"{APP}"'
failures = []


def check(name, ok, detail=""):
    if not ok:
        failures.append(f"{name}: {detail}".strip())


with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    env = dict(os.environ, HOME=tmp, USERPROFILE=tmp)

    def hook(tool, tool_input):
        event = {"tool_name": tool, "tool_input": tool_input, "cwd": tmp}
        done = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True,
                              text=True, env=env, cwd=tmp)
        out = done.stdout + done.stderr
        return done.returncode == 2 and "Blocked by chrome-keychain-guard" in out, out

    def expect(label, want, tool, tool_input):
        got, out = hook(tool, tool_input)
        check(f"{'deny' if want else 'pass'} {label}", got is want, out[-300:])

    def bash(want, command):
        expect(repr(command), want, "Bash", {"command": command})

    # Each form of a direct start: denied without the switch, passes with it.
    forms = [
        "google-chrome {a} --dump-dom about:blank",
        BIN + " {a}",
        "HOME=/x USERPROFILE=/x " + BIN + " {a}",
        "timeout 30 " + BIN + " {a}",
        f'CHROME={BIN}; "$CHROME" {{a}}',
        f'C={BIN}; "$C" {{a}}',
        '"$CHROME" {a}',
        '"${{CHROME_BIN}}" {a}',
        'open -a "Google Chrome" --args {a}',
        "xvfb-run -a chromium {a}",
        "chrome-headless-shell {a}",
        'bash -c "chromium {a}"',
        "x=$(chromium {a})",
        "true && chromium {a} | cat",
        "bash <<'EOF'\nchromium {a}\nEOF",
    ]
    for form in forms:
        bad = form.format(a=HL + "=new")
        bash(True, bad)
        bash(False, form.format(a=HL + "=new " + FLAG))
    bash(False, f'F="{FLAG}"; chromium {HL} $F')
    bash(False, "google-chrome https://example.org")

    # Words that only mention a start.
    for command in (f"grep -- '{HL}' . && echo google-chrome",
                    f'git commit -m "google-chrome {HL} is refused"',
                    f"git commit -m \"$(cat <<'EOF'\nchromium {HL}\nEOF\n)\"",
                    f"gh issue create --body-file - <<'EOF'\n{BIN} {HL}\nEOF",
                    f"chromium {HL}  # chrome-keychain: " + "allow a fake browser"):
        bash(False, command)

    # Script files that a command runs, and inline code.
    code = f'import subprocess\nsubprocess.run(["{APP}", "{HL}"])\n'
    (work / "sub").mkdir()
    (work / "bad.py").write_text(code)
    (work / "sub" / "bad.sh").write_text(f"#!/bin/sh\n{BIN} {HL}\n")
    (work / "good.py").write_text(code.replace(f'"{HL}"', f'"{HL}", "{FLAG}"'))
    for command in ("python3 bad.py", "python3 -u bad.py --x", "bash sub/bad.sh", "./sub/bad.sh",
                    "cd sub && ./bad.sh", "sh sub/bad.sh", "source sub/bad.sh", f"python3 - <<'EOF'\n{code}EOF",
                    f"python3 -c '{code}'"):
        bash(True, command)
    for command in ("python3 good.py", "python3 missing.py", "python3 -m pytest", "cat bad.py"):
        bash(False, command)

    def write(want, name, content):
        expect(f"write {name} {content[:60]!r}", want, "Write",
               {"file_path": str(work / name), "content": content})

    write(True, "a.py", code)
    write(False, "a.md", code)
    write(True, "Makefile", f"t:\n\tchromium {HL} x.html\n")
    write(True, "ci.yml", f"    - run: google-chrome {HL} x.html\n")
    write(True, "run", f"#!/bin/sh\nchromium {HL}\n")
    write(False, "notes", f"chromium {HL}\n")
    write(True, "package.json", json.dumps({"scripts": {"t": f"chromium {HL} x"}}))
    write(True, "apart.py", f'CANDIDATES = ["{APP}"]\nflags = ["{HL}"]\nrun([exe, *flags])\n')
    write(True, "helper.py", f'run([chrome(), "{HL}"])\n')
    write(True, "env.js", f"spawn(process.env.CHROME_PATH, ['{HL}=new'])\n")
    write(False, "comment.py", f'# "{APP}" {HL}\n')
    write(False, "office.py", f'run(["soffice", "{HL}"])\n')

    # The program name alone, in each position of a file.
    for name, text in (("t.sh", 'HOME="$tmp" USERPROFILE="$tmp" chromium {a} x'), ("t.sh", "timeout 30 chromium {a}"),
                       ("t.sh", "exec chromium {a}"), ("t.sh", "xvfb-run chromium {a}"),
                       ("t.sh", "if x; then chromium {a}; fi"), ("t.sh", "/usr/bin/chromium {a}"),
                       ("s.py", 'os.system("chromium {a} x")'), ("s.js", "execSync('chromium {a} x')"),
                       ("s.py", 'run(["/usr/bin/chromium", "{a}"])'), ("Makefile", "t:\n\t@chromium {a} x"),
                       ("package.json", '{{"scripts": {{"t": "cross-env A=1 chromium {a} x"}}}}'),
                       ("ci.yml", "    run: xvfb-run chromium {a} x"),
                       ("t.sh", "chromium {a}  # no " + FLAG + " here")):
        write(True, name, text.format(a=HL) + "\n")
    write(False, "t.sh", f"pytest --browser chromium {HL}\n")
    write(False, "t.sh", f"npx playwright install chromium  # then {HL}\n")
    write(False, "cli.py", f'@click.option("{HL}/--headed")\ndef run(browser="chrome"): pass\n')

    # The name with no flag next to it: an address or a line break comes first.
    for name, text in (("t.sh", "chromium about:blank {a}"), ("t.sh", 'chromium "file:///x.html" {a}'),
                       ("t.sh", "chromium \\\n  {a}"), ("t.sh", "HOME=$(mktemp -d) USERPROFILE=/x chromium \\\n  {a}"),
                       ("package.json", '{{"scripts": {{"t": "chromium http://x {a}"}}}}'),
                       ("ci.yml", "    run: chromium https://x {a}"),
                       ("s.py", 'os.system("chromium about:blank {a}")'),
                       ("s.py", 'os.system(f"chromium {{url}} {a}")'),
                       ("s.py", 'n = total // 2; run(["{app}", "{a}"])')):
        write(True, name, text.format(a=HL, app=APP) + "\n")
    write(True, "s.js", f"go('{APP}', '{HL}') // not {FLAG}\n")

    # An option with a value does not hide the script.
    for command in ("bash -euo pipefail sub/bad.sh", "bash -o errexit sub/bad.sh", "python3 -W ignore bad.py",
                    "python3 -X dev bad.py", "node -r dotenv/config bad.py", "uv run bad.py",
                    "uv run python bad.py", "poetry run python3 bad.py", f"echo x | xargs chromium {HL}"):
        bash(True, command)

    # Launch libraries add the switch by themselves.
    write(False, "pw.js", f"const {{chromium}} = require('playwright')\nawait chromium.launch({{ args: ['{HL}=new'] }})\n")
    write(False, "pw.py", f'from playwright.sync_api import sync_playwright\np.chromium.launch(args=["{HL}=new"])\n')
    write(False, "cl.js", f"const chromeLauncher = require('chrome-launcher')\nchromeLauncher.launch({{chromeFlags: ['{HL}']}})\n")
    write(False, "sel.py", f'options = webdriver.ChromeOptions()\noptions.add_argument("{HL}=new")\ndriver = webdriver.Chrome(options=options)\n')
    write(True, "own.py", f'def launch(f): run(["{APP}", f])\nlaunch("{HL}")\n')
    write(True, "re.js", f"// playwright\nrelaunch('google-chrome', '{HL}')\n")

    # Library opt-outs.
    yes, py_yes = IGN + "Args", IGN_PY
    for bad in (f"launch({{{yes}: true}})",
                f"launch({py_yes}=True)",
                f"launch({{{IGN}Flags: true}})",
                f"launch({{{yes}: ['{FLAG}']}})",
                f'launch({py_yes}=["{FLAG}"])',
                f"o = {{excludeSwitches: ['{SWITCH}']}}",
                f'o.add_experimental_option("excludeSwitches", ["{SWITCH}"])',
                f"launch({{{yes}: [\n  '--mute-audio',\n  '{FLAG}',\n]}})"):
        write(True, "opt.js", bad + "\n")
    for good in (f"launch({{{yes}: ['--enable-automation']}})",
                 f'launch({py_yes}=["--enable-automation"])',
                 "o = {excludeSwitches: ['enable-automation']}",
                 f"launch({{{yes}: true, args: ['{FLAG}']}})"):
        write(False, "opt.js", good + "\n")

    # The exemption needs a reason.
    marked = f'run(["chromium", "{HL}"])  # chrome-keychain: ' + "allow"
    write(False, "m.py", marked + " a fake browser\n")
    write(True, "m.py", marked + "\n")
    write(True, "m.py", marked.split("  #")[0] + "\n")

    # An edit is judged on the file as it is after the edit.
    target = work / "e.py"
    good = f'run(["chromium",\n     "{FLAG}",\n     "{HL}"])\n'
    target.write_text(good)
    drop = {"old_string": f'     "{FLAG}",\n', "new_string": ""}
    expect("edit removes the switch", True, "Edit", {"file_path": str(target), **drop})
    expect("multi-edit removes the switch", True, "MultiEdit", {"file_path": str(target), "edits": [drop]})
    expect("edit keeps the switch", False, "Edit",
           {"file_path": str(target), "old_string": f'"{HL}"', "new_string": f'"{HL}=new"'})
    target.write_text(f'run(["chromium",\n     "{FLAG}"])\n')
    expect("edit adds headless", False, "Edit",
           {"file_path": str(target), "old_string": '"chromium",', "new_string": f'"chromium", "{HL}",'})

    # Off switch, and input the hook cannot use.
    expect("other tool", False, "Read", {"file_path": str(work / "bad.py")})
    (work / ".handrail.toml").write_text("[rules]\nchrome_keychain = false\n")
    bash(False, f"chromium {HL}")
    (work / ".handrail.toml").unlink()

    # scan names file and line.
    def scan(*names):
        return subprocess.run([sys.executable, str(HOOK), "scan", *names], capture_output=True, text=True, cwd=tmp)

    done = scan("bad.py", "good.py", "gone.py")
    check("scan fault", done.returncode == 1 and "bad.py:2:" in done.stdout and "good.py" not in done.stdout, done.stdout + done.stderr)
    done = scan("good.py")
    check("scan clean", done.returncode == 0, done.stdout + done.stderr)

for line in failures:
    print("FAIL", line)
print(f"{len(failures)} failed")
sys.exit(1 if failures else 0)
