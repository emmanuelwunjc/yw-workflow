"""Find the folder whose repo settings hook.py reads, and enforce workspace trust."""
import json
import os
import subprocess
import sys
from pathlib import Path

MAX_WITNESS_CALLS = 3
WITNESS_GIT_TIMEOUT = 3
WITNESS_FAIL_NOTICE = (
    "[yw-harness] Worktree trust verification failed for all candidate witnesses; "
    "treating workspace as untrusted and skipping repo hooks."
)


def workspace_root(cwd):
    """Resolve the git repo root or nearest workspace root, never returning HOME."""
    if not cwd or not os.path.isdir(cwd):
        return None
    home = Path.home().resolve()
    start = Path(cwd).resolve()
    if start == home:
        return None
    try:
        done = subprocess.run(
            ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=3,
        )
        if done.returncode == 0 and done.stdout.strip():
            root = Path(done.stdout.strip()).resolve()
            return None if root == home else root
    except (OSError, subprocess.SubprocessError):
        pass
    cur = start
    while cur != cur.parent and cur != home:
        if (
            (cur / ".claude" / "settings.json").is_file()
            or (cur / "CLAUDE.md").is_file()
            or (cur / "bot.json").is_file()
        ):
            return cur
        cur = cur.parent
    return None


def _norm_key(path):
    return os.path.normcase(str(path.resolve()))


def _resolve_relative(raw_target, base_dir):
    path = Path(raw_target)
    if not path.is_absolute():
        path = base_dir / path
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return None


def _read_path_file(path, prefix="", forbid_symlink=False):
    """Read first line of a git pointer file and resolve it relative to path.parent."""
    try:
        if (forbid_symlink and path.is_symlink()) or not path.is_file():
            return None
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    first = lines[0].strip() if lines else ""
    if prefix:
        if not first.startswith(prefix):
            return None
        first = first[len(prefix):].strip()
    return _resolve_relative(first, path.parent) if first else None


def _load_trusted_workspaces():
    """Load exact resolved trusted workspace roots from agy user settings.json."""
    settings_path = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"
    if not settings_path.exists() and not settings_path.is_symlink():
        return {}
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        print(f"[yw-harness] unreadable or malformed {settings_path} ({type(err).__name__}); treating all workspaces as untrusted.", file=sys.stderr)
        return {}
    raw = data.get("trustedWorkspaces") if isinstance(data, dict) else False
    if raw is None:
        return {}
    if not isinstance(raw, list):
        print(f"[yw-harness] invalid trustedWorkspaces in {settings_path}; treating all workspaces as untrusted.", file=sys.stderr)
        return {}

    trusted = {}
    for entry in raw:
        if not isinstance(entry, str) or not entry.strip():
            continue
        is_tilde = entry == "~" or entry.startswith(("~/", "~\\"))
        candidate = Path(entry).expanduser() if is_tilde else Path(entry)
        if not candidate.is_absolute():
            continue
        resolved = _resolve_relative(str(candidate), candidate.parent)
        if resolved is not None:
            trusted[_norm_key(resolved)] = resolved
    return trusted


def _is_plain_dot_git(root):
    """True when root/.git is not a symlink or Windows junction (checked before resolve)."""
    dot_git = root / ".git"
    try:
        if dot_git.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(dot_git)):
            return False
        return dot_git.exists() and os.path.normcase(str(dot_git.resolve())) == os.path.normcase(str(root.resolve() / ".git"))
    except (OSError, RuntimeError):
        return False


def _hint_common_dir(root):
    """Inspect root/.git strictly as an untrusted hint to locate candidate witnesses."""
    dot_git = root / ".git"
    try:
        if dot_git.is_dir():
            return dot_git.resolve()
        if not dot_git.is_file():
            return None
    except OSError:
        return None
    target = _read_path_file(dot_git, prefix="gitdir:", forbid_symlink=True)
    if target is None:
        return None
    common = _read_path_file(target / "commondir")
    if common is not None and common.is_dir():
        return common
    if target.parent.name == "worktrees" and target.parent.parent.is_dir():
        return target.parent.parent.resolve()
    return target if target.is_dir() else None


def _candidate_witnesses(hint_common, trusted):
    """Collect existing trusted witnesses by scanning main, bare, and all worktrees/*/gitdir."""
    candidates, seen = [], set()

    def add(path):
        try:
            key = _norm_key(path)
        except (OSError, RuntimeError):
            return
        if key not in seen and key in trusted and trusted[key].is_dir():
            seen.add(key)
            candidates.append(trusted[key])

    if hint_common.name == ".git":
        add(hint_common.parent)
    add(hint_common)
    wt_dir = hint_common / "worktrees"
    if wt_dir.is_dir():
        try:
            entries = sorted(wt_dir.iterdir())
        except OSError:
            entries = []
        for entry in entries:
            backlink = _read_path_file(entry / "gitdir")
            if backlink is not None:
                add(backlink.parent)
    return candidates


def _run_witness_git(witness, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        done = subprocess.run(
            ["git", "-C", str(witness), *args],
            capture_output=True, encoding="utf-8", errors="replace",
            timeout=WITNESS_GIT_TIMEOUT, env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _query_witness(witness):
    """Query a trusted witness for resolved worktree paths and git common dir."""
    wt_out = _run_witness_git(witness, "worktree", "list", "--porcelain")
    cd_out = _run_witness_git(witness, "rev-parse", "--git-common-dir")
    if wt_out is None or not cd_out or not cd_out.strip():
        return None
    listed_keys = set()
    for line in wt_out.splitlines():
        if line.startswith("worktree "):
            wt_path = line[len("worktree "):]
            resolved = _resolve_relative(wt_path, witness) if wt_path else None
            if resolved is not None:
                listed_keys.add(_norm_key(resolved))
    common = _resolve_relative(cd_out.strip(), witness)
    return (listed_keys, common) if common is not None else None


def _verify_worktree_link(root, listed_keys, common):
    """Confirm root is listed by witness and satisfies the two-way gitdir invariant."""
    if not _is_plain_dot_git(root):
        return False
    dot_git = root / ".git"
    try:
        if _norm_key(root) not in listed_keys:
            return False
        if dot_git.is_file():
            target = _read_path_file(dot_git, prefix="gitdir:", forbid_symlink=True)
            if target is None or not target.is_dir():
                return False
            if _norm_key(target.parent) != _norm_key(common / "worktrees"):
                return False
            backlink = _read_path_file(target / "gitdir")
            return backlink is not None and _norm_key(backlink) == _norm_key(dot_git)
        if dot_git.is_dir():
            return _norm_key(dot_git) == _norm_key(common)
    except (OSError, RuntimeError):
        return False
    return False


def is_trusted_workspace(root):
    """True when root matches trustedWorkspaces exactly or passes two-way worktree check."""
    if root is None:
        return False
    root = Path(root)
    trusted = _load_trusted_workspaces()
    if not trusted:
        return False
    try:
        if _norm_key(root) in trusted:
            return True
    except (OSError, RuntimeError):
        return False
    hint_common = _hint_common_dir(root) if _is_plain_dot_git(root) else None
    if hint_common is None:
        return False
    attempted, failures = 0, 0
    for witness in _candidate_witnesses(hint_common, trusted)[:MAX_WITNESS_CALLS]:
        attempted += 1
        info = _query_witness(witness)
        if info is None:
            failures += 1
            continue
        listed, common = info
        if _norm_key(witness) != _norm_key(common) and not _verify_worktree_link(witness, listed, common):
            continue
        if _verify_worktree_link(root, listed, common):
            return True
    if attempted > 0 and failures == attempted:
        print(WITNESS_FAIL_NOTICE, file=sys.stderr)
    return False
