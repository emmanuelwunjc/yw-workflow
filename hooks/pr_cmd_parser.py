#!/usr/bin/env python3
"""Parse Bash commands for `gh pr create`, `gh pr edit`, and `gh api` PR writes."""
from dataclasses import dataclass, field
import re

from gh_shell_lib import (
    iter_gh_commands,
    normalize_repo,
    parse_gh_api_call,
    read_body,
    take_flag,
)

_PR_CREATE_EP_RE = re.compile(r"^/?repos/([^/]+/[^/]+)/pulls/?$")
_PR_PATCH_EP_RE = re.compile(r"^/?repos/([^/]+/[^/]+)/pulls/[0-9]+/?$")
_PR_URL_RE = re.compile(r"https?://[^/]+/([^/]+/[^/]+)/pull/[0-9]+")
_CREATE_VAL_FLAGS = (
    ("-B", "--base"), ("-H", "--head"), ("-a", "--assignee"),
    ("-r", "--reviewer"), ("-m", "--milestone"), ("-p", "--project"),
    ("", "--recover"),
)
_EDIT_VAL_FLAGS = (
    ("-B", "--base"), ("", "--add-assignee"), ("", "--remove-assignee"),
    ("", "--add-reviewer"), ("", "--remove-reviewer"),
    ("", "--add-project"), ("", "--remove-project"), ("-m", "--milestone"),
)


@dataclass
class PrWriteCall:
    """One parsed PR create/edit command or `gh api` PR create/patch call."""
    kind: str
    target_repo: str | None = None
    effective_cwd: str = ""
    title: str = ""
    body: str | None = None
    labels: list[str] = field(default_factory=list)
    template: str | None = None
    draft: bool = False
    fill: bool = False
    error: str | None = None
    base: str | None = None
    env: dict = field(default_factory=dict)


def _take_any(args, i, specs):
    for sf, lf in specs:
        val, ni = take_flag(args, i, sf, lf)
        if val is not None:
            return val, ni
    return None, i


def _extract_repo_and_pos(args, env_vars):
    repo, pos, i = normalize_repo(env_vars.get("GH_REPO")), [], 0
    while i < len(args):
        val, ni = take_flag(args, i, "-R", "--repo")
        if val is not None:
            repo, i = normalize_repo(val), ni
        else:
            pos.append(args[i])
            i += 1
    return repo, pos


def _parse_pr_create(pos, repo, env_vars, cwd, heredocs, hfiles, stdin_txt):
    title, body, has_body, labels, base = "", None, False, [], None
    tmpl, draft, fill, inter, err, i = None, False, False, False, None, 2
    while i < len(pos):
        a = pos[i]
        if a in ("-h", "--help", "-w", "--web", "-e", "--editor"):
            inter, i = True, i + 1
        elif a in ("-d", "--draft"):
            draft, i = True, i + 1
        elif a in ("-f", "--fill", "--fill-first", "--fill-verbose"):
            fill, i = True, i + 1
        elif (v := take_flag(pos, i, "-t", "--title"))[0] is not None:
            title, i = v
        elif (v := take_flag(pos, i, "-b", "--body"))[0] is not None:
            has_body, body, i = True, heredocs.get(v[0], v[0]), v[1]
        elif (v := take_flag(pos, i, "-F", "--body-file"))[0] is not None:
            has_body = True
            body, e2 = read_body(v[0], env_vars, cwd, hfiles, stdin_txt)
            if e2 is not None and err is None:
                err = e2
            i = v[1]
        elif (v := take_flag(pos, i, "-l", "--label"))[0] is not None:
            labels.extend(x.strip() for x in v[0].split(",") if x.strip())
            i = v[1]
        elif (v := take_flag(pos, i, "-T", "--template"))[0] is not None:
            tmpl, i = v
        elif (v := take_flag(pos, i, "-B", "--base"))[0] is not None:
            base, i = v
        elif (v := _take_any(pos, i, _CREATE_VAL_FLAGS))[0] is not None:
            i = v[1]
        else:
            i += 1
    if inter and not has_body and err is None:
        return None
    if fill and not has_body and err is None:
        err = (
            "gh pr create --fill/--fill-first/--fill-verbose omits an explicit PR body; "
            "pass --body or --body-file with ## ELI5 and required PR template sections."
        )
    return PrWriteCall("gh_pr_create", repo, cwd, title, body, labels, tmpl, draft, fill, err, base)


def _parse_pr_edit(pos, repo, env_vars, cwd, heredocs, hfiles, stdin_txt):
    title, body, has_body, labels, err, rest, i = "", None, False, [], None, [], 2
    while i < len(pos):
        a = pos[i]
        if (v := take_flag(pos, i, "-t", "--title"))[0] is not None:
            title, i = v
        elif (v := take_flag(pos, i, "-b", "--body"))[0] is not None:
            has_body, body, i = True, heredocs.get(v[0], v[0]), v[1]
        elif (v := take_flag(pos, i, "-F", "--body-file"))[0] is not None:
            has_body = True
            body, e2 = read_body(v[0], env_vars, cwd, hfiles, stdin_txt)
            if e2 is not None and err is None:
                err = e2
            i = v[1]
        elif (v := take_flag(pos, i, "", "--add-label"))[0] is not None:
            labels.extend(x.strip() for x in v[0].split(",") if x.strip())
            i = v[1]
        elif (v := take_flag(pos, i, "", "--remove-label"))[0] is not None:
            i = v[1]
        elif (v := _take_any(pos, i, _EDIT_VAL_FLAGS))[0] is not None:
            i = v[1]
        else:
            rest.append(a)
            i += 1
    if not has_body and err is None:
        return None
    if repo is None:
        for tok in rest:
            if (m := _PR_URL_RE.search(tok)):
                repo = normalize_repo(m.group(1))
                if repo is not None:
                    break
    return PrWriteCall("gh_pr_edit", repo, cwd, title, body, labels, None, False, False, err)


def _parse_pr_api(args, env_vars, cwd, heredocs, hfiles, stdin_txt):
    api = parse_gh_api_call(
        args, env_vars, cwd, heredocs, hfiles, stdin_txt, allowed_methods=("POST", "PATCH")
    )
    if api is None:
        return None
    if api.method == "POST" and _PR_CREATE_EP_RE.match(api.endpoint):
        return PrWriteCall("gh_api_create", api.repo, cwd, api.title, api.body, api.labels, None, False, False, api.error)
    if api.method == "PATCH" and _PR_PATCH_EP_RE.match(api.endpoint):
        if not api.has_body_field and api.error is None:
            return None
        return PrWriteCall("gh_api_patch", api.repo, cwd, api.title, api.body, api.labels, None, False, False, api.error)
    return None


def parse_pr_writes(command, initial_cwd, depth=0, env_vars=None):
    """Return list of PrWriteCall objects found in command position."""
    calls = []
    for gh_args, cmd_env, cmd_cwd, heredocs, hfiles, stdin_txt in iter_gh_commands(
        command, initial_cwd, depth=depth, env_vars=env_vars
    ):
        repo, pos = _extract_repo_and_pos(gh_args, cmd_env)
        hit = None
        if len(pos) >= 2 and pos[0] == "pr":
            if pos[1] == "create":
                hit = _parse_pr_create(pos, repo, cmd_env, cmd_cwd, heredocs, hfiles, stdin_txt)
            elif pos[1] == "edit":
                hit = _parse_pr_edit(pos, repo, cmd_env, cmd_cwd, heredocs, hfiles, stdin_txt)
        if hit is None:
            hit = _parse_pr_api(gh_args, cmd_env, cmd_cwd, heredocs, hfiles, stdin_txt)
        if hit is not None:
            hit.env = cmd_env
            calls.append(hit)
    return calls
