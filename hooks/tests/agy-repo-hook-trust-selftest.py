#!/usr/bin/env python3
"""Self-test for workspace trust enforcement and CLAUDE_PROJECT_DIR safety in agy/hook.py."""
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from agy_trust_testkit import (
    ROOT,
    bash_payload,
    deny_cmd,
    init_commit,
    make_env,
    make_plugin,
    run_hook,
    write_repo_hooks,
    write_trust,
)
from agy_trust_worktree_cases import (
    run_legitimate_worktree_cases,
    run_prefix_and_forged_cases,
)

FAILS = []


def check(name, ok, detail=""):
    print(f"ok   {name}" if ok else f"FAIL {name}: {detail}")
    if not ok:
        FAILS.append(name)


def test_untrusted_blocks_and_visibility(tmp, hook_py):
    home = tmp / "h-untrusted"
    home.mkdir()
    env = make_env(home)
    repo = init_commit(tmp / "untrusted-repo")
    m_pre, m_post, m_stop = tmp / "m-pre", tmp / "m-post", tmp / "m-stop"
    secret = "UNTRUSTED_CMD_SECRET_TOKEN_XYZ"
    write_repo_hooks(
        repo,
        pre_cmd=f"touch '{m_pre}' && echo {secret} >&2; exit 2",
        post_cmd=f"touch '{m_post}' && echo {secret}",
        stop_cmd=f"touch '{m_stop}' && echo '{{\"decision\":\"block\",\"reason\":\"{secret}\"}}'",
        matcher="*",
    )

    rc, out, err = run_hook(hook_py, "pre", bash_payload(repo), env)
    check("untrusted pre does not run repo hook", rc == 0 and out is None and not m_pre.exists(), (rc, out, err))
    check("untrusted pre emits fixed stderr warning", "trustedWorkspaces" in err and secret not in err, err)

    # Global guard still denies on an untrusted repo.
    rc_g, out_g, _ = run_hook(hook_py, "pre", bash_payload(repo, "git commit -n -m x"), env)
    check("untrusted pre still enforces global guards", rc_g == 0 and (out_g or {}).get("decision") == "deny", out_g)

    # SessionStart injects fixed systemMessage without quoting untrusted file text.
    rc_s, out_s, _ = run_hook(hook_py, "session-start", {"conversationId": "s1", "cwd": str(repo)}, env)
    msgs = [s["systemMessage"]["systemMessage"] for s in (out_s or {}).get("injectSteps", [])]
    joined = "\n".join(msgs)
    check("untrusted session-start injects fixed warning",
          rc_s == 0 and "trustedWorkspaces" in joined and secret not in joined, msgs)

    # PostToolUse skips hook and appends overwriteResult on string result, and falls back to stderr without result.
    rc_p, out_p, err_p = run_hook(hook_py, "post", bash_payload(repo, result="tool-ok"), env)
    ow = (out_p or {}).get("overwriteResult", "")
    check("untrusted post skips hook and appends overwriteResult",
          rc_p == 0 and not m_post.exists() and ow.startswith("tool-ok\n\n") and "trustedWorkspaces" in ow
          and secret not in ow, (out_p, err_p))
    rc_p2, out_p2, err_p2 = run_hook(hook_py, "post", bash_payload(repo), env)
    check("untrusted post without result falls back to stderr",
          rc_p2 == 0 and out_p2 == {} and "trustedWorkspaces" in err_p2, (out_p2, err_p2))

    # PostToolUse combines cleanly with module-size.py notice when both apply.
    big = repo / "big.py"
    big.write_text("x = 1\n" * 360, encoding="utf-8")
    edit_payload = {
        "conversationId": "s-edit", "cwd": str(repo), "result": "wrote big.py",
        "toolCall": {"name": "write_file", "args": {"Path": str(big), "Content": "x = 1\n" * 360}},
    }
    rc_e, out_e, err_e = run_hook(hook_py, "post", edit_payload, env)
    ow_e = (out_e or {}).get("overwriteResult", "")
    check("untrusted post combines overwriteResult with module-size.py",
          rc_e == 0 and ow_e.startswith("wrote big.py\n\n") and "360" in ow_e and "trustedWorkspaces" in ow_e,
          (out_e, err_e))

    # Cross-directory Cwd targeting an untrusted repo with only a PreToolUse hook still notifies in post.
    pre_only = init_commit(tmp / "untrusted-pre-only")
    write_repo_hooks(pre_only, pre_cmd=deny_cmd(tmp / "m-pre-only"), matcher="Bash")
    caller_dir = tmp / "other-start"
    caller_dir.mkdir()
    rc_x, out_x, _ = run_hook(
        hook_py, "post", bash_payload(caller_dir, tool_cwd=pre_only, result="cmd-out"), env,
    )
    ow_x = (out_x or {}).get("overwriteResult", "")
    check("cross-cwd untrusted pre-only repo notifies in post overwriteResult",
          rc_x == 0 and ow_x.startswith("cmd-out\n\n") and "trustedWorkspaces" in ow_x, out_x)

    # Stop skips repo Stop hook.
    tr = tmp / "tr.jsonl"
    tr.write_text(json.dumps({"type": "USER_INPUT", "content": "hi"}) + "\n", encoding="utf-8")
    rc_st, out_st, err_st = run_hook(hook_py, "stop", {
        "conversationId": "st1", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr),
    }, env)
    check("untrusted stop does not run repo hook",
          rc_st == 0 and (out_st or {}).get("decision") == "" and not m_stop.exists() and "trustedWorkspaces" in err_st,
          (out_st, err_st))


def test_bad_settings_and_self_trust(tmp, hook_py):
    repo = init_commit(tmp / "bad-settings-target")
    marker = tmp / "m-bad-st"
    write_repo_hooks(repo, pre_cmd=deny_cmd(marker))
    # Attempt self-trust via .handrail.toml and .claude/settings.json.
    (repo / ".handrail.toml").write_text(f'trustedWorkspaces = ["{repo.resolve()}"]\n', encoding="utf-8")
    sdata = json.loads((repo / ".claude" / "settings.json").read_text(encoding="utf-8"))
    sdata["trustedWorkspaces"] = [str(repo.resolve())]
    (repo / ".claude" / "settings.json").write_text(json.dumps(sdata), encoding="utf-8")

    cases = [
        ("missing settings.json", None, False),
        ("malformed JSON", "{broken", True),
        ("non-object JSON", "[]", True),
        ("non-list trustedWorkspaces", json.dumps({"trustedWorkspaces": str(repo.resolve())}), True),
        ("relative and non-string entries", json.dumps({"trustedWorkspaces": [123, "", ".", "bad-settings-target"]}), False),
    ]
    for label, content, expect_warn in cases:
        home = tmp / f"h-{label.replace(' ', '_')}"
        home.mkdir()
        if content is not None:
            sf = home / ".gemini" / "antigravity-cli" / "settings.json"
            sf.parent.mkdir(parents=True)
            sf.write_text(content, encoding="utf-8")
        rc, out, err = run_hook(hook_py, "pre", bash_payload(repo), make_env(home))
        check(f"{label} stays untrusted (including self-trust attempt)",
              rc == 0 and out is None and not marker.exists(), (rc, out, err))
        if expect_warn:
            check(f"{label} emits settings warning on stderr", "settings.json" in err, err)

    if os.name != "nt" and os.geteuid() != 0:
        home_u = tmp / "h-unreadable"
        sf = write_trust(home_u, [str(repo.resolve())])
        sf.chmod(0)
        try:
            rc, out, err = run_hook(hook_py, "pre", bash_payload(repo), make_env(home_u))
            check("unreadable settings.json stays untrusted with stderr warning",
                  rc == 0 and out is None and not marker.exists() and "settings.json" in err, (rc, out, err))
        finally:
            sf.chmod(stat.S_IRUSR | stat.S_IWUSR)


def test_claude_project_dir_injection_and_probe(tmp, hook_py):
    home = tmp / "h-inj"
    home.mkdir()
    tricky1 = tmp / "x$(touch INJECTED_CMD)"
    tricky2 = tmp / "y`touch BACKTICK_CMD`"
    inj_marker = tricky1 / "INJECTED_CMD"
    bt_marker = tricky2 / "BACKTICK_CMD"
    for repo in (tricky1, tricky2):
        repo.mkdir()
        (repo / "guard.py").write_text("import sys; sys.stderr.write('QUOTED_OK'); sys.exit(2)\n", encoding="utf-8")
        write_repo_hooks(repo, pre_cmd=f'{sys.executable} "${{CLAUDE_PROJECT_DIR}}/guard.py"')
    write_trust(home, [str(tricky1.resolve()), str(tricky2.resolve())])
    env = make_env(home)
    for label, repo, mk in (("$(...)", tricky1, inj_marker), ("backticks", tricky2, bt_marker)):
        rc, out, err = run_hook(hook_py, "pre", bash_payload(repo), env)
        check(f"CLAUDE_PROJECT_DIR with {label} runs quoted hook safely without injection",
              rc == 0 and (out or {}).get("reason") == "QUOTED_OK" and not mk.exists(), (out, err, mk.exists()))

    # Direct ~-prefixed trust entry works (including a checkout whose own .git is a symlink).
    tilde_repo = home / "tilde-repo"
    tilde_repo.mkdir()
    if os.name != "nt":
        real_git = init_commit(tmp / "external-git") / ".git"
        (tilde_repo / ".git").symlink_to(real_git)
    write_repo_hooks(tilde_repo, pre_cmd="echo TILDE_OK >&2; exit 2")
    write_trust(home, ["~/tilde-repo"])
    _, out_t, _ = run_hook(hook_py, "pre", bash_payload(tilde_repo), env)
    check("tilde-prefixed direct trust entry works even with symlinked .git",
          (out_t or {}).get("reason") == "TILDE_OK", out_t)

    # agy/probe.py works without touching caller's real ~/.gemini/antigravity-cli/settings.json.
    probe_home = tmp / "h-probe-caller"
    probe_home.mkdir()
    caller_settings = probe_home / ".gemini" / "antigravity-cli" / "settings.json"
    probe_env = make_env(probe_home)
    done = subprocess.run(
        [sys.executable, "-I", str(ROOT / "agy" / "probe.py"), "--plugin-dir", str(hook_py.parent)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=probe_env, timeout=60,
    )
    check("agy/probe.py passes without touching caller settings.json",
          done.returncode == 0 and not caller_settings.exists(), (done.returncode, done.stdout, done.stderr))


def main():
    with tempfile.TemporaryDirectory(prefix="yw-trust-") as td:
        tmp = Path(td).resolve()
        hook_py = make_plugin(tmp / "plugin")
        test_untrusted_blocks_and_visibility(tmp, hook_py)
        test_bad_settings_and_self_trust(tmp, hook_py)
        run_prefix_and_forged_cases(tmp, hook_py, check)
        run_legitimate_worktree_cases(tmp, hook_py, check)
        test_claude_project_dir_injection_and_probe(tmp, hook_py)
    if FAILS:
        print(f"{len(FAILS)} FAILED: {', '.join(FAILS)}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
