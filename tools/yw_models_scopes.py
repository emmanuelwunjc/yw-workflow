#!/usr/bin/env python3
"""Scoped override validation, target repo/worktree resolution, and lookup for yw-models."""
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yw_models_pairing
import yw_models_pool

_told_missing = False
RULE_KEYS = frozenset({"id", "note", "match", "roles", "until"})
MATCH_KEYS = frozenset({"repo", "cwd_prefix", "worktree_prefix", "project"})
SUPPORTED_ROLES = ("cli", "orchestrator", "plan", "grill", "worker", "reviewer")
REPO_RE = re.compile(r"^[^/\s:]+/[^/\s:]+$")

def _clean_repo(raw):
    return re.sub(r"\.git$", "", (raw or "").strip(), flags=re.I)

def _validate_prefix(raw, label):
    if not isinstance(raw, str) or not raw or "\x00" in raw or not raw.startswith(("/", "~/")):
        raise ValueError("%s prefix must be /... or ~/... without NUL bytes" % label)
    expanded = os.path.expanduser(raw)
    norm, prefix_real = Path(os.path.normpath(expanded)), Path(os.path.realpath(expanded))
    home_real = Path(os.path.realpath(os.path.expanduser("~")))
    tmp_roots = {Path("/tmp"), Path("/private/tmp")} | ({Path(os.path.realpath("/tmp"))} if os.path.exists("/tmp") else set())
    if (home_real.is_relative_to(prefix_real)
            or any(r.is_relative_to(norm) or r.is_relative_to(prefix_real) for r in tmp_roots)
            or len(norm.parts) < 3 or len(prefix_real.parts) < 3):
        raise ValueError("%s prefix is too broad: %r" % (label, raw))
    return str(prefix_real)

def _check_repo(item):
    slug = _clean_repo(item)
    if not REPO_RE.match(slug):
        raise ValueError("invalid scoped repo matcher: %r" % (item,))
    return slug.lower()

def _validate_match(raw_match):
    if not isinstance(raw_match, dict) or not raw_match or (set(raw_match) - MATCH_KEYS):
        raise ValueError("scoped_overrides match must be a non-empty object with valid keys")
    out = {}
    for key, val in raw_match.items():
        items = [val] if isinstance(val, str) else val
        if not isinstance(items, list) or not items or not all(isinstance(x, str) and x for x in items):
            raise ValueError("matcher %s must be a non-empty string or list of strings" % key)
        if key == "repo":
            out[key] = [_check_repo(item) for item in items]
        elif key in ("cwd_prefix", "worktree_prefix"):
            out[key] = [_validate_prefix(item, key) for item in items]
        else:
            if any(any(ch.isspace() for ch in item) for item in items):
                raise ValueError("project matcher must not contain whitespace")
            out[key] = [item.lower() for item in items]
    return out

def validate_scoped_overrides(raw, validate_role_fn, allowed_efforts, parse_date_fn, today=None):
    """Validate scoped_overrides list and return active (non-expired) rules."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("scoped_overrides must be a list")
    ref_day, active = today or datetime.date.today(), []
    for idx, rule in enumerate(raw):
        if not isinstance(rule, dict) or (set(rule) - RULE_KEYS):
            raise ValueError("invalid scoped_overrides[%d] rule keys" % idx)
        if any(opt in rule and not isinstance(rule[opt], str) for opt in ("id", "note")):
            raise ValueError("scoped_overrides[%d] id/note must be strings" % idx)
        match, raw_roles = _validate_match(rule.get("match")), rule.get("roles")
        if not isinstance(raw_roles, dict) or not raw_roles:
            raise ValueError("scoped_overrides[%d].roles must be a non-empty object" % idx)
        roles = {}
        for role_name, spec_val in raw_roles.items():
            if role_name not in SUPPORTED_ROLES:
                raise ValueError("unsupported scoped role: %s" % role_name)
            items = [spec_val] if isinstance(spec_val, dict) else spec_val
            if not isinstance(items, list) or not items:
                raise ValueError("scoped_overrides[%d].roles.%s must be a spec or non-empty list" % (idx, role_name))
            roles[role_name] = [validate_role_fn(s, "scoped[%d]:%s[%d]" % (idx, role_name, j), allowed_efforts)
                                for j, s in enumerate(items)]
        if not (ref_day >= parse_date_fn(rule["until"]) if rule.get("until") is not None else False):
            active.append({"match": match, "roles": roles,
                           **{k: rule[k] for k in ("id", "note", "until") if rule.get(k) is not None}})
    return active

def remote_target(found):
    """Return (is_remote, remote_env) with --environment local treated as local."""
    remote_env = found.get("--on") or found.get("--environment") or ""
    remote = bool(found.get("--on") or found.get("--pairing-code") or (remote_env and remote_env != "local"))
    return remote, remote_env

def _github_repo_from_url(url):
    m = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?/?$", (url or "").strip(), re.I)
    return m.group(1) if m else None

def _run_git(path, *args):
    if not path or not os.path.isdir(path):
        return None
    try:
        out = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
        return out.stdout.strip() if out.returncode == 0 else None
    except Exception:
        return None

def _git_origin_repo(path):
    return _github_repo_from_url(_run_git(path, "remote", "get-url", "origin"))

def _git_worktree_root(path):
    top = _run_git(path, "rev-parse", "--show-toplevel")
    if top or not path or not os.path.isdir(path):
        return top or path
    cur = os.path.abspath(path)
    while cur != os.path.dirname(cur) and not os.path.exists(os.path.join(cur, ".git")):
        cur = os.path.dirname(cur)
    return cur if os.path.dirname(cur) != cur else path

def _load_projects_entries():
    """(name, entry) from PROJECTS_JSON, else $BOT_HOME and then the bot files. The first name wins."""
    global _told_missing
    env_pj = os.environ.get("PROJECTS_JSON")
    if env_pj:
        paths = [Path(env_pj)]
    else:
        home = os.environ.get("BOT_HOME")
        bots = Path(os.path.expanduser(os.environ.get("ORCA_BOTS_DIR") or "~/.orca/bots"))
        paths = ([Path(home) / "projects.json"] if home else []) + sorted(bots.glob("*/projects.json"))
    seen = set()
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            if env_pj and not _told_missing:  # one line in each process: a hook loads more than once
                _told_missing = True
                print("yw-models: PROJECTS_JSON names a missing file: %s" % path, file=sys.stderr)
            continue
        except Exception:
            continue
        if isinstance(data, dict) and isinstance(data.get("projects"), dict):
            for key, proj in data["projects"].items():
                if key not in seen and isinstance(proj, dict):
                    seen.add(key)
                    yield key, proj

def _project_repo_for_id(repo_id):
    for _, proj in _load_projects_entries():
        ids = proj.get("orca_repo_ids")
        if proj.get("repo") and (proj.get("orca_repo_id") == repo_id or (isinstance(ids, dict) and repo_id in ids.values())):
            return _clean_repo(proj["repo"])
    return None

def _project_repo_for_name(name):
    want, matches = name.lower(), {}
    for key, proj in _load_projects_entries():
        repo = proj.get("repo")
        if isinstance(repo, str) and repo:
            slug = _clean_repo(repo)
            if key.lower() == want or slug.split("/")[-1].lower() == want:
                matches[slug.lower()] = slug
    return matches

def _project_repo_for_key(project):
    want = (project or "").strip().lower()
    for key, proj in _load_projects_entries():
        repo = proj.get("repo")
        if want and key.lower() == want and isinstance(repo, str) and repo:
            return _clean_repo(repo)
    return None

def _projects_for_repo(repo_slug):
    if not repo_slug:
        return set()
    want = _clean_repo(repo_slug).lower()
    return {k.lower() for k, p in _load_projects_entries()
            if isinstance(p.get("repo"), str) and _clean_repo(p["repo"]).lower() == want}

def _orca_repos(env=""):
    cmd = [os.environ.get("ORCA_CLI_COMMAND", "orca"), "repo", "list"] + (["--environment", env] if env and env != "local" else [])
    try:
        out = subprocess.run(cmd + ["--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        data = json.loads(out.stdout) if out.returncode == 0 and out.stdout.strip() else {}
    except Exception:
        return []
    repos = (data.get("result") or {}).get("repos") if isinstance(data, dict) else None
    return repos if isinstance(repos, list) else []

def _orca_repo_slug(item, remote=False):
    gri = item.get("gitRemoteIdentity") or {}
    for cand in (gri.get("remoteUrl"), gri.get("canonicalKey")):
        repo = _github_repo_from_url(cand) if isinstance(cand, str) else None
        if repo:
            return repo
    return None if remote else (_git_origin_repo(item.get("path")) if item.get("path") else None)

def _lookup_orca_repos(remote, remote_env):
    if remote and not (remote_env and remote_env != "local"):
        return []
    return _orca_repos(env=remote_env if remote else "")

def _resolve_repo_id(repo_id, remote=False, remote_env=""):
    if not repo_id:
        return None
    repo = _project_repo_for_id(repo_id)
    if repo:
        return repo
    for item in _lookup_orca_repos(remote, remote_env):
        if isinstance(item, dict) and item.get("id") == repo_id:
            return _orca_repo_slug(item, remote=remote)
    return None

def _resolve_repo_name(name, remote=False, remote_env=""):
    if not name:
        return None
    proj_matches = _project_repo_for_name(name)
    if len(proj_matches) > 1:
        return None
    if len(proj_matches) == 1:
        return next(iter(proj_matches.values()))
    matches = {}
    for item in _lookup_orca_repos(remote, remote_env):
        if isinstance(item, dict) and item.get("displayName") == name:
            slug = _orca_repo_slug(item, remote=remote)
            if not slug:
                return None
            matches[slug.lower()] = slug
    return next(iter(matches.values())) if len(matches) == 1 else None

def _resolve_local_path(raw, cwd):
    if not raw or "$" in raw or "\x00" in raw:
        return None
    if raw == "~" or raw.startswith("~/"):
        return os.path.expanduser(raw)
    return raw if os.path.isabs(raw) else (os.path.normpath(os.path.join(cwd, raw)) if cwd is not None else None)

def resolve_target_repo(found, cwd, remote_env=""):
    """Resolve target owner/repo slug from Orca flags and effective cwd, or None."""
    remote, detected_env = remote_target(found)
    remote_env = remote_env or detected_env
    if remote_env and remote_env != "local":
        remote = True
    wt, raw_repo = found.get("--worktree", ""), found.get("--repo", "")
    if raw_repo and wt in ("", "new-child", "new-top-level"):
        if raw_repo.startswith("id:"):
            return _resolve_repo_id(raw_repo[3:], remote=remote, remote_env=remote_env)
        if raw_repo.startswith("path:"):
            return None if remote else _git_origin_repo(_resolve_local_path(raw_repo[5:], cwd))
        if raw_repo.startswith("name:"):
            return _resolve_repo_name(raw_repo[5:], remote=remote, remote_env=remote_env)
        if "/" in raw_repo and ":" not in raw_repo:
            repo = _clean_repo(raw_repo)
            return repo if REPO_RE.match(repo) else None
        return _resolve_repo_name(raw_repo.strip(), remote=remote, remote_env=remote_env) if ":" not in raw_repo else None
    if wt in ("", "active", "current"):
        if found.get("--project") or found.get("--project-host-setup") or remote or cwd is None:
            return None
        return _git_origin_repo(cwd)
    if wt.startswith("path:"):
        return None if remote else _git_origin_repo(_resolve_local_path(wt[5:], cwd))
    if wt.startswith("id:"):
        return _resolve_repo_id(wt[3:].partition("::")[0], remote=remote, remote_env=remote_env)
    return None

def resolve_worktree_path(pair, found, cwd):
    """Extract runtime worktree filesystem path for worktree_prefix matching, or None."""
    remote, _ = remote_target(found)
    if remote or pair == ("worktree", "create"):
        return None
    wt = found.get("--worktree", "")
    if wt in ("new-child", "new-top-level"):
        return None
    if wt.startswith("path:"):
        return _resolve_local_path(wt[5:], cwd)
    if wt.startswith("id:"):
        _, sep, suffix = wt[3:].partition("::")
        return suffix if (sep and suffix.startswith("/") and "$" not in suffix and "\x00" not in suffix) else None
    if wt in ("", "active", "current"):
        if found.get("--project") or found.get("--project-host-setup") or cwd is None:
            return None
        return _git_worktree_root(cwd)
    return None

def build_scope_ctx(pair, found, cwd):
    return {"repo": resolve_target_repo(found, cwd), "cwd": cwd,
            "worktree": resolve_worktree_path(pair, found, cwd), "project": None}

def _rule_matches(rule, scope_ctx):
    for key, patterns in rule["match"].items():
        if key == "repo":
            actual = scope_ctx.get("repo")
            if not actual or _clean_repo(actual).lower() not in patterns:
                return False
        elif key in ("cwd_prefix", "worktree_prefix"):
            val = scope_ctx.get("cwd" if key == "cwd_prefix" else "worktree")
            if not val or not isinstance(val, str):
                return False
            try:
                actual_real = Path(os.path.realpath(val))
            except (OSError, ValueError):
                return False
            if not any(actual_real.is_relative_to(Path(p)) for p in patterns):
                return False
        else:
            explicit = scope_ctx.get("project")
            cands = {explicit.strip().lower()} if explicit else _projects_for_repo(scope_ctx.get("repo"))
            if not (cands & set(patterns)):
                return False
    return True

def _is_failover(effective, role):
    import yw_models
    return yw_models.is_failover_active(effective, role)

def scoped_role_specs(effective, role, scope_ctx):
    if role not in SUPPORTED_ROLES or not scope_ctx or not effective.get("scoped_overrides"):
        return None
    for rule in effective["scoped_overrides"]:
        specs = rule["roles"].get(role)
        if specs and _rule_matches(rule, scope_ctx):
            return [dict(s) for s in specs]
    return None

def allowed_role_specs_for_scope(effective, role, scope_ctx=None):
    """Precedence: failover > first matching scoped_overrides rule for role > paired scoped worker > global specs."""
    if not _is_failover(effective, role):
        scoped = scoped_role_specs(effective, role, scope_ctx)
        if scoped is not None:
            return scoped
        if (role == "reviewer" and "reviewer" not in (effective.get("overrides") or ())
                and "reviewer" not in (effective.get("role_pools") or {})
                and not _is_failover(effective, "worker")):
            w_scoped = scoped_role_specs(effective, "worker", scope_ctx)
            if w_scoped is not None:
                paired = yw_models_pairing.paired_worker_specs(w_scoped, effective)
                if paired:
                    return paired
    return yw_models_pool.allowed_role_specs(effective, role)

def _pick_spec(specs, seed):
    if len(specs) == 1 or seed is None:
        return dict(specs[0])
    n = (int(seed) if (isinstance(seed, int) and not isinstance(seed, bool))
         or (isinstance(seed, str) and seed.isascii() and seed.isdigit())
         else int.from_bytes(hashlib.sha256(str(seed).encode("utf-8")).digest()[:8], "big"))
    return dict(specs[n % len(specs)])

def pick_scoped_flags_spec(effective, role, project=None, repo=None, cwd=None, seed=None,
                           agent=None, rounds=0, escalate_fn=None, escalate_threshold=4):
    """Resolve scoped_overrides for pick_flags_spec, or return None to fall back to global."""
    if not effective.get("scoped_overrides") or role not in SUPPORTED_ROLES or _is_failover(effective, role):
        return None
    resolved_repo = resolve_target_repo({"--repo": repo}, cwd) if repo is not None else _project_repo_for_key(project)
    scope_ctx = {"repo": resolved_repo, "cwd": cwd, "worktree": None, "project": project or None}
    specs = scoped_role_specs(effective, role, scope_ctx)
    if not specs:
        if (role == "reviewer" and "reviewer" not in (effective.get("overrides") or ())
                and "reviewer" not in (effective.get("role_pools") or {})
                and not _is_failover(effective, "worker")
                and effective.get("reviewer_pairing")):
            w_specs = scoped_role_specs(effective, "worker", scope_ctx)
            if w_specs:
                chosen = yw_models_pairing.pick_paired_reviewer(w_specs, effective, seed=seed, agent=agent, pick_fn=_pick_spec)
                return {"spec": chosen, "source": "scoped_override", "label": "", "slot": None, "count": None,
                        "escalated": False, "failover_won": False}
        return None
    if agent:
        specs = [s for s in specs if s["agent"] == agent]
        if not specs:
            raise ValueError("no %s spec for agent %s" % (role, agent))
    chosen = _pick_spec(specs, seed)
    if role == "worker" and rounds >= escalate_threshold and escalate_fn is not None:
        esc, changed = escalate_fn(effective, chosen)
        if changed:
            return {"spec": esc, "source": "escalation", "label": "", "slot": None, "count": None,
                    "escalated": True, "failover_won": False}
    return {"spec": chosen, "source": "scoped_override", "label": "", "slot": None, "count": None,
            "escalated": False, "failover_won": False}
