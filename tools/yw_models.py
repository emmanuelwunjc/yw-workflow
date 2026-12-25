#!/usr/bin/env python3
"""Model presets and role lookup for yw-workflow.

Reads preset defaults from models.json beside this file and user state from
~/.yw-models.json. No model id lives in code.
"""
import datetime
import json
import os
import re
import sys
import tempfile
from pathlib import Path

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
import yw_models_escalate
import yw_models_pairing
import yw_models_pool
from yw_models_pool import allowed_role_specs, clear_pool_override, pick_role_spec, pinned_automation_spec, role_specs
try:
    import yw_models_scopes
    from yw_models_scopes import allowed_role_specs_for_scope
except ImportError:
    yw_models_scopes, allowed_role_specs_for_scope = None, allowed_role_specs

DATA_FILE = Path(__file__).resolve().with_name("models.json")
STATE_NAME = ".yw-models.json"
ESCALATE_THRESHOLD = 4
FIELDS = ("agent", "model", "effort", "surface")
SURFACES = ("chat", "terminal")


def state_path(home=None):
    return Path(home or Path.home()) / STATE_NAME


def load_catalog(path=None):
    data = json.loads(Path(path or DATA_FILE).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("presets"), dict):
        raise ValueError("models catalog is malformed")
    if data.get("default_preset") not in data["presets"]:
        raise ValueError("default_preset missing from presets")
    if not isinstance(data.get("roles"), list) or not data["roles"]:
        raise ValueError("roles missing from catalog")
    efforts = data.get("efforts")
    if efforts is not None and (not isinstance(efforts, list) or not all(isinstance(e, str) and e for e in efforts)):
        raise ValueError("efforts must be a list of non-empty strings")
    return data


def load_state(home=None):
    path = state_path(home)
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("state must be a JSON object")
    return data


def validate_effort(value, allowed_efforts=None):
    if not isinstance(value, str):
        raise ValueError("effort must be a string")
    if value and allowed_efforts is not None and value not in allowed_efforts:
        raise ValueError("invalid effort: %s (expected one of: %s)" % (value, ", ".join(allowed_efforts)))
    return value


def validate_role(entry, name, allowed_efforts=None):
    if not isinstance(entry, dict):
        raise ValueError("role %s must be an object" % name)
    for key in FIELDS:
        if key not in entry or not isinstance(entry[key], str):
            raise ValueError("role %s field %s must be a string" % (name, key))
    if not entry["agent"] or not entry["model"]:
        raise ValueError("role %s needs agent and model" % name)
    validate_effort(entry["effort"], allowed_efforts)
    if entry["surface"] not in SURFACES:
        raise ValueError("role %s surface must be one of %s" % (name, ", ".join(SURFACES)))
    return {k: entry[k] for k in FIELDS}


def parse_date(text):
    if not isinstance(text, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError("date must be YYYY-MM-DD")
    return datetime.date.fromisoformat(text)


def resolve(catalog=None, state=None, today=None):
    """Compute effective preset, roles, bot overrides, and expiration status."""
    catalog = catalog or load_catalog()
    state = state or {}
    presets = catalog["presets"]
    default_name = catalog["default_preset"]
    role_names = list(catalog["roles"])

    configured = state.get("preset") or default_name
    if configured not in presets:
        raise ValueError("unknown preset: %s" % configured)

    previous = state.get("previous_preset")
    if previous not in presets:
        previous = default_name

    until = state.get("until")
    expired = False
    if until is not None:
        end_date = parse_date(until)
        if (today or datetime.date.today()) >= end_date:
            expired = True

    active_name = previous if expired else configured
    preset = presets[active_name]
    allowed_efforts = list(catalog.get("efforts") or []) or None
    roles = {name: validate_role(preset["roles"][name], name, allowed_efforts) for name in role_names}
    raw_pinned_roles = catalog.get("pinned_roles") or {}
    if not isinstance(raw_pinned_roles, dict):
        raise ValueError("pinned_roles must be a JSON object")
    pinned_roles = {}
    for role_name, spec in raw_pinned_roles.items():
        if role_name not in roles:
            raise ValueError("unknown pinned_roles role: %s" % role_name)
        pinned_roles[role_name] = validate_role(spec, "pinned_role:%s" % role_name, allowed_efforts)
        roles[role_name] = dict(pinned_roles[role_name])
    overrides = set()

    if not expired and state.get("overrides"):
        raw_overrides = state["overrides"]
        if not isinstance(raw_overrides, dict):
            raise ValueError("overrides must be a JSON object")
        for name, patch in raw_overrides.items():
            if name not in roles or not isinstance(patch, dict):
                raise ValueError("invalid override role: %s" % name)
            merged = dict(roles[name])
            for key, val in patch.items():
                if key not in FIELDS:
                    raise ValueError("unknown field %s on role %s" % (key, name))
                merged[key] = val
            roles[name] = validate_role(merged, name, allowed_efforts)
            overrides.add(name)

    subagent_types = {k: validate_role(v, "subagent_type:%s" % k, allowed_efforts) for k, v in (preset.get("subagent_types") or {}).items()}
    bots = {k: validate_role(v, "bot:%s" % k, allowed_efforts) for k, v in (preset.get("bots") or {}).items()}
    pinned_automations = yw_models_pool.resolve_pinned_automations(catalog.get("pinned_automations"), validate_role, allowed_efforts)
    escalations = yw_models_escalate.resolve_escalations(catalog.get("escalations"), validate_effort, allowed_efforts, SURFACES)
    role_pools = yw_models_pool.resolve_role_pools(preset, state, roles, validate_role, allowed_efforts, expired=expired, pinned_roles=pinned_roles)
    reviewer_pairing = yw_models_pairing.apply_base_pairing(catalog, roles, overrides, role_pools, validate_role, allowed_efforts)
    trials = yw_models_pool.resolve_trials(catalog.get("trials"), roles, validate_role, allowed_efforts)
    trial = yw_models_pool.validate_trial(state.get("trial"), roles, validate_role, allowed_efforts)
    if yw_models_scopes is not None:
        scoped_overrides = yw_models_scopes.validate_scoped_overrides(state.get("scoped_overrides"), validate_role, allowed_efforts, parse_date, today=today)
    elif state.get("scoped_overrides") is not None:
        raise ValueError("yw_models_scopes unavailable")
    else:
        scoped_overrides = []
    return {
        "preset": active_name, "configured_preset": configured, "previous_preset": previous, "until": until, "expired": expired,
        "automations_follow_bot": bool(preset.get("automations_follow_bot", False)),
        "roles": roles, "role_order": role_names, "role_pools": role_pools, "trials": trials, "trial": trial,
        "efforts": list(catalog.get("efforts") or []), "cli_targets": catalog.get("cli_targets") or {},
        "agent_quotas": dict(catalog.get("agent_quotas") or {}),
        "third_party_model_prefixes": list(catalog.get("third_party_model_prefixes") or []),
        "failover_presets": dict(catalog.get("failover_presets") or {}),
        "agy_subagent_models": catalog.get("agy_subagent_models") or {}, "overrides": sorted(overrides),
        "scoped_overrides": scoped_overrides, "subagent_types": subagent_types, "bots": bots,
        "pinned_roles": pinned_roles, "pinned_automations": pinned_automations, "escalations": escalations, "reviewer_pairing": reviewer_pairing,
        "presets": {k: v.get("description", "") for k, v in presets.items()},
    }


def is_third_party(spec, catalog=None):
    return yw_models_pool.is_third_party(spec, catalog if catalog is not None else load_catalog())


def is_claude_family(spec, catalog=None):
    return yw_models_pool.is_claude_family(spec, catalog if catalog is not None else load_catalog())


def failover_spec(catalog, effective, role, quota=None):
    return yw_models_pool.failover_spec(catalog, effective, role, validate_role, quota=quota)


def apply_failover(catalog, state, role, quota=None):
    return yw_models_pool.apply_failover(catalog, state, role, resolve, validate_role, quota=quota)


def apply_failover_all(catalog, state, quota=None):
    return yw_models_pool.apply_failover_all(catalog, state, resolve, validate_role, quota=quota)


def load_effective(home=None, today=None, strict=False):
    catalog = load_catalog()
    try:
        state = load_state(home)
        return resolve(catalog, state, today=today)
    except Exception as exc:
        if strict:
            raise
        sys.stderr.write("yw-models: user state unreadable (%s), using default preset\n"
                         % type(exc).__name__)
        return resolve(catalog, {}, today=today)


def state_lock(home=None):
    """Serialize read-modify-write updates to ~/.yw-models.json across processes."""
    import yw_models_lock  # lazy: read-only callers can run without this file
    target = state_path(home)
    target.parent.mkdir(parents=True, exist_ok=True)
    return yw_models_lock.file_lock(target.with_name(STATE_NAME + ".lock"))


def save_state(state, home=None):
    target = state_path(home)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".yw-models.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2)
            handle.write("\n")
        os.replace(tmp, target)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _escalations(source):
    return source.get("escalations") if isinstance(source, dict) and "escalations" in source else source


def escalate_spec(effective_or_escalations, spec, rounds=ESCALATE_THRESHOLD, non_falling=False):
    """Return (spec of the highest earned ladder step, changed)."""
    return yw_models_escalate.escalate_spec(_escalations(effective_or_escalations), spec, rounds=rounds, non_falling=non_falling, fields=FIELDS)


def all_escalation_specs(effective_or_escalations, spec):
    """Return every spec the ladder can move `spec` to."""
    return yw_models_escalate.all_escalation_specs(_escalations(effective_or_escalations), spec, fields=FIELDS)


def is_failover_active(effective, role, catalog=None):
    """True when `role` carries a failover override."""
    return yw_models_pool.is_failover_override(catalog if catalog is not None else load_catalog(), effective, role)


def pick_flags_spec(role, project=None, seed=None, agent=None, home=None, today=None, rounds=0, non_falling=False, repo=None, cwd=None):
    """Pick role flags. A worker gets the ladder step its review rounds earned.

    An escalated pick advances no trial. A failover override wins over scoped_overrides and escalation.
    """
    effective = load_effective(home=home, today=today)
    if role not in effective["roles"]:
        raise ValueError("unknown role: %s (expected one of: %s)" % (role, ", ".join(effective["role_order"])))

    def escalate(source, spec):
        return escalate_spec(source, spec, rounds=rounds, non_falling=non_falling)

    if yw_models_scopes is not None:
        scoped = yw_models_scopes.pick_scoped_flags_spec(
            effective, role, project=project, repo=repo, cwd=cwd, seed=seed, agent=agent,
            rounds=rounds, escalate_fn=escalate, escalate_threshold=0,
        )
        if scoped is not None:
            return scoped
    failover = is_failover_active(effective, role)
    if role == "worker" and not failover:
        spec, changed = escalate(effective, pick_role_spec(effective, role, seed=seed, agent=agent))
        if changed:
            return {"spec": spec, "source": "escalation", "label": "", "slot": None, "count": None,
                    "escalated": True, "failover_won": False}
    picked = _pick_normal_spec(role, project, seed, agent, home, today)
    stuck = role == "worker" and any(rounds >= step["after_rounds"] or (non_falling and step["on_non_falling"])
                                     for steps in effective["escalations"].values() for step in steps)
    return dict(picked, escalated=False, failover_won=stuck and failover)


def _pick_normal_spec(role, project, seed, agent, home, today):
    """Pick role flags, atomically advancing an active project trial when matched."""
    catalog = load_catalog()
    effective = load_effective(home=home, today=today)
    if role not in effective["roles"]:
        raise ValueError("unknown role: %s (expected one of: %s)" % (role, ", ".join(effective["role_order"])))
    if project and not agent and role != "reviewer" and role not in (effective.get("pinned_roles") or {}) and yw_models_pool.trial_active(effective.get("trial"), project=project, role=role):
        with state_lock(home):
            state = load_state(home)
            effective = resolve(catalog, state, today=today)
            trial = effective.get("trial")
            if yw_models_pool.trial_active(trial, project=project, role=role):
                if role in effective["overrides"]:
                    is_fo = yw_models_pool.is_failover_override(catalog, effective, role)
                    return {"spec": dict(effective["roles"][role]), "source": "failover" if is_fo else "override",
                            "label": "failover" if is_fo else "", "slot": None, "count": None}
                pos = trial["position"]
                slots = trial["roles"]
                spec = dict(slots[pos % len(slots)])
                slot = pos + 1
                count = trial["count"]
                state["trial"] = dict(trial, position=slot)
                if slot >= count and trial.get("after"):
                    state["overrides"] = dict(state.get("overrides") or {}, **{role: dict(trial["after"])})
                    yw_models_pool.clear_pool_override(state, role)
                save_state(state, home=home)
                return {"spec": spec, "source": "trial", "label": "trial %d/%d" % (slot, count), "slot": slot, "count": count}
    spec = pick_role_spec(effective, role, seed=seed, agent=agent)
    source = "override" if role in effective["overrides"] else "preset"
    return {"spec": spec, "source": source, "label": "", "slot": None, "count": None}

def role_flags(role_cfg):
    out = ["--agent", role_cfg["agent"], "--model", role_cfg["model"]]
    if role_cfg["effort"]:
        out += ["--effort", role_cfg["effort"]]
    out += ["--surface", role_cfg["surface"]]
    return out


def format_flags(role_cfg):
    return " ".join(role_flags(role_cfg))

def format_short(spec):
    parts = [spec["agent"], spec["model"]]
    if spec["effort"]:
        parts.append("effort " + spec["effort"])
    return " / ".join(parts)


def is_model(value, want, agent=""):
    return bool(value) and (value == want or (bool(agent) and value.startswith("%s-%s-" % (agent, want))))


def role_quota(spec, catalog=None):
    return yw_models_pool.role_quota(spec, catalog if catalog is not None else load_catalog())


def model_family(model, agent="", catalog=None):
    """Extract family slug from a model id using agent and catalog agent prefixes."""
    prefixes = [agent] if agent else []
    if catalog is None:
        try:
            catalog = load_catalog()
        except Exception:
            catalog = {}
    for bucket in (catalog.get("agent_quotas") or {}, catalog.get("cli_targets") or {}):
        for key in bucket:
            if key not in prefixes:
                prefixes.append(key)
    for prefix in prefixes:
        if prefix:
            match = re.match(r"%s-([a-z]+)-" % re.escape(prefix), model)
            if match:
                return match.group(1)
    return model


def bot_spec(effective, bot_name=""):
    if bot_name and bot_name in effective["bots"] and "bot" not in effective["overrides"]:
        return effective["bots"][bot_name]
    return effective["roles"]["bot"]


def automation_spec(effective, bot_name=""):
    if "automation" in effective["overrides"]:
        return effective["roles"]["automation"]
    if bot_name and bot_name in effective["bots"]:
        return effective["bots"][bot_name]
    return effective["roles"]["automation"]


def automation_uses_bot_default(effective, bot_name=""):
    if "automation" in effective["overrides"]:
        return effective["roles"]["automation"]["agent"] == "bot"
    if effective["automations_follow_bot"]:
        return True
    if bot_name and bot_name in effective["bots"]:
        return True
    return False


def subagent_spec(effective, subagent_type=""):
    chosen = effective["roles"]["subagent"]
    if subagent_type and subagent_type in effective["subagent_types"]:
        role_key = subagent_type.lower()
        sub_agent = effective["roles"]["subagent"]["agent"]
        if role_key in effective["roles"] and effective["roles"][role_key]["agent"] == sub_agent:
            chosen = effective["roles"][role_key]
        else:
            chosen = effective["subagent_types"][subagent_type]
    return {k: chosen[k] for k in FIELDS}


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors=stream.errors)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import yw_models_cli
    sys.exit(yw_models_cli.main())
