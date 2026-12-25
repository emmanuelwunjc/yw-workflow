"""Find the folder whose repo settings hook.py reads for a call."""
import os
import subprocess
from pathlib import Path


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
