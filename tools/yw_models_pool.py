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


def resolve_role_pools(preset, state, valid_roles, validate_role_fn, allowed_efforts=None, expired=False):
    """Resolve preset role_pools merged with optional non-expired state role_pools."""
    pools = validate_role_pools(preset.get("role_pools"), valid_roles, validate_role_fn, allowed_efforts)
    if not expired and state.get("role_pools"):
        pools.update(validate_role_pools(state["role_pools"], valid_roles, validate_role_fn, allowed_efforts))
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
    return agent if quota in (None, "anthropic") else None


def failover_spec(catalog, effective, role, validate_role_fn, quota=None):
    """Spec to run `role` on after its agent/quota hits a limit, or None."""
    specs = role_specs(effective, role)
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


def apply_failover(catalog, state, role, resolve_fn, validate_role_fn, quota=None):
    """Set overrides[role] to the failover spec. Returns it, or None when nothing applies."""
    spec = failover_spec(catalog, resolve_fn(catalog, state), role, validate_role_fn, quota=quota)
    if spec is not None:
        state["overrides"] = dict(state.get("overrides") or {}, **{role: spec})
        clear_pool_override(state, role)
    return spec


def apply_failover_all(catalog, state, resolve_fn, validate_role_fn, quota=None):
    """Set overrides for every role that has a failover spec. Returns {role: spec}."""
    changed = {}
    for role in catalog["roles"]:
        spec = apply_failover(catalog, state, role, resolve_fn, validate_role_fn, quota=quota)
        if spec is not None:
            changed[role] = spec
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
