#!/usr/bin/env python3
"""Opposite-family reviewer auto-pairing helpers for yw-models."""
import yw_models_pool

FIELDS = ("agent", "model", "effort", "surface")
PAIR_KEYS = ("claude_family", "non_claude_family")


def validate_reviewer_pairing(raw_pairing, validate_role_fn, allowed_efforts=None):
    """Validate catalog reviewer_pairing into {claude_family, non_claude_family} 4-field specs."""
    if raw_pairing is None:
        return {}
    if not isinstance(raw_pairing, dict) or set(raw_pairing) != set(PAIR_KEYS):
        raise ValueError("reviewer_pairing must define claude_family and non_claude_family")
    return {
        key: validate_role_fn(raw_pairing[key], "reviewer_pairing:%s" % key, allowed_efforts)
        for key in PAIR_KEYS
    }


def pair_reviewer(worker_spec, catalog):
    """Return the opposite-family 4-field reviewer spec for worker_spec, or None if unconfigured."""
    pairing = (catalog or {}).get("reviewer_pairing")
    if not isinstance(pairing, dict) or not pairing:
        return None
    key = "claude_family" if yw_models_pool.is_claude_family(worker_spec, catalog) else "non_claude_family"
    spec = pairing.get(key)
    if not isinstance(spec, dict):
        raise ValueError("reviewer_pairing missing %s" % key)
    return {k: spec[k] for k in FIELDS}


def paired_worker_specs(worker_specs, catalog):
    """Return deduplicated opposite-family reviewer specs for a list of worker specs."""
    if not (catalog or {}).get("reviewer_pairing"):
        return None
    out = []
    for worker_spec in worker_specs:
        paired = pair_reviewer(worker_spec, catalog)
        if paired is not None and paired not in out:
            out.append(paired)
    return out


def apply_base_pairing(catalog, roles, overrides, role_pools, validate_role_fn, allowed_efforts=None):
    """Validate reviewer_pairing and set roles['reviewer'] from roles['worker'] when unoverridden."""
    pairing = validate_reviewer_pairing((catalog or {}).get("reviewer_pairing"), validate_role_fn, allowed_efforts)
    if "reviewer" not in overrides and "reviewer" not in role_pools:
        paired = pair_reviewer(roles["worker"], {"reviewer_pairing": pairing, "third_party_model_prefixes": (catalog or {}).get("third_party_model_prefixes") or []})
        if paired is not None:
            roles["reviewer"] = paired
    return pairing


def pick_paired_reviewer(worker_specs, catalog, seed=None, agent=None, pick_fn=None):
    """Pick one paired reviewer spec from scoped worker specs."""
    if agent:
        candidates = [s for s in (paired_worker_specs(worker_specs, catalog) or []) if s["agent"] == agent]
        if not candidates:
            raise ValueError("no reviewer spec for agent %s" % agent)
        return pick_fn(candidates, seed)
    chosen_worker = pick_fn(worker_specs, seed)
    return pair_reviewer(chosen_worker, catalog)
