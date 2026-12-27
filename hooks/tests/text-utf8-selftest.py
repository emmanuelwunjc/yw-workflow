#!/usr/bin/env python3
"""Text from other programs, files and git is read and written as UTF-8.

Each probe runs in a child whose own encoding is not UTF-8: the C locale for
what it reads, cp1252 for what it prints. All names and data are invented.

Usage: python3 hooks/tests/text-utf8-selftest.py
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
HOOKS = ROOT / "hooks"
NAME = "\u00e9\u4e2d"
TMP = Path(tempfile.mkdtemp(prefix="text-utf8-")).resolve()
BIN = TMP / "bin"
FAILED = []

LOAD = """import importlib.util, json, os, sys
from pathlib import Path
ROOT = Path(sys.argv[1])
sys.path[:0] = [str(ROOT / "hooks"), str(ROOT / "agy")]
def load(rel):
    spec = importlib.util.spec_from_file_location(Path(rel).stem.replace("-", "_"), ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
"""


def check(label, got, want):
    if got == want:
        print("ok  ", label)
    else:
        FAILED.append(label)
        print("FAIL", label, "\n     got  %a\n     want %a" % (got, want))


def environment(**extra):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("LC_", "ORCA_", "YW_", "GH_", "GIT_", "SKIP_", "CLAUDE_", "PYTHON"))}
    env.update(HOME=str(TMP), USERPROFILE=str(TMP), GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1",
               PATH=str(BIN) + os.pathsep + os.environ.get("PATH", ""))
    env.update(extra)
    return env


def probe(code, *args):
    """What `code` prints as JSON, run by a Python that does not read UTF-8 by itself."""
    env = environment(LC_ALL="C", PYTHONCOERCECLOCALE="0", PYTHONUTF8="0")
    # -S: a site setup can change the encoding of open().
    done = subprocess.run([sys.executable, "-I", "-S", "-X", "utf8=0", "-c", LOAD + code, str(ROOT), *map(str, args)],
                          capture_output=True, env=env, timeout=60)
    if done.returncode:
        return "exit %d: %s" % (done.returncode, done.stderr.decode("utf-8", "replace")[-400:])
    return json.loads(done.stdout)


def printed(script, args=(), cwd=None, data=""):
    """stdout + stderr of one program whose standard streams are cp1252, as bytes."""
    env = environment(PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
    done = subprocess.run([sys.executable, str(ROOT / script), *args], input=data.encode("utf-8"),
                          capture_output=True, cwd=cwd, env=env, timeout=60)
    return done.stdout + done.stderr


def holds(label, output, text):
    check(label, text if text.encode("utf-8") in output else output[-400:], text)


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   check=True, capture_output=True, env=environment())


def commit(repo, files, message="c"):
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", message)


def new_repo(name):
    repo = TMP / name
    repo.mkdir()
    git(repo, "init", "-qb", "main")
    commit(repo, {"old.py": "1\n2\n3\n4\n", "kept.py": "a\nb\nc\nd\n"}, "base")
    return repo


def fake(name, text):
    """A program on PATH that prints `text` as UTF-8 bytes."""
    BIN.mkdir(exist_ok=True)
    (TMP / (name + ".out")).write_bytes(text.encode("utf-8"))
    path = BIN / name
    path.write_text("#!/bin/sh\ncat '%s'\n" % (TMP / (name + ".out")).as_posix(), encoding="utf-8")
    path.chmod(0o755)


def reads_from_programs():
    repo = new_repo("reads")
    git(repo, "switch", "-qc", "fix/" + NAME)
    check("hooks: a git call reads a branch name", probe(
        "print(json.dumps(load('hooks/branch-name-guard.py')._current_branch(sys.argv[2])))", repo), "fix/" + NAME)
    if os.name != "nt":  # the fake programs are shell files
        fake("orca", json.dumps({"result": {"name": NAME}}, ensure_ascii=False))
        check("agy: an orca call reads a name", probe(
            "print(json.dumps(load('agy/sync_scopes.py')._run_orca_json(['x'], 'YW_UNSET')[0]))"),
            {"result": {"name": NAME}})
    guard = TMP / "guard.py"
    guard.write_text("import json, sys\nsys.stdout.buffer.write(json.dumps({'systemMessage': '\\u00e9\\u4e2d'},"
                     " ensure_ascii=False).encode('utf-8'))\n", encoding="utf-8")
    check("agy: the adapter reads the message of a guard", probe(
        "h = load('agy/hook.py'); print(json.dumps(h.run_guard(Path(sys.argv[2]), {'cwd': ''})[1]))", guard), NAME)


def decisions():
    """What the adapter reads from a program that can be from outside this plugin."""
    say = TMP / "say.py"
    say.write_text("import sys\nsys.stdout.buffer.write(open(sys.argv[0] + '.out', 'rb').read())\n", encoding="utf-8")
    reason = "\u65e5"
    for encoding, computer in (("utf-8", "cp932"), ("utf-8", "cp936"), ("cp932", "cp932"), ("cp936", "cp936")):
        load_as = "import locale; locale.getpreferredencoding = lambda *a: '%s'; h = load('agy/hook.py')\n" % computer
        label = "%s on a %s computer" % (encoding, computer)

        def answer(data):
            raw = json.dumps(data, ensure_ascii=False).encode(encoding)
            (TMP / "say.py.out").write_bytes(raw)
            (TMP / "answer.out").write_bytes(raw)

        def repo_command(strict):
            return probe(load_as + "print(json.dumps(h._run_repo_command('cat ' + sys.argv[2], Path(sys.argv[3]), "
                         "{}, %r)))" % strict, TMP / "answer.out", TMP)

        answer({"decision": "block", "reason": reason})
        if os.name != "nt":  # a repo command is a shell line
            check("agy: a repo Stop refusal, " + label, repo_command(False), [reason, None])
        check("agy: a stop script refusal, " + label, probe(
            load_as + "print(json.dumps(h._run_stop_script(Path(sys.argv[2]), [], {}, '')[0]))", say), reason)
        answer({"hookSpecificOutput": {"permissionDecision": "allow"}, "systemMessage": reason})
        if os.name != "nt":
            check("agy: a repo permission before a tool call, " + label, repo_command(True), [None, reason])
        check("agy: a guard script permission, " + label, probe(
            load_as + "print(json.dumps(h.run_guard(Path(sys.argv[2]), {'cwd': ''})))", say), [None, reason])
    env = TMP / "env.py"
    env.write_text("import json, os\nvalue = os.environ.get('PYTHONUTF8')\n"
                   "print(json.dumps({'decision': 'block', 'reason': value, 'systemMessage': value}))\n",
                   encoding="utf-8")
    check("agy: a stop script and a guard script keep the encoding setting of the computer", probe(
        "h = load('agy/hook.py'); p = Path(sys.argv[2])\n"
        "print(json.dumps([h._run_stop_script(p, [], {}, '')[0], h.run_guard(p, {'cwd': ''})[1]]))", env), ["0", "0"])


def signed_commits():
    key = TMP / "key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "t", "-f", str(key)],
                   check=True, capture_output=True)
    (TMP / "signers").write_text("t@example.invalid " + (TMP / "key.pub").read_text(encoding="utf-8"),
                                 encoding="utf-8")
    repo = TMP / "signed"
    repo.mkdir()
    git(repo, "init", "-qb", "main")
    for name, value in (("gpg.format", "ssh"), ("user.signingkey", str(key)), ("log.showSignature", "true"),
                        ("gpg.ssh.allowedSignersFile", str(TMP / "signers"))):
        git(repo, "config", name, value)
    git(repo, "commit", "-qS", "--allow-empty", "-m", "signed")
    check("branch_warning: a signed commit with no file", probe(
        "os.chdir(sys.argv[2]); m = load('hooks/handoff-freshness.py'); m.MIN_COMMITS = 1\n"
        "print(json.dumps([k for k, _ in m.branch_warning()]))", repo), [])
    (repo / "docs").mkdir()
    (repo / "docs" / "HANDOFF.md").write_text("x\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qS", "-m", "signed handoff")
    check("touched_since: a signed commit that has the handoff", probe(
        "os.chdir(sys.argv[2]); print(json.dumps(load('hooks/handoff_touch.py').touched_since('8.hours')))",
        repo), True)


def push_names():
    """A branch name in another encoding. The refs are written as bytes: some file systems refuse the file name."""
    for label, branch, on_remote in (("a push of a branch that the remote has", b"fix/caf\xe9", True),
                                     ("a message that names the branch", b"Bad_caf\xe9", False)):
        repo = new_repo("push" + str(int(on_remote)))
        git(repo, "remote", "add", "origin", "https://example.invalid/o/r.git")
        head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True,
                              env=environment()).stdout.strip()
        refs = [b"refs/heads/" + branch] + ([b"refs/remotes/origin/" + branch] if on_remote else [])
        (repo / ".git" / "packed-refs").write_bytes(b"".join(head + b" " + ref + b"\n" for ref in refs))
        (repo / ".git" / "HEAD").write_bytes(b"ref: refs/heads/" + branch + b"\n")
        call = {"tool_name": "Bash", "cwd": str(repo), "tool_input": {"command": "git push"}}
        env = environment(PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
        done = subprocess.run([sys.executable, str(HOOKS / "branch-name-guard.py")], input=json.dumps(call).encode(),
                              capture_output=True, cwd=repo, env=env, timeout=60)
        got = (done.returncode, b"Bad_caf\\udce9" in done.stderr)
        check("git push: " + label, got, (0, False) if on_remote else (2, True))


def reads_from_files():
    state = TMP / "state.json"
    state.write_text(json.dumps({"noticed": 5, "note": NAME}, ensure_ascii=False), encoding="utf-8")
    check("hooks: a state file", probe(
        "print(json.dumps(load('hooks/context_handoff_session.py').read_state(Path(sys.argv[2]))['noticed']))",
        state), 5)
    config = TMP / "config"
    clone = TMP / "clone"
    root = config / "plugins" / "cache" / "market" / "plugin" / "1.0.0"
    for folder, version in ((root, "1.0.0"), (clone, "2.0.0")):
        (folder / ".claude-plugin").mkdir(parents=True)
        (folder / ".claude-plugin" / "plugin.json").write_text(
            json.dumps({"name": "plugin", "version": version, "description": NAME}, ensure_ascii=False),
            encoding="utf-8")
    (config / "plugins" / "known_marketplaces.json").write_text(
        json.dumps({"market": {"installLocation": str(clone), "note": NAME}}, ensure_ascii=False), encoding="utf-8")
    (root / "hooks").mkdir()
    shutil.copy(HOOKS / "plugin-lag.py", root / "hooks")
    check("hooks: the plugin manifests", probe(
        "import contextlib, io\nos.environ['CLAUDE_CONFIG_DIR'] = sys.argv[2]\n"
        "spec = importlib.util.spec_from_file_location('lag', sys.argv[3])\n"
        "lag = importlib.util.module_from_spec(spec); spec.loader.exec_module(lag)\n"
        "lag.fetch_later = lambda clone: None; out = io.StringIO()\n"
        "with contextlib.redirect_stdout(out): lag.main()\n"
        "print(json.dumps('2.0.0' in out.getvalue()))", config, root / "hooks" / "plugin-lag.py"), True)


def path_names():
    repo = new_repo("paths")
    git(repo, "config", "diff.renames", "copies")
    git(repo, "switch", "-qc", "fix/names")
    odd = [NAME + ".py", 'a"b.py', "a\\b.py", "a\tb.py", "a b.py"]
    if os.name == "nt":
        odd = [NAME + ".py", "a b.py"]
    commit(repo, {name: "x\n" for name in odd})
    git(repo, "mv", "old.py", NAME + "-moved.py")
    commit(repo, {"kept.py": "a\nb\nc\nd\ne\n", NAME + "-copy.py": "a\nb\nc\nd\n"})
    parts = probe("r, p = load('hooks/loop1-plan-guard.py')._diff_parts(sys.argv[2], 'main')\n"
                  "print(json.dumps([sorted(r), sorted(p)]))", repo)
    want = [[[name], 1] for name in odd] + [[["kept.py"], 1], [["old.py", NAME + "-moved.py"], 0],
                                            [[NAME + "-copy.py"], 4]]
    check("_diff_parts: each name, a rename and a copy", parts, [sorted(want), [["kept.py", NAME + "-copy.py"]]])

    warn = ("os.chdir(sys.argv[2]); m = load('hooks/handoff-freshness.py'); m.MIN_COMMITS = 1\n"
            "print(json.dumps([k for k, _ in m.branch_warning()]))")
    docs = new_repo("docs-only")
    git(docs, "switch", "-qc", "fix/docs")
    commit(docs, {NAME + ".md": "x\n", "a b.md": "x\n"})
    check("branch_warning: a branch with documents only", probe(warn, docs), [])
    git(docs, "switch", "-qc", "docs/handoff-x", "main")
    old = environment(GIT_COMMITTER_DATE="2001-01-01T00:00:00")
    subprocess.run(["git", "-C", str(docs), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "commit", "--amend", "-qm", "base"], check=True, capture_output=True, env=old)
    commit(docs, {NAME + ".md": "x\n", "a b.md": "x\n"})
    check("branch_warning: a commit with documents only", probe(warn, docs), [])
    commit(docs, {"docs/HANDOFF.md": "x\n", NAME + ".py": "x\n"})
    check("touched_since: a commit that has the handoff", probe(
        "os.chdir(sys.argv[2]); print(json.dumps(load('hooks/handoff_touch.py').touched_since('8.hours')))",
        docs), True)


def output():
    fake("gh", "")
    repo = new_repo("output")
    git(repo, "switch", "-qc", "fix/" + NAME)
    commit(repo, {"n.py": "x\n"}, "work")
    git(repo, "switch", "-q", "main")
    git(repo, "remote", "add", "origin", "https://github.com/o/r.git")
    if os.name == "nt":  # the fake gh is a shell file, and the real gh must not run
        print("skip unpushed-branches.py prints a branch name: no fake gh on Windows")
    else:
        holds("unpushed-branches.py prints a branch name",
              printed("hooks/unpushed-branches.py", cwd=repo, data="{}"), "fix/" + NAME)
    call = {"tool_name": "Bash", "cwd": str(repo), "tool_input": {"command": "git checkout -b Bad_" + NAME}}
    holds("branch-name-guard.py refusal",
          printed("hooks/branch-name-guard.py", cwd=repo, data=json.dumps(call)), "Bad_" + NAME)
    if os.name == "nt":  # the fake gh is a shell file
        return
    url = "https://example.invalid/" + NAME
    fake("gh", json.dumps({"labels": [], "state": "open", "body": "PASS", "id": 1, "html_url": url}, ensure_ascii=False))
    comments = json.dumps([[{"body": "BLOCK 1", "id": 1, "html_url": url}]], ensure_ascii=False)
    (TMP / "comments.out").write_bytes(comments.encode("utf-8"))
    (BIN / "gh").write_text("#!/bin/sh\ncase \"$*\" in *comments*) cat '%s';; *) cat '%s';; esac\n"
                            % ((TMP / "comments.out").as_posix(), (TMP / "gh.out").as_posix()), encoding="utf-8")
    holds("loop1_verdict.py prints a comment address",
          printed("tools/loop1_verdict.py", ["1", "-R", "o/r"]), url)
    holds("start_worker.py prints the answer of the verdict tool",
          printed("skills/space-cleanup/start_worker.py",
                  ["--ticket", "1", "--repo", "o/r", "--remote", "true", "--on", "other", "--local", "true"]), url)


try:
    reads_from_programs()
    decisions()
    reads_from_files()
    signed_commits()
    push_names()
    path_names()
    output()
finally:
    shutil.rmtree(TMP, ignore_errors=True)
print("%d failed" % len(FAILED))
sys.exit(1 if FAILED else 0)
