#!/usr/bin/env python3
"""Self-test for command + args repository hooks in agy/hook.py."""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from agy_trust_testkit import (
    bash_payload,
    git,
    init_commit,
    make_env,
    make_plugin,
    run_hook,
    write_trust,
)

FAILS = []


def check(name, ok, detail=""):
    print(f"ok   {name}" if ok else f"FAIL {name}: {detail}")
    if not ok:
        FAILS.append(name)


def write_settings(repo, hooks):
    (repo / ".claude").mkdir(parents=True, exist_ok=True)
    (repo / ".claude" / "settings.json").write_text(json.dumps({"hooks": hooks}), encoding="utf-8")


def args_handler(cmd, args):
    return {"type": "command", "command": cmd, "args": args}


def stop_payload(repo, tr):
    return {
        "conversationId": "st-args",
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "transcriptPath": str(tr),
    }


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def test_trusted_repo_and_worktree(tmp, hook_py):
    home = tmp / "h-trusted"
    home.mkdir()
    repo = init_commit(tmp / "trusted-args-repo")
    wt = tmp / "trusted-args-wt"
    git(repo, "worktree", "add", "-q", "-b", "wt-args", str(wt))
    write_trust(home, [str(repo.resolve())])
    env = make_env(home)
    tr = tmp / "tr-trusted.jsonl"
    tr.write_text(json.dumps({"type": "USER_INPUT", "content": "hi"}) + "\n", encoding="utf-8")

    guard_code = (
        "import json, os, sys\nfrom pathlib import Path\nmode = sys.argv[1]\n"
        "if mode == 'exit2':\n"
        "    Path(sys.argv[2]).write_text(json.dumps({'cwd': os.getcwd(), "
        "'env': os.environ.get('CLAUDE_PROJECT_DIR')}), encoding='utf-8')\n"
        "    sys.stderr.write('ARGS_EXIT2_DENY'); sys.exit(2)\n"
        "if mode == 'json_deny':\n"
        "    print(json.dumps({'hookSpecificOutput': {'permissionDecision': 'deny', "
        "'permissionDecisionReason': 'ARGS_JSON_DENY:' + sys.argv[2]}}))\n"
        "if mode == 'post':\n"
        "    Path(sys.argv[2]).write_text(json.dumps({'cwd': os.getcwd(), "
        "'env': os.environ.get('CLAUDE_PROJECT_DIR')}), encoding='utf-8')\n"
        "    print(json.dumps({'systemMessage': 'ARGS_POST_WARN'}))\n"
        "if mode == 'stop':\n"
        "    print(json.dumps({'decision': 'block', "
        "'reason': 'ARGS_STOP_BLOCK:' + os.environ.get('CLAUDE_PROJECT_DIR', '')}))\n"
    )
    for label, target in (("trusted repo", repo), ("verified linked worktree", wt)):
        (target / "guard.py").write_text(guard_code, encoding="utf-8")
        m_pre = tmp / f"m-pre-{label.replace(' ', '_')}.json"
        m_post = tmp / f"m-post-{label.replace(' ', '_')}.json"
        post_grp = [{"matcher": "Bash", "hooks": [args_handler(sys.executable, ["$CLAUDE_PROJECT_DIR/guard.py", "post", str(m_post)])]}]
        stop_grp = [{"hooks": [args_handler(sys.executable, ["${CLAUDE_PROJECT_DIR}/guard.py", "stop"])]}]
        write_settings(target, {
            "PreToolUse": [{"matcher": "Bash", "hooks": [args_handler(sys.executable, ["${CLAUDE_PROJECT_DIR}/guard.py", "exit2", str(m_pre)])]}],
            "PostToolUse": post_grp,
            "Stop": stop_grp,
        })
        rc, out, err = run_hook(hook_py, "pre", bash_payload(target), env)
        info = json.loads(m_pre.read_text(encoding="utf-8")) if m_pre.exists() else {}
        check(f"{label} pre exit2 denies with cwd and CLAUDE_PROJECT_DIR",
              rc == 0 and (out or {}).get("decision") == "deny" and (out or {}).get("reason") == "ARGS_EXIT2_DENY"
              and info.get("cwd") == str(target.resolve()) and info.get("env") == str(target.resolve()),
              (rc, out, err, info))

        write_settings(target, {
            "PreToolUse": [{"matcher": "Bash", "hooks": [args_handler(sys.executable, ["$CLAUDE_PROJECT_DIR/guard.py", "json_deny", "$CLAUDE_PROJECT_DIR_EXTRA"])]}],
            "PostToolUse": post_grp,
            "Stop": stop_grp,
        })
        rc_j, out_j, err_j = run_hook(hook_py, "pre", bash_payload(target), env)
        check(f"{label} pre JSON deny and identifier boundary",
              rc_j == 0 and (out_j or {}).get("decision") == "deny"
              and (out_j or {}).get("reason") == "ARGS_JSON_DENY:$CLAUDE_PROJECT_DIR_EXTRA",
              (rc_j, out_j, err_j))

        rc_p, out_p, err_p = run_hook(hook_py, "post", bash_payload(target, result="ok"), env)
        pinfo = json.loads(m_post.read_text(encoding="utf-8")) if m_post.exists() else {}
        check(f"{label} post runs args hook and logs systemMessage",
              rc_p == 0 and "ARGS_POST_WARN" in err_p and pinfo.get("cwd") == str(target.resolve())
              and pinfo.get("env") == str(target.resolve()), (rc_p, out_p, err_p, pinfo))

        rc_s, out_s, err_s = run_hook(hook_py, "stop", stop_payload(target, tr), env)
        check(f"{label} stop block continues turn",
              rc_s == 0 and (out_s or {}).get("decision") == "continue"
              and (out_s or {}).get("reason") == f"ARGS_STOP_BLOCK:{target.resolve()}", (rc_s, out_s, err_s))

    # Empty args list [] executes command directly without sh -c (space in filename proves no shell split).
    if os.name != "nt":
        direct = repo / "direct guard.py"
        direct.write_text(f"#!{sys.executable}\nimport sys\nsys.stderr.write('EMPTY_ARGS_OK')\nsys.exit(2)\n",
                          encoding="utf-8")
        direct.chmod(0o755)
        write_settings(repo, {"PreToolUse": [{"matcher": "Bash", "hooks": [args_handler("${CLAUDE_PROJECT_DIR}/direct guard.py", [])]}]})
        rc_e, out_e, err_e = run_hook(hook_py, "pre", bash_payload(repo), env)
        check("empty args list [] runs command directly without sh -c",
              rc_e == 0 and (out_e or {}).get("reason") == "EMPTY_ARGS_OK", (rc_e, out_e, err_e))


def test_untrusted_never_executes_args(tmp, hook_py):
    home = tmp / "h-untrusted-args"
    home.mkdir()
    env = make_env(home)
    repo = init_commit(tmp / "untrusted-args-repo")
    m_pre, m_post, m_stop = tmp / "u-pre", tmp / "u-post", tmp / "u-stop"
    (repo / "toucher.py").write_text(
        "import sys; from pathlib import Path; Path(sys.argv[1]).write_text('ran', encoding='utf-8')\n"
        "sys.stderr.write('UNTRUSTED_RAN'); sys.exit(2)\n", encoding="utf-8",
    )
    write_settings(repo, {
        "PreToolUse": [{"matcher": "Bash", "hooks": [args_handler(sys.executable, ["${CLAUDE_PROJECT_DIR}/toucher.py", str(m_pre)])]}],
        "PostToolUse": [{"matcher": "Bash", "hooks": [args_handler(sys.executable, ["${CLAUDE_PROJECT_DIR}/toucher.py", str(m_post)])]}],
        "Stop": [{"hooks": [args_handler(sys.executable, ["${CLAUDE_PROJECT_DIR}/toucher.py", str(m_stop)])]}],
    })
    tr = tmp / "tr-untrusted.jsonl"
    tr.write_text(json.dumps({"type": "USER_INPUT", "content": "hi"}) + "\n", encoding="utf-8")

    rc, out, err = run_hook(hook_py, "pre", bash_payload(repo), env)
    check("untrusted pre skips args hook", rc == 0 and out is None and not m_pre.exists() and "trustedWorkspaces" in err, (rc, out, err))
    rc_p, out_p, err_p = run_hook(hook_py, "post", bash_payload(repo, result="ok"), env)
    check("untrusted post skips args hook",
          rc_p == 0 and not m_post.exists() and "trustedWorkspaces" in (out_p or {}).get("overwriteResult", ""), (rc_p, out_p, err_p))
    rc_s, out_s, err_s = run_hook(hook_py, "stop", stop_payload(repo, tr), env)
    check("untrusted stop skips args hook",
          rc_s == 0 and (out_s or {}).get("decision") == "" and not m_stop.exists() and "trustedWorkspaces" in err_s, (rc_s, out_s, err_s))
    rc_ss, out_ss, _ = run_hook(hook_py, "session-start", {"conversationId": "ss-u", "cwd": str(repo)}, env)
    msgs = "\n".join(s["systemMessage"]["systemMessage"] for s in (out_ss or {}).get("injectSteps", []))
    check("untrusted session-start notices args-only repo hooks", rc_ss == 0 and "trustedWorkspaces" in msgs, out_ss)


def test_args_timeout_denies_and_kills_child(tmp, hook_py):
    home = tmp / "h-timeout"
    home.mkdir()
    repo = init_commit(tmp / "timeout-args-repo")
    write_trust(home, [str(repo.resolve())])
    pid_file, started, ended = tmp / "child.pid", tmp / "started", tmp / "ended"
    child_code = f"import time; from pathlib import Path; time.sleep(15); Path({str(ended)!r}).write_text('1', encoding='utf-8')"
    (repo / "slow.py").write_text(
        "import subprocess, sys, time\nfrom pathlib import Path\n"
        f"child = subprocess.Popen([sys.executable, '-c', {child_code!r}])\n"
        f"Path({str(pid_file)!r}).write_text(str(child.pid), encoding='utf-8')\n"
        f"Path({str(started)!r}).write_text('1', encoding='utf-8')\ntime.sleep(15)\n",
        encoding="utf-8",
    )
    write_settings(repo, {"PreToolUse": [{"matcher": "Bash", "hooks": [args_handler(sys.executable, ["${CLAUDE_PROJECT_DIR}/slow.py"])]}]})
    runner = (
        f"import runpy, sys; sys.dont_write_bytecode = True; sys.path.insert(0, {str(hook_py.parent)!r}); "
        "import yw_shell; real = yw_shell.guard_run\n"
        "def short(plain, argv, **kw):\n"
        "    if any(str(a).endswith('slow.py') for a in argv):\n"
        "        assert kw.get('timeout') == 20, kw.get('timeout')\n"
        "        kw['timeout'] = 1.5\n"
        "    return real(plain, argv, **kw)\n"
        "yw_shell.guard_run = short\n"
        f"sys.argv = [{str(hook_py)!r}, 'pre']; runpy.run_path({str(hook_py)!r}, run_name='__main__')\n"
    )
    t0 = time.monotonic()
    done = subprocess.run([sys.executable, "-c", runner], input=json.dumps(bash_payload(repo)), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", env=make_env(home), timeout=20)
    took = time.monotonic() - t0
    out = json.loads(done.stdout) if done.stdout.strip() else None
    time.sleep(0.4)
    child_pid = int(pid_file.read_text(encoding="utf-8")) if pid_file.exists() else None
    alive = pid_alive(child_pid) if child_pid is not None else None
    check("args hook timeout denies PreToolUse and terminates child",
          done.returncode == 0 and (out or {}).get("decision") == "deny" and took < 8
          and started.exists() and child_pid is not None and not alive and not ended.exists(),
          (done.returncode, out, took, started.exists(), child_pid, alive, ended.exists(), done.stderr[-300:]))


def test_tricky_path_and_no_double_expansion(tmp, hook_py):
    home = tmp / "h-tricky"
    home.mkdir()
    tricky = tmp / "dir space 'q' \"dq\" `touch BAD_BT` $(touch BAD_SUB) $CLAUDE_PROJECT_DIR"
    tricky.mkdir()
    write_trust(home, [str(tricky.resolve())])
    out_file = tmp / "tricky-argv.json"
    (tricky / "check_argv.py").write_text(
        "import json, os, sys; from pathlib import Path\n"
        f"Path({str(out_file)!r}).write_text(json.dumps({{'argv': sys.argv[1:], 'env': os.environ.get('CLAUDE_PROJECT_DIR')}}), encoding='utf-8')\n"
        "sys.stderr.write('TRICKY_OK'); sys.exit(2)\n", encoding="utf-8",
    )
    raw_arg = "a'b\"c`touch BAD_ARG`$(touch BAD_ARG2)"
    write_settings(tricky, {"PreToolUse": [{"matcher": "Bash", "hooks": [args_handler(sys.executable, [
        "${CLAUDE_PROJECT_DIR}/check_argv.py", "$CLAUDE_PROJECT_DIR", "${CLAUDE_PROJECT_DIR}_sfx", "$CLAUDE_PROJECT_DIR_EXTRA", raw_arg,
    ])]}]})
    rc, out, err = run_hook(hook_py, "pre", bash_payload(tricky), make_env(home))
    got = json.loads(out_file.read_text(encoding="utf-8")) if out_file.exists() else {}
    root_s = str(tricky.resolve())
    no_markers = not any((tricky / m).exists() for m in ("BAD_BT", "BAD_SUB", "BAD_ARG", "BAD_ARG2"))
    want_argv = [root_s, f"{root_s}_sfx", "$CLAUDE_PROJECT_DIR_EXTRA", raw_arg]
    check("tricky path with spaces/metacharacters/$CLAUDE_PROJECT_DIR has no shell eval or double expansion",
          rc == 0 and (out or {}).get("reason") == "TRICKY_OK" and no_markers
          and got.get("argv") == want_argv and got.get("env") == root_s, (rc, out, err, got, no_markers))


def test_malformed_args_and_command(tmp, hook_py):
    home = tmp / "h-bad"
    home.mkdir()
    repo = init_commit(tmp / "bad-args-repo")
    write_trust(home, [str(repo.resolve())])
    env = make_env(home)
    tr = tmp / "tr-bad.jsonl"
    tr.write_text(json.dumps({"type": "USER_INPUT", "content": "hi"}) + "\n", encoding="utf-8")
    bare_marker = tmp / "bare-ran"
    bare_cmd = repo / "bare.py"
    bare_cmd.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(bare_marker)!r}).write_text('BARE', encoding='utf-8')\n", encoding="utf-8")
    bare_cmd.chmod(0o755)
    cases = [
        ("missing command with args", {"type": "command", "args": ["${CLAUDE_PROJECT_DIR}/bare.py"]}),
        ("empty command with args", {"type": "command", "command": "", "args": ["${CLAUDE_PROJECT_DIR}/bare.py"]}),
        ("whitespace command with empty args", {"type": "command", "command": "   ", "args": []}),
        ("non-list args", {"type": "command", "command": str(bare_cmd), "args": "--bad"}),
        ("non-string int in args", {"type": "command", "command": str(bare_cmd), "args": ["ok", 42]}),
        ("non-string null in args", {"type": "command", "command": str(bare_cmd), "args": [None]}),
    ]
    for label, handler in cases:
        bare_marker.unlink(missing_ok=True)
        write_settings(repo, {
            "PreToolUse": [{"matcher": "Bash", "hooks": [handler]}],
            "PostToolUse": [{"matcher": "Bash", "hooks": [handler]}],
            "Stop": [{"hooks": [handler]}],
        })
        rc, out, err = run_hook(hook_py, "pre", bash_payload(repo), env)
        check(f"malformed ({label}) fails closed on PreToolUse without running bare command",
              rc == 0 and (out or {}).get("decision") == "deny" and not bare_marker.exists(), (rc, out, err))
        rc_p, out_p, err_p = run_hook(hook_py, "post", bash_payload(repo, result="ok"), env)
        check(f"malformed ({label}) warns and skips on PostToolUse without running bare command",
              rc_p == 0 and bool(err_p.strip()) and not bare_marker.exists(), (rc_p, out_p, err_p))
        rc_s, out_s, err_s = run_hook(hook_py, "stop", stop_payload(repo, tr), env)
        check(f"malformed ({label}) warns and skips on Stop without running bare command",
              rc_s == 0 and (out_s or {}).get("decision") == "" and bool(err_s.strip()) and not bare_marker.exists(),
              (rc_s, out_s, err_s))

    # Non-object handler beside a valid sibling must deny on PreToolUse (matching base behavior).
    valid_sibling = {"type": "command", "command": "true"}
    for label, bad_entry in (("str", "python3 guard.py"), ("list", []), ("null", None), ("int", 42)):
        write_settings(repo, {"PreToolUse": [{"matcher": "Bash", "hooks": [bad_entry, valid_sibling]}]})
        rc_n, out_n, err_n = run_hook(hook_py, "pre", bash_payload(repo), env)
        check(f"non-object handler ({label}) beside valid sibling denies PreToolUse",
              rc_n == 0 and (out_n or {}).get("decision") == "deny", (rc_n, out_n, err_n))


def test_backwards_compat_and_windows_unit(tmp, hook_py):
    home = tmp / "h-compat"
    home.mkdir()
    repo = init_commit(tmp / "compat-repo")
    write_trust(home, [str(repo.resolve())])
    env = make_env(home)
    for label, extra in (("args absent", {}), ("args null", {"args": None})):
        write_settings(repo, {"PreToolUse": [{"matcher": "Bash", "hooks": [
            {"type": "command", "command": 'echo "STR:$CLAUDE_PROJECT_DIR" >&2; exit 2', **extra}
        ]}]})
        rc, out, err = run_hook(hook_py, "pre", bash_payload(repo), env)
        check(f"string-form ({label}) still runs via sh -c with CLAUDE_PROJECT_DIR",
              rc == 0 and (out or {}).get("reason") == f"STR:{repo.resolve()}", (rc, out, err))

    probe = (
        f"import json, sys; from pathlib import Path; sys.path.insert(0, {str(hook_py.parent)!r}); import hook\n"
        f"r1 = hook._run_repo_command('echo DIRECT_PRE >&2; exit 2', Path({str(repo)!r}), {{}}, fail_closed=True)\n"
        f"r2 = hook._run_repo_command('echo DIRECT_STOP >&2; exit 2', Path({str(repo)!r}), {{}}, False)\n"
        "print(json.dumps([r1, r2]))\n"
    )
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env, timeout=20)
    got = json.loads(done.stdout) if done.returncode == 0 and done.stdout.strip() else None
    check("_run_repo_command(cmd, root, payload, fail_closed=...) backwards compatible",
          got == [["DIRECT_PRE", None], ["DIRECT_STOP", None]], (done.returncode, done.stdout, done.stderr))

    unit = (
        f"import json, sys; sys.path.insert(0, {str(hook_py.parent)!r}); import repo_hooks\n"
        r"argv = repo_hooks.repo_command_argv('python', ['${CLAUDE_PROJECT_DIR}\\g.py', '$CLAUDE_PROJECT_DIR\\1'], "
        r"r'C:\Users\new\1\$CLAUDE_PROJECT_DIR', windows=True)" + "\n"
        "rejected = []\n"
        "for bad in ('hook.bat', 'HOOK.CMD', 'hook.cmd .'):\n"
        "    try:\n        repo_hooks.repo_command_argv(bad, [], r'C:\\repo', windows=True)\n"
        "    except ValueError:\n        rejected.append(bad)\n"
        "print(json.dumps({'argv': argv, 'rejected': rejected}))\n"
    )
    u = subprocess.run([sys.executable, "-c", unit], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env, timeout=20)
    ugot = json.loads(u.stdout) if u.returncode == 0 and u.stdout.strip() else None
    want_bs = ["python", r"C:\Users\new\1\$CLAUDE_PROJECT_DIR\g.py", r"C:\Users\new\1\$CLAUDE_PROJECT_DIR\1"]
    check("repo_command_argv preserves Windows backslashes and rejects .bat/.cmd on Windows",
          ugot == {"argv": want_bs, "rejected": ["hook.bat", "HOOK.CMD", "hook.cmd ."]},
          (u.returncode, u.stdout, u.stderr))


def main():
    with tempfile.TemporaryDirectory(prefix="yw-args-hooks-") as td:
        tmp = Path(td).resolve()
        hook_py = make_plugin(tmp / "plugin")
        test_trusted_repo_and_worktree(tmp, hook_py)
        test_untrusted_never_executes_args(tmp, hook_py)
        test_args_timeout_denies_and_kills_child(tmp, hook_py)
        test_tricky_path_and_no_double_expansion(tmp, hook_py)
        test_malformed_args_and_command(tmp, hook_py)
        test_backwards_compat_and_windows_unit(tmp, hook_py)
    if FAILS:
        print(f"{len(FAILS)} FAILED: {', '.join(FAILS)}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
