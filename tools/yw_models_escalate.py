#!/usr/bin/env python3
"""Stepped escalation ladder for yw-models.

A ladder is keyed by '<agent>:<model>'. Each step names the review round
(`after_rounds`) from which it applies, and the spec fields it changes. A step
with `on_non_falling` also applies early when blocking findings stop falling.
The highest matching step wins. A legacy single-object entry is a one-step
ladder at DEFAULT_AFTER_ROUNDS.
"""

FIELDS = ("agent", "model", "effort", "surface")
DEFAULT_AFTER_ROUNDS = 4
_STEP_KEYS = FIELDS + ("after_rounds", "on_non_falling")


def _clean_targets(entry, label, validate_effort_fn, allowed_efforts, surfaces):
    """Validate the present target fields. None is allowed for effort and surface only."""
    cleaned = {}
    for field in ("agent", "model"):
        if field in entry:
            if not isinstance(entry[field], str) or not entry[field]:
                raise ValueError("%s %s must be a non-empty string" % (label, field))
            cleaned[field] = entry[field]
    if entry.get("effort") is not None:
        cleaned["effort"] = validate_effort_fn(entry["effort"], allowed_efforts)
    val = entry.get("surface")
    if val is not None:
        if not isinstance(val, str) or val not in surfaces:
            raise ValueError("%s surface must be one of %s" % (label, ", ".join(sorted(surfaces))))
        cleaned["surface"] = val
    return cleaned


def _check_keys(entry, label, allowed):
    if not isinstance(entry, dict):
        raise ValueError("%s must be an object" % label)
    unknown = [k for k in entry if k not in allowed]
    if unknown:
        raise ValueError("%s has unknown keys: %s" % (label, ", ".join(map(repr, unknown))))


def _resolve_steps(key, entry, *rules):
    """Normalize one ladder entry (object or list) into a list of steps."""
    label = "escalation %s" % key
    if not isinstance(entry, list):
        _check_keys(entry, label, FIELDS)
        cleaned = _clean_targets(entry, label, *rules)
        if "agent" not in cleaned or "model" not in cleaned:
            raise ValueError("%s needs agent and model" % label)
        return [dict(after_rounds=DEFAULT_AFTER_ROUNDS, on_non_falling=False, **cleaned)]
    if not entry:
        raise ValueError("%s must not be an empty list" % label)
    steps, previous = [], 0
    for idx, step in enumerate(entry):
        name = "%s step %d" % (label, idx)
        _check_keys(step, name, _STEP_KEYS)
        after = step.get("after_rounds")
        if not isinstance(after, int) or isinstance(after, bool) or after <= previous:
            raise ValueError("%s after_rounds must be an integer above %d" % (name, previous))
        early = step.get("on_non_falling", False)
        if not isinstance(early, bool):
            raise ValueError("%s on_non_falling must be true or false" % name)
        cleaned = _clean_targets(step, name, *rules)
        if not cleaned:
            raise ValueError("%s changes nothing: set one of %s" % (name, ", ".join(FIELDS)))
        steps.append(dict(after_rounds=after, on_non_falling=early, **cleaned))
        previous = after
    return steps


def resolve_escalations(raw_escalations, validate_effort_fn, allowed_efforts=None, surfaces=("chat", "terminal")):
    """Validate the escalations mapping into {'<agent>:<model>': [step, ...]}."""
    if raw_escalations is None:
        return {}
    if not isinstance(raw_escalations, dict):
        raise ValueError("escalations must be a JSON object")
    out = {}
    for key, entry in raw_escalations.items():
        agent, _, model = key.partition(":") if isinstance(key, str) else ("", "", "")
        if not agent or not model:
            raise ValueError("escalation key %r must be '<agent>:<model>'" % (key,))
        out[key] = _resolve_steps(key, entry, validate_effort_fn, allowed_efforts, surfaces)
    return out


def _ladder(escalations, spec, fields):
    """Return (normalized base spec, its ladder steps)."""
    base = {k: spec.get(k, "") for k in fields}
    steps = (escalations or {}).get("%s:%s" % (base.get("agent"), base.get("model")))
    return base, steps or []


def _apply(base, step, fields):
    return dict(base, **{k: step[k] for k in fields if k in step})


def escalate_spec(escalations, spec, rounds=DEFAULT_AFTER_ROUNDS, non_falling=False, fields=FIELDS):
    """Return (spec of the highest matching step, changed)."""
    base, steps = _ladder(escalations, spec, fields)
    out = base
    for step in steps:
        if rounds >= step["after_rounds"] or (non_falling and step.get("on_non_falling", False)):
            out = _apply(base, step, fields)
    return out, out != base


def all_escalation_specs(escalations, spec, fields=FIELDS):
    """Return every distinct spec the ladder can move `spec` to, in ladder order."""
    base, steps = _ladder(escalations, spec, fields)
    found = {}
    for step in steps:
        out = _apply(base, step, fields)
        if out != base:
            found.setdefault(tuple(out.get(k, "") for k in fields), out)
    return list(found.values())
