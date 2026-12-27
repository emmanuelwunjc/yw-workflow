#!/usr/bin/env python3
"""Read the ticket and repository of `gh issue develop` for hooks/loop1-plan-guard.py."""
import re

from gh_shell_lib import normalize_repo
from pr_cmd_parser import _resolve_repo_value, _split_pr_subcommand, read_flags

_VALUE_FLAGS = frozenset({"-R", "--repo", "-n", "--name", "-b", "--base", "--branch-repo", "--worktree"})
_ISSUE_REF = re.compile(r"^(?:(\d+)|https?://[^/]+/([^/]+/[^/]+)/issues/(\d+))$")
_READ_ONLY = {"--list": "list", "-l": "list", "--help": "help", "-h": "help"}


def parse_issue_develop(gh_args, env_vars):
    """(ticket, repo, repo_error) for `gh issue develop <ticket>`, else None. The last -R/--repo
    wins, then the repository in an issue URL, then GH_REPO. repo is None when none is set."""
    sub, _, repo, repo_err = _split_pr_subcommand(gh_args, env_vars, "issue", ("develop",))
    if sub is None:
        return None
    hit, named, read_only = None, False, {}
    for flag, value in read_flags(gh_args, _VALUE_FLAGS):
        if flag is None:
            hit = hit or _ISSUE_REF.match(value)
        elif flag in _READ_ONLY:  # a repeated boolean flag is last-wins
            read_only[_READ_ONLY[flag]] = value.lower() not in ("false", "f", "0")
        elif flag in ("-R", "--repo") and value is None:
            named, repo, repo_err = True, None, "missing value for -R/--repo"
        elif flag in ("-R", "--repo"):
            named = True
            repo, repo_err = _resolve_repo_value(value, env_vars, "-R/--repo")
    if hit is None or any(read_only.values()):
        return None
    if hit.group(2) and not named:
        repo, repo_err = normalize_repo(hit.group(2)), None
    return hit.group(1) or hit.group(3), repo, repo_err
