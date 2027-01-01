#!/usr/bin/env python3
"""Shell path and git-invocation resolver for hooks/git-safety-guard.sh."""
from __future__ import annotations

import json, os, re, sys, threading

import hook_io
from git_safety_words import _PROC_SUB, _REDIR, _has_cmdsub, _read_cmdsub, _tokenize, _unquote, plain_quotes

_KW_PFX = {"{", "}", "!", "if", "then", "elif", "else", "fi", "do", "done"}
_WRAPPERS = {"command", "exec", "time", "nohup", "builtin", "nice", "env"}
_WRAP_ARG = {"exec": ("-a",), "nice": ("-n", "--adjustment"), "env": ("-u", "--unset")}
_GIT_VFLAGS = {"-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--exec-path", "--config-env"}
_GIT_VPFX = tuple(f + "=" for f in _GIT_VFLAGS if f.startswith("--")) + ("-c",)
_SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
_DYN_RE = re.compile(r"\$(?:\{|\(|[A-Za-z_@*#?!0-9-])")
_COMMIT_PUSH_RE = re.compile(r"\bgit\b.*\b(?:commit|push)\b", re.DOTALL)
_SHELL_VOPT_RE = re.compile(r"[-+][A-Za-z]*[oO]|--rcfile|--init-file")
_COMMIT_VSHORT = "mFCctSu"  # short commit flags that take the rest of their group as a value
_COMMIT_VLONG = {"--" + f for f in "message file reuse-message reedit-message template author date fixup squash trailer cleanup pathspec-from-file".split()}
_ASSIGN_RE = re.compile(r"^[A-Za-z_]\w*=")
_FALSE_RE = re.compile(r"|false|no|off|\s*[-+]?(?:0x)?0+[kmg]?", re.IGNORECASE)  # false, as git reads it
_NO_QUOTES = str.maketrans("", "", "\"'\\$")
_merge = lambda a, b: a + [d for d in b if d not in a]
_strip_prefix = lambda parts, n: [p for p in [(parts[0][0], parts[0][1][n:])] + parts[1:] if p[1]]
_dup = lambda st: (list(st[0]), st[1], list(st[2]))
_deny = lambda why: {"action": "deny", "reason": f"CLAUDE.md: cannot verify target repo before git commit/push ({why}). Use an explicit literal path: git -C <literal path> ..."}


def _resolve_path(parts: list, base_dirs: list[str]) -> tuple[list[str], str | None]:
    for q, seg in parts:
        if q in (None, '"') and ("$(" in seg or "`" in seg or _DYN_RE.search(seg)):
            return [], "dynamic shell expression in path"
        if q is None and any(c in seg for c in "*?["):
            return [], "glob pattern in path"
    raw = _unquote(parts)
    if not raw or raw == "-":
        return [], "dynamic target"
    if parts and parts[0][0] is None and raw.startswith("~"):
        home = os.environ.get("HOME", "") if (raw == "~" or raw.startswith("~/")) else ""
        if not home:
            return [], "HOME is unset or tilde-user unsupported"
        raw = home + raw[1:]
    raw = hook_io.native_path(raw)
    out = []
    for base in base_dirs:
        cand = os.path.normpath(raw if os.path.isabs(raw) else os.path.join(base, raw))
        if not os.path.isdir(cand):
            return [], f"missing directory: {cand}"
        if cand not in out:
            out.append(cand)
    return out, None


def _apply_cd(args: list, dirs: list[str], stack: list[str], is_pushd: bool) -> tuple[list[str], list[str], str | None]:
    pushd_n, end_opts, saw_dd, clean = False, False, False, []
    for p in args:
        w = _unquote(p)
        if not end_opts and p and p[0][0] is None and (w == "--" or (is_pushd and w == "-n") or w in ("-L", "-P", "-e", "-@")):
            pushd_n, end_opts, saw_dd = pushd_n or (is_pushd and w == "-n"), (w == "--"), (saw_dd or w == "--")
        else:
            end_opts = True; clean.append(p)
    if not clean:
        home = os.environ.get("HOME", "")
        return ([], stack, "pushd with no arguments" if is_pushd else "HOME unavailable") if (is_pushd or not home or not os.path.isdir(home)) else ([os.path.normpath(home)], stack, None)
    if len(clean) > 1 or (is_pushd and not saw_dd and _unquote(clean[0]).startswith(("+", "-"))):
        return [], stack, "invalid directory argument"
    nd, err = _resolve_path(clean[0], dirs)
    return ([], stack, err) if err else ((dirs if (is_pushd and pushd_n) else nd), (stack + [nd[0] if pushd_n else dirs[0]] if len(dirs) == 1 else []) if is_pushd else stack, None)


def _unwrap_wrappers(words: list, dirs: list[str], err: str | None) -> tuple[list, list[str], str | None, bool, bool]:
    """Strip command wrappers and resolve env -C/--chdir into command-scoped dirs."""
    cd, ce, bad, is_env = list(dirs), err, False, False
    while words and (_ASSIGN_RE.match(_unquote(words[0])) or _unquote(words[0]) in _WRAPPERS):
        w0 = _unquote(words.pop(0))
        if _ASSIGN_RE.match(w0):
            continue
        is_env = is_env or (w0 == "env")
        while words:
            p, opt = words[0], _unquote(words[0])
            if w0 == "env" and _ASSIGN_RE.match(opt):
                words.pop(0); continue
            if not opt.startswith("-") or (w0 != "env" and opt == "-"):
                break
            words.pop(0)
            if opt == "--":
                break
            if w0 == "command" and opt in ("-v", "-V"):
                return [], cd, ce, False, is_env
            if opt in _WRAP_ARG.get(w0, ()):
                words = words[1:]
            elif w0 == "env" and (opt in ("-C", "--chdir") or opt.startswith(("-C", "--chdir="))):
                arg = words.pop(0) if opt in ("-C", "--chdir") and words else (_strip_prefix(p, 2 if opt.startswith("-C") else 8) if opt not in ("-C", "--chdir") else None)
                nd, ne = ([], "env -C missing directory") if arg is None else _resolve_path(arg, cd)
                cd, ce = (cd, ce or ne) if ne else (nd, ce)
            elif not ((w0 in ("command", "time") and opt == "-p") or (w0 == "exec" and ((opt.startswith("-a") and len(opt) > 2) or all(c in "cl" for c in opt[1:])))
                      or (w0 == "nice" and (opt.startswith(("-n", "--adjustment=")) or opt[1:].isdigit()))
                      or (w0 == "env" and (opt in ("-", "-i", "-0", "--ignore-environment", "--null") or opt.startswith(("-u", "--unset="))))):
                bad = True
    return words, cd, ce, bad, is_env


def _reads_stdin(args: list) -> bool:
    """True when a shell gets only options, so it reads its script from stdin."""
    words = iter(map(_unquote, args))
    for w in words:
        if not w.startswith(("-", "+")):
            return False
        if _SHELL_VOPT_RE.fullmatch(w):
            next(words, None)
    return True


def _skips_hooks(args: list) -> bool:
    """True when the arguments of `git commit` hold -n, the short form of --no-verify."""
    words = iter(map(_unquote, args))
    for w in words:
        if w == "--":
            break
        if w in _COMMIT_VLONG:
            next(words, None)
        elif w.startswith("-") and not w.startswith("--"):
            for pos, flag in enumerate(w[1:], 1):
                if flag == "n":
                    return True
                if flag in _COMMIT_VSHORT:
                    if flag not in "Su" and pos == len(w) - 1:
                        next(words, None)
                    break
    return False


def _setting_flag(flag: str, setting: str) -> str | None:
    """The flag that does the same as this command-line setting, when the shell rules refuse that flag."""
    key, equals, value = setting.partition("=")
    if key.lower() == "core.hookspath":
        return "--no-verify"
    if flag == "-c" and key.lower() == "commit.gpgsign" and equals and _FALSE_RE.fullmatch(value):
        return "--no-gpg-sign"
    return None


def _parse_git(args: list, dirs: list[str], err: str | None) -> tuple[dict | None, str | None]:
    cur_dirs, cur_err, check_p, norm_p, subcmd, i = list(dirs), err, ["git"], ["git"], "", 0
    clean = lambda s: re.sub(r"[;&|\n]+", "_", s)
    added = []  # the flags that the settings stand for
    while i < len(args):
        parts, w = args[i], _unquote(args[i])
        if w == "-C" or (w.startswith("-C") and len(w) > 2):
            if w == "-C" and i + 1 >= len(args):
                return None, cur_err or "git -C missing directory"
            if not cur_err:
                nxt, cur_err = _resolve_path(args[i + 1] if w == "-C" else _strip_prefix(parts, 2), cur_dirs)
                cur_dirs = cur_dirs if cur_err else nxt
            i += 2 if w == "-C" else 1
        elif w in _GIT_VFLAGS or w.startswith("-"):
            flag, value = (w, _unquote(args[i + 1]) if i + 1 < len(args) else "") if w in ("-c", "--config-env") else (
                ("-c", w[2:]) if w.startswith("-c") else w.partition("=")[::2])
            if flag in ("-c", "--config-env") and (stands_for := _setting_flag(flag, value)):
                added.append(stands_for)
            if w in _GIT_VFLAGS:
                check_p.extend([clean(w)] + ([clean(_unquote(args[i + 1]))] if i + 1 < len(args) else [])); i += 2
            else:
                if w.startswith(_GIT_VPFX):
                    check_p.append(clean(w))
                i += 1
        else:
            subcmd = w; rest = [clean(_unquote(p)) for p in args[i:]]; check_p.extend(rest); norm_p.extend(rest)
            if subcmd == "commit" and _skips_hooks(args[i + 1:]):
                norm_p.insert(2, "--no-verify")
            if subcmd in ("commit", "push"):
                norm_p[2:2] = added
            break
    if subcmd in ("commit", "push") and cur_err:
        return None, cur_err
    return ({"dirs": [] if cur_err else cur_dirs, "subcmd": subcmd, "check_cmd": " ".join(check_p), "norm_cmd": " ".join(norm_p)}, None) if subcmd else (None, None)


def _walk_commands(tokens: list, start_dir: str, complex_hd: bool, segments: list | None = None) -> dict:
    in_st, acc_ok, acc_fail, prev_op, pipe_st = ([start_dir], None, []), ([start_dir], None, []), ([], None, []), None, None
    sub_stack, if_stack, cmds, fdirs, seg, skip_redir, seg_complex, fallback, prev_open = [], [], [], [], [], False, False, complex_hd, False
    redir, git_seen, herestr_git, piped = None, False, False, False
    add_fdirs = lambda ds: [fdirs.append(d) for d in ds if d not in fdirs]
    for kind, val in tokens + [("op", ";")]:
        if kind == "word" and "git" in _unquote(val):
            git_seen, herestr_git = True, herestr_git or redir == "<<<"
        redir = val if kind == "op" and val in _REDIR else None
        if skip_redir or (kind == "op" and val in _REDIR):
            if kind == "op" and val in ("<<", "<<-") and complex_hd:
                add_fdirs(in_st[0])
            if kind == "word" and skip_redir:
                seg_complex = seg_complex or _has_cmdsub(val)
            skip_redir, prev_open = (kind == "op" and val in _REDIR), False
            if kind == "word" or skip_redir:
                continue
        if kind == "word":
            seg_complex, prev_open = seg_complex or _has_cmdsub(val), False; seg.append(val); continue
        fed_git, herestr_git = herestr_git or (piped and git_seen), False
        if seg or val != "\n":  # a pipe may continue on the next line
            piped = val in ("|", "|&")
        prev_open, words, seg, sc, seg_complex = (val == "("), list(seg), [], seg_complex or (prev_open and val == "("), False
        while words and _unquote(words[0]) in _KW_PFX:
            w0 = _unquote(words.pop(0))
            if w0 == "if":
                if_stack.append([(list(in_st[0]), in_st[1]), [], False])
            elif w0 in ("elif", "else") and if_stack:
                top = if_stack[-1]; top[1].append((list(in_st[0]), in_st[1])); top[2] = top[2] or (w0 == "else")
                in_st, prev_op = (list(top[0][0]), top[0][1], []), None
            elif w0 == "fi" and if_stack:
                entry, ends, has_else = if_stack.pop(); ds, err = [], None
                for ed, ee in ends + [(in_st[0], in_st[1])] + ([] if has_else else [entry]):
                    ds, err = _merge(ds, ed), err or ee
                in_st, prev_op = (ds or [start_dir], err, []), None
        seg_ok = seg_fail = _dup(in_st)
        typed = list(words)
        words, cmd_dirs, cmd_err, bad_wrap, is_env = _unwrap_wrappers(words, in_st[0], in_st[1])
        entry = None
        if segments is not None and typed:  # for git_push_rule.py
            segments.append((typed, words, cmd_dirs, cmd_err))
        if words:
            name = os.path.basename(_unquote(words[0]))
            if not is_env and name in ("cd", "pushd"):
                nd, ns, ne = _apply_cd(words[1:], in_st[0], in_st[2], name == "pushd")
                seg_ok = (list(in_st[0]), in_st[1] or ne, list(in_st[2])) if ne else (nd, in_st[1], ns)
                seg_fail = seg_ok if ne else _dup(in_st)
            elif not is_env and name == "popd":
                pop_n = any(_unquote(p) == "-n" for p in words[1:]); bad_p = len(words) > (2 if pop_n else 1) or not in_st[2]
                seg_ok = (list(in_st[0]), in_st[1] or "popd stack unknown", list(in_st[2])) if bad_p else (list(in_st[0]) if pop_n else [in_st[2][-1]], in_st[1], in_st[2][:-1])
                seg_fail = seg_ok if bad_p else _dup(in_st)
            elif name == "git":
                entry, ge = _parse_git(words[1:], cmd_dirs, cmd_err)
                if ge:
                    return _deny(ge)
                if entry:
                    cmds.append(entry); add_fdirs(entry["dirs"])
            elif name in ("eval", "case") or (name in _SHELLS and any(_unquote(w).startswith("-") and "c" in _unquote(w)[1:] for w in words[1:])) or (fed_git and name in _SHELLS and _reads_stdin(words[1:])) or any(len(w) == 1 and w[0][0] is None and os.path.basename(w[0][1]) == "git" for w in words[1:]):
                sc = True
        if sc or (bad_wrap and any("git" in _unquote(w) for w in words)) or (val in _PROC_SUB and words and os.path.basename(_unquote(words[0])) == "git" and entry is None):
            fallback = True; add_fdirs(entry["dirs"] if entry else cmd_dirs)
        if val in ("(", "<(", ">("):
            sub_stack.append((in_st, acc_ok, acc_fail, prev_op, pipe_st, len(if_stack)))
            in_st, acc_ok, acc_fail, prev_op, pipe_st = _dup(in_st), _dup(in_st), ([], None, []), None, None
        elif val == ")" and sub_stack:
            in_st, acc_ok, acc_fail, prev_op, pipe_st, if_len = sub_stack.pop(); del if_stack[if_len:]
        elif val in ("|", "|&"):
            pipe_st = pipe_st or _dup(in_st); in_st = _dup(pipe_st)
        elif val != ")":
            if pipe_st is not None:
                seg_ok = seg_fail = _dup(pipe_st); pipe_st = None
            acc_ok, acc_fail = (seg_ok, seg_fail) if prev_op is None else ((seg_ok, (_merge(acc_fail[0], seg_fail[0]), acc_fail[1] or seg_fail[1], [])) if prev_op == "&&" else ((_merge(acc_ok[0], seg_ok[0]), acc_ok[1] or seg_ok[1], acc_ok[2] if _merge(acc_ok[0], seg_ok[0]) == seg_ok[0] and acc_ok[2] == seg_ok[2] else []), seg_fail))
            if val in ("&&", "||"):
                in_st, prev_op = _dup(acc_ok if val == "&&" else (acc_fail if acc_fail[0] else acc_ok)), val
            else:
                st = [] if val == "&" or (acc_fail[0] and acc_ok[0] != acc_fail[0]) else acc_ok[2]
                in_st = (_merge(acc_ok[0], acc_fail[0]) or [start_dir], acc_ok[1] or acc_fail[1], st) if (val != "&" or prev_op) else (in_st[0], in_st[1], [])
                acc_fail, prev_op = ([], None, []), None
    return {"action": "fallback", "commands": cmds, "fallback_dirs": fdirs or [start_dir]} if fallback else {"action": "parsed", "commands": cmds}


def _read(cmd: str, start: str) -> dict:
    try: tokens, complex_hd, unterminated = _tokenize(cmd)
    except ValueError as exc: return _deny(str(exc)) if _COMMIT_PUSH_RE.search(cmd) else {"action": "fallback", "commands": [], "fallback_dirs": []}
    return _deny("unterminated heredoc with git") if unterminated else _walk_commands(tokens, start, complex_hd)


def analyze_command(cmd: str, cwd: str | None = None) -> dict:
    """Analyze a shell command and resolve git command target directories.

    A text with a `$'...'` quote is also read without that `$`. The second reading only adds.
    """
    start = os.path.normpath(cwd) if cwd else os.getcwd()
    if "git" not in cmd.translate(_NO_QUOTES): return {"action": "parsed", "commands": []}
    result, other = _read(cmd, start), plain_quotes(cmd)
    if result["action"] == "deny" or other == cmd:
        return result
    more = _read(other, start)
    if more["action"] == "deny":
        return more
    for command in more["commands"]:
        if command not in result["commands"]:
            result["commands"].append(command)
    if more["action"] == "fallback":
        # With no folder named, the start folder is checked. Keep it when this reading adds a folder.
        dirs = result.get("fallback_dirs") or ([start] if result["action"] == "fallback" else [])
        result.update(action="fallback", fallback_dirs=_merge(dirs, more["fallback_dirs"]))
    return result

def _too_slow() -> None:
    reason = "git-safety-guard: this command takes too long to read, so it is refused. Run the git command on its own."
    sys.stdout.write(json.dumps({"action": "deny", "reason": reason}))
    sys.stdout.flush()
    os._exit(0)  # the work on the main thread cannot be stopped in another way


def time_limit(seconds: float) -> threading.Timer:
    """Refuse the command when the caller does not cancel the timer in `seconds`."""
    limit = threading.Timer(max(seconds, 0), _too_slow)
    limit.daemon = True
    try:
        limit.start()
    except BaseException:
        _too_slow()  # with no timer, the answer can be late
    return limit


def main(left: float | None = None) -> None:  # `left` is what git-safety-guard.sh has left
    cmd = ""
    try:
        limit = None if left is None else time_limit(left)
        p = json.loads(hook_io.read_input())
        cmd, cwd = (p.get("tool_input") or {}).get("command") or "", p.get("cwd") or os.getcwd()
        plan = analyze_command(cmd, cwd)
        if plan["action"] != "deny":
            import git_push_rule
            if reason := git_push_rule.check(cmd, cwd):
                plan = {"action": "deny", "reason": reason}
        if limit: limit.cancel()
        print(json.dumps(plan))
    except BaseException:  # no answer: the shell hook refuses a push
        if "push" not in cmd:
            print(json.dumps({"action": "fallback", "commands": [], "fallback_dirs": []}))

if __name__ == "__main__": main(float(sys.argv[1]) if sys.argv[1:] else None)
