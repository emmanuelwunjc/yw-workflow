#!/usr/bin/env python3
"""Parse Bash commands for `gh issue create|new` and `gh api` issue creation."""
from __future__ import annotations
from dataclasses import dataclass, field
import re

from gh_shell_lib import (
    iter_gh_commands,
    normalize_repo,
    parse_gh_api_call,
    read_body,
    take_flag,
)

_ISSUE_EP_RE = re.compile(r"^/?repos/([^/]+/[^/]+)/issues/?$")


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


def _parse_gh_issue(args, env_vars, cwd, heredocs, hfiles, stdin_txt):
    repo, pos, i = normalize_repo(env_vars.get("GH_REPO")), [], 0
    while i < len(args):
        val, ni = take_flag(args, i, "-R", "--repo")
        if val is not None:
            repo, i = normalize_repo(val), ni
        else:
            pos.append(args[i])
            i += 1
    if len(pos) < 2 or pos[0] != "issue" or pos[1] not in ("create", "new"):
        return None
    title, body, labels, tmpl, err, inter, i = "", None, [], None, None, False, 2
    while i < len(pos):
        a = pos[i]
        if a in ("-h", "--help", "-w", "--web", "-e", "--editor"):
            inter, i = True, i + 1
        elif a in ("-f", "--fill"):
            i += 1
        elif (v := take_flag(pos, i, "-t", "--title"))[0] is not None:
            title, i = v
        elif (v := take_flag(pos, i, "-b", "--body"))[0] is not None:
            body, i = heredocs.get(v[0], v[0]), v[1]
        elif (v := take_flag(pos, i, "-F", "--body-file"))[0] is not None:
            body, err = read_body(v[0], env_vars, cwd, hfiles, stdin_txt)
            i = v[1]
        elif (v := take_flag(pos, i, "-l", "--label"))[0] is not None:
            labels.extend(x.strip() for x in v[0].split(",") if x.strip())
            i = v[1]
        elif (v := take_flag(pos, i, "-T", "--template"))[0] is not None:
            tmpl, i = v
        else:
            i += 1
    if inter and body is None and err is None:
        return None
    return IssueCreateCall("gh_issue", repo, cwd, title, body, labels, tmpl, err)


def _parse_issue_api(args, env_vars, cwd, heredocs, hfiles, stdin_txt):
    api = parse_gh_api_call(
        args, env_vars, cwd, heredocs, hfiles, stdin_txt, allowed_methods=("POST",)
    )
    if api is None or not _ISSUE_EP_RE.match(api.endpoint):
        return None
    return IssueCreateCall(
        "gh_api", api.repo, cwd, api.title, api.body, api.labels, None, api.error
    )


def parse_issue_creates(command, initial_cwd, depth=0, env_vars=None):
    """Return list of IssueCreateCall objects found in command position."""
    calls = []
    for gh_args, cmd_env, cmd_cwd, heredocs, hfiles, stdin_txt in iter_gh_commands(
        command, initial_cwd, depth=depth, env_vars=env_vars
    ):
        hit = _parse_gh_issue(
            gh_args, cmd_env, cmd_cwd, heredocs, hfiles, stdin_txt
        ) or _parse_issue_api(
            gh_args, cmd_env, cmd_cwd, heredocs, hfiles, stdin_txt
        )
        if hit is not None:
            calls.append(hit)
    return calls
