#!/usr/bin/env python3
"""Parse a Bash hook payload into normalized git command records."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from git_safety_lex import ComplexShellSyntaxError, tokenize_shell  # noqa: E402
from git_safety_scan import scan_and_strip  # noqa: E402
from git_safety_shell import may_contain_git, resolve_dir, unwrap_command  # noqa: E402

SHELL_RUNNERS = frozenset({"bash", "sh", "zsh"})
GIT_GLOBAL_VAL_FLAGS = frozenset({
    "-c", "--git-dir", "--work-tree", "--namespace",
    "--super-prefix", "--exec-path", "--config-env",
})
COMMIT_VAL_FLAGS = frozenset({
    "-m", "--message", "-F", "--file", "-C", "--reuse-message",
    "-c", "--reedit-message", "--fixup", "--squash", "-t", "--template",
    "--author", "--date", "--cleanup", "--trailer", "--pathspec-from-file",
})
PUSH_VAL_FLAGS = frozenset({"--repo", "--receive-pack", "--exec", "-o", "--push-option"})
BUILTIN_GIT_CMDS = frozenset({
    "commit", "push", "status", "reset", "clean",
    "checkout", "restore", "switch", "pull", "stash",
})


def _cd_target(name: str, args: list[str], cwd: str | None, cwd_why: str):
    """Resolve cd/pushd/popd into (new_cwd, reason_if_none)."""
    if name == "popd":
        return None, "`popd` leaves the shell in an unknown directory"
    if name == "cd":
        rest, past_dd = [], False
        for a in args:
            if not past_dd and a == "--":
                past_dd = True
            elif not past_dd and len(a) >= 2 and a[0] == "-" and set(a[1:]) <= {"L", "P", "e", "@"}:
                continue
            else:
                rest.append(a)
        if len(rest) != 1:
            return None, "cannot resolve `cd` with missing or extra arguments"
        return resolve_dir(rest[0], cwd)
    rest, past_dd = [], False
    for a in args:
        if not past_dd and a == "--":
            past_dd = True
        elif not past_dd and a == "-n":
            return cwd, cwd_why
        else:
            rest.append(a)
    if len(rest) != 1 or rest[0].startswith("+") or (rest[0].startswith("-") and rest[0][1:].isdigit()):
        return None, "cannot resolve `pushd` target"
    return resolve_dir(rest[0], cwd)


def _git_aliases(repo_dir: str, cache: dict) -> dict:
    """Return {alias_name: expansion} for repo_dir."""
    if repo_dir in cache:
        return cache[repo_dir]
    aliases = {}
    try:
        res = subprocess.run(
            ["git", "-C", repo_dir, "config", "--get-regexp", r"^alias\."],
            capture_output=True, text=True, timeout=5,
        )
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                key, _, val = line.partition(" ")
                if key.startswith("alias."):
                    aliases[key[6:]] = val
    except Exception:
        pass
    cache[repo_dir] = aliases
    return aliases


def _scan_flags(args: list[str], val_flags: frozenset, short_val_chars: str = "") -> tuple[list[str], list[str]]:
    """Return (flags_before_dd, positional_args) skipping values of val_flags."""
    flags, pos, past_dd, i = [], [], False, 0
    while i < len(args):
        a = args[i]
        if past_dd:
            pos.append(a)
        elif a == "--":
            past_dd = True
        elif a in val_flags or (
            short_val_chars and a.startswith("-") and not a.startswith("--")
            and len(a) >= 2 and a[-1] in short_val_chars
            and not any(c in short_val_chars for c in a[1:-1])
        ):
            i += 1
        elif a.startswith("-"):
            flags.append(a)
        else:
            pos.append(a)
        i += 1
    return flags, pos


def _classify_git(subcmd: str, sub_args: list[str], git_dir: str | None, git_why: str, core_hooks_path: bool) -> dict:
    """Classify one git invocation into rule-ready fields."""
    no_verify = no_gpg_sign = push_force = destructive = tree_move = False
    push_targets = []

    if subcmd == "commit":
        flags, _ = _scan_flags(sub_args, COMMIT_VAL_FLAGS, "mFCct")
        no_verify = "--no-verify" in flags
        no_gpg_sign = "--no-gpg-sign" in flags
    elif subcmd == "push":
        flags, pos = _scan_flags(sub_args, PUSH_VAL_FLAGS, "o")
        no_verify = "--no-verify" in flags
        push_force = any(
            a in ("--force", "--force-with-lease") or a.startswith("--force-with-lease=")
            or (not a.startswith("--") and "f" in a[1:])
            for a in flags
        )
        for ref in pos[1:]:
            if ref.startswith("+"):
                push_force = True
            dest = ref.lstrip("+").split(":", 1)[-1]
            if dest.startswith("refs/heads/"):
                dest = dest[len("refs/heads/"):]
            push_targets.append(dest)
        if push_force and not push_targets:
            push_targets = [""]
    elif subcmd == "reset":
        flags, _ = _scan_flags(sub_args, frozenset())
        destructive = "--hard" in flags
    elif subcmd == "clean":
        flags, _ = _scan_flags(sub_args, frozenset({"-e", "--exclude"}))
        destructive = any(a == "--force" or (not a.startswith("--") and "f" in a[1:]) for a in flags)
    elif subcmd == "checkout":
        tree_move = True
        destructive = "--" in sub_args or "." in sub_args
    elif subcmd == "restore":
        destructive = True
    elif subcmd in ("switch", "pull", "stash"):
        tree_move = True

    return {
        "dir": git_dir, "dir_why": git_why, "subcmd": subcmd,
        "core_hooks_path": core_hooks_path, "no_verify": no_verify,
        "no_gpg_sign": no_gpg_sign, "push_force": push_force,
        "push_targets": push_targets, "destructive": destructive, "tree_move": tree_move,
    }


def _parse_git(args: list[str], cwd: str | None, cwd_why: str, alias_cache: dict, depth: int) -> list[dict]:
    """Parse global git flags, expand aliases, and return command records."""
    git_dir, git_why, core_hooks_path, i = cwd, cwd_why, False, 0
    while i < len(args):
        a = args[i]
        if a == "--":
            i += 1
            break
        if not a.startswith("-"):
            break
        if a == "-C":
            if i + 1 < len(args):
                git_dir, git_why = resolve_dir(args[i + 1], git_dir)
                i += 2
            else:
                git_dir, git_why = None, "missing argument to `git -C`"
                i += 1
        elif a.startswith("-C") and len(a) > 2:
            git_dir, git_why = resolve_dir(a[2:], git_dir)
            i += 1
        elif a == "-c" and i + 1 < len(args):
            core_hooks_path = core_hooks_path or ("core.hookspath" in args[i + 1].lower())
            i += 2
        elif a.startswith("-c") and len(a) > 2:
            core_hooks_path = core_hooks_path or ("core.hookspath" in a[2:].lower())
            i += 1
        elif a in GIT_GLOBAL_VAL_FLAGS:
            i += 2
        else:
            i += 1
    subcmd = args[i] if i < len(args) else ""
    sub_args = args[i + 1 :] if i < len(args) else []
    if subcmd and subcmd not in BUILTIN_GIT_CMDS and git_dir:
        val = _git_aliases(git_dir, alias_cache).get(subcmd)
        if val:
            if val.startswith("!"):
                return _walk(val[1:], git_dir, git_why, alias_cache, depth + 1)
            try:
                expanded = shlex.split(val)
            except ValueError:
                expanded = val.split()
            if expanded:
                subcmd, sub_args = expanded[0], expanded[1:] + sub_args
    return [_classify_git(subcmd, sub_args, git_dir, git_why, core_hooks_path)] if subcmd else []


def _shell_c_script(args: list[str]):
    """Return the script string passed to bash/sh/zsh -c, or None."""
    i, saw_c = 0, False
    while i < len(args):
        a = args[i]
        if a in ("--", "-"):
            i += 1
            break
        if not a.startswith(("-", "+")) or a == "+":
            break
        is_short = not a.startswith("--") and len(a) >= 2
        if a[0] == "-" and is_short and "c" in a[1:]:
            saw_c = True
        if a in ("--rcfile", "--init-file") or (is_short and a[-1] in "oO"):
            i += 2
            continue
        i += 1
    return args[i] if (saw_c and i < len(args)) else None


def _walk(
    text: str, cwd: str | None, cwd_why: str, alias_cache: dict, depth: int = 0, strip: bool = True,
) -> list[dict]:
    """Walk a shell command string and collect normalized git command records."""
    if depth > 4 or not text.strip():
        return []
    if strip:
        cleaned, reason, git_check, ansic_sub = scan_and_strip(text)
        if reason:
            if may_contain_git(git_check, ansic_sub):
                raise ComplexShellSyntaxError(reason)
            return []
    else:
        cleaned = text
    out, subshells, seg, seg_subs, skip_next = [], [], [], [], False
    for tok, is_op, subs in tokenize_shell(cleaned) + [("\n", True, [])]:
        seg_subs.extend(subs)
        if skip_next:
            skip_next = False
            continue
        if not is_op:
            seg.append(tok)
            continue
        if "<" in tok or ">" in tok:
            skip_next = True
            continue
        raw, raw_subs, seg, seg_subs = seg, seg_subs, [], []
        for sub in raw_subs:
            out.extend(_walk(sub, cwd, cwd_why, alias_cache, depth + 1, strip=False))
        if raw:
            words, cmd_cwd, cmd_why = unwrap_command(raw, cwd, cwd_why)
            if words:
                base = os.path.basename(words[0])
                if base in ("cd", "pushd", "popd"):
                    cwd, cwd_why = _cd_target(base, words[1:], cwd, cwd_why)
                elif base == "eval":
                    out.extend(_walk(" ".join(words[1:]), cmd_cwd, cmd_why, alias_cache, depth + 1, strip=True))
                elif base in SHELL_RUNNERS:
                    script = _shell_c_script(words[1:])
                    if script:
                        out.extend(_walk(script, cmd_cwd, cmd_why, alias_cache, depth + 1, strip=True))
                elif base == "git":
                    out.extend(_parse_git(words[1:], cmd_cwd, cmd_why, alias_cache, depth))
        if tok == "(":
            subshells.append((cwd, cwd_why))
        elif tok == ")" and subshells:
            cwd, cwd_why = subshells.pop()
    return out


def parse_command(cmd: str, start_cwd: str) -> dict:
    """Entrypoint: parse cmd starting at start_cwd."""
    if start_cwd and os.path.isdir(start_cwd):
        cwd, cwd_why = os.path.normpath(start_cwd), ""
    else:
        cwd, cwd_why = None, f"working directory does not exist: `{start_cwd}`"
    try:
        return {"commands": _walk(cmd, cwd, cwd_why, {}, strip=True)}
    except (ComplexShellSyntaxError, ValueError) as exc:
        msg = (
            f"CLAUDE.md: git-safety-guard cannot safely verify git commands combined with "
            f"complex shell syntax ({exc}). Simplify the shell expression or run the git command separately."
        )
        return {"commands": [], "block_reason": msg}


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        print('{"commands":[]}')
        return
    cmd = (payload.get("tool_input") or {}).get("command") or ""
    start_cwd = payload.get("cwd") or os.getcwd()
    print(json.dumps(parse_command(cmd, start_cwd)))


if __name__ == "__main__":
    main()
