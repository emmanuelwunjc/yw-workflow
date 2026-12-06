#!/usr/bin/env python3
"""Shell path and git-invocation resolver for hooks/git-safety-guard.sh."""
from __future__ import annotations

import json
import os
import re
import sys

_REDIR = ("<<-", "<<<", "<<", ">>", "<>", ">&", "<&", ">", "<")
_OPS = _REDIR + ("&&", "||", ";", "&", "|", "(", ")", "\n")
_PFX = {"{", "}", "!", "if", "then", "elif", "else", "fi", "do", "done", "time", "command", "builtin", "exec", "nohup"}
_GIT_VFLAGS = {"-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--exec-path", "--config-env"}
_GIT_VPFX = tuple(f + "=" for f in _GIT_VFLAGS if f.startswith("--")) + ("-c",)
_SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
_DYN_RE = re.compile(r"\$(?:\{|\(|[A-Za-z_@*#?!0-9-])")
_COMMIT_PUSH_RE = re.compile(r"\bgit\b.*\b(?:commit|push)\b", re.DOTALL)


def _unquote(parts: list) -> str:
    return "".join(s for _, s in parts)


def _deny(why: str) -> dict:
    return {"action": "deny", "reason": f"CLAUDE.md: cannot verify target repo before git commit/push ({why}). Use an explicit literal path: git -C <literal path> ..."}


def _consume_heredocs(text: str, i: int, pending: list) -> tuple[int, bool, bool]:
    n, chd = len(text), False
    for delim, stabs, quoted in pending:
        pos, bstart, closed = i, i, False
        while pos <= n:
            nl = text.find("\n", pos)
            if (text[pos:nl] if nl != -1 else text[pos:]).lstrip("\t" if stabs else "") == delim:
                i, closed = (n if nl == -1 else nl + 1), True; break
            if nl == -1:
                break
            pos = nl + 1
        if not closed:
            return i, chd, True
        chd = chd or (not quoted and ("$(" in text[bstart:pos] or "`" in text[bstart:pos]) and "git" in text[bstart:pos])
    pending.clear()
    return i, chd, False


def _read_word(text: str, i: int) -> tuple[list, bool, int]:
    n, parts, buf, qd = len(text), [], [], False
    flush = lambda: (parts.append((None, "".join(buf))), buf.clear()) if buf else None
    while i < n and text[i] not in " \t\r\n;|&()<>":
        if text.startswith("\\\n", i):
            i += 2
        elif text[i] == "'":
            flush(); end = text.find("'", i + 1)
            if end == -1:
                raise ValueError("unterminated single quote")
            parts.append(("'", text[i + 1:end])); qd, i = True, end + 1
        elif text[i] == '"':
            flush(); i += 1; dq = []
            while i < n and text[i] != '"':
                if text.startswith("\\\n", i):
                    i += 2
                elif text[i] == "\\" and i + 1 < n and text[i + 1] in '$`"\\':
                    dq.append(text[i + 1]); i += 2
                else:
                    dq.append(text[i]); i += 1
            if i >= n:
                raise ValueError("unterminated double quote")
            parts.append(('"', "".join(dq))); qd, i = True, i + 1
        elif text[i] == "\\" and i + 1 < n:
            buf.append(text[i + 1]); qd, i = True, i + 2
        else:
            buf.append(text[i]); i += 1
    flush()
    return parts, qd, i


def _tokenize(text: str) -> tuple[list, bool, bool]:
    toks, pending, exp_d, stabs, chd, i, n = [], [], False, False, False, 0, len(text)
    while i < n:
        if text[i] in " \t\r":
            i += 1
        elif text.startswith("\\\n", i):
            i += 2
        elif text[i] == "#":
            i = n if (nl := text.find("\n", i)) == -1 else nl
        elif (op := next((o for o in _OPS if text.startswith(o, i)), None)) is not None:
            toks.append(("op", op)); i += len(op)
            if exp_d:
                chd, exp_d = True, False
            if op in ("<<", "<<-"):
                exp_d, stabs = True, (op == "<<-")
            elif op == "\n" and pending:
                i, c2, unterm = _consume_heredocs(text, i, pending); chd = chd or c2
                if unterm:
                    return toks, chd, True
        else:
            parts, qd, i = _read_word(text, i); toks.append(("word", parts))
            if exp_d:
                exp_d, delim = False, _unquote(parts)
                if not delim or any(q in (None, '"') and ("$" in s or "`" in s) for q, s in parts):
                    chd = True
                else:
                    pending.append((delim, stabs, qd))
    return toks, chd, bool(pending)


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
    out = []
    for base in base_dirs:
        cand = os.path.normpath(raw if os.path.isabs(raw) else os.path.join(base, raw))
        if not os.path.isdir(cand):
            return [], f"missing directory: {cand}"
        if cand not in out:
            out.append(cand)
    return out, None


def _has_complex_syntax(tokens: list) -> bool:
    cmd_pos, expect_c = True, False
    for kind, val in tokens:
        if kind == "op":
            cmd_pos, expect_c = val in (";", "&&", "||", "|", "&", "(", "\n"), False; continue
        word = _unquote(val)
        if any(q in (None, '"') and ("$(" in s or "`" in s) for q, s in val) or (val and val[0][0] is None and val[0][1].startswith(("((", "<(", ">("))):
            return True
        if cmd_pos:
            if word in _PFX or re.match(r"^[A-Za-z_]\w*=", word):
                continue
            base = os.path.basename(word)
            if base in ("eval", "case"):
                return True
            expect_c, cmd_pos = base in _SHELLS, False
        elif expect_c and word.startswith("-") and "c" in word[1:]:
            return True
    return False


def _apply_cd(args: list, dirs: list[str], stack: list[str], is_pushd: bool) -> tuple[list[str], list[str], str | None]:
    pushd_n, clean = False, []
    for p in args:
        w = _unquote(p)
        if p and p[0][0] is None and ((is_pushd and w == "-n") or w in ("--", "-L", "-P", "-e", "-@")):
            pushd_n = pushd_n or (is_pushd and w == "-n")
        else:
            clean.append(p)
    if not clean:
        home = os.environ.get("HOME", "")
        return ([], stack, "pushd with no arguments" if is_pushd else "HOME unavailable") if (is_pushd or not home or not os.path.isdir(home)) else ([os.path.normpath(home)], stack, None)
    if len(clean) > 1 or (is_pushd and _unquote(clean[0]).startswith(("+", "-"))):
        return [], stack, "invalid directory argument"
    nd, err = _resolve_path(clean[0], dirs)
    return ([], stack, err) if err else ((dirs if (is_pushd and pushd_n) else nd), (stack + [nd[0] if pushd_n else dirs[0]] if len(dirs) == 1 else []) if is_pushd else stack, None)


def _parse_git(args: list, dirs: list[str], err: str | None) -> tuple[dict | None, str | None]:
    cur_dirs, cur_err, check_p, norm_p, subcmd, i = list(dirs), err, ["git"], ["git"], "", 0
    clean = lambda s: re.sub(r"[;&|\n]+", "_", s)
    while i < len(args):
        parts = args[i]; w = _unquote(parts)
        if w == "-C" or (w.startswith("-C") and len(w) > 2):
            if w == "-C" and i + 1 >= len(args):
                return (None, cur_err or "git -C missing directory")
            p_arg = args[i + 1] if w == "-C" else [p for p in [(parts[0][0], parts[0][1][2:])] + parts[1:] if p[1]]
            if not cur_err:
                nxt, cur_err = _resolve_path(p_arg, cur_dirs)
                cur_dirs = cur_dirs if cur_err else nxt
            i += 2 if w == "-C" else 1
        elif w in _GIT_VFLAGS:
            check_p.extend([clean(w)] + ([clean(_unquote(args[i + 1]))] if i + 1 < len(args) else [])); i += 2
        elif w.startswith("-"):
            if w.startswith(_GIT_VPFX):
                check_p.append(clean(w))
            i += 1
        else:
            subcmd = w; rest = [clean(_unquote(p)) for p in args[i:]]
            check_p.extend(rest); norm_p.extend(rest); break
    if subcmd in ("commit", "push") and cur_err:
        return None, cur_err
    return ({"dirs": cur_dirs, "subcmd": subcmd, "check_cmd": " ".join(check_p), "norm_cmd": " ".join(norm_p)}, None) if subcmd else (None, None)


def _walk_commands(tokens: list, start_dir: str) -> dict:
    dirs, err, stack, c_dirs, c_err, in_rhs, cond_cd = [start_dir], None, [], [start_dir], None, False, False
    pipe_st, sub_stack, if_stack, cmds, seg, skip_redir = None, [], [], [], [], False
    merge = lambda a, b: a + [d for d in b if d not in a]

    for kind, val in tokens + [("op", ";")]:
        if skip_redir or (kind == "op" and val in _REDIR):
            skip_redir = (kind == "op" and val in _REDIR); continue
        if kind == "word":
            seg.append(val); continue
        words, seg = list(seg), []
        while words and (_unquote(words[0]) in _PFX or re.match(r"^[A-Za-z_]\w*=", _unquote(words[0]))):
            w0 = _unquote(words.pop(0))
            if w0 == "if":
                if_stack.append([(list(dirs), err), [], False])
            elif w0 in ("elif", "else") and if_stack:
                top = if_stack[-1]; top[1].append((list(dirs), err)); top[2] = top[2] or (w0 == "else")
                dirs, err = list(top[0][0]), top[0][1]; c_dirs, c_err, in_rhs, cond_cd = list(dirs), err, False, False
            elif w0 == "fi" and if_stack:
                entry, ends, has_else = if_stack.pop()
                all_ends, dirs, err = ends + [(dirs, err)] + ([] if has_else else [entry]), [], None
                for ed, ee in all_ends:
                    dirs, err = merge(dirs, ed), err or ee
                dirs = dirs or [start_dir]; c_dirs, c_err, in_rhs, cond_cd = list(dirs), err, False, False
        pre_dirs, pre_err = list(dirs), err
        if words:
            name = os.path.basename(_unquote(words[0]))
            if name in ("cd", "pushd"):
                if in_rhs:
                    stack, cond_cd = [], True
                nd, ns, ne = _apply_cd(words[1:], dirs, stack, name == "pushd")
                dirs, stack, err = (dirs, stack, err or ne) if ne else (nd, ns, err)
            elif name == "popd":
                pop_n = any(_unquote(p) == "-n" for p in words[1:]); cond_cd = cond_cd or in_rhs
                if len(words) > (2 if pop_n else 1) or not stack:
                    err = err or "popd stack unknown"
                else:
                    dirs, stack = (dirs, stack[:-1]) if pop_n else ([stack[-1]], stack[:-1])
            elif name in ("git", "env"):
                k, ed, ee = (1 if name == "env" else 0), list(dirs), err
                while name == "env" and k < len(words) and (_unquote(words[k]).startswith("-") or "=" in _unquote(words[k])):
                    if _unquote(words[k]) == "-C" and k + 1 < len(words):
                        nd, ne = _resolve_path(words[k + 1], ed); ed, ee = (ed, ee or ne) if ne else (nd, ee); k += 2
                    else:
                        k += 1
                if k < len(words) and os.path.basename(_unquote(words[k])) == "git":
                    entry, ge = _parse_git(words[k + 1:], ed, ee)
                    if ge:
                        return _deny(ge)
                    if entry:
                        cmds.append(entry)
        if val == "(":
            sub_stack.append((list(dirs), err, list(stack), list(c_dirs), c_err, in_rhs, cond_cd, pipe_st)); pipe_st = None
        elif val == ")":
            dirs, err, pipe_st = (pipe_st[0], pipe_st[1], None) if pipe_st else (dirs, err, None)
            if sub_stack:
                dirs, err, stack, c_dirs, c_err, in_rhs, cond_cd, pipe_st = sub_stack.pop()
        elif val == "|":
            pipe_st = pipe_st or (pre_dirs, pre_err); dirs, err, stack = list(pipe_st[0]), pipe_st[1], []
        elif val == "&":
            dirs, err = pipe_st if pipe_st is not None else (pre_dirs, pre_err)
            pipe_st, c_dirs, c_err, in_rhs, cond_cd, stack = None, list(dirs), err, False, False, []
        elif val in ("&&", "||", ";", "\n"):
            dirs, err, pipe_st = (pipe_st[0], pipe_st[1], None) if pipe_st else (dirs, err, None)
            if val in ("&&", "||"):
                cond_cd, in_rhs = cond_cd or (val == "||"), True
            else:
                if cond_cd:
                    dirs, err = merge(c_dirs, dirs), c_err or err
                c_dirs, c_err, in_rhs, cond_cd = list(dirs), err, False, False
    return {"action": "parsed", "commands": cmds}


def analyze_command(cmd: str, cwd: str | None = None) -> dict:
    """Analyze a shell command and resolve git command target directories."""
    start = os.path.normpath(cwd) if cwd else os.getcwd()
    if "git" not in cmd:
        return {"action": "parsed", "commands": []}
    try:
        tokens, complex_hd, unterminated = _tokenize(cmd)
    except ValueError as exc:
        return _deny(str(exc)) if _COMMIT_PUSH_RE.search(cmd) else {"action": "fallback", "resolved_dir": ""}
    if unterminated:
        return _deny("unterminated heredoc with git")
    res = _walk_commands(tokens, start)
    if res["action"] != "deny" and (complex_hd or _has_complex_syntax(tokens)):
        rdir = res["commands"][-1]["dirs"][0] if res["commands"] and res["commands"][-1]["dirs"] else ""
        return {"action": "fallback", "resolved_dir": rdir}
    return res


def main() -> None:
    try:
        p = json.load(sys.stdin)
        print(json.dumps(analyze_command((p.get("tool_input") or {}).get("command") or "", p.get("cwd") or os.getcwd())))
    except Exception:
        print(json.dumps({"action": "fallback", "resolved_dir": ""}))


if __name__ == "__main__":
    main()
