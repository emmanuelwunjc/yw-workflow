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
PIPE_FILTER_CMDS = frozenset("head tail wc nl grep egrep fgrep jq cut tr cat more".split())


def expand_path_text(raw_path):
    """Expand ~, $HOME, and ${HOME} without resolving symlinks."""
    text = raw_path.strip() if isinstance(raw_path, str) else ""
    if not text:
        return ""
    home_str = str(Path.home())
    text = text.replace("${HOME}", home_str).replace("$HOME", home_str)
    return home_str + text[1:] if (text == "~" or text.startswith("~/")) else text


def _is_under(path, root):
    return path is not None and root is not None and (path == root or root in path.parents)


def _code_root():
    return (Path.home() / "code").resolve()


def _skill_install_roots():
    h = Path.home()
    return tuple((h / p).resolve() for p in (".claude/skills", ".agents/skills", ".claude/plugins", ".gemini/antigravity-cli/builtin/skills"))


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
            # Reject '..' anywhere after a non-'..' segment (or from inside a skill cwd) to block cross-prefix escape.
            if ".." in raw_parts:
                seen_real = any(p in ("skills", ".agents", ".claude") for p in Path(str(base_cwd or "")).parts)
                for part in raw_parts:
                    if part == ".." and seen_real:
                        return False
                    if part not in ("", ".", ".."):
                        seen_real = True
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
    if _is_brain_system_generated_read(raw_path, resolved) or any(_is_under(resolved, r) for r in _skill_install_roots()) or _is_orca_resource_skill(resolved):
        return True
    yw_root = (_code_root() / "yw-workflow").resolve()
    if _is_under(resolved, yw_root / "skills") or (_is_under(resolved, yw_root) and resolved.name == "SKILL.md"):
        return True
    if is_lexical_bot_skill(raw_path, bot_dir, base_cwd):
        return (
            _is_under(resolved, bot_dir) or _is_under(resolved, yw_root / "skills")
            or _is_under(resolved, yw_root / "orca" / "loop")
            or any(_is_under(resolved, r) for r in _skill_install_roots()) or _is_orca_resource_skill(resolved)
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
    sub, sub2 = (args[0] if args else ""), (args[1] if len(args) > 1 else "")
    return (
        sub in ("bot", "orchestration")
        or (sub == "worktree" and sub2 in ORCA_WORKTREE_SUBS)
        or (sub == "terminal" and sub2 in ORCA_TERMINAL_SUBS)
        or (sub == "skills" and sub2 in ORCA_SKILLS_SUBS)
    )


def is_allowlisted_gh(args):
    """True for gh coordination subcommands (issue, pr, run, workflow, label list, api)."""
    _, pos = _scan_posix_args(args, {"R"}, {"--repo", "--hostname"})
    if not pos:
        return False
    sub = pos[0]
    return sub == "api" or (sub in GH_COORD_SUBS and len(pos) >= 2 and pos[1] in GH_COORD_SUBS[sub])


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


YQ_VAL_SHORTS = frozenset({"f", "o", "p", "I", "s"})
YQ_VAL_LONGS = frozenset({
    "--from-file", "--output-format", "--input-format", "--indent", "--split-exp", "--split-exp-file",
})
SORT_VAL_SHORTS = frozenset({"o", "k", "t", "T", "S"})
SORT_VAL_LONGS = {
    "--output": 3, "--key": 3, "--field-separator": 5, "--files0-from": 5, "--temporary-directory": 3,
    "--buffer-size": 4, "--batch-size": 4, "--compress-program": 4, "--parallel": 3, "--random-source": 12, "--sort": 4,
}
UNIQ_VAL_SHORTS = frozenset({"f", "s", "w"})
UNIQ_VAL_LONGS = {"--skip-fields": 8, "--skip-chars": 8, "--check-chars": 4}


def _resolve_long(name, long_val):
    if not isinstance(long_val, dict):
        return name
    hits = [f for f, n in long_val.items() if len(name) >= n and f.startswith(name)]
    return hits[0] if len(hits) == 1 else name


def _scan_posix_args(args, short_val, long_val, obsolete_plus=False):
    """Walk POSIX/GNU options -> (flags, positionals), stopping option parsing at '--'."""
    flags, pos, i = [], [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            pos.extend(args[i + 1:])
            break
        if obsolete_plus and len(a) > 1 and a[0] == "+" and a[1:].isascii() and a[1:].isdigit():
            i += 1
            continue
        if a.startswith("--"):
            raw_name, has_eq, eq_val = a.partition("=")[0], "=" in a, a.partition("=")[2]
            name, val = _resolve_long(raw_name, long_val), (eq_val if has_eq else None)
            if not has_eq and name in long_val and i + 1 < len(args):
                val = args[i + 1]
                i += 1
            flags.append((name, val, True))
        elif a.startswith("-") and a != "-":
            for j in range(1, len(a)):
                ch = a[j]
                if ch in short_val:
                    rest = a[j + 1:]
                    val = rest[1:] if rest.startswith("=") else rest
                    if not val and i + 1 < len(args):
                        val = args[i + 1]
                        i += 1
                    flags.append(("-" + ch, val or None, False))
                    break
                if j + 1 < len(a) and a[j + 1] == "=":
                    flags.append(("-" + ch, a[j + 2:] or None, False))
                    break
                flags.append(("-" + ch, None, False))
        else:
            pos.append(a)
        i += 1
    return flags, pos


def _yq_truthy(val):
    return val is None or val.strip().lower() not in {"false", "0", "f"}


def mutating_write_targets(base, args):
    """Return write target paths for yq -i, sort -o, or two-operand uniq, else None."""
    if base == "yq":
        flags, pos = _scan_posix_args(args, YQ_VAL_SHORTS, YQ_VAL_LONGS)
        return pos if any(n in ("-i", "--inplace", "--in-place") and _yq_truthy(v) for n, v, _ in flags) else None
    if base == "uniq":
        _, pos = _scan_posix_args(args, UNIQ_VAL_SHORTS, UNIQ_VAL_LONGS, obsolete_plus=True)
        return [pos[1]] if len(pos) >= 2 else None
    if base == "sort":
        flags, _ = _scan_posix_args(args, SORT_VAL_SHORTS, SORT_VAL_LONGS)
        return [val for name, val, _ in flags if name in ("-o", "--output") and val] or None
    return None
