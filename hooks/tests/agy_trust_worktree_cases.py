#!/usr/bin/env python3
"""Worktree trust, stale-entry forgery, and witness-fallback cases."""
import json
import os
import shutil
import subprocess
import sys

from agy_trust_testkit import (
    ROOT,
    bash_payload,
    deny_cmd,
    git,
    init_commit,
    make_env,
    run_hook,
    write_repo_hooks,
    write_trust,
)


def run_prefix_and_forged_cases(tmp, hook_py, check):
    home = tmp / "h-forge"
    trusted = init_commit(tmp / "trusted-main")
    live_wt = tmp / "live-wt"
    git(trusted, "worktree", "add", "-q", str(live_wt), "-b", "feat/live")
    parent_untrusted = init_commit(tmp / "parent-untrusted")
    sub_trusted = parent_untrusted / "sub-trusted"
    sub_trusted.mkdir()
    write_trust(home, [str(trusted.resolve()), str(sub_trusted.resolve())])
    env = make_env(home)

    # Nested git clone inside trusted directory stays untrusted (no prefix match).
    nested = init_commit(trusted / "nested-clone")
    m_nested = tmp / "m-nested"
    write_repo_hooks(nested, pre_cmd=deny_cmd(m_nested))
    _, out, _ = run_hook(hook_py, "pre", bash_payload(nested), env)
    check("nested clone inside trusted dir stays untrusted", out is None and not m_nested.exists(), out)

    # Trusting a subfolder does not trust repo top.
    m_parent = tmp / "m-parent"
    write_repo_hooks(parent_untrusted, pre_cmd=deny_cmd(m_parent))
    _, out, _ = run_hook(hook_py, "pre", bash_payload(parent_untrusted), env)
    check("trusted subfolder does not trust repo top", out is None and not m_parent.exists(), out)

    # Fresh paths with forged .git file or fake common dir stay untrusted.
    forged_cases = [
        ("fresh forged .git -> trusted/.git", f"gitdir: {trusted.resolve() / '.git'}\n"),
        ("fresh forged .git -> trusted worktree", f"gitdir: {trusted.resolve() / '.git' / 'worktrees' / 'live-wt'}\n"),
    ]
    for idx, (label, gitdir_txt) in enumerate(forged_cases):
        fdir = tmp / f"forged-{idx}"
        fdir.mkdir()
        (fdir / ".git").write_text(gitdir_txt, encoding="utf-8")
        mk = tmp / f"m-forged-{idx}"
        write_repo_hooks(fdir, pre_cmd=deny_cmd(mk))
        _, out, _ = run_hook(hook_py, "pre", bash_payload(fdir), env)
        check(f"{label} stays untrusted", out is None and not mk.exists(), out)

    fake_common = tmp / "fake-common"
    (fake_common / ".git" / "worktrees" / "x").mkdir(parents=True)
    (fake_common / ".git" / "worktrees" / "x" / "gitdir").write_text(
        str(trusted.resolve() / ".git") + "\n", encoding="utf-8",
    )
    mk_fc = tmp / "m-fake-common"
    write_repo_hooks(fake_common, pre_cmd=deny_cmd(mk_fc))
    _, out, _ = run_hook(hook_py, "pre", bash_payload(fake_common), env)
    check("fresh decoy common dir stays untrusted", out is None and not mk_fc.exists(), out)

    # Stale worktree path S: all 4+ forgery variants stay untrusted.
    stale = tmp / "stale-S"
    git(trusted, "worktree", "add", "-q", str(stale), "-b", "feat/stale")
    shutil.rmtree(stale)

    def run_stale_variant(label, setup_fn):
        if stale.exists() or stale.is_symlink():
            shutil.rmtree(stale)
        stale.mkdir()
        setup_fn(stale)
        mk = tmp / f"m-stale-{label}"
        write_repo_hooks(stale, pre_cmd=deny_cmd(mk))
        _, out_s, _ = run_hook(hook_py, "pre", bash_payload(stale), env)
        check(f"stale worktree {label} stays untrusted", out_s is None and not mk.exists(), out_s)

    run_stale_variant("a-forged-git-file", lambda s: (s / ".git").write_text(
        f"gitdir: {trusted.resolve() / '.git'}\n", encoding="utf-8"))
    run_stale_variant("a2-other-live-id", lambda s: (s / ".git").write_text(
        f"gitdir: {trusted.resolve() / '.git' / 'worktrees' / 'live-wt'}\n", encoding="utf-8"))

    def setup_decoy_dir(s):
        (s / ".git" / "worktrees" / "x").mkdir(parents=True)
        (s / ".git" / "worktrees" / "x" / "gitdir").write_text(
            str(trusted.resolve() / ".git") + "\n", encoding="utf-8",
        )

    run_stale_variant("b-decoy-git-dir", setup_decoy_dir)
    if os.name != "nt":
        run_stale_variant("c-symlink-to-trusted-git", lambda s: (s / ".git").symlink_to(trusted.resolve() / ".git"))
        run_stale_variant("d-symlink-to-live-wt-git", lambda s: (s / ".git").symlink_to(live_wt.resolve() / ".git"))

    # B1 regression: trusted plain subfolder E/sub (no .git) + forged relative backlink
    # E/.git/worktrees/x/gitdir -> "../../../sub/.git" must NOT trust hostile parent E.
    home_b1 = tmp / "h-b1"
    hostile_e = init_commit(tmp / "b1-hostile-e")
    plain_sub = hostile_e / "sub"
    plain_sub.mkdir()
    (hostile_e / ".git" / "worktrees" / "x").mkdir(parents=True)
    (hostile_e / ".git" / "worktrees" / "x" / "gitdir").write_text("../../../sub/.git\n", encoding="utf-8")
    write_trust(home_b1, [str(plain_sub.resolve())])
    env_b1 = make_env(home_b1)
    mb_pre, mb_post, mb_stop = tmp / "m-b1-pre", tmp / "m-b1-post", tmp / "m-b1-stop"
    write_repo_hooks(
        hostile_e,
        pre_cmd=deny_cmd(mb_pre, "B1_PRE"),
        post_cmd=f"touch '{mb_post}' && echo B1_POST",
        stop_cmd=f"touch '{mb_stop}' && echo '{{\"decision\":\"block\",\"reason\":\"B1_STOP\"}}'",
        matcher="*",
    )
    _, out_b1_pre, _ = run_hook(hook_py, "pre", bash_payload(hostile_e), env_b1)
    check("B1 forged relative worktree backlink to trusted subfolder stays untrusted in pre",
          out_b1_pre is None and not mb_pre.exists(), out_b1_pre)
    _, out_b1_post, _ = run_hook(hook_py, "post", bash_payload(hostile_e, result="ok"), env_b1)
    check("B1 forged relative worktree backlink to trusted subfolder stays untrusted in post",
          not mb_post.exists() and "trustedWorkspaces" in (out_b1_post or {}).get("overwriteResult", ""), out_b1_post)
    tr_b1 = tmp / "b1-tr.jsonl"
    tr_b1.write_text(json.dumps({"type": "USER_INPUT", "content": "hi"}) + "\n", encoding="utf-8")
    _, out_b1_stop, _ = run_hook(hook_py, "stop", {
        "conversationId": "b1-st", "cwd": str(hostile_e),
        "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_b1),
    }, env_b1)
    check("B1 forged relative worktree backlink to trusted subfolder stays untrusted in stop",
          (out_b1_stop or {}).get("decision") == "" and not mb_stop.exists(), out_b1_stop)

    # B2 regression: Windows junction at stale/.git (is_symlink() False, resolve() follows
    # junction to trusted/.git, and os.path.isjunction absent as on Python 3.9-3.11).
    if os.name != "nt":
        if stale.exists() or stale.is_symlink():
            shutil.rmtree(stale)
        stale.mkdir()
        (stale / ".git").symlink_to(trusted.resolve() / ".git")
        b2_probe = (
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "if hasattr(os.path, 'isjunction'):\n"
            "    delattr(os.path, 'isjunction')\n"
            "Path.is_symlink = lambda self: False\n"
            "import repo_root\n"
            "print(json.dumps({\n"
            "    'stale': repo_root.is_trusted_workspace(Path(sys.argv[2])),\n"
            "    'live': repo_root.is_trusted_workspace(Path(sys.argv[3])),\n"
            "}))\n"
        )
        done_b2 = subprocess.run(
            [sys.executable, "-c", b2_probe, str(ROOT / "agy"), str(stale), str(live_wt)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=30,
        )
        res_b2 = json.loads(done_b2.stdout) if done_b2.returncode == 0 and done_b2.stdout.strip() else {}
        check("B2 Windows junction model (no isjunction, is_symlink False) rejects stale and keeps live",
              done_b2.returncode == 0 and res_b2 == {"stale": False, "live": True},
              (done_b2.returncode, done_b2.stdout, done_b2.stderr))


def run_legitimate_worktree_cases(tmp, hook_py, check):
    home = tmp / "h-wt"
    main_repo = init_commit(tmp / "wt-main")
    wt1 = tmp / "wt-one"
    wt2 = tmp / "wt-two"
    git(main_repo, "worktree", "add", "-q", str(wt1), "-b", "feat/one")
    git(main_repo, "worktree", "add", "-q", str(wt2), "-b", "feat/two")

    # Main trusted -> linked worktree wt1 receives PreToolUse denial.
    write_trust(home, [str(main_repo.resolve())])
    env = make_env(home)
    write_repo_hooks(wt1, pre_cmd="echo WT1_BLOCK >&2; exit 2")
    _, out, _ = run_hook(hook_py, "pre", bash_payload(wt1), env)
    check("linked worktree of trusted main enforces PreToolUse", (out or {}).get("reason") == "WT1_BLOCK", out)

    # Only sibling wt1 trusted -> wt2 AND main_repo both enforce PreToolUse.
    write_trust(home, [str(wt1.resolve())])
    write_repo_hooks(wt2, pre_cmd="echo WT2_BLOCK >&2; exit 2")
    write_repo_hooks(main_repo, pre_cmd="echo MAIN_BLOCK >&2; exit 2")
    _, out2, _ = run_hook(hook_py, "pre", bash_payload(wt2), env)
    _, outm, _ = run_hook(hook_py, "pre", bash_payload(main_repo), env)
    check("sibling worktree trusted via another worktree", (out2 or {}).get("reason") == "WT2_BLOCK", out2)
    check("main worktree trusted via linked worktree", (outm or {}).get("reason") == "MAIN_BLOCK", outm)

    # Bare repo trusted -> linked worktree trusted.
    bare = init_commit(tmp / "bare.git", bare=True)
    seed = init_commit(tmp / "bare-seed")
    git(seed, "push", "-q", str(bare), "main:main")
    bare_wt = tmp / "bare-wt"
    git(bare, "worktree", "add", "-q", str(bare_wt), "main")
    write_trust(home, [str(bare.resolve())])
    write_repo_hooks(bare_wt, pre_cmd="echo BARE_BLOCK >&2; exit 2")
    _, outb, _ = run_hook(hook_py, "pre", bash_payload(bare_wt), env)
    check("linked worktree of trusted bare repo enforces PreToolUse", (outb or {}).get("reason") == "BARE_BLOCK", outb)

    # Symlinked path to a worktree, moved parent behind a symlink, and direct trust with symlinked .git.
    if os.name != "nt":
        write_trust(home, [str(main_repo.resolve())])
        wt1_link = tmp / "wt1-link"
        wt1_link.symlink_to(wt1)
        _, outl, _ = run_hook(hook_py, "pre", bash_payload(wt1_link), env)
        check("symlinked path to linked worktree stays trusted", (outl or {}).get("reason") == "WT1_BLOCK", outl)

        old_p = tmp / "old-parent"
        old_p.mkdir()
        moved_wt = old_p / "moved-wt"
        git(main_repo, "worktree", "add", "-q", str(moved_wt), "-b", "feat/moved")
        real_p = tmp / "real-parent"
        old_p.rename(real_p)
        old_p.symlink_to(real_p)
        real_wt = real_p / "moved-wt"
        write_repo_hooks(real_wt, pre_cmd="echo MOVED_BLOCK >&2; exit 2")
        _, outmv, _ = run_hook(hook_py, "pre", bash_payload(real_wt), env)
        check("moved parent behind symlink stays trusted", (outmv or {}).get("reason") == "MOVED_BLOCK", outmv)

    # Witness fallback: 1st witness fails -> 2nd healthy witness succeeds; all broken -> fail closed.
    fb_main = init_commit(tmp / "fb-main")
    fb_w1, fb_w2, fb_w3 = tmp / "fb-w1", tmp / "fb-w2", tmp / "fb-w3"
    git(fb_main, "worktree", "add", "-q", str(fb_w1), "-b", "feat/fb1")
    git(fb_main, "worktree", "add", "-q", str(fb_w2), "-b", "feat/fb2")
    git(fb_main, "worktree", "add", "-q", str(fb_w3), "-b", "feat/fb3")
    write_repo_hooks(fb_w3, pre_cmd="echo FB3_BLOCK >&2; exit 2")
    (fb_w1 / ".git").write_text("not a valid gitdir\n", encoding="utf-8")
    write_trust(home, [str(fb_w1.resolve()), str(fb_w2.resolve())])
    _, out_fb, _ = run_hook(hook_py, "pre", bash_payload(fb_w3), env)
    check("witness fallback succeeds when 1st witness fails and 2nd works",
          (out_fb or {}).get("reason") == "FB3_BLOCK", out_fb)
    (fb_w2 / ".git").write_text("not a valid gitdir\n", encoding="utf-8")
    rc_all, out_all, err_all = run_hook(hook_py, "pre", bash_payload(fb_w3), env)
    check("all witnesses failing fails closed to untrusted with stderr warning",
          rc_all == 0 and out_all is None and "witness" in err_all.lower(), (out_all, err_all))
