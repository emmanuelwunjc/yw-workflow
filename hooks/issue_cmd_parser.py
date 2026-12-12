#!/usr/bin/env python3
"""Parse Bash commands for `gh issue create|new` and `gh api` issue creation."""
from dataclasses import dataclass, field
import json, os, re, shlex, subprocess
from pathlib import Path

_WRAPPERS = {"env", "command", "exec", "nohup", "nice", "timeout", "sudo"}
_CMD_SEPS = {";", "&&", "||", "|", "&", "(", "{", "then", "do", "else", "elif"}
_SHELLS = {"sh", "bash", "zsh"}
_HEREDOC_HDR = re.compile(r"(?<!<)<<(?!<)(-?)\s*(['\"]?)([A-Za-z0-9_.-]+)\2")
_CAT_SUB = re.compile(r"\$\(\s*cat\s+<<(__HEREDOC_\d+__)\s*\)")
_VAR_REF = re.compile(r"^\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))$")
_ASSIGN_RE = re.compile(r"^([A-Za-z_]\w*)=(.*)$")
_ISSUE_EP_RE = re.compile(r"^/?repos/([^/]+/[^/]+)/issues/?$")
_ORIGIN_RE = re.compile(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", re.I)


@dataclass
class IssueCreateCall:
    """One parsed `gh issue create|new` or `gh api POST repos/.../issues` call."""
    kind: str
    target_repo: str | None = None
    effective_cwd: str = ""
    title: str = ""
    body: str | None = None
    labels: list[str] = field(default_factory=list)
    template: str | None = None
    error: str | None = None


def _extract_heredocs(command):
    """Replace heredoc bodies with __HEREDOC_k__ sentinels before shlex."""
    lines, out, bodies, i, idx = command.replace("\r\n", "\n").splitlines(keepends=True), [], {}, 0, 0
    while i < len(lines):
        line, in_sq, has_hd = lines[i], False, False
        for j, ch in enumerate(line):
            if ch == "'" and (j == 0 or line[j - 1] != "\\"): in_sq = not in_sq
            elif ch == "#" and not in_sq and (j == 0 or line[j - 1].isspace()): break
            elif not in_sq and line[j:j + 2] == "<<" and line[j:j + 3] != "<<<": has_hd = True; break
        if not has_hd:
            out.append(line); i += 1; continue
        pending = []
        def _repl(m):
            nonlocal idx
            s = f"__HEREDOC_{idx}__"; idx += 1
            pending.append((s, m.group(1) == "-", m.group(3)))
            return f"<<{s}"
        out.append(_HEREDOC_HDR.sub(_repl, line)); i += 1
        for sentinel, strip_tabs, delim in pending:
            buf = []
            while i < len(lines):
                cur = lines[i].rstrip("\r\n"); i += 1
                if (cur.lstrip("\t") if strip_tabs else cur) == delim: break
                buf.append(cur.lstrip("\t") if strip_tabs else cur)
            bodies[sentinel] = "\n".join(buf)
    return _CAT_SUB.sub(r"\1", "".join(out)), bodies


def _origin_repo(cwd):
    try:
        done = subprocess.run(["git", "-C", str(cwd), "remote", "get-url", "origin"], capture_output=True, text=True, timeout=3)
        m = _ORIGIN_RE.search(done.stdout.strip()) if done.returncode == 0 else None
        return m.group(1).lower() if m else None
    except (OSError, subprocess.SubprocessError): return None

def _join_cwd(base, raw):
    p = Path(os.path.expanduser(raw))
    return str(p if p.is_absolute() else Path(base) / p)

def _var_key(word):
    m = _VAR_REF.match(word.strip())
    return f"var:{m.group(1) or m.group(2)}" if m else None


def _read_body(target, env_vars, cwd, hfiles, stdin_txt):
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
    p = Path(_join_cwd(cwd, val))
    if str(p) in hfiles:
        return hfiles[str(p)], None
    try:
        return p.read_text(encoding="utf-8"), None
    except OSError as exc:
        return None, f"cannot read body file {p}: {exc}"


def _strip_redirs(tokens, env_vars, cwd, heredocs, hfiles):
    args, cmd_hd, redir_out, stdin_txt, i = [], None, [], None, 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("<<", "<<-") and i + 1 < len(tokens):
            cmd_hd, i = heredocs.get(tokens[i + 1], cmd_hd), i + 2
        elif tok.startswith("<<") and tok[2:] in heredocs:
            cmd_hd, i = heredocs[tok[2:]], i + 1
        elif tok in (">", ">>", ">|") and i + 1 < len(tokens):
            redir_out.append(tokens[i + 1]); i += 2
        elif tok == "<" and i + 1 < len(tokens):
            txt, _ = _read_body(tokens[i + 1], env_vars, cwd, hfiles, None)
            stdin_txt, i = (txt if txt is not None else stdin_txt), i + 2
        else:
            args.append(tok); i += 1
    if cmd_hd is not None:
        stdin_txt = cmd_hd if stdin_txt is None else stdin_txt
        for tgt in redir_out:
            if (vk := _var_key(tgt)): hfiles[vk] = cmd_hd
            elif "$" not in tgt and "`" not in tgt: hfiles[_join_cwd(cwd, tgt)] = cmd_hd
    return args, stdin_txt


def _unwrap_cmd(args, env_vars, cwd):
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
                if a in ("-C", "--chdir") and i + 1 < len(args): local_cwd, i = _join_cwd(local_cwd, args[i + 1]), i + 2
                elif a.startswith("--chdir="): local_cwd, i = _join_cwd(local_cwd, a.split("=", 1)[1]), i + 1
                elif a == "-u" and i + 1 < len(args): local_env.pop(args[i + 1], None); i += 2
                elif a.startswith("-"): i += 1
                elif (am := _ASSIGN_RE.match(a)): local_env[am.group(1)], i = am.group(2), i + 1
                else: break
        elif prog in ("timeout", "nice", "sudo"):
            two = {"-k", "-s", "--kill-after", "--signal", "-n", "-u", "-g"}
            while i < len(args) and args[i].startswith("-"):
                i += 2 if args[i] in two and i + 1 < len(args) else 1
            if prog == "timeout" and i < len(args): i += 1
    return args[i:], local_env, local_cwd


def _take_flag(args, i, short, long_):
    a = args[i]
    if a in (short, long_) and i + 1 < len(args): return args[i + 1], i + 2
    if long_ and a.startswith(long_ + "="): return a.split("=", 1)[1], i + 1
    if short and a.startswith(short) and len(a) > 2: return (a[3:] if a[2] == "=" else a[2:]), i + 1
    return None, i


def _parse_gh_issue(args, env_vars, cwd, heredocs, hfiles, stdin_txt):
    repo, pos, i = env_vars.get("GH_REPO") or None, [], 0
    while i < len(args):
        val, ni = _take_flag(args, i, "-R", "--repo")
        if val is not None: repo, i = val.lower(), ni
        else: pos.append(args[i]); i += 1
    if len(pos) < 2 or pos[0] != "issue" or pos[1] not in ("create", "new"): return None
    title, body, labels, tmpl, err, inter, i = "", None, [], None, None, False, 2
    while i < len(pos):
        a = pos[i]
        if a in ("-h", "--help", "-w", "--web", "-e", "--editor"): inter, i = True, i + 1
        elif a in ("-f", "--fill"): i += 1
        elif (v := _take_flag(pos, i, "-t", "--title"))[0] is not None: title, i = v
        elif (v := _take_flag(pos, i, "-b", "--body"))[0] is not None: body, i = heredocs.get(v[0], v[0]), v[1]
        elif (v := _take_flag(pos, i, "-F", "--body-file"))[0] is not None:
            body, err = _read_body(v[0], env_vars, cwd, hfiles, stdin_txt); i = v[1]
        elif (v := _take_flag(pos, i, "-l", "--label"))[0] is not None:
            labels.extend(x.strip() for x in v[0].split(",") if x.strip()); i = v[1]
        elif (v := _take_flag(pos, i, "-T", "--template"))[0] is not None: tmpl, i = v
        else: i += 1
    return None if (inter and body is None and err is None) else IssueCreateCall(
        "gh_issue", repo, cwd, title, body, labels, tmpl, err)


def _apply_input(target, env_vars, cwd, hfiles, stdin_txt, labels):
    raw, err = _read_body(target, env_vars, cwd, hfiles, stdin_txt)
    if err is not None or raw is None: return None, "", err
    try: data = json.loads(raw)
    except ValueError as exc: return None, "", f"invalid JSON in --input: {exc}"
    if not isinstance(data, dict): return None, "", None
    for item in data.get("labels") or []:
        name = item if isinstance(item, str) else (item.get("name") if isinstance(item, dict) else None)
        if isinstance(name, str) and name.strip(): labels.append(name.strip())
    return (data["body"] if isinstance(data.get("body"), str) else None), (data["title"] if isinstance(data.get("title"), str) else ""), None


_API_VAL_FLAGS = (("-H", "--header"), ("-q", "--jq"), ("-t", "--template"), ("", "--hostname"), ("", "--cache"), ("-p", "--preview"))


def _parse_gh_api(args, env_vars, cwd, heredocs, hfiles, stdin_txt):
    if not args or args[0] != "api": return None
    method, has_payload, ep, title, body, labels, err, i = None, False, None, "", None, [], None, 1
    while i < len(args):
        a = args[i]
        if (v := _take_flag(args, i, "-X", "--method"))[0] is not None: method, i = v[0].upper(), v[1]
        elif (v := _take_flag(args, i, "-F", "--field"))[0] is not None or (
                v := _take_flag(args, i, "-f", "--raw-field"))[0] is not None:
            has_payload, is_typed = True, a.startswith(("-F", "--field"))
            if "=" in v[0]:
                k, _, val = v[0].partition("="); val = heredocs.get(val, val)
                if k == "body":
                    body, err = (_read_body(val[1:], env_vars, cwd, hfiles, stdin_txt)
                                 if is_typed and val.startswith("@") else (val, err))
                elif k == "title": title = val
                elif k in ("labels[]", "labels"): labels.append(val)
            i = v[1]
        elif (v := _take_flag(args, i, "", "--input"))[0] is not None:
            has_payload = True
            b2, t2, err = _apply_input(v[0], env_vars, cwd, hfiles, stdin_txt, labels)
            body, title, i = (b2 if b2 is not None else body), (t2 or title), v[1]
        elif (ni := next((nv[1] for sf, lf in _API_VAL_FLAGS if (nv := _take_flag(args, i, sf, lf))[0] is not None), None)) is not None:
            i = ni
        elif not a.startswith("-") and ep is None: ep, i = a, i + 1
        else: i += 1
    if not ep: return None
    norm = re.split(r"[?#]", re.sub(r"^https?://[^/]+/", "", ep), 1)[0]
    m = _ISSUE_EP_RE.match(norm)
    if not m or (method or ("POST" if has_payload else "GET")) != "POST": return None
    repo = m.group(1)
    if repo in (":owner/:repo", "{owner}/{repo}"):
        repo = (env_vars.get("GH_REPO") or _origin_repo(cwd) or "").lower() or None
    return IssueCreateCall("gh_api", repo.lower() if repo else None, cwd, title, body, labels, None, err)


def parse_issue_creates(command, initial_cwd, depth=0, env_vars=None):
    """Return list of IssueCreateCall objects found in command position."""
    if not command or depth > 3: return []
    cleaned, heredocs = _extract_heredocs(command)
    lex = shlex.shlex(cleaned, posix=True, punctuation_chars=";|&()<>"); lex.whitespace_split = True
    try: tokens = list(lex)
    except ValueError: return []
    cmds, cur, prev_op = [], [], None
    for tok in tokens:
        if tok in _CMD_SEPS:
            if cur: cmds.append((cur, prev_op)); cur = []
            prev_op = tok
        else: cur.append(tok)
    if cur: cmds.append((cur, prev_op))
    cur_env, cur_cwd, dir_stack, hfiles, calls, prev_pipe = dict(os.environ if env_vars is None else env_vars), str(initial_cwd or os.getcwd()), [], {}, [], None
    for raw_cmd, prev_op in cmds:
        args, stdin_txt = _strip_redirs(raw_cmd, cur_env, cur_cwd, heredocs, hfiles)
        if prev_op == "|" and stdin_txt is None: stdin_txt = prev_pipe
        p0 = os.path.basename(args[0]) if args else ""
        prev_pipe = (" ".join(t for t in args[1:] if t not in ("-n", "-e", "-E")) if p0 == "echo"
                     else (args[1].replace("\\n", "\n") if p0 == "printf" and len(args) >= 2 and "%" not in args[1] else None))
        if not args: continue
        if len(args) == 1 and (am := _ASSIGN_RE.match(args[0])): cur_env[am.group(1)] = am.group(2); continue
        if args[0] == "export":
            for item in args[1:]:
                if (am := _ASSIGN_RE.match(item)): cur_env[am.group(1)] = am.group(2)
            continue
        if args[0] in ("cd", "pushd") and len(args) >= 2:
            if args[0] == "pushd": dir_stack.append(cur_cwd)
            cur_cwd = _join_cwd(cur_cwd, args[1]); continue
        if args[0] == "popd" and dir_stack: cur_cwd = dir_stack.pop(); continue
        cmd, cmd_env, cmd_cwd = _unwrap_cmd(args, cur_env, cur_cwd)
        if not cmd: continue
        prog = os.path.basename(cmd[0])
        if prog in _SHELLS and len(cmd) >= 3 and re.fullmatch(r"-[a-zA-Z]*c", cmd[1]):
            calls.extend(parse_issue_creates(cmd[2], cmd_cwd, depth + 1, cmd_env))
        elif prog == "gh":
            hit = _parse_gh_issue(cmd[1:], cmd_env, cmd_cwd, heredocs, hfiles, stdin_txt) or _parse_gh_api(
                cmd[1:], cmd_env, cmd_cwd, heredocs, hfiles, stdin_txt)
            if hit is not None: calls.append(hit)
    return calls
