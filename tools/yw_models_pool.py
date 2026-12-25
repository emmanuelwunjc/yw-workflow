#!/usr/bin/env python3
"""Role pool validation, deterministic selection, and failover helpers for yw-models."""
import hashlib
import re

FIELDS = ("agent", "model", "effort", "surface")


def validate_pool_entry(entry, name, validate_role_fn, allowed_efforts=None):
    """Validate one pool entry (4 role fields plus positive integer weight)."""
    if not isinstance(entry, dict):
        raise ValueError("pool entry %s must be an object" % name)
    base = validate_role_fn(entry, name, allowed_efforts)
    weight = entry.get("weight", 1)
    if not isinstance(weight, int) or isinstance(weight, bool) or weight <= 0:
        raise ValueError("role pool %s weight must be a positive integer" % name)
    base["weight"] = weight
    return base


def validate_role_pools(raw_pools, valid_roles, validate_role_fn, allowed_efforts=None):
    """Validate a role_pools mapping {role: [entry, ...]}."""
    if raw_pools is None:
        return {}
    if not isinstance(raw_pools, dict):
        raise ValueError("role_pools must be a JSON object")
    out = {}
    for role, entries in raw_pools.items():
        if role not in valid_roles:
            raise ValueError("invalid role_pools role: %s" % role)
        if not isinstance(entries, list) or not entries:
            raise ValueError("role_pools[%s] must be a non-empty list" % role)
        out[role] = [
            validate_pool_entry(entry, "pool:%s[%d]" % (role, idx), validate_role_fn, allowed_efforts)
            for idx, entry in enumerate(entries)
        ]
    return out


def resolve_role_pools(preset, state, valid_roles, validate_role_fn, allowed_efforts=None, expired=False, pinned_roles=None):
    """Resolve preset role_pools merged with optional non-expired state role_pools, excluding pinned_roles."""
    pools = validate_role_pools(preset.get("role_pools"), valid_roles, validate_role_fn, allowed_efforts)
    if not expired and state.get("role_pools"):
        pools.update(validate_role_pools(state["role_pools"], valid_roles, validate_role_fn, allowed_efforts))
    for role in (pinned_roles or ()):
        pools.pop(role, None)
    return pools


def clear_pool_override(state, role=None):
    """Remove role (or all roles when role is None) from state['role_pools']."""
    raw = state.get("role_pools")
    if not isinstance(raw, dict):
        return state.pop("role_pools", None) is not None
    if role is None:
        state.pop("role_pools", None)
        return True
    if role not in raw:
        return False
    pools = dict(raw)
    pools.pop(role, None)
    if pools:
        state["role_pools"] = pools
    else:
        state.pop("role_pools", None)
    return True


def role_specs(effective, role):
    """Return pool specs for role when pooled and not overridden, else [roles[role]]."""
    pools = effective.get("role_pools") or {}
    if role in pools and role not in (effective.get("overrides") or ()):
        return pools[role]
    return [effective["roles"][role]]


def validate_trial(raw_trial, valid_roles, validate_role_fn, allowed_efforts=None):
    """Validate an active or completed trial state entry."""
    if raw_trial is None:
        return None
    if not isinstance(raw_trial, dict):
        raise ValueError("trial must be a JSON object")
    project = raw_trial.get("project")
    if not isinstance(project, str) or not project.strip():
        raise ValueError("trial project must be a non-empty string")
    role = raw_trial.get("role", "worker")
    if not isinstance(role, str) or role not in valid_roles:
        raise ValueError("invalid trial role: %r" % (role,))
    raw_roles = raw_trial.get("roles")
    if not isinstance(raw_roles, list) or not raw_roles:
        raise ValueError("trial roles must be a non-empty list")
    slots = [
        validate_role_fn(entry, "trial:%s[%d]" % (role, idx), allowed_efforts)
        for idx, entry in enumerate(raw_roles)
    ]
    count = raw_trial.get("count")
    if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
        raise ValueError("trial count must be a positive integer")
    position = raw_trial.get("position", 0)
    if not isinstance(position, int) or isinstance(position, bool) or position < 0:
        raise ValueError("trial position must be a non-negative integer")
    out = {
        "project": project,
        "role": role,
        "roles": slots,
        "count": count,
        "position": position,
    }
    name = raw_trial.get("name")
    if name is not None:
        if not isinstance(name, str):
            raise ValueError("trial name must be a string")
        if name:
            out["name"] = name
    after = raw_trial.get("after")
    if after is not None:
        out["after"] = validate_role_fn(after, "trial:%s:after" % role, allowed_efforts)
    return out


def resolve_trials(raw_trials, valid_roles, validate_role_fn, allowed_efforts=None):
    """Validate catalog trials mapping into normalized trial definitions."""
    if raw_trials is None:
        return {}
    if not isinstance(raw_trials, dict):
        raise ValueError("trials must be a JSON object")
    return {
        name: validate_trial(dict(spec, name=name) if isinstance(spec, dict) else spec,
                             valid_roles, validate_role_fn, allowed_efforts)
        for name, spec in raw_trials.items()
    }


def trial_matches_role(trial, role):
    """True when trial is unfinished and applies to `role`."""
    return (
        isinstance(trial, dict)
        and trial.get("position", 0) < trial.get("count", 0)
        and trial.get("role", "worker") == role
    )


def trial_active(trial, project=None, role=None):
    """True when trial is unfinished and matches explicit `project` and `role`."""
    if not project or not isinstance(trial, dict):
        return False
    return (
        trial.get("project") == project
        and trial.get("position", 0) < trial.get("count", 0)
        and (role is None or trial.get("role", "worker") == role)
    )


def allowed_role_specs(effective, role):
    """Return role_specs plus any active trial specs for `role` when not overridden or pinned."""
    specs = [_strip_fields(s) for s in role_specs(effective, role)]
    if (
        role not in (effective.get("pinned_roles") or {})
        and trial_matches_role(effective.get("trial"), role)
        and role not in (effective.get("overrides") or ())
    ):
        for entry in effective["trial"]["roles"]:
            clean = _strip_fields(entry)
            if clean not in specs:
                specs.append(clean)
    return specs


def is_failover_override(catalog, effective, role):
    """True when `role` has an override matching a failover preset's role spec."""
    if role not in (effective.get("overrides") or ()):
        return False
    current = _strip_fields(effective["roles"][role])
    presets = (catalog or {}).get("presets") or {}
    for target in ((catalog or {}).get("failover_presets") or {}).values():
        spec = (presets.get(target) or {}).get("roles", {}).get(role)
        if isinstance(spec, dict) and _strip_fields(spec) == current:
            return True
    return False


def _strip_fields(spec, fields=FIELDS):
    return {k: spec[k] for k in fields}


def pick_role_spec(effective, role, seed=None, agent=None, fields=FIELDS):
    """Pick one spec from role_specs(effective, role) by agent filter or deterministic seed."""
    specs = list(role_specs(effective, role))
    if agent:
        specs = [s for s in specs if s["agent"] == agent]
        if not specs:
            raise ValueError("no %s spec for agent %s" % (role, agent))
    if len(specs) == 1:
        return _strip_fields(specs[0], fields)
    if seed is None:
        base = effective["roles"][role]
        for spec in specs:
            if all(spec[k] == base[k] for k in fields):
                return _strip_fields(spec, fields)
        return _strip_fields(specs[0], fields)
    weights = [s.get("weight", 1) for s in specs]
    total = sum(weights)
    if isinstance(seed, int) and not isinstance(seed, bool):
        idx = seed % total
    elif isinstance(seed, str) and re.fullmatch(r"\d+", seed):
        idx = int(seed) % total
    else:
        digest = hashlib.sha256(str(seed).encode("utf-8")).digest()
        idx = int.from_bytes(digest[:8], "big") % total
    cursor = 0
    for spec, weight in zip(specs, weights):
        cursor += weight
        if idx < cursor:
            return _strip_fields(spec, fields)
    return _strip_fields(specs[0], fields)


def is_third_party(spec, catalog):
    """True when spec's model starts with any catalog third_party_model_prefixes."""
    model = (spec or {}).get("model") or ""
    prefixes = (catalog or {}).get("third_party_model_prefixes") or ()
    return any(model.startswith(p) for p in prefixes)


def is_claude_family(spec, catalog):
    """True when spec targets a Claude model family (native or third-party)."""
    return (spec or {}).get("agent") == "claude" or is_third_party(spec, catalog)


def role_quota(spec, catalog):
    """Return the quota label for a role spec from catalog agent_quotas."""
    agent = (spec or {}).get("agent") or ""
    quotas = (catalog or {}).get("agent_quotas") or {}
    if is_third_party(spec, catalog):
        return quotas.get("%s:third-party" % agent) or quotas.get(agent) or agent
    return quotas.get(agent) or agent


def _failover_key(catalog, spec, quota=None):
    agent = (spec or {}).get("agent") or ""
    if is_third_party(spec, catalog):
        return "%s:third-party" % agent if quota in (None, "third-party") else None
    expected_quota = role_quota(spec, catalog)
    if expected_quota == "agy":
        return agent if quota == "agy" else None
    return agent if quota in (None, expected_quota) else None


def failover_spec(catalog, effective, role, validate_role_fn, quota=None):
    """Spec to run `role` on after its agent/quota hits a limit, or None."""
    if is_failover_override(catalog, effective, role):
        return None
    specs = allowed_role_specs(effective, role)
    presets = catalog.get("failover_presets") or {}
    target = next(
        (presets[key] for s in specs for key in (_failover_key(catalog, s, quota),) if key and key in presets),
        None,
    )
    if not target:
        return None
    spec = validate_role_fn(catalog["presets"][target]["roles"][role], role, catalog.get("efforts") or None)
    if len(specs) == 1 and all(specs[0][k] == spec[k] for k in FIELDS):
        return None
    return spec


def _narrow_reviewer_pool(catalog, state, exhausted_quota):
    """Drop the used-up entries of a mixed reviewer pool in state. True when the pool was mixed."""
    pool = (state.get("role_pools") or {}).get("reviewer") or []
    keep = [entry for entry in pool if role_quota(entry, catalog) != exhausted_quota]
    if not keep or len(keep) == len(pool):
        return False
    state["role_pools"] = dict(state["role_pools"], reviewer=keep)
    return True


def apply_failover(catalog, state, role, resolve_fn, validate_role_fn, quota=None):
    """Set overrides[role] to the failover spec. Returns it, or None when nothing applies."""
    effective_before = resolve_fn(catalog, state)
    spec = failover_spec(catalog, effective_before, role, validate_role_fn, quota=quota)
    if spec is not None:
        state["overrides"] = dict(state.get("overrides") or {}, **{role: spec})
        clear_pool_override(state, role)
        if role == "worker" and "reviewer" not in state["overrides"]:
            import yw_models_pairing
            exhausted_quota = quota or role_quota(effective_before["roles"]["worker"], catalog)
            paired_rev = yw_models_pairing.pair_reviewer(spec, catalog)
            if _narrow_reviewer_pool(catalog, state, exhausted_quota):
                pass  # the entries left in the pool review; no override
            elif paired_rev is not None and role_quota(paired_rev, catalog) == exhausted_quota:
                rev_spec = failover_spec(catalog, resolve_fn(catalog, state), "reviewer", validate_role_fn, quota=exhausted_quota)
                if rev_spec is not None:
                    state["overrides"] = dict(state["overrides"], reviewer=rev_spec)
                    clear_pool_override(state, "reviewer")
    return spec


def apply_failover_all(catalog, state, resolve_fn, validate_role_fn, quota=None):
    """Set overrides for every role that has a failover spec. Returns {role: spec}."""
    changed = {}
    reviewer_before = (state.get("overrides") or {}).get("reviewer")
    for role in catalog["roles"]:
        spec = apply_failover(catalog, state, role, resolve_fn, validate_role_fn, quota=quota)
        if spec is not None:
            changed[role] = spec
    return _with_written_reviewer(changed, reviewer_before, state)


def apply_failover_changes(catalog, state, role, resolve_fn, validate_role_fn, quota=None):
    """Fail over `role` or "all". Returns {role: spec} for each override written."""
    if role == "all":
        return apply_failover_all(catalog, state, resolve_fn, validate_role_fn, quota=quota)
    reviewer_before = (state.get("overrides") or {}).get("reviewer")
    spec = apply_failover(catalog, state, role, resolve_fn, validate_role_fn, quota=quota)
    return _with_written_reviewer({} if spec is None else {role: spec}, reviewer_before, state)


def _with_written_reviewer(changed, reviewer_before, state):
    """Add a new reviewer override to `changed`: the worker step can write it."""
    reviewer = (state.get("overrides") or {}).get("reviewer")
    if reviewer != reviewer_before:
        changed["reviewer"] = reviewer
    return changed


def pinned_automation_spec(effective, name=""):
    """Return the pinned 4-field spec for a named automation, or None."""
    if not name or not isinstance(effective, dict):
        return None
    spec = (effective.get("pinned_automations") or {}).get(name)
    return _strip_fields(spec) if isinstance(spec, dict) else None


def resolve_pinned_automations(raw_pinned, validate_role_fn, allowed_efforts=None):
    """Validate pinned_automations catalog mapping into 4-field specs."""
    return {
        k: validate_role_fn(v, "pinned_automation:%s" % k, allowed_efforts)
        for k, v in (raw_pinned or {}).items()
    }
