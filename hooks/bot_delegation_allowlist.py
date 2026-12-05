#!/usr/bin/env python3
"""Allow-list helpers for bot skill reads, coordination scripts, gh, and pipes."""
import os
from pathlib import Path

ALLOWLIST_SCRIPTS = ("/skills/slack-post/post.sh", "/skills/needs-you/ask.sh")
ORCA_WORKTREE_SUBS = frozenset({"ps", "create", "set", "rm"})
ORCA_TERMINAL_SUBS = frozenset({"close", "list", "read", "status", "switch", "show", "wait"})
ORCA_SKILLS_SUBS = frozenset({"get", "list"})
GH_COORD_SUBS = {
    "issue": frozenset({"list", "view", "edit", "develop", "create", "comment", "close", "reopen", "status"}),
    "pr": frozenset({"list", "view", "checks", "diff", "status", "comment", "review", "edit", "merge", "ready", "close"}),
    "run": frozenset({"list", "view"}),
    "workflow": frozenset({"run", "list", "view"}),
    "label": frozenset({"list"}),
}
PIPE_FILTER_CMDS = frozenset(
    "head tail wc nl grep egrep fgrep rg jq uniq cut tr cat less more".split()
)


def expand_path_text(raw_path):
    """Expand ~, $HOME, and ${HOME} without resolving symlinks."""
    if not isinstance(raw_path, str):
        return ""
    text = raw_path.strip()
    if not text:
        return ""
    home_str = str(Path.home())
    text = text.replace("${HOME}", home_str).replace("$HOME", home_str)
    if text == "~":
        return home_str
    if text.startswith("~/"):
        return home_str + text[1:]
    return text


def _is_under(path, root):
    return path is not None and root is not None and (path == root or root in path.parents)


def _code_root():
    return (Path.home() / "code").resolve()


def _skill_install_roots():
    home = Path.home()
    return (
        (home / ".claude" / "skills").resolve(),
        (home / ".agents" / "skills").resolve(),
        (home / ".claude" / "plugins").resolve(),
        (home / ".gemini" / "antigravity-cli" / "builtin" / "skills").resolve(),
    )


def _is_orca_resource_skill(resolved):
    orca_res = Path("/Applications/Orca.app/Contents/Resources").resolve()
    if not _is_under(resolved, orca_res):
        return False
    return "skills" in resolved.relative_to(orca_res).parts


def is_lexical_bot_skill(raw_path, bot_dir, base_cwd, only_skills=False):
    """True when raw_path lexically stays under bot skill dirs without '..' escape."""
    text = expand_path_text(raw_path).replace("\\", "/")
    if not text or bot_dir is None:
        return False
    try:
        if os.path.isabs(text):
            joined = text
        else:
            base = Path(base_cwd).resolve() if base_cwd else bot_dir
            joined = os.path.join(str(base), text)
        lex = Path(os.path.normpath(joined))
    except OSError:
        return False
    subs = (("skills",),) if only_skills else (("skills",), (".agents", "skills"), (".claude", "skills"))
    raw_parts = Path(text).parts
    for sub in subs:
        slen = len(sub)
        for idx in range(len(lex.parts) - slen + 1):
            if lex.parts[idx : idx + slen] != sub:
                continue
            try:
                if Path(*lex.parts[:idx]).resolve() != bot_dir:
                    continue
            except OSError:
                continue
            # Reject '..' inside or after the first matched skill prefix so symlinks cannot escape.
            if ".." in raw_parts:
                s_idx = next(
                    (i for i in range(len(raw_parts) - slen + 1) if raw_parts[i : i + slen] == sub),
                    None,
                )
                if s_idx is None:
                    s_idx = next((i for i, part in enumerate(raw_parts) if part == "skills"), None)
                    step = 1
                else:
                    step = slen
                if s_idx is None or any(p == ".." for p in raw_parts[s_idx + step:]):
                    return False
            return True
    return False


def _is_brain_system_generated_read(raw_path, resolved):
    """True for read-only agy truncated outputs under brain/*/.system_generated/**."""
    if resolved is None:
        return False
    norm = expand_path_text(raw_path).replace("\\", "/")
    if norm and ".." in norm.split("/"):
        return False
    brain_root = (Path.home() / ".gemini" / "antigravity-cli" / "brain").resolve()
    if not _is_under(resolved, brain_root):
        return False
    rel = resolved.relative_to(brain_root)
    return len(rel.parts) >= 2 and rel.parts[1] == ".system_generated"


def is_allowlisted_skill_read(raw_path, resolved, bot_dir, base_cwd):
    """True for read-only installed/system skills, yw-workflow skill docs, bot skills, and brain outputs."""
    if resolved is None:
        return False
    if _is_brain_system_generated_read(raw_path, resolved):
        return True
    if any(_is_under(resolved, root) for root in _skill_install_roots()):
        return True
    if _is_orca_resource_skill(resolved):
        return True
    yw_root = (_code_root() / "yw-workflow").resolve()
    if _is_under(resolved, yw_root / "skills") or (
        _is_under(resolved, yw_root) and resolved.name == "SKILL.md"
    ):
        return True
    if is_lexical_bot_skill(raw_path, bot_dir, base_cwd):
        return (
            _is_under(resolved, bot_dir)
            or _is_under(resolved, yw_root / "skills")
            or _is_under(resolved, yw_root / "orca" / "loop")
            or any(_is_under(resolved, root) for root in _skill_install_roots())
            or _is_orca_resource_skill(resolved)
        )
    return False


def is_allowlisted_script(raw_arg, base_cwd, bot_dir, resolve_path):
    """True for bot coordination scripts under <bot_dir>/skills/** and ~/code/yw-workflow/orca/loop/**."""
    if not raw_arg:
        return False
    norm = raw_arg.replace("\\", "/")
    if ".." in norm.split("/"):
        return False
    res = resolve_path(raw_arg, base_cwd)
    if any(norm.endswith(s) or norm == s.lstrip("/") for s in ALLOWLIST_SCRIPTS):
        return True
    if res is not None and any(res.as_posix().endswith(s) for s in ALLOWLIST_SCRIPTS):
        return True
    yw_root = (_code_root() / "yw-workflow").resolve()
    yw_loop = (yw_root / "orca" / "loop").resolve()
    if res is not None and _is_under(res, yw_loop) and res != yw_loop:
        return True
    if is_lexical_bot_skill(raw_arg, bot_dir, base_cwd, only_skills=True):
        return res is not None and (
            _is_under(res, bot_dir)
            or _is_under(res, yw_root / "skills")
            or _is_under(res, yw_loop)
        )
    return False


def is_allowlisted_orca(args):
    """True for allowlisted orca bot/orchestration/worktree/terminal/skills subcommands."""
    sub = args[0] if args else ""
    sub2 = args[1] if len(args) > 1 else ""
    if sub in ("bot", "orchestration"):
        return True
    if sub == "worktree":
        return sub2 in ORCA_WORKTREE_SUBS
    if sub == "terminal":
        return sub2 in ORCA_TERMINAL_SUBS
    if sub == "skills":
        return sub2 in ORCA_SKILLS_SUBS
    return False


def is_allowlisted_gh(args):
    """True for gh coordination subcommands (issue, pr, run, workflow, label list, api)."""
    pos, i = [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            pos.extend(args[i + 1:])
            break
        if a in ("-R", "--repo", "--hostname") and i + 1 < len(args):
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        pos.append(a)
        i += 1
    if not pos:
        return False
    sub = pos[0]
    if sub == "api":
        return True
    if sub in GH_COORD_SUBS and len(pos) >= 2:
        return pos[1] in GH_COORD_SUBS[sub]
    return False


def is_safe_pipe_filter(args, seg_cwd, bot_dir, resolve_path, is_read_allowlisted):
    """Classify a piped read-only filter segment -> 'allowlist'|'repo_read'|'other'."""
    croot = _code_root()
    if _is_under(resolve_path(".", seg_cwd), croot):
        return "repo_read"
    candidates, i = [], 0
    while i < len(args):
        a = args[i]
        if a in ("-n", "-c", "-m", "-A", "-B", "-C", "-L", "-d") and i + 1 < len(args) and args[i + 1].isdigit():
            i += 2
            continue
        if a.startswith("-f") and len(a) > 2:
            candidates.append(a[2:])
            i += 1
            continue
        if a.startswith("--from-file="):
            candidates.append(a.split("=", 1)[1])
            i += 1
            continue
        if a in ("-f", "--from-file") and i + 1 < len(args):
            candidates.append(args[i + 1])
            i += 2
            continue
        if not a.startswith("-"):
            candidates.append(a)
        i += 1

    for cand in candidates:
        res = resolve_path(cand, seg_cwd)
        explicit_path = (
            cand.startswith(("/", "~/", "$HOME/", "${HOME}/", "./", "../"))
            or cand in ("~", "..")
        )
        if explicit_path or (res is not None and res.exists()):
            if is_read_allowlisted(cand, res, bot_dir, seg_cwd):
                continue
            if _is_under(res, croot):
                return "repo_read"
            return "other"
    return "allowlist"


def classify_read_cmd(args, seg_cwd, bot_dir, resolve_path, is_read_allow, out_allow):
    """Classify a READ_CMDS segment -> 'allowlist'|'repo_read'|'other'."""
    croot = _code_root()
    paths = [a for a in args if not a.startswith("-")]
    in_code_cwd = _is_under(resolve_path(".", seg_cwd), croot)
    non_allow = [p for p in paths if not is_read_allow(p, resolve_path(p, seg_cwd), bot_dir, seg_cwd)]
    if (in_code_cwd and not (paths and not non_allow)) or any(
        _is_under(resolve_path(p, seg_cwd), croot) for p in non_allow
    ):
        return "repo_read"
    if (paths and not non_allow) or (
        not paths and (out_allow or is_read_allow(".", resolve_path(".", seg_cwd), bot_dir, seg_cwd))
    ):
        return "allowlist"
    return "other"


def mutating_write_targets(base, args):
    """Return write target paths for yq -i or sort -o, or None when read-only."""
    if base == "yq":
        for a in args:
            if a == "--":
                break
            if a in ("-i", "--inplace", "--in-place") or (a.startswith("-") and not a.startswith("--") and "i" in a[1:]):
                return [x for x in args if not x.startswith("-")]
        return None
    if base != "sort":
        return None
    targets, i = [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            break
        if a in ("-o", "--output") and i + 1 < len(args):
            targets.append(args[i + 1])
            i += 2
        elif a.startswith("--output="):
            targets.append(a.split("=", 1)[1])
            i += 1
        elif a.startswith("-") and not a.startswith("--") and "o" in a[1:]:
            after = a.split("o", 1)[1]
            targets.append(after if after else (args[i + 1] if i + 1 < len(args) else ""))
            i += 1 if after else 2
        else:
            i += 1
    return [t for t in targets if t] or None
