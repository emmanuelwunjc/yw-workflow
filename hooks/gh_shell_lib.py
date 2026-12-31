#!/usr/bin/env python3
"""Shared shell-command parsing, heredoc/body-file reading, and `gh api` helpers."""
from __future__ import annotations
from dataclasses import dataclass, field
import json, os, re, subprocess
from pathlib import Path, PurePosixPath, PureWindowsPath

from bot_delegation_wrappers import ONLY_PRINTS_RE, skip_options
from bot_relay_shell import eval_text, shell_script
from gh_shell_split import Redir, split_commands

_WRAPPERS = {"env", "command", "exec", "nohup", "nice", "timeout", "sudo"}
_SHELLS = {"sh", "bash", "zsh"}
_CD_FLAGS = frozenset("LPe@")
_GIT_BASH_DRIVE_RE = re.compile(r"^/([A-Za-z])(?:/(.*))?$")
_VAR_REF = re.compile(r"^\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))$")
_ASSIGN_RE = re.compile(r"^([A-Za-z_]\w*)=(.*)$")
_SENTINEL_RE = re.compile(r"__HEREDOC_\d+__")
_SAFE_REPO_PART = re.compile(r"^[A-Za-z0-9_.-]+$")
_SSH_SCP_RE = re.compile(r"^(?:[^@/\s]+@)?([^:/\s]+):(.+)$")
_API_VAL_FLAGS = (
    ("-H", "--header"), ("-q", "--jq"), ("-t", "--template"),
    ("", "--hostname"), ("", "--cache"), ("-p", "--preview"),
)


@dataclass
class GhApiCall:
    """Parsed `gh api` invocation with normalized endpoint, repo, and payload fields."""
    method: str
    endpoint: str
    repo: str | None
    title: str = ""
    body: str | None = None
    has_body_field: bool = False
    labels: list[str] = field(default_factory=list)
    error: str | None = None


class _Files(dict):
    """The temp files a command writes. `stamp` changes with each write, so equal stamps mean equal files."""
    stamp = 0

    def __setitem__(self, path, text):
        super().__setitem__(path, text)
        self.stamp = hash((self.stamp, path, text))


def normalize_repo(raw: str | None) -> str | None:
    """Normalize a GitHub repo slug or URL to lowercase `owner/repo`, or None."""
    if not isinstance(raw, str):
        return None
    s = re.split(r"[?#]", raw.strip(), maxsplit=1)[0].strip().rstrip("/")
    if not s:
        return None
    if "://" in s:
        _, _, rest = s.partition("://")
        if "/" not in rest:
            return None
        _, _, s = rest.partition("/")
    elif (scp := _SSH_SCP_RE.match(s)):
        s = scp.group(2)
    elif s.count("/") >= 2:
        first, _, rest = s.partition("/")
        if "." in first or ":" in first or first.lower() == "localhost":
            s = rest
    s = s.strip("/")
    if s.lower().endswith(".git"):
        s = s[:-4].rstrip("/")
    parts = s.split("/")
    if len(parts) != 2:
        return None
    owner, repo = parts
    if any(p in ("", ".", "..") or not _SAFE_REPO_PART.fullmatch(p) for p in (owner, repo)):
        return None
    return f"{owner.lower()}/{repo.lower()}"


def origin_repo(cwd):
    """Return normalized `owner/repo` from git remote `origin` in `cwd`, or None."""
    try:
        done = subprocess.run(
            ["git", "-C", str(cwd), "remote", "get-url", "origin"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=3,
        )
        return normalize_repo(done.stdout.strip()) if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _is_windows(windows=None):
    """Return whether Windows path handling is active."""
    return bool(windows) if windows is not None else (os.name == "nt" or os.environ.get("YW_HOOK_WINDOWS") == "1")


def _to_windows_drive(raw):
    """Translate a single-letter Git Bash drive path to Windows drive syntax."""
    m = _GIT_BASH_DRIVE_RE.match(raw)
    return f"{m.group(1).upper()}:/{(m.group(2) or '').lstrip('/')}" if m else raw


def join_cwd(base, raw, windows=None):
    """Join raw onto base using Windows or POSIX path semantics."""
    try:
        expanded = os.path.expanduser(raw)
    except (OSError, RuntimeError, ValueError):
        expanded = raw
    cls = PureWindowsPath if _is_windows(windows) else PurePosixPath
    p = cls(_to_windows_drive(expanded) if cls is PureWindowsPath else expanded)
    base_p = cls(_to_windows_drive(str(base)) if cls is PureWindowsPath else str(base))
    return (p if p.is_absolute() else base_p / p).as_posix()


def _step_dir_builtin(args, cur_cwd, dir_stack):
    """Update cur_cwd and dir_stack for cd, pushd, and popd builtins."""
    cmd, no_cd, end, idx = args[0], False, False, None
    for tok in args[1:]:
        if not end and tok == "--":
            end = True
        elif not end and cmd == "cd" and len(tok) >= 2 and tok[0] == "-" and set(tok[1:]) <= _CD_FLAGS:
            continue
        elif not end and cmd != "cd" and tok == "-n":
            no_cd = True
        elif cmd == "popd" and idx is None and (m := re.fullmatch(r"([+-])(\d+)", tok)):
            idx = m
        elif not end and (tok.startswith("-") or (cmd != "cd" and tok.startswith("+"))):
            return cur_cwd
        elif cmd == "popd":
            break
        else:
            dest = join_cwd(cur_cwd, tok)
            if cmd == "pushd":
                dir_stack.append(dest if no_cd else cur_cwd)
            return cur_cwd if no_cd else dest
    n = len(dir_stack) if cmd == "popd" else 0
    pos = 0 if idx is None else (int(idx.group(2)) if idx.group(1) == "+" else n - int(idx.group(2)))
    if n and 0 <= pos <= n:
        removed = dir_stack.pop(n - 1 if pos == 0 else n - pos)
        return removed if pos == 0 and not no_cd else cur_cwd
    return cur_cwd


def _var_key(word):
    m = _VAR_REF.match(word.strip())
    return f"var:{m.group(1) or m.group(2)}" if m else None


def read_body(target, env_vars, cwd, hfiles, stdin_txt):
    """Resolve `-`, shell temp files, env vars, or disk paths into body text."""
    if target == "-":
        return (stdin_txt, None) if stdin_txt is not None else (
            None, "cannot read body from stdin without a literal heredoc, '< file', or static echo/printf pipe")
    if (vk := _var_key(target)) and vk in hfiles:
        return hfiles[vk], None
    val, m = target, _VAR_REF.match(target)
    if m:
        name = m.group(1) or m.group(2)
        if name not in env_vars: return None, f"unresolved variable {target!r} in body file path"
        val = env_vars[name]
    if "$" in val or "`" in val:
        return None, f"unresolved variable in body file path {target!r}"
    joined = join_cwd(cwd, val)
    if joined in hfiles:
        return hfiles[joined], None
    p = Path(joined)
    try:
        return p.read_text(encoding="utf-8"), None
    except OSError as exc:
        return None, f"cannot read body file {p}: {exc}"


def strip_redirs(tokens, env_vars, cwd, heredocs, hfiles):
    """Strip shell redirections from one command, tracking stdin and written files."""
    args, cmd_hd, redir_out, stdin_txt, i = [], None, [], None, 0
    while i < len(tokens):
        tok = tokens[i]
        if not isinstance(tok, Redir):
            args.append(tok); i += 1
        elif tok in ("<<", "<<-") and i + 1 < len(tokens):
            cmd_hd, i = heredocs.get(tokens[i + 1], cmd_hd), i + 2
        elif tok in (">", ">>", ">|") and i + 1 < len(tokens):
            redir_out.append(tokens[i + 1]); i += 2
        elif tok == "<" and i + 1 < len(tokens):
            txt, _ = read_body(tokens[i + 1], env_vars, cwd, hfiles, None)
            stdin_txt, i = (txt if txt is not None else stdin_txt), i + 2
        else:
            args.append(tok); i += 1
    if cmd_hd is not None:
        stdin_txt = cmd_hd if stdin_txt is None else stdin_txt
        for tgt in redir_out:
            if (vk := _var_key(tgt)): hfiles[vk] = cmd_hd
            elif "$" not in tgt and "`" not in tgt: hfiles[join_cwd(cwd, tgt)] = cmd_hd
    return args, stdin_txt


def unwrap_cmd(args, env_vars, cwd):
    """Strip leading VAR=val assignments and wrapper commands (`env`, `timeout`, etc.)."""
    local_env, local_cwd, i = dict(env_vars), cwd, 0
    while i < len(args):
        tok = args[i]
        if (m := _ASSIGN_RE.match(tok)) and not tok.startswith("-"):
            local_env[m.group(1)], i = m.group(2), i + 1; continue
        prog = os.path.basename(tok)
        if prog not in _WRAPPERS: break
        i += 1
        if prog == "env":
            while i < len(args):
                a = args[i]
                if a in ("-C", "--chdir") and i + 1 < len(args): local_cwd, i = join_cwd(local_cwd, args[i + 1]), i + 2
                elif a.startswith("--chdir="): local_cwd, i = join_cwd(local_cwd, a.split("=", 1)[1]), i + 1
                elif a == "-u" and i + 1 < len(args): local_env.pop(args[i + 1], None); i += 2
                elif a.startswith("-"): i += 1
                elif (am := _ASSIGN_RE.match(a)): local_env[am.group(1)], i = am.group(2), i + 1
                else: break
        elif prog in ("command", "exec"):
            if prog == "command" and ONLY_PRINTS_RE.match(" ".join(args[i:i + 3])): return [], local_env, local_cwd
            i, _ = skip_options(prog, args, i, "", None, None)
        elif prog in ("timeout", "nice", "sudo"):
            two = {"-k", "-s", "--kill-after", "--signal", "-n", "-u", "-g"}
            while i < len(args) and args[i].startswith("-"):
                i += 2 if args[i] in two and i + 1 < len(args) else 1
            if prog == "timeout" and i < len(args): i += 1
    return args[i:], local_env, local_cwd


def take_flag(args, i, short, long_):
    """Consume separate, `--flag=val`, `-fval`, or `-f=val` flag values."""
    a = args[i]
    if ((short and a == short) or (long_ and a == long_)) and i + 1 < len(args):
        return args[i + 1], i + 2
    if long_ and a.startswith(long_ + "="): return a.split("=", 1)[1], i + 1
    if short and a.startswith(short) and len(a) > 2: return (a[3:] if a[2] == "=" else a[2:]), i + 1
    return None, i


def _apply_input(target, env_vars, cwd, hfiles, stdin_txt, labels):
    raw, err = read_body(target, env_vars, cwd, hfiles, stdin_txt)
    if err is not None or raw is None: return None, "", False, err
    try: data = json.loads(raw)
    except ValueError as exc: return None, "", False, f"invalid JSON in --input: {exc}"
    if not isinstance(data, dict): return None, "", False, "--input JSON payload must be an object"
    for item in data.get("labels") or []:
        name = item if isinstance(item, str) else (item.get("name") if isinstance(item, dict) else None)
        if isinstance(name, str) and name.strip(): labels.append(name.strip())
    has_body = "body" in data
    return (data["body"] if isinstance(data.get("body"), str) else ("" if has_body else None)), (
        data["title"] if isinstance(data.get("title"), str) else ""), has_body, None


def parse_gh_api_call(args, env_vars, cwd, heredocs, hfiles, stdin_txt, allowed_methods=("POST",)):
    """Parse a `gh api` invocation if its effective method is in `allowed_methods`."""
    if not args or args[0] != "api": return None
    method, has_payload, ep = None, False, None
    title, body, has_body_field, labels, err, i = "", None, False, [], None, 1
    while i < len(args):
        a = args[i]
        if (v := take_flag(args, i, "-X", "--method"))[0] is not None: method, i = v[0].upper(), v[1]
        elif (v := take_flag(args, i, "-F", "--field"))[0] is not None or (
                v := take_flag(args, i, "-f", "--raw-field"))[0] is not None:
            has_payload, is_typed = True, a.startswith(("-F", "--field"))
            if "=" in v[0]:
                k, _, val = v[0].partition("="); val = heredocs.get(val, val)
                if k == "body":
                    has_body_field = True
                    if is_typed and val.startswith("@"):
                        body, e2 = read_body(val[1:], env_vars, cwd, hfiles, stdin_txt)
                        if e2 is not None and err is None: err = e2
                    else: body = val
                elif k == "title": title = val
                elif k in ("labels[]", "labels"): labels.append(val)
            i = v[1]
        elif (v := take_flag(args, i, "", "--input"))[0] is not None:
            has_payload = True
            b2, t2, hb2, e2 = _apply_input(v[0], env_vars, cwd, hfiles, stdin_txt, labels)
            if hb2: has_body_field, body = True, b2
            if t2: title = t2
            if e2 is not None and err is None: err = e2
            i = v[1]
        elif (ni := next((nv[1] for sf, lf in _API_VAL_FLAGS if (nv := take_flag(args, i, sf, lf))[0] is not None), None)) is not None:
            i = ni
        elif not a.startswith("-") and ep is None: ep, i = a, i + 1
        else: i += 1
    if not ep: return None
    eff_method = method or ("POST" if has_payload else "GET")
    if eff_method not in {m.upper() for m in allowed_methods}: return None
    norm = re.split(r"[?#]", re.sub(r"^https?://[^/]+/", "", ep), maxsplit=1)[0]
    m = re.match(r"^/?repos/([^/]+/[^/]+)(?:/.*)?$", norm)
    repo = None
    if m:
        raw_repo = m.group(1)
        repo = (normalize_repo(env_vars.get("GH_REPO")) or origin_repo(cwd)) if raw_repo in (":owner/:repo", "{owner}/{repo}") else normalize_repo(raw_repo)
    return GhApiCall(eff_method, norm, repo, title, body, has_body_field, labels, err)


def _walk(items, heredocs, cur_env, cur_cwd, programs):
    """Yield `(program, args, env, cwd, hfiles, stdin_txt)` for each command that runs one of `programs`."""
    dir_stack, hfiles, prev_pipe, saved = [], _Files(), None, []
    own = False  # a group copies the variables only when it changes them
    for raw_cmd, prev_op, next_op in items:
        if raw_cmd in ("(", "$("):
            saved.append((raw_cmd, cur_env, cur_cwd, dir_stack, own, prev_pipe))
            own = False
            continue
        if raw_cmd == ")":
            opener, cur_env, cur_cwd, dir_stack, own, pipe = saved.pop()
            if opener == "$(": prev_pipe = pipe  # a substitution feeds no pipe
            continue
        # A pipeline member runs in its own shell: its state does not persist.
        isolated = prev_op in ("|", "|&") or next_op in ("|", "|&")
        args, stdin_txt = strip_redirs(raw_cmd, cur_env, cur_cwd, heredocs, hfiles)
        if prev_op in ("|", "|&") and stdin_txt is None: stdin_txt = prev_pipe
        p0 = os.path.basename(args[0]) if args else ""
        prev_pipe = (" ".join(t for t in args[1:] if t not in ("-n", "-e", "-E")) if p0 == "echo"
                     else (args[1].replace("\\n", "\n") if p0 == "printf" and len(args) >= 2 and "%" not in args[1] else None))
        if not args: continue
        assigned = args if len(args) == 1 and _ASSIGN_RE.match(args[0]) else args[1:] if args[0] == "export" else None
        if assigned is not None:
            if isolated: continue
            if not own: cur_env, own = dict(cur_env), True
            cur_env.update(am.groups() for item in assigned if (am := _ASSIGN_RE.match(item)))
            continue
        if args[0] in ("cd", "pushd", "popd"):
            if isolated: continue
            if args[0] != "cd": dir_stack = list(dir_stack)  # an outer group can hold the same list
            cur_cwd = _step_dir_builtin(args, cur_cwd, dir_stack)
            continue
        cmd, cmd_env, cmd_cwd = unwrap_cmd(args, cur_env, cur_cwd)
        if cmd and (prog := os.path.basename(cmd[0])) in programs:
            yield prog, cmd[1:], cmd_env, cmd_cwd, hfiles, stdin_txt


def iter_gh_commands(command, initial_cwd, depth=0, env_vars=None, want="gh"):
    """Yield `(args_after_gh, env_vars, cwd, heredocs, hfiles, stdin_txt)` in command position.

    `want` names another program (e.g. `git`) to yield the same way. When the shell families
    read the text differently, the calls of each one are here, and an equal call is here once."""
    if not command or depth > 3: return
    env, cwd = dict(os.environ if env_vars is None else env_vars), join_cwd(str(initial_cwd or os.getcwd()), ".")
    readings, seen = split_commands(command), set()
    for items, heredocs in readings:
        found = set()
        for prog, args, *state in _walk(items, heredocs, env, cwd, {*_SHELLS, "eval", want}):
            cmd_env, cmd_cwd, hfiles, stdin_txt = state
            if len(readings) > 1:
                key = (prog, tuple(_SENTINEL_RE.sub(lambda m: heredocs.get(m[0], m[0]), a) for a in args), cmd_cwd, stdin_txt, hfiles.stamp,
                       hash(frozenset(cmd_env.items())))
                if key in seen: continue
                found.add(key)
            if prog == want:
                yield args, cmd_env, cmd_cwd, heredocs, hfiles, stdin_txt
            elif (script := eval_text(args) if prog == "eval" else shell_script(prog, args)):
                yield from iter_gh_commands(script, cmd_cwd, depth + 1, cmd_env, want)
        seen |= found
