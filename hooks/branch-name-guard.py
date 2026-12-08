#!/usr/bin/env python3
"""PreToolUse(Bash) hook: block non-conforming branch names before creation or push.

Reads the allowed pattern, slug bounds, and exceptions exclusively from
hooks/branch_names.json (no copies in code). Checks:
  - git checkout -b / -B / --orphan
  - git switch -c / -C / --create / --force-create / --orphan
  - git branch <new> / -m / -M / -c / -C
  - git worktree add -b / -B / --orphan
  - git push of a new branch (allows pushing branches already on the remote)
  - gh issue develop --name (and blocks omitting --name without --list)
  - orca worktree create (requires --branch matching the branch format)

`repo_exceptions` in the same file lets named repos keep an old form for a time.
The repo is read from -R, --branch-repo, GH_REPO or the folder's remote URL. For
`orca worktree create --repo <name or id>` it is read from `orca repo show`.

Known misses: branches made inside external scripts, git wrappers/aliases,
or subprocess calls inside python3 -c / ssh. Switch: `[rules] branch_name_guard`.
"""
import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_FILE = HERE / "branch_names.json"
sys.path.insert(0, str(HERE))
try:
    import handrail_config
except Exception:
    handrail_config = None

OPERATORS = set(";&|()<>\n")
HEREDOC = re.compile(
    r"^(?P<head>[^\n]*?)<<-?\s*[\\'\"]?(?P<tag>\w+)['\"]?(?P<tail>[^\n]*)\n"
    r"(?P<body>.*?)^\s*(?P=tag)\s*$",
    re.M | re.S,
)
SHELLS = ("bash", "sh", "zsh")
SHELL_C = re.compile(r"^-[a-z]*c$")
KEYWORDS = ("!", "{", "}", "if", "then", "elif", "else", "fi", "while", "until", "do", "done")
WRAPPERS = ("env", "timeout", "time", "nohup", "command", "exec", "xargs", "sudo", "nice", "caffeinate")
ASSIGNMENT = re.compile(r"^([A-Za-z_]\w*)=(.*)$")
ORCA_VAR = re.compile(r"^\$\{?ORCA_CLI_COMMAND\b")
VAR_REF = re.compile(r"\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))")
TRIGGER_HINT = re.compile(r"\b(?:git|gh|orca)\b|ORCA_CLI_COMMAND")

_GIT_VFLAGS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--exec-path", "--config-env"}
_BRANCH_LIST_FLAGS = {
    "-d", "-D", "--delete", "-l", "--list", "-a", "--all", "-r", "--remotes",
    "--show-current", "--edit-description", "--unset-upstream", "-u",
    "--set-upstream-to", "--merged", "--no-merged", "--contains",
    "--no-contains", "--points-at", "--sort", "--format", "-h", "--help",
}
_BRANCH_LIST_PFX = ("--set-upstream-to=", "--merged=", "--no-merged=", "--contains=", "--no-contains=", "--points-at=", "--sort=", "--format=")
_BRANCH_MOVE_FLAGS = {"-m", "-M", "--move", "-c", "-C", "--copy"}
_PUSH_VFLAGS = {"-o", "--push-option", "--receive-pack", "--exec", "--repo"}


def build_spec(data):
    types_alt = "|".join(re.escape(t) for t in data["types"])
    ticket = data["ticket_pattern"]
    s = data["slug"]
    w1, w = s["word_first_pattern"], s["word_pattern"]
    rmin, rmax = int(s["min_words"]) - 1, int(s["max_words"]) - 1
    pattern = re.compile(rf"^(?:{types_alt})/(?:{ticket}-)?(?P<slug>{w1}(?:-{w}){{{rmin},{rmax}}})$")
    return {
        "pattern": pattern,
        "max_slug_len": int(s["max_length"]),
        "exceptions": list(data["exceptions"]),
        "repo_exceptions": {k.lower(): v for k, v in data.get("repo_exceptions", {}).items()},
        "format_help": data["format_help"],
        "example": data["example"],
    }


def load_spec(path=DATA_FILE):
    return build_spec(json.loads(path.read_text(encoding="utf-8")))


def is_valid_branch(name, spec):
    if not name or "$" in name:
        return False
    if any(fnmatch.fnmatchcase(name, pat) for pat in spec["exceptions"]):
        return True
    m = spec["pattern"].match(name)
    return bool(m and len(m.group("slug")) <= spec["max_slug_len"])


def _slug(repo):
    """owner/name, lowercased, from owner/name, HOST/owner/name or a remote URL."""
    parts = re.split(r"[/:]", (repo or "").rstrip("/").removesuffix(".git"))
    return "/".join(parts[-2:]).lower()


def _remote_slug(cwd, remote="origin"):
    if re.search(r"[/:]", remote):
        return _slug(remote)
    res = _git_out(cwd, "config", "--get", f"remote.{remote}.url")  # raw: no insteadOf rewrite
    return _slug(res.stdout.strip()) if res and res.returncode == 0 else ""


def _orca_slug(selector, cwd):
    """The repo Orca itself would pick for `--repo <selector>`; "" when it cannot say."""
    try:
        res = subprocess.run(["orca", "repo", "show", "--repo", selector, "--json"],
                             capture_output=True, text=True, timeout=5, cwd=cwd if os.path.isdir(cwd) else None)
        return _slug(json.loads(res.stdout)["result"]["repo"]["gitRemoteIdentity"]["remoteUrl"])
    except Exception:
        return ""


def _allowed(name, spec, repo):
    """A valid name, or one that this repo's own exception list allows. `repo` is read only then."""
    if is_valid_branch(name, spec):
        return True
    if not spec["repo_exceptions"]:
        return False
    return any(re.fullmatch(p, name) for p in spec["repo_exceptions"].get(repo(), []))


def format_block(reason, spec):
    return f"Blocked: {reason} Allowed format: {spec['format_help']}, e.g. {spec['example']}."


def _closing(text, i):
    depth, quote = 1, None
    while i < len(text):
        ch = text[i]
        if ch == "\\" and quote != "'":
            i += 1
        elif quote == '"' and text.startswith("$(", i):
            i = _closing(text, i + 2)
        elif quote:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in "()":
            depth += 1 if ch == "(" else -1
            if not depth:
                return i
        i += 1
    return len(text)


def _backtick(text, i):
    while i < len(text) and text[i] != "`":
        i += 2 if text[i] == "\\" else 1
    return min(i, len(text))


def _scan_substitutions(text):
    out, bodies, quote, i = [], [], None, 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and quote != "'":
            out.append(text[i:i + 2])
            i += 2
            continue
        opener = "$(" if text.startswith("$(", i) else "`" if ch == "`" else None
        if quote != "'" and opener:
            start = i + len(opener)
            end = _closing(text, start) if opener == "$(" else _backtick(text, start)
            bodies.append(text[start:end])
            out.append("$_")
            i = end + 1
            continue
        if quote:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (not i or text[i - 1] in " \t\n;&|()"):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
            continue
        out.append(ch)
        i += 1
    return "".join(out), bodies


def _reads_shell(head):
    words = re.sub(r"\d*>>?\s*\S+", " ", re.split(r"[;|&(]", head)[-1]).split()
    for w in words:
        if w in KEYWORDS or ASSIGNMENT.match(w):
            continue
        if os.path.basename(w) in SHELLS:
            return True
        if os.path.basename(w) not in WRAPPERS:
            return False
    return False


def _tokenize(text):
    lexer = shlex.shlex(text, posix=True, punctuation_chars="".join(OPERATORS))
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def _segments(words):
    cur = []
    for w in words:
        if w and set(w) <= OPERATORS:
            yield cur
            cur = []
        else:
            cur.append(w)
    yield cur


def _expand(val, env_vars):
    if "$" not in val:
        return val
    return VAR_REF.sub(lambda m: env_vars.get(m.group(1) or m.group(2), m.group(0)), val)


def _resolve_dir(base, target):
    if not target or "$" in target:
        return base
    p = os.path.expanduser(target)
    return os.path.normpath(p if os.path.isabs(p) else os.path.join(base, p))


def _unwrap(segment, cwd, env_vars):
    i, cmd_cwd = 0, cwd
    while i < len(segment):
        w = segment[i]
        if w in KEYWORDS:
            i += 1
            continue
        m = ASSIGNMENT.match(w)
        if m:
            env_vars[m.group(1)] = _expand(m.group(2), env_vars)
            i += 1
            continue
        base = os.path.basename(w)
        if base in WRAPPERS:
            i += 1
            while i < len(segment):
                opt = segment[i]
                if base == "env" and ASSIGNMENT.match(opt):
                    i += 1
                    continue
                if opt == "--":
                    i += 1
                    break
                if not opt.startswith("-") or opt == "-":
                    break
                i += 1
                if base == "env" and opt in ("-C", "--chdir") and i < len(segment):
                    cmd_cwd = _resolve_dir(cmd_cwd, _expand(segment[i], env_vars))
                    i += 1
                elif base == "env" and opt.startswith("--chdir="):
                    cmd_cwd = _resolve_dir(cmd_cwd, _expand(opt.split("=", 1)[1], env_vars))
                elif (base == "env" and opt in ("-u", "--unset")) or (base == "exec" and opt == "-a") or (base == "nice" and opt in ("-n", "--adjustment")):
                    i += 1
            continue
        return segment[i:], cmd_cwd
    return [], cmd_cwd


def _short_bundle_value(args, i, targets):
    arg = args[i]
    if not (arg.startswith("-") and not arg.startswith("--") and len(arg) >= 2):
        return None, i
    for idx, ch in enumerate(arg[1:], 1):
        if ch in targets:
            rest = arg[idx + 1:]
            if rest:
                return rest, i + 1
            if i + 1 < len(args):
                return args[i + 1], i + 2
            return "", i + 1
    return None, i


def _check_checkout(args, spec):
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            break
        if a == "--orphan" and i + 1 < len(args):
            return args[i + 1]
        if a.startswith("--orphan="):
            return a.split("=", 1)[1]
        if a in ("--conflict", "--pathspec-from-file"):
            i += 2
            continue
        val, nxt = _short_bundle_value(args, i, ("b", "B"))
        if val is not None:
            return val
        i += 1
    return None


def _check_switch(args, spec):
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            break
        for flag in ("--create", "--force-create", "--orphan"):
            if a == flag and i + 1 < len(args):
                return args[i + 1]
            if a.startswith(flag + "="):
                return a.split("=", 1)[1]
        if a == "--conflict":
            i += 2
            continue
        val, nxt = _short_bundle_value(args, i, ("c", "C"))
        if val is not None:
            return val
        i += 1
    return None


def _check_branch(args):
    is_move = False
    pos, i = [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            pos.extend(args[i + 1:])
            break
        if a in _BRANCH_LIST_FLAGS or a.startswith(_BRANCH_LIST_PFX):
            return None
        if a in _BRANCH_MOVE_FLAGS:
            is_move = True
            i += 1
            continue
        if a.startswith("-") and not a.startswith("--") and len(a) > 1:
            if any(c in "dDlaru" for c in a[1:]):
                return None
            if any(c in "mMcC" for c in a[1:]):
                is_move = True
            i += 1
            continue
        if a.startswith("--"):
            i += 1
            continue
        pos.append(a)
        i += 1
    if not pos:
        return None
    return pos[-1] if is_move else pos[0]


def _check_worktree_add(args):
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            break
        if a == "--orphan" and i + 1 < len(args):
            return args[i + 1]
        if a.startswith("--orphan="):
            return a.split("=", 1)[1]
        if a == "--reason":
            i += 2
            continue
        val, nxt = _short_bundle_value(args, i, ("b", "B"))
        if val is not None:
            return val
        i += 1
    return None


def _git_out(cwd, *args, timeout=3):
    try:
        return subprocess.run(
            ["git", "-C", cwd, *args],
            capture_output=True, text=True, timeout=timeout,
        )
    except Exception:
        return None


def _current_branch(cwd):
    res = _git_out(cwd, "branch", "--show-current")
    return res.stdout.strip() if res and res.returncode == 0 else ""


def _default_remote(cwd, branch):
    res = _git_out(cwd, "config", "--get", f"branch.{branch}.remote")
    if res and res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip()
    res = _git_out(cwd, "config", "--get", "remote.pushDefault")
    if res and res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip()
    return "origin"


def _remote_exists(cwd, remote, branch, check_upstream=False):
    if not os.path.isdir(cwd):
        return False
    rem = remote or _default_remote(cwd, branch)
    if check_upstream:
        res = _git_out(cwd, "rev-parse", "--symbolic-full-name", f"{branch}@{{upstream}}")
        if res and res.returncode == 0 and res.stdout.strip() == f"refs/remotes/{rem}/{branch}":
            return True
    res = _git_out(cwd, "show-ref", "--verify", "--quiet", f"refs/remotes/{rem}/{branch}")
    if res and res.returncode == 0:
        return True
    res = _git_out(cwd, "ls-remote", "--heads", rem, f"refs/heads/{branch}", timeout=3)
    return bool(res and res.returncode == 0 and res.stdout.strip())


def _is_local_tag(cwd, name):
    if not os.path.isdir(cwd):
        return False
    res = _git_out(cwd, "show-ref", "--verify", "--quiet", f"refs/tags/{name}")
    return bool(res and res.returncode == 0)


def _check_push(args, cwd, env_vars, spec):
    pos, tags_only, all_branches, i = [], False, False, 0
    while i < len(args):
        a = args[i]
        if a == "--":
            pos.extend(args[i + 1:])
            break
        if a in ("-d", "--delete"):
            return None
        if a == "--tags":
            tags_only = True
        elif a in ("--all", "--mirror"):
            all_branches = True
        elif a in _PUSH_VFLAGS:
            i += 2
            continue
        elif a.startswith("-") and not a.startswith("--") and "d" in a[1:]:
            return None
        elif a.startswith("-"):
            pass
        else:
            pos.append(a)
        i += 1
    if all_branches:
        rem = _expand(pos[0], env_vars) if pos else "origin"
        res = _git_out(cwd, "for-each-ref", "--format=%(refname:short)", "refs/heads")
        if res and res.returncode == 0:
            for b in res.stdout.splitlines():
                if not _allowed(b, spec, lambda: _remote_slug(cwd, rem)) and not _remote_exists(cwd, rem, b, check_upstream=True):
                    return format_block(f"cannot push new branch '{b}' with no upstream on remote.", spec)
        return None
    if len(pos) <= 1:
        if tags_only:
            return None
        rem = _expand(pos[0], env_vars) if pos else ""
        cur = _current_branch(cwd)
        if (cur and not _allowed(cur, spec, lambda: _remote_slug(cwd, rem or _default_remote(cwd, cur)))
                and not _remote_exists(cwd, rem, cur, check_upstream=True)):
            return format_block(f"cannot push new branch '{cur}' with no upstream on remote.", spec)
        return None
    rem = _expand(pos[0], env_vars)
    for spec_arg in pos[1:]:
        ref = _expand(spec_arg, env_vars).lstrip("+")
        if ref.startswith(":"):
            continue
        src, dst = ref.split(":", 1) if ":" in ref else (ref, ref)
        if dst.startswith("refs/tags/"):
            continue
        if not dst.startswith("refs/heads/") and src == dst and _is_local_tag(cwd, src):
            continue
        dst = dst[len("refs/heads/"):] if dst.startswith("refs/heads/") else dst
        if dst == "HEAD":
            dst = _current_branch(cwd)
            if not dst:
                continue
        if not _allowed(dst, spec, lambda: _remote_slug(cwd, rem)):
            if not _remote_exists(cwd, rem, dst, check_upstream=(src == dst or src == "HEAD")):
                return format_block(f"cannot push new branch '{dst}' to remote '{rem}'.", spec)
    return None


def _check_git(args, cwd, env_vars, spec):
    i, cmd_cwd = 0, cwd
    while i < len(args):
        a = args[i]
        if a == "-C" and i + 1 < len(args):
            cmd_cwd = _resolve_dir(cmd_cwd, _expand(args[i + 1], env_vars))
            i += 2
        elif a.startswith("-C") and len(a) > 2:
            cmd_cwd = _resolve_dir(cmd_cwd, _expand(a[2:], env_vars))
            i += 1
        elif a in _GIT_VFLAGS:
            i += 2
        elif a.startswith("-"):
            i += 1
        else:
            break
    if i >= len(args):
        return None
    sub, rest = args[i], args[i + 1:]
    target = None
    if sub == "checkout":
        target = _check_checkout(rest, spec)
    elif sub == "switch":
        target = _check_switch(rest, spec)
    elif sub == "branch":
        target = _check_branch(rest)
    elif sub == "worktree" and rest and rest[0] == "add":
        target = _check_worktree_add(rest[1:])
    elif sub == "push":
        return _check_push(rest, cmd_cwd, env_vars, spec)
    if target is not None:
        resolved = _expand(target, env_vars)
        if not _allowed(resolved, spec, lambda: _remote_slug(cmd_cwd)):
            return format_block(f"branch name '{resolved}' does not conform.", spec)
    return None


def _flag(args, *names):
    """The value of the last `--flag v` or `--flag=v` among names, else None."""
    value = None
    for i, a in enumerate(args):
        if a in names and i + 1 < len(args):
            value = args[i + 1]
        elif a.split("=", 1)[0] in names and "=" in a:
            value = a.split("=", 1)[1]
    return value


def _check_gh(args, cwd, env_vars, spec):
    pos, i = [], 0
    while i < len(args) and len(pos) < 2:
        a = args[i]
        if a in ("-R", "--repo") and i + 1 < len(args):
            i += 2
        elif a.startswith("-"):
            i += 1
        else:
            pos.append(a)
            i += 1
    if tuple(pos) != ("issue", "develop"):
        return None
    rest = args[i:]
    if any(a in ("-l", "--list", "-h", "--help") for a in rest):
        return None
    name, j = None, 0
    while j < len(rest):
        a = rest[j]
        if a in ("-n", "--name") and j + 1 < len(rest):
            name = rest[j + 1]
            j += 2
            continue
        if a.startswith("--name="):
            name = a.split("=", 1)[1]
        elif a.startswith("-n") and len(a) > 2:
            name = a[2:]
        elif a in ("-b", "--base", "--branch-repo", "--worktree", "-R", "--repo"):
            j += 2
            continue
        j += 1
    if name is None:
        return format_block("gh issue develop requires --name <branch>.", spec)
    resolved = _expand(name, env_vars)
    # The branch is made in --branch-repo, else -R, else GH_REPO, else the repo of the folder.
    named = _flag(args, "--branch-repo") or _flag(args, "-R", "--repo") or env_vars.get("GH_REPO")
    if not _allowed(resolved, spec, lambda: _slug(_expand(named, env_vars)) if named else _remote_slug(cwd)):
        return format_block(f"branch name '{resolved}' does not conform.", spec)
    return None


def _check_orca(args, cwd, env_vars, spec):
    if tuple(args[:2]) != ("worktree", "create"):
        return None
    rest = args[2:]
    if any(a in ("-h", "--help") for a in rest):
        return None
    branch = None
    for i, a in enumerate(rest):
        if a == "--branch" and i + 1 < len(rest):
            branch = rest[i + 1]
        elif a.startswith("--branch="):
            branch = a.split("=", 1)[1]
    if branch is None:
        return format_block(
            "orca worktree create without --branch creates an unprefixed user branch that does not conform; pass --branch <branch>.",
            spec,
        )
    resolved = _expand(branch, env_vars)

    def repo():
        # Another server or a --project form names a repo that cannot be read here: no exception.
        if (_flag(rest, "--project", "--project-host-setup", "--pairing-code")
                or _flag(rest, "--environment") not in (None, "local")):
            return ""
        selector = _expand(_flag(rest, "--repo") or "", env_vars)
        if not selector or selector.startswith("path:"):
            return _remote_slug(_resolve_dir(cwd, selector.removeprefix("path:")))
        return "" if "$" in selector else _orca_slug(selector, cwd)

    if not _allowed(resolved, spec, repo):
        return format_block(f"branch name '{resolved}' does not conform.", spec)
    return None


def check_command(command, cwd, spec, depth=0, env_vars=None):
    if not TRIGGER_HINT.search(command):
        return None
    env_vars = {} if env_vars is None else env_vars
    text = command.replace("\\\n", " ")
    text = HEREDOC.sub(lambda m: m.group(0) if _reads_shell(m["head"]) else m["head"] + m["tail"], text)
    text, inner = _scan_substitutions(text)
    try:
        toks = _tokenize(text)
    except ValueError:
        return None
    cur_cwd = cwd
    for seg in _segments(toks):
        cmd_parts, eff_cwd = _unwrap(seg, cur_cwd, env_vars)
        if not cmd_parts:
            continue
        prog, args = cmd_parts[0], cmd_parts[1:]
        base = os.path.basename(prog)
        if base == "cd":
            if args and not args[0].startswith("-"):
                cur_cwd = _resolve_dir(cur_cwd, _expand(args[0], env_vars))
            continue
        if base == "git":
            err = _check_git(args, eff_cwd, env_vars, spec)
            if err:
                return err
        elif base == "gh":
            err = _check_gh(args, eff_cwd, env_vars, spec)
            if err:
                return err
        elif base == "orca" or ORCA_VAR.match(prog):
            err = _check_orca(args, eff_cwd, env_vars, spec)
            if err:
                return err
        if base in SHELLS:
            for j in range(len(args) - 1):
                if SHELL_C.match(args[j]):
                    inner.append(args[j + 1])
        elif base == "eval" and args:
            inner.append(" ".join(args))
    for body in inner:
        if depth < 3 and TRIGGER_HINT.search(body):
            err = check_command(body, cur_cwd, spec, depth + 1, env_vars)
            if err:
                return err
    return None


def _enabled():
    if handrail_config is None:
        return True
    try:
        return handrail_config.load().enabled("branch_name_guard")
    except Exception as exc:
        sys.stderr.write(f"handrail: config unreadable ({handrail_config.safe_error(exc)}), enforcing defaults\n")
        return True


def main():
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)
    if payload.get("tool_name") != "Bash":
        sys.exit(0)
    cmd = (payload.get("tool_input") or {}).get("command") or ""
    cwd = payload.get("cwd") or os.getcwd()
    spec = load_spec()
    reason = check_command(cmd, cwd, spec)
    if reason and _enabled():
        print(reason, file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
