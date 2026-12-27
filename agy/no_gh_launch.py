#!/usr/bin/env python3
"""Launch writing Antigravity (agy) workers with no GitHub login.

Builds a credential-scrubbed POSIX environment and terminal command for `agy`,
prepares the target branch in a fresh Orca worktree, starts `agy` via
`orca terminal create --keep-open`, and waits for `tui-idle`.
"""
import argparse
import importlib.util
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

# An explicit path: orca/loop/start.sh runs this file with python3 -I.
_SPEC = importlib.util.spec_from_file_location(
    "branch_name", Path(__file__).resolve().parents[1] / "orca" / "loop" / "branch_name.py")
branch_name = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(branch_name)

PLACEHOLDER_TOKEN = "dummy-no-github-login"
UNSET_VARS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "SSH_AUTH_SOCK")
GIT_CLEAR_KEYS = (
    "credential.helper", "credential.https://github.com.helper",
    "credential.https://gist.github.com.helper", "core.askPass",
)
SSH_NO_AUTH = "ssh -o BatchMode=yes -o IdentitiesOnly=yes -o IdentityAgent=none -o IdentityFile=none -F none"


class LaunchError(Exception):
    """Raised when a no-GitHub-login launch cannot proceed."""

    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def _safe_ref(name: str) -> str:
    try:
        return branch_name.safe_ref(name)
    except RuntimeError as exc:
        raise LaunchError(str(exc)) from exc


def _chmod_ro(path: Path) -> Path:
    if os.name != "nt":
        path.chmod(0o500)
    return path


def ensure_empty_gh_dir(path=None) -> Path:
    """Return an empty read-only directory (0500 on POSIX) for GH_CONFIG_DIR."""
    if path is not None:
        gh_dir = Path(path)
        gh_dir.mkdir(parents=True, exist_ok=True)
        return _chmod_ro(gh_dir)
    base = Path(tempfile.gettempdir()).resolve()
    uid = getattr(os, "getuid", lambda: 0)()
    shared = base / f"yw-no-gh-config-{uid}"
    try:
        if shared.exists() and not shared.is_symlink() and shared.is_dir():
            st = shared.stat()
            if getattr(st, "st_uid", uid) == uid and not any(shared.iterdir()):
                return _chmod_ro(shared) if stat.S_IMODE(st.st_mode) != 0o500 else shared
        elif not shared.exists() and not shared.is_symlink():
            shared.mkdir(mode=0o500)
            return _chmod_ro(shared)
    except OSError:
        pass
    return _chmod_ro(Path(tempfile.mkdtemp(prefix="yw-no-gh-config-", dir=str(base))))


def _scrubbed_overrides(empty_gh_dir) -> dict:
    overrides = {
        "GH_CONFIG_DIR": str(ensure_empty_gh_dir(empty_gh_dir)),
        "GH_PROMPT_DISABLED": "1",
        "GH_TOKEN": PLACEHOLDER_TOKEN,
        "GH_ENTERPRISE_TOKEN": PLACEHOLDER_TOKEN,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "",
        "SSH_ASKPASS": "",
        "GCM_INTERACTIVE": "never",
        "GIT_CONFIG_COUNT": str(len(GIT_CLEAR_KEYS)),
        "GIT_SSH_COMMAND": SSH_NO_AUTH,
    }
    for idx, key in enumerate(GIT_CLEAR_KEYS):
        overrides[f"GIT_CONFIG_KEY_{idx}"] = key
        overrides[f"GIT_CONFIG_VALUE_{idx}"] = ""
    return overrides


def no_gh_env(empty_gh_dir=None, base_env=None) -> dict:
    """Return a copy of base_env with GitHub/Git/SSH credentials scrubbed."""
    env = dict(os.environ if base_env is None else base_env)
    for key in UNSET_VARS:
        env.pop(key, None)
    env.update(_scrubbed_overrides(empty_gh_dir))
    return env


def _trusted_workspace_paths(workspace_path: str) -> list[str]:
    return list(dict.fromkeys([os.path.normpath(workspace_path), str(Path(workspace_path).resolve())]))


def _validate_launch_args(model: str):
    if os.name == "nt":
        raise LaunchError("local Windows no-GitHub-login agy launch is not supported", code=2)
    if not model or model == "-":
        raise LaunchError("agy_terminal_command requires a model", code=2)


def agy_terminal_command(model: str, effort: str = "", empty_gh_dir=None, workspace_path: str = "") -> str:
    """Build one POSIX-quoted `env ... agy ...` command; fail closed on Windows."""
    _validate_launch_args(model)
    parts = ["env"]
    for key in UNSET_VARS:
        parts.extend(["-u", key])
    for key, val in no_gh_env(empty_gh_dir, base_env={}).items():
        parts.append(f"{key}={val}")
    parts.extend(["agy", "--dangerously-skip-permissions", "--model", model])
    if effort and effort != "-":
        parts.extend(["--effort", effort])
    if workspace_path:
        settings = json.dumps({"trustedWorkspaces": _trusted_workspace_paths(workspace_path)}, separators=(",", ":"))
        parts.extend(["--settings", settings])
    return shlex.join(parts)


def _run(cmd, cwd=None, timeout=120):
    return subprocess.run(
        cmd, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout
    )


def _git(cwd, *args):
    return _run(["git", "-C", str(cwd), *args])


def _orca_json(cmd, what: str, timeout=120) -> dict:
    proc = _run(cmd, timeout=timeout)
    if proc.returncode != 0:
        raise LaunchError(f"{what} failed: {(proc.stdout + proc.stderr).strip()}")
    try:
        return json.loads(proc.stdout)["result"]
    except (ValueError, KeyError, TypeError):
        raise LaunchError(f"{what} returned invalid JSON: {proc.stdout.strip()}")


def _git_common_dir(wpath: str):
    res = _git(wpath, "rev-parse", "--git-common-dir")
    if res.returncode != 0 or not res.stdout.strip():
        return None
    raw = Path(res.stdout.strip())
    return raw if raw.is_absolute() else (Path(wpath) / raw).resolve()


def _default_base(wpath: str, base_branch: str) -> str:
    if base_branch:
        return base_branch
    sym = _git(wpath, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD")
    if sym.returncode == 0 and sym.stdout.strip().startswith("refs/remotes/origin/"):
        return sym.stdout.strip().removeprefix("refs/remotes/origin/")
    return "main"


def _unpushed_count(repo_dir, rev: str, branch: str, base_ref: str) -> int:
    args = ["rev-list", "--count", rev, f"^origin/{branch}"]
    if base_ref and _git(repo_dir, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{base_ref}").returncode == 0:
        args.append(f"^origin/{base_ref}")
    res = _git(repo_dir, *args)
    if res.returncode != 0:
        raise LaunchError(f"cannot count unpushed commits for {branch}: {res.stderr.strip()}")
    return int(res.stdout.strip())


def _worktree_holders(wpath: str):
    res = _git(wpath, "worktree", "list", "--porcelain")
    if res.returncode != 0:
        raise LaunchError(f"git worktree list failed: {res.stderr.strip()}")
    main_wt, holders, cur = None, {}, None
    for line in res.stdout.splitlines() + [""]:
        if line.startswith("worktree "):
            cur = Path(line.split(" ", 1)[1]).resolve()
            main_wt = main_wt or cur
        elif line.startswith("branch refs/heads/") and cur is not None:
            holders[line.removeprefix("branch refs/heads/")] = cur
        elif not line:
            cur = None
    return main_wt, holders


def _check_holder(holder: Path, main_wt, branch: str, base_ref: str):
    if main_wt and holder == main_wt:
        raise LaunchError(f"{holder} holds {branch} and is the main worktree")
    result = _orca_json(["orca", "worktree", "ps", "--json", "--limit", "100000"], f"{holder}: orca worktree ps", timeout=30)
    if result.get("truncated") is not False:
        raise LaunchError(f"{holder} holds {branch}, and orca worktree ps was truncated")
    row = next(
        (w for w in result.get("worktrees") or [] if w.get("path") and Path(w["path"]).resolve() == holder),
        None,
    )
    if row is None:
        raise LaunchError(f"{holder} holds {branch} and is not listed in orca worktree ps")
    if row.get("isMainWorktree"):
        raise LaunchError(f"{holder} holds {branch} and is the main worktree")
    for agent in row.get("agents") or []:
        if agent.get("state") != "done":
            raise LaunchError(f"{holder} holds {branch} with agent state {agent.get('state')}")
    if int(row.get("liveTerminalCount") or 0) > 0:
        raise LaunchError(f"{holder} holds {branch} with live terminals")
    st = _git(holder, "status", "--porcelain")
    if st.returncode != 0 or st.stdout.strip():
        raise LaunchError(f"{holder} holds {branch} and has uncommitted changes")
    cnt = _unpushed_count(holder, "HEAD", branch, base_ref)
    if cnt != 0:
        raise LaunchError(f"{holder} holds {branch} with {cnt} unpushed commit(s)")


def _prepare_branch(wpath: str, checkout_branch: str, base_branch: str, scratch_branch: str):
    for ref in [checkout_branch, *([base_branch] if base_branch else [])]:
        res = _git(wpath, "fetch", "--", "origin", ref)
        if res.returncode != 0:
            raise LaunchError(f"git fetch origin {ref} failed: {res.stderr.strip()}")
    base_ref = _default_base(wpath, base_branch)
    main_wt, holders = _worktree_holders(wpath)
    holder = holders.get(checkout_branch)
    if holder is not None and holder != Path(wpath).resolve():
        _check_holder(holder, main_wt, checkout_branch, base_ref)
        det = _git(holder, "switch", "--detach")
        if det.returncode != 0:
            raise LaunchError(f"could not detach {holder}: {det.stderr.strip()}")
    else:
        holder = None
        if _git(wpath, "show-ref", "--verify", "--quiet", f"refs/heads/{checkout_branch}").returncode == 0:
            cnt = _unpushed_count(wpath, checkout_branch, checkout_branch, base_ref)
            if cnt != 0:
                raise LaunchError(f"local branch {checkout_branch} has {cnt} unpushed commit(s)")
    sw = _git(wpath, "switch", "-C", checkout_branch, "--track", f"origin/{checkout_branch}")
    if sw.returncode != 0:
        if holder is not None:
            _git(holder, "switch", "--", checkout_branch)
        raise LaunchError(f"could not switch {wpath} to {checkout_branch}: {sw.stderr.strip()}")
    if scratch_branch:
        _git(wpath, "branch", "-D", "--", scratch_branch)


def _close_idle_terminals(wpath: str, keep_handle: str, create_res: dict):
    handles = [
        create_res.get("terminalHandle"),
        create_res.get("agentTerminalHandle"),
        (create_res.get("terminal") or {}).get("handle") if isinstance(create_res.get("terminal"), dict) else None,
        ((create_res.get("launch") or {}).get("outcome") or {}).get("handle"),
    ]
    listed = _run(["orca", "terminal", "list", "--worktree", f"path:{wpath}", "--json"], timeout=20)
    if listed.returncode == 0 and listed.stdout.strip():
        try:
            handles.extend(
                t.get("handle") for t in json.loads(listed.stdout)["result"].get("terminals") or [] if isinstance(t, dict)
            )
        except (ValueError, KeyError, TypeError):
            pass
    for handle in dict.fromkeys(h for h in handles if isinstance(h, str)):
        if handle.startswith("term_") and handle != keep_handle:
            _run(["orca", "terminal", "close", "--terminal", handle, "--json"], timeout=20)


def _cleanup(wpath: str, common_dir, scratch_branch: str, term_handle: str):
    if term_handle:
        _run(["orca", "terminal", "close", "--terminal", term_handle, "--json"], timeout=20)
    if wpath:
        if scratch_branch and Path(wpath).is_dir():
            _git(wpath, "switch", "--detach")
        _run(["orca", "worktree", "rm", "--worktree", f"path:{wpath}", "--force"], timeout=60)
    if common_dir and scratch_branch:
        _run(["git", "--git-dir", str(common_dir), "branch", "-D", "--", scratch_branch], timeout=20)


def _wait_tui_idle(term_handle: str, wait_timeout_ms: int):
    timeout = max(int(wait_timeout_ms / 1000) + 30, 90)
    tw = _run([
        "orca", "terminal", "wait", "--terminal", term_handle,
        "--for", "tui-idle", "--timeout-ms", str(wait_timeout_ms), "--json",
    ], timeout=timeout)
    if tw.returncode == 0:
        return
    try:
        blocked = ((json.loads(tw.stdout).get("result") or {}).get("wait") or {}).get("blockedReason")
    except (ValueError, AttributeError):
        blocked = None
    output = (tw.stdout + tw.stderr).strip()
    if blocked == "agent-trust-workspace":
        raise LaunchError(f"workspace trust prompt blocked launch (agent-trust-workspace): {output}")
    raise LaunchError(f"orca terminal wait failed: {output}")


def launch_worktree_terminal(
    *, repo: str, name: str, branch: str, model: str, effort: str = "",
    checkout_branch: str = "", base_branch: str = "", empty_gh_dir=None, wait_timeout_ms: int = 60000,
):
    """Create worktree, check out branch, launch scrubbed agy terminal, wait for tui-idle."""
    _validate_launch_args(model)
    for ref in [checkout_branch or branch, *([base_branch] if base_branch else [])]:
        _safe_ref(ref)
    scratch = f"chore/no-gh-scratch-{os.getpid()}" if checkout_branch else ""
    res = _orca_json([
        "orca", "worktree", "create", "--repo", repo, "--name", name,
        "--branch", scratch or branch, "--no-parent", "--json",
    ], "orca worktree create")
    wpath = (res.get("worktree") or {}).get("path") or ""
    actual_branch = ((res.get("worktree") or {}).get("branch") or "").removeprefix("refs/heads/")
    if not wpath:
        raise LaunchError("orca worktree create returned no worktree path")
    scratch_created = ""
    common_dir = _git_common_dir(wpath) if (scratch and actual_branch and Path(wpath).is_dir()) else None
    term_handle = ""
    try:
        if scratch and actual_branch:
            scratch_created = _safe_ref(actual_branch)
        cmd = agy_terminal_command(model, effort, empty_gh_dir, workspace_path=wpath)
        if checkout_branch:
            _prepare_branch(wpath, checkout_branch, base_branch, scratch_created)
            scratch_created = ""
        tc = _orca_json([
            "orca", "terminal", "create", "--keep-open",
            "--worktree", f"path:{wpath}", "--command", cmd, "--json",
        ], "orca terminal create")
        term_handle = (tc.get("terminal") or {}).get("handle") or ""
        if not isinstance(term_handle, str) or not term_handle.startswith("term_"):
            raise LaunchError(f"terminal create returned non-terminal handle: {term_handle!r}")
        _wait_tui_idle(term_handle, wait_timeout_ms)
        _close_idle_terminals(wpath, term_handle, res)
        return term_handle, wpath, checkout_branch or actual_branch or branch
    except BaseException:
        _cleanup(wpath, common_dir, scratch_created, term_handle)
        raise


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        getattr(stream, "reconfigure", lambda **_: None)(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    for opt, req in (("--repo", True), ("--name", True), ("--branch", True), ("--model", True),
                     ("--effort", False), ("--checkout-branch", False), ("--base-branch", False)):
        parser.add_argument(opt, required=req, default="" if not req else None)
    parser.add_argument("--wait-timeout-ms", type=int, default=60000)
    parser.add_argument("--format", choices=("json", "lines"), default="json")
    args = parser.parse_args(argv)
    try:
        term, wpath, branch = launch_worktree_terminal(
            repo=args.repo, name=args.name, branch=args.branch, model=args.model,
            effort=args.effort, checkout_branch=args.checkout_branch,
            base_branch=args.base_branch, wait_timeout_ms=args.wait_timeout_ms,
        )
    except LaunchError as exc:
        print(str(exc), file=sys.stderr)
        return exc.code
    if args.format == "lines":
        print(term, wpath, branch, sep="\n")
    else:
        print(json.dumps({"terminal": term, "worktree": wpath, "branch": branch}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
