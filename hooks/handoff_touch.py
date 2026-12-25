#!/usr/bin/env python3
"""Has the handoff been written lately? One answer, shared by two hooks.

handoff-freshness.py asks it about the last 8 hours. context-handoff.py asks
it about the time since its wind-down notice. Both must agree on what counts,
so the test lives here once.

Counts as written: a non-merge commit newer than `since` that changes
docs/HANDOFF.md, or an uncommitted change to it in the working tree, a new
untracked file included. The commit must be in HEAD's history, or with
all_refs=True on any ref (another branch or worktree, a fetched one, a stash).
handoff-freshness.py judges trunk by trunk's own history, so it keeps HEAD.
context-handoff.py asks whether anyone wrote the handoff after its notice, so
it passes all_refs=True.

Cannot count: a branch's `## Handoff notes` in its PR body, since seeing that
needs the network and a hook must work offline; and anything outside a git
repo, since there is no history to ask.

git runs in the process's working directory, which is the session's.
"""
import fnmatch
import posixpath
import re
import subprocess
import sys

try:
    import handrail_config
except Exception:  # missing or broken config module falls back to defaults
    handrail_config = None
try:
    from handoff_merge import merge_status
except Exception:  # missing or broken helper fails open
    merge_status = None

HANDOFF = "docs/HANDOFF.md"
_SAFE_PATH = re.compile(r"[A-Za-z0-9._/-]{1,200}")


def git(*args: str, check: bool = False) -> str:
    """git's stdout, or "" when it fails or takes over 15s. With check=True a
    failure raises RuntimeError with the reason instead, for a caller that
    must tell "nothing found" from "could not look"."""
    try:
        out = subprocess.run(
            ["git", *args], capture_output=True, encoding="utf-8", errors="replace", timeout=15
        )
    except Exception as exc:
        if check:
            raise RuntimeError("git %s: %s" % (args[0], exc)) from exc
        return ""
    if out.returncode == 0:
        return out.stdout
    if check:
        raise RuntimeError("git %s exited %d: %s"
                           % (args[0], out.returncode, out.stderr.strip()))
    return ""


def touched_since(since: str, all_refs: bool = False,
                  handoff_path: str = HANDOFF) -> bool:
    """`since` is anything `git log --since` takes: "8.hours", "@1790000000"."""
    refs = ["--all"] if all_refs else []
    for sha in git("log", *refs, "--since=" + since, "--pretty=%H",
                   "--no-merges").split():
        if any(f == handoff_path
               for f in git("show", "--no-show-signature", "--name-only", "-z", "--pretty=", sha).split("\0")):
            return True
    # ponytail: an uncommitted edit carries no time, so one made before `since`
    # counts too. Compare the file's mtime if that ever matters.
    return bool(git("status", "--porcelain", "--untracked-files=all", "--",
                    ":(top)" + handoff_path).strip())


def valid_handoff_path(raw) -> str:
    """Relative handoff path in the repo, or HANDOFF when unset or unsafe."""
    if not isinstance(raw, str):
        return HANDOFF
    p = raw.strip()
    while p.startswith("./"):
        p = p[2:]
    if (not _SAFE_PATH.fullmatch(p) or p.startswith("/")
            or p.endswith("/") or ".." in p.split("/")):
        return HANDOFF
    if p.split("/")[-1] == ".":
        return HANDOFF
    norm = posixpath.normpath(p)
    if (not norm or norm == "." or norm.startswith("/")
            or ".." in norm.split("/")):
        return HANDOFF
    return norm


def _match_glob(path: str, pat: str) -> bool:
    segs, pats = path.split("/"), pat.split("/")
    m, n = len(segs), len(pats)
    dp = [False] * (n + 1)
    dp[n] = True
    for j in range(n - 1, -1, -1):
        if pats[j] == "**":
            dp[j] = dp[j + 1]
    for i in range(m - 1, -1, -1):
        nxt = [False] * (n + 1)
        for j in range(n - 1, -1, -1):
            if pats[j] == "**":
                nxt[j] = nxt[j + 1] or dp[j]
            elif fnmatch.fnmatchcase(segs[i], pats[j]):
                nxt[j] = dp[j + 1]
        dp = nxt
    return dp[0]


def _normalize_allow_pat(raw: str) -> str:
    """Normalize a stray_allowlist pattern while preserving any trailing slash."""
    pat = raw.strip()
    trailing = pat.endswith("/")
    while pat.startswith("/") or pat.startswith("./"):
        pat = pat[1:] if pat.startswith("/") else pat[2:]
    segs = [s for s in pat.split("/") if s not in ("", ".")]
    if not segs:
        return ""
    return "/".join(segs) + ("/" if trailing else "")


def is_stray_allowed(path: str, allowlist) -> bool:
    """True when a repo-relative path matches any entry in stray_allowlist."""
    for raw in allowlist or ():
        if not isinstance(raw, str):
            continue
        pat = _normalize_allow_pat(raw)
        if not pat:
            continue
        has_glob = any(c in pat for c in "*?[")
        if not has_glob:
            if pat.endswith("/") and path.startswith(pat):
                return True
            if path == pat or path.startswith(pat + "/"):
                return True
        else:
            if pat.endswith("/"):
                pat += "*/**"
            if _match_glob(path, pat):
                return True
    return False


def handoff_policy():
    """Return (freshness_on, shape_on, handoff_path, stray_allowlist)."""
    if handrail_config is None:
        return True, True, HANDOFF, []
    try:
        cfg = handrail_config.load()
    except Exception as exc:
        sys.stderr.write(
            "handrail: config unreadable (%s), enforcing handoff defaults\n"
            % handrail_config.safe_error(exc)
        )
        return True, True, HANDOFF, []
    freshness_on = cfg.enabled("handoff_freshness")
    shape_on = cfg.enabled("handoff_shape")
    path = valid_handoff_path(cfg.value("handoff", "path"))
    raw_allow = cfg.value("handoff", "stray_allowlist")
    if isinstance(raw_allow, list):
        allow = [s for s in raw_allow if isinstance(s, str)]
    else:
        sys.stderr.write("handrail: [handoff] stray_allowlist must be a list of strings\n")
        allow = []
    return freshness_on, shape_on, path, allow


def in_repo() -> bool:
    return bool(git("rev-parse", "--show-toplevel").strip())


def session_merged_pr(transcript_path, branch_prefix: str = "docs/handoff-") -> bool:
    """True when the session transcript ran a non-failed `gh pr merge` call."""
    return bool(merge_status and merge_status(transcript_path, branch_prefix)[0])


def unhanded_off_merge(transcript_path, branch_prefix: str = "docs/handoff-") -> bool:
    """True when `gh pr merge` ran with no later docs/handoff-* branch made."""
    return bool(merge_status and merge_status(transcript_path, branch_prefix)[1])


def merge_block_reason(handoff_path: str = HANDOFF,
                       branch_prefix: str = "docs/handoff-") -> str:
    """Stop block reason when a session merged a PR without a handoff pass."""
    return (
        f"BLOCKED: this session ran `gh pr merge` and has not created a "
        f"`{branch_prefix}*` branch after the merge.\n\n"
        f"Run the handoff pass now on a `{branch_prefix}*` branch "
        f"(load the yw-workflow:handoff skill): send each line of the merged "
        f"PR's `## Handoff notes` to its home and rewrite `## Now` and "
        f"`## Next` in `{handoff_path}`.\n"
        f"Deliberate skip: SKIP_HANDOFF_CHECK=1"
    )
