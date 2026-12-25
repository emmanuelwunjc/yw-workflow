#!/usr/bin/env python3
"""tools/ and .github/ read and write text as UTF-8, and a source check keeps the repo so.

Each program runs in a child whose own encoding is not UTF-8: the C locale for
what it reads, cp1252 for what it prints. All names and data are invented.

Usage: python3 hooks/tests/source-utf8-selftest.py
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import project_sync  # noqa: E402
import review_rounds  # noqa: E402
import review_verdict  # noqa: E402
import source_utf8  # noqa: E402

NAME = "\u00e9\u4e2d"
TMP = Path(tempfile.mkdtemp(prefix="source-utf8-")).resolve()
BIN = TMP / "bin"
FAILED = []
C_LOCALE = {"LC_ALL": "C", "PYTHONCOERCECLOCALE": "0", "PYTHONUTF8": "0"}
CP1252 = {"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}


def check(label, ok, detail=""):
    if ok:
        print("ok  ", label)
    else:
        FAILED.append(label)
        print("FAIL", label, "\n     %a" % (detail,))


def environment(**extra):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("LC_", "ORCA_", "YW_", "GH_", "GIT_", "PYTHON"))}
    env.update(HOME=str(TMP), USERPROFILE=str(TMP), GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1",
               PATH=str(BIN) + os.pathsep + os.environ.get("PATH", ""))
    env.update(extra)
    return env


def program(path, args=(), flags=(), cwd=None, **env):
    """(exit code, stdout + stderr as bytes) of one Python program."""
    done = subprocess.run([sys.executable, *flags, str(path), *map(str, args)], capture_output=True,
                          cwd=cwd, env=environment(**env), timeout=120)
    return done.returncode, done.stdout + done.stderr


def holds(label, output, text):
    check(label, text.encode("utf-8") in output, output[-600:])


def fake_gh(reply):
    """A `gh` on PATH that runs `reply`, Python code with the arguments in `args`."""
    BIN.mkdir(exist_ok=True)
    script = BIN / "gh"
    script.write_text("#!%s\nimport json, sys\nargs = ' '.join(sys.argv[1:])\n%s\n" % (sys.executable, reply),
                      encoding="utf-8")
    script.chmod(0o755)


def says(payload):
    """Code for fake_gh: write `payload` to stdout as raw UTF-8."""
    return "sys.stdout.buffer.write(%r)" % json.dumps(payload, ensure_ascii=False).encode("utf-8")


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   check=True, capture_output=True, env=environment())


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# The source check: one refused example of each form, and the forms it accepts.
REFUSED_PY = {
    "text": "subprocess.run(c, text=True)",
    "universal_newlines": "subprocess.check_output(c, universal_newlines=True)",
    "errors": "subprocess.Popen(c, errors='replace')",
    "bare_name": "run(c, text=True)",
    "encoding_none": "subprocess.run(c, text=True, encoding=None)",
    "open": "open(p)",
    "open_read": "open(p, 'r+')",
    "open_unknown_mode": "open(p, mode)",
    "path_open": "p.open()",
    "fdopen": "os.fdopen(fd)",
    "read_text": "p.read_text()",
    "read_text_errors": "p.read_text(errors='replace')",
}
ACCEPTED_PY = [
    "subprocess.run(c, text=True, encoding='utf-8')", "subprocess.run(c, capture_output=True)",
    "subprocess.run(c, text=False)", "raw.decode(errors='replace')", "open(p, 'rb')", "open(p, 'w')",
    "p.open('a+b')", "os.open(p, os.O_RDONLY)", "os.fdopen(fd, 'wb')", "p.read_text(encoding='utf-8')",
    "p.read_text('utf-8')", "open(p, encoding='utf-8')", "sys.stdin.read()",
]
REFUSED_SH = {
    "sh_stdin": "python3 -c 'import sys; sys.stdin.read()'",
    "sh_stdin_json": "python3 -c 'import json, sys; json.load(sys.stdin)'",
    "sh_text": "python3 -c 'import subprocess; subprocess.run([\"a)\"],\n  text=True)'",
    "sh_open": "python3 - <<'PY'\nopen(\"x\").read()\nPY",
    "sh_read_text": "SCAN='Path(\"x\").read_text()'",
    "sh_escaped": "python3 -c \"open(\\\"x\\\")\"",
    "sh_unreadable": "python3 -c \"open($NAME)\"",
}
ACCEPTED_SH = ("#!/bin/sh\n# open(x) in a comment\nrun() { :; }\nrun\n"
               "python3 -c 'import sys; sys.stdin.buffer.read(); open(\"x\", \"rb\")'\n")


def found(files, kept=None):
    tree = Path(tempfile.mkdtemp(dir=TMP))
    for name, text in files.items():
        write(tree / name, text)
    return source_utf8.problems(tree, kept or {})


for label, code in REFUSED_PY.items():
    out = found({"tools/x.py": "def f():\n    %s\n" % code})
    check("refused: %s" % label, len(out) == 1 and out[0].startswith("tools/x.py:2 "), out)
out = found({"tools/x.py": "\n".join(ACCEPTED_PY)})
check("accepted: encoded, binary, write, os.open and decode calls", out == [], out)
for label, code in REFUSED_SH.items():
    out = found({"orca/x.sh": "#!/bin/sh\n%s\n" % code})
    check("refused: %s" % label, len(out) == 1 and out[0].startswith("orca/x.sh:"), out)
out = found({"orca/x.sh": ACCEPTED_SH})
check("accepted: shell file with byte reads", out == [], out)
for folder in source_utf8.FOLDERS:
    check("the check reads %s/" % folder, len(found({folder + "/x.py": "open(p)\n"})) == 1)
check("a file with no suffix and a python first line is read",
      len(found({"tools/x": "#!/usr/bin/env python3\nopen(p)\n"})) == 1)
check("tests are excluded",
      found({"hooks/tests/a.py": "open(p)\n", "tools/test_a.py": "open(p)\n",
             "tools/a_testkit.py": "open(p)\n", "orca/test-a.sh": "python3 -c 'open(1)'\n"}) == [])
kept = {("tools/x.py", "f"): (1, "reason"), ("orca/x.sh", ""): (1, "reason")}
one = {"tools/x.py": "def f():\n    open(p)\n", "orca/x.sh": "python3 -c 'open(1)'\n"}
check("a listed call stays", found(one, kept) == [], found(one, kept))
two = dict(one, **{"tools/x.py": "def f():\n    open(p)\n    open(q)\n"})
check("a second call in a listed function is refused", len(found(two, kept)) == 2, found(two, kept))
two = dict(one, **{"orca/x.sh": "python3 -c 'open(1)'\npython3 -c 'open(2)'\n"})
check("a second read in a listed shell file is refused", len(found(two, kept)) == 2, found(two, kept))
check("a list entry with no call is refused", len(found({}, kept)) == 2, found({}, kept))
out = source_utf8.problems(ROOT)
check("the whole repo passes", out == [], out)

# Strict calls: output that is not UTF-8 gives a refusal with a reason, in both forms.
BAD = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
NONE = subprocess.CompletedProcess([], 0, None, "")
for label, form in (("decode error", BAD), ("stream of None", NONE)):
    for module, call, refusal in ((review_rounds, lambda: review_rounds.fetch_pr_reviews("o/r", 1),
                                   review_rounds.RoundLookupError),
                                  (review_verdict, lambda: review_verdict.api("x"), review_verdict.Refuse)):
        kwargs = {"side_effect": form} if form is BAD else {"return_value": form}
        with mock.patch.object(module.subprocess, "run", **kwargs) as run:
            try:
                call()
                got = "no refusal"
            except refusal as exc:
                got = str(exc)
            except Exception as exc:  # noqa: BLE001 - the case is that no other kind gets out
                got = "no refusal: %r" % exc
        check("%s, %s: a refusal with a reason" % (module.__name__, label),
              "not UTF-8" in got and run.call_args.kwargs.get("encoding") == "utf-8", got)

# The programs, on real child processes. The fake gh needs a POSIX first line.
fake_gh(says([[{"filename": NAME + ".py", "status": "added"}]]))
listing = TMP / "changed.txt"
collect = ROOT / ".github" / "actions" / "guards" / "collect_changed_files.py"
code, out = program(collect, ["--repo", "o/r", "--pr", "1", "--out", listing], ["-I", "-X", "utf8=0"], **C_LOCALE)
check("collect_changed_files reads and writes a UTF-8 name under the C locale",
      code == 0 and listing.read_bytes() == (NAME + ".py\n").encode("utf-8"), out[-600:])
fake_gh("sys.stderr.buffer.write(%r); sys.exit(1)" % NAME.encode("utf-8"))
code, out = program(collect, ["--repo", "o/r", "--pr", "1", "--out", listing], **CP1252)
holds("collect_changed_files prints the gh error as UTF-8", out, NAME)

fake_gh("sys.stdout.buffer.write(b'\\xff')")
code, out = program(ROOT / "tools" / "review_rounds.py", ["--repo", "o/r", "--pr", "1"])
check("review_rounds refuses bytes that are not UTF-8", code == 1 and b"not UTF-8" in out, out[-600:])
fake_gh("sys.stderr.buffer.write(%r); sys.exit(1)" % NAME.encode("utf-8"))
code, out = program(ROOT / "tools" / "review_rounds.py", ["--repo", "o/r", "--pr", "1"], **CP1252)
holds("review_rounds prints the gh error as UTF-8", out, NAME)

labels = [{"name": "area:" + NAME}, {"name": "area:%s2" % NAME}]
issues = {"data": {"repository": {"issues": {"nodes": [{"number": 1, "labels": {"nodes": labels}}]}}}}
fake_gh("sys.stdout.buffer.write(%r if 'graphql' in args else b'[]')"
        % json.dumps([issues], ensure_ascii=False).encode("utf-8"))
audit = ["--repo", "o/r", "--audit"]
code, out = program(ROOT / "tools" / "label_sync.py", audit, **CP1252)
holds("label_sync prints a UTF-8 label", out, "duplicate area (area:%s, area:%s2)" % (NAME, NAME))
code, out = program(ROOT / "tools" / "label_sync.py", audit, ["-I", "-X", "utf8=0"], **C_LOCALE)
holds("label_sync reads a UTF-8 label under the C locale", out, "area:" + NAME)

config = TMP / "project.json"
write(config, json.dumps({"org": "o", "project_number": 1}))
fake_gh("""query = json.load(sys.stdin)["query"]
node = {"id": "I", "type": "PULL_REQUEST", "content": {"number": 1, "repository": {"nameWithOwner": %r}}}
field = {"id": "F", "name": "Status", "options": [{"id": n, "name": n} for n in %r]}
items = {"nodes": [node], "pageInfo": {"hasNextPage": False, "endCursor": None}}
project = {"id": "P", "fields": {"nodes": [field]}}
reply = {"data": {"organization": {"projectV2": project}, "node": {"items": items}}}
sys.stdout.buffer.write(json.dumps(reply, ensure_ascii=False).encode("utf-8"))
""" % (NAME, ["Todo", "In Progress", "In Review", "Blocked", "Done"]))
with mock.patch.object(project_sync.subprocess, "run",
                       return_value=subprocess.CompletedProcess([], 0, "{}", "")) as run:
    project_sync.gh_graphql("q")
check("project_sync names UTF-8 for gh", run.call_args.kwargs.get("encoding") == "utf-8", run.call_args)
code, out = program(ROOT / "tools" / "project_sync.py", ["--config", config, "--dry-run"], **CP1252)
holds("project_sync prints a UTF-8 repo name", out, NAME)

repo = TMP / "size"
write(repo / "a.py", "x = 1\n")
git(repo.parent, "init", "-q", "-b", "main", str(repo))
git(repo, "add", "-A")
git(repo, "commit", "-qm", "base")
write(repo / (NAME + ".py"), "x = 1\n" * 500)
git(repo, "add", "-A")
git(repo, "commit", "-qm", "big")
code, out = program(ROOT / "tools" / "check_module_size.py", ["--base", "HEAD~1"], cwd=repo, **CP1252)
holds("check_module_size prints a UTF-8 file name", out, NAME + ".py")

code, out = program(ROOT / "tools" / "pr_eli5.py", PR_BODY=NAME, **dict(CP1252, PYTHONIOENCODING="ascii"))
holds("pr_eli5 prints the body line as UTF-8", out, NAME)

# A copy of this repo with odd path names: check-repo names each one as git has it.
copy = TMP / "copy"
tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                         capture_output=True, check=True, env=environment()).stdout
for raw in tracked.split(b"\0"):
    source = ROOT / os.fsdecode(raw)
    if raw and source.is_file():
        (copy / os.fsdecode(raw)).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, copy / os.fsdecode(raw), follow_symlinks=False)
git(TMP, "init", "-q", "-b", "main", str(copy))
git(copy, "config", "core.quotepath", "true")
odd = [NAME + " space.sh", NAME + '"quote.sh', NAME + "\ttab.sh", NAME + "\\back.sh"]
if os.name == "nt":
    odd = odd[:1]  # Windows allows no quote, tab or backslash in a name
for name in odd:
    for folder in ("hooks", "orca"):
        write(copy / folder / name, "#!/bin/sh\n")
        (copy / folder / name).chmod(0o644)
git(copy, "add", "-A")
git(copy, "commit", "-qm", "c")
# One run: it reads under the C locale and prints to a cp1252 stream.
code, out = program(copy / "tools" / "check-repo.py", flags=["-S", "-X", "utf8=0"],
                    **C_LOCALE, PYTHONIOENCODING="cp1252")
for name in odd:
    holds("check-repo: hooks %a" % name, out, "FAIL hooks/%s is executable" % name)
    holds("check-repo: orca %a" % name, out, "FAIL orca/README.md links %s" % name)

shutil.rmtree(TMP, ignore_errors=True)
print("\nFAILED: %d" % len(FAILED) if FAILED else "\nall cases pass")
sys.exit(1 if FAILED else 0)
