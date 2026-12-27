#!/usr/bin/env python3
"""Parse Bash commands for `gh pr create`, `gh pr edit`, and `gh api` PR writes."""
from __future__ import annotations
from dataclasses import dataclass, field
import json
import re

from gh_shell_lib import (
    iter_gh_commands,
    normalize_repo,
    parse_gh_api_call,
    read_body,
    take_flag,
)

# One segment is a repository held in one variable, e.g. repos/$REPO/pulls.
_PR_CREATE_EP_RE = re.compile(r"^/?repos/([^/]+(?:/[^/]+)?)/pulls/?$")
_PR_PATCH_EP_RE = re.compile(r"^/?repos/([^/]+/[^/]+)/pulls/[0-9]+/?$")
_PR_URL_RE = re.compile(r"https?://[^/]+/([^/]+/[^/]+)/pull/[0-9]+")
_VAR_TOKEN = re.compile(r"\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))")
_API_VALUE_FLAGS = frozenset({
    "-F", "--field", "-f", "--raw-field", "--input", "-H", "--header", "-q", "--jq",
    "-t", "--template", "--hostname", "--cache", "-p", "--preview", "-X", "--method",
})
_CREATE_VAL_FLAGS = (
    ("-a", "--assignee"), ("-r", "--reviewer"), ("-m", "--milestone"),
    ("-p", "--project"), ("", "--recover"), ("", "--attach"),
)
_EDIT_VAL_FLAGS = (
    ("-B", "--base"), ("", "--add-assignee"), ("", "--remove-assignee"),
    ("", "--add-reviewer"), ("", "--remove-reviewer"),
    ("", "--add-project"), ("", "--remove-project"), ("-m", "--milestone"),
    ("", "--attach"),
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
    head: str | None = None
    repo_error: str | None = None


def _take_any(args, i, specs):
    for sf, lf in specs:
        val, ni = take_flag(args, i, sf, lf)
        if val is not None:
            return val, ni
    return None, i


def _expand_shell_value(raw, env_vars):
    """Expand simple $VAR/${VAR} references from env_vars, or return None if unresolved."""
    if not isinstance(raw, str) or "`" in raw or "$(" in raw:
        return None
    missing = False

    def _sub(match):
        nonlocal missing
        name = match.group(1) or match.group(2)
        if name not in env_vars:
            missing = True
            return match.group(0)
        val = env_vars[name]
        if not isinstance(val, str) or "$" in val or "`" in val:
            missing = True
            return match.group(0)
        return val

    out = _VAR_TOKEN.sub(_sub, raw)
    if missing or "$" in out or "`" in out:
        return None
    return out


def _resolve_repo_value(raw, env_vars, label):
    exp = _expand_shell_value(raw, env_vars)
    norm = normalize_repo(exp)
    if norm is not None:
        return norm, None
    return None, f"cannot read {label} target repository ({raw!r})"


def _default_repo(env_vars):
    raw = env_vars.get("GH_REPO")
    if not isinstance(raw, str) or not raw.strip():
        return None, None
    return _resolve_repo_value(raw, env_vars, "GH_REPO")


def _split_pr_subcommand(gh_args, env_vars, group="pr", verbs=("create", "edit")):
    """Scan up to `<group> <verb>`, resolving leading -R/--repo and GH_REPO."""
    repo, repo_err = _default_repo(env_vars)
    stage, i = 0, 0
    while i < len(gh_args):
        a = gh_args[i]
        if a == "--":
            return None, [], repo, repo_err
        if (v := take_flag(gh_args, i, "-R", "--repo"))[0] is not None:
            repo, repo_err = _resolve_repo_value(v[0], env_vars, "-R/--repo")
            i = v[1]
        elif a in ("-R", "--repo"):
            repo, repo_err, i = None, "missing value for -R/--repo", i + 1
        elif stage == 0:
            if a == group:
                stage = 1
            elif not a.startswith("-"):
                return None, [], repo, repo_err
            i += 1
        else:
            if a in verbs:
                return a, gh_args[i + 1:], repo, repo_err
            if not a.startswith("-"):
                return None, [], repo, repo_err
            i += 1
    return None, [], repo, repo_err


def _parse_pr_create(args, repo, repo_err, env_vars, cwd, heredocs, hfiles, stdin_txt):
    title, body, has_body, labels, base, head = "", None, False, [], None, None
    tmpl, draft, fill, inter, err, i = None, False, False, False, None, 0
    while i < len(args):
        a = args[i]
        if a == "--":
            break
        if a in ("-h", "--help", "-w", "--web", "-e", "--editor"):
            inter, i = True, i + 1
        elif a in ("-d", "--draft"):
            draft, i = True, i + 1
        elif a in ("-f", "--fill", "--fill-first", "--fill-verbose"):
            fill, i = True, i + 1
        elif (v := take_flag(args, i, "-R", "--repo"))[0] is not None:
            repo, repo_err = _resolve_repo_value(v[0], env_vars, "-R/--repo")
            i = v[1]
        elif a in ("-R", "--repo"):
            repo, repo_err, i = None, "missing value for -R/--repo", i + 1
        elif (v := take_flag(args, i, "-t", "--title"))[0] is not None:
            title, i = v
        elif (v := take_flag(args, i, "-b", "--body"))[0] is not None:
            has_body, body, i = True, heredocs.get(v[0], v[0]), v[1]
        elif (v := take_flag(args, i, "-F", "--body-file"))[0] is not None:
            has_body = True
            body, e2 = read_body(v[0], env_vars, cwd, hfiles, stdin_txt)
            if e2 is not None and err is None:
                err = e2
            i = v[1]
        elif (v := take_flag(args, i, "-l", "--label"))[0] is not None:
            labels.extend(x.strip() for x in v[0].split(",") if x.strip())
            i = v[1]
        elif (v := take_flag(args, i, "-T", "--template"))[0] is not None:
            tmpl, i = v
        elif (v := take_flag(args, i, "-B", "--base"))[0] is not None:
            exp = _expand_shell_value(v[0], env_vars)
            base, i = (exp if exp is not None else v[0]), v[1]
        elif (v := take_flag(args, i, "-H", "--head"))[0] is not None:
            exp = _expand_shell_value(v[0], env_vars)
            head, i = (exp if exp is not None else v[0]), v[1]
        elif a in ("-H", "--head"):
            head, i = "", i + 1
        elif (v := _take_any(args, i, _CREATE_VAL_FLAGS))[0] is not None:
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
    return PrWriteCall(
        "gh_pr_create", repo, cwd, title, body, labels, tmpl, draft, fill, err, base,
        head=head, repo_error=repo_err,
    )


def _parse_pr_edit(args, repo, repo_err, env_vars, cwd, heredocs, hfiles, stdin_txt):
    title, body, has_body, labels, err, rest, i = "", None, False, [], None, [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            rest.extend(args[i + 1:])
            break
        if (v := take_flag(args, i, "-R", "--repo"))[0] is not None:
            repo, repo_err = _resolve_repo_value(v[0], env_vars, "-R/--repo")
            i = v[1]
        elif a in ("-R", "--repo"):
            repo, repo_err, i = None, "missing value for -R/--repo", i + 1
        elif (v := take_flag(args, i, "-t", "--title"))[0] is not None:
            title, i = v
        elif (v := take_flag(args, i, "-b", "--body"))[0] is not None:
            has_body, body, i = True, heredocs.get(v[0], v[0]), v[1]
        elif (v := take_flag(args, i, "-F", "--body-file"))[0] is not None:
            has_body = True
            body, e2 = read_body(v[0], env_vars, cwd, hfiles, stdin_txt)
            if e2 is not None and err is None:
                err = e2
            i = v[1]
        elif (v := take_flag(args, i, "", "--add-label"))[0] is not None:
            labels.extend(x.strip() for x in v[0].split(",") if x.strip())
            i = v[1]
        elif (v := take_flag(args, i, "", "--remove-label"))[0] is not None:
            i = v[1]
        elif (v := _take_any(args, i, _EDIT_VAL_FLAGS))[0] is not None:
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
    return PrWriteCall("gh_pr_edit", repo, cwd, title, body, labels, None, False, False, err, repo_error=repo_err)


def read_flags(args, value_flags):
    """Read words as `gh` (Cobra) does: yield (flag, value), and (None, word) for a positional.

    A flag in value_flags takes the next word, whatever it looks like. Short flags can be
    bundled. A flag that takes no value gets "". A value flag with no word left gets None.
    After `--` each word is positional."""
    i = 0
    while i < len(args):
        word, i = args[i], i + 1
        if word == "--":
            for rest in args[i:]:
                yield None, rest
            return
        if word.startswith("--"):
            flag, joined, value = word.partition("=")
        elif word.startswith("-") and len(word) > 1:
            for j in range(1, len(word)):
                flag, tail = "-" + word[j], word[j + 1:]
                if flag in value_flags or tail.startswith("="):
                    break
                if tail:
                    yield flag, ""
            joined, value = tail, tail[1:] if tail.startswith("=") else tail
        else:
            yield None, word
            continue
        if not joined and flag in value_flags:
            value, i = (args[i], i + 1) if i < len(args) else (None, i)
        yield flag, value


def _api_payload(args, env_vars, cwd, heredocs, hfiles, stdin_txt):
    """(request fields, error when the body cannot be read) of a `gh api` call.

    With --input, gh sends the field flags in the query string, so only the file holds
    the body. A file that cannot be read gives no field."""
    fields, payload, field_err, input_err = {}, None, None, None
    for flag, value in read_flags(args, _API_VALUE_FLAGS):
        if value is None:
            continue
        if flag in ("-f", "--raw-field", "-F", "--field"):
            key, _, val = value.partition("=")
            val = heredocs.get(val, val)
            if flag in ("-F", "--field") and val.startswith("@"):
                val, err = read_body(val[1:], env_vars, cwd, hfiles, stdin_txt)
                if key == "body":
                    field_err = field_err or err
            fields[key] = val
        elif flag == "--input":
            try:
                raw, input_err = read_body(value, env_vars, cwd, hfiles, stdin_txt)
                payload = json.loads(raw) if input_err is None else {}
            except ValueError as exc:
                payload, input_err = {}, "cannot read JSON in --input: %s" % exc
            if not isinstance(payload, dict):
                payload, input_err = {}, "--input JSON payload must be an object"
    if payload is None:
        return fields, field_err
    return payload, input_err


def _parse_pr_api(args, env_vars, cwd, heredocs, hfiles, stdin_txt):
    api = parse_gh_api_call(
        args, env_vars, cwd, heredocs, hfiles, stdin_txt, allowed_methods=("POST", "PATCH")
    )
    if api is None:
        return None
    if api.method == "POST" and (hit := _PR_CREATE_EP_RE.match(api.endpoint)):
        repo, repo_err = api.repo, None
        if repo is None:
            repo, repo_err = _resolve_repo_value(hit.group(1), env_vars, "gh api")
        data, body_err = _api_payload(args, env_vars, cwd, heredocs, hfiles, stdin_txt)
        head, base, body = data.get("head"), data.get("base"), data.get("body")
        body = body if isinstance(body, str) else None
        # "" keeps the local HEAD from standing in for a head that cannot be read.
        head = _expand_shell_value(head, env_vars) or ""
        base = (_expand_shell_value(base, env_vars) or base) if isinstance(base, str) else None
        return PrWriteCall("gh_api_create", repo, cwd, api.title, body, api.labels, None, False, False,
                           body_err, base, head=head, repo_error=repo_err)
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
        sub, rest, repo, repo_err = _split_pr_subcommand(gh_args, cmd_env)
        hit = None
        if sub == "create":
            hit = _parse_pr_create(rest, repo, repo_err, cmd_env, cmd_cwd, heredocs, hfiles, stdin_txt)
        elif sub == "edit":
            hit = _parse_pr_edit(rest, repo, repo_err, cmd_env, cmd_cwd, heredocs, hfiles, stdin_txt)
        if hit is None:
            hit = _parse_pr_api(gh_args, cmd_env, cmd_cwd, heredocs, hfiles, stdin_txt)
        if hit is not None:
            hit.env = cmd_env
            calls.append(hit)
    return calls
