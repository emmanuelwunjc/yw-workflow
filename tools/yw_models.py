#!/usr/bin/env python3
"""Model presets and role lookup for yw-workflow.

Reads preset defaults from models.json beside this file and user state from
~/.yw-models.json. No model id lives in code.
"""
import contextlib
import datetime
import fcntl
import json
import os
import re
import sys
import tempfile
import time
import uuid
from pathlib import Path

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
import yw_models_pool
from yw_models_pool import allowed_role_specs, clear_pool_override, pick_role_spec, pinned_automation_spec, role_specs

DATA_FILE = Path(__file__).resolve().with_name("models.json")
STATE_NAME = ".yw-models.json"
PROOF_NAME = ".yw-models-escalations.json"
PROOF_TTL_SECS = 900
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

    subagent_types = {
        k: validate_role(v, "subagent_type:%s" % k, allowed_efforts)
        for k, v in (preset.get("subagent_types") or {}).items()
    }
    bots = {
        k: validate_role(v, "bot:%s" % k, allowed_efforts)
        for k, v in (preset.get("bots") or {}).items()
    }
    pinned_automations = yw_models_pool.resolve_pinned_automations(catalog.get("pinned_automations"), validate_role, allowed_efforts)
    escalations = yw_models_pool.resolve_escalations(
        catalog.get("escalations"), validate_effort, allowed_efforts, SURFACES
    )
    role_pools = yw_models_pool.resolve_role_pools(
        preset, state, roles, validate_role, allowed_efforts, expired=expired
    )
    trials = yw_models_pool.resolve_trials(
        catalog.get("trials"), roles, validate_role, allowed_efforts
    )
    trial = yw_models_pool.validate_trial(
        state.get("trial"), roles, validate_role, allowed_efforts
    )
    return {
        "preset": active_name,
        "configured_preset": configured,
        "previous_preset": previous,
        "until": until,
        "expired": expired,
        "automations_follow_bot": bool(preset.get("automations_follow_bot", False)),
        "roles": roles,
        "role_order": role_names,
        "role_pools": role_pools,
        "trials": trials,
        "trial": trial,
        "efforts": list(catalog.get("efforts") or []),
        "cli_targets": catalog.get("cli_targets") or {},
        "agent_quotas": dict(catalog.get("agent_quotas") or {}),
        "third_party_model_prefixes": list(catalog.get("third_party_model_prefixes") or []),
        "failover_presets": dict(catalog.get("failover_presets") or {}),
        "agy_subagent_models": catalog.get("agy_subagent_models") or {},
        "overrides": sorted(overrides),
        "subagent_types": subagent_types,
        "bots": bots,
        "pinned_automations": pinned_automations,
        "escalations": escalations,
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


@contextlib.contextmanager
def state_lock(home=None):
    """Serialize read-modify-write updates to ~/.yw-models.json across processes."""
    target = state_path(home)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_file = target.with_name(STATE_NAME + ".lock")
    with open(lock_file, "a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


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


def escalate_spec(effective_or_escalations, spec):
    """Return (escalated_spec, changed) for a base spec."""
    escalations = (
        effective_or_escalations.get("escalations")
        if isinstance(effective_or_escalations, dict) and "escalations" in effective_or_escalations
        else effective_or_escalations
    )
    return yw_models_pool.escalate_spec(escalations, spec, FIELDS)


def is_failover_active(effective, role, catalog=None):
    """True when `role` carries a failover override."""
    return yw_models_pool.is_failover_override(catalog if catalog is not None else load_catalog(), effective, role)


def proof_path(home=None):
    return Path(home or Path.home()) / PROOF_NAME


def _load_proofs_unlocked(home=None, now=None):
    path = proof_path(home)
    if not path.exists():
        return [], False
    ts = time.time() if now is None else float(now)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return [], True
    if not isinstance(raw, list):
        return [], True
    kept = []
    changed = False
    for entry in raw:
        if not isinstance(entry, dict):
            changed = True
            continue
        exp = entry.get("expires_at")
        rounds = entry.get("rounds")
        spec = entry.get("spec")
        if (not isinstance(exp, (int, float)) or exp <= ts
                or not isinstance(rounds, int) or rounds < ESCALATE_THRESHOLD
                or not isinstance(spec, dict) or not all(k in spec for k in FIELDS)):
            changed = True
            continue
        kept.append(entry)
    return kept, changed


def _save_proofs_unlocked(proofs, home=None):
    target = proof_path(home)
    if not proofs:
        try:
            target.unlink()
        except FileNotFoundError:
            pass
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".yw-models-esc.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(proofs, handle, indent=2)
            handle.write("\n")
        os.replace(tmp, target)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def record_escalation_proof(spec, repo=None, pr=None, ticket=None, rounds=0, home=None, ttl_secs=PROOF_TTL_SECS, now=None):
    """Record a short-lived escalation proof under state_lock(home) and return its id."""
    ts = time.time() if now is None else float(now)
    proof_id = uuid.uuid4().hex
    entry = {
        "id": proof_id,
        "spec": {k: spec[k] for k in FIELDS},
        "repo": repo,
        "pr": int(pr) if pr is not None else None,
        "ticket": int(ticket) if ticket is not None else None,
        "rounds": int(rounds),
        "expires_at": ts + ttl_secs,
    }
    with state_lock(home):
        proofs, _ = _load_proofs_unlocked(home=home, now=ts)
        proofs = proofs[-31:] + [entry]
        _save_proofs_unlocked(proofs, home=home)
    return proof_id


def remove_escalation_proof(proof_id, home=None):
    """Remove a proof entry by id under state_lock(home)."""
    if not proof_id:
        return False
    with state_lock(home):
        proofs, dirty = _load_proofs_unlocked(home=home)
        kept = [p for p in proofs if p.get("id") != proof_id]
        if len(kept) != len(proofs) or dirty:
            _save_proofs_unlocked(kept, home=home)
            return len(kept) != len(proofs)
    return False


def clear_escalation_proofs(home=None):
    """Remove all stored escalation proofs under state_lock(home)."""
    with state_lock(home):
        _save_proofs_unlocked([], home=home)


def _proof_matches_spec(spec, agent, model, effort="", surface="", require_surface=True):
    if agent != spec["agent"]:
        return False
    if not is_model(model, spec["model"], spec["agent"]):
        return False
    if spec["effort"] and effort != spec["effort"]:
        return False
    if require_surface and surface != spec["surface"]:
        return False
    return True


def _proof_matches_target(proof, pr=None, ticket=None):
    p_pr, p_ticket = proof.get("pr"), proof.get("ticket")
    if pr is not None:
        if p_pr is not None:
            return int(pr) == int(p_pr)
        if p_ticket is not None:
            return False
    if ticket is not None and p_ticket is not None:
        return int(ticket) == int(p_ticket)
    return True


def consume_escalation_proof(agent, model, effort="", surface="", pr=None, ticket=None,
                             home=None, now=None, require_surface=True):
    """Consume and return True if an active escalation proof matches the worker flags and target."""
    ts = time.time() if now is None else float(now)
    with state_lock(home):
        proofs, dirty = _load_proofs_unlocked(home=home, now=ts)
        for idx, proof in enumerate(proofs):
            if (_proof_matches_spec(proof["spec"], agent, model, effort=effort, surface=surface, require_surface=require_surface)
                    and _proof_matches_target(proof, pr=pr, ticket=ticket)):
                kept = proofs[:idx] + proofs[idx + 1:]
                _save_proofs_unlocked(kept, home=home)
                return True
        if dirty:
            _save_proofs_unlocked(proofs, home=home)
    return False


def pick_flags_spec(role, project=None, seed=None, agent=None, home=None, today=None,
                    rounds=None, repo=None, pr=None, ticket=None, record_proof=True):
    """Pick role flags, applying 4-round escalation (without trial advance) or project trial."""
    catalog = load_catalog()
    effective = load_effective(home=home, today=today)
    if role not in effective["roles"]:
        raise ValueError("unknown role: %s (expected one of: %s)" % (role, ", ".join(effective["role_order"])))
    if role == "worker" and rounds is not None and int(rounds) >= ESCALATE_THRESHOLD:
        round_count = int(rounds)
        if yw_models_pool.is_failover_override(catalog, effective, role):
            is_trial = bool(project and not agent and yw_models_pool.trial_active(effective.get("trial"), project=project, role=role))
            return {
                "spec": dict(effective["roles"][role]),
                "source": "failover",
                "label": "failover" if is_trial else "",
                "slot": None,
                "count": None,
                "escalated": False,
                "failover_won": True,
                "rounds": round_count,
                "pr": pr,
                "ticket": ticket,
                "proof_id": None,
            }
        base_spec = pick_role_spec(effective, role, seed=seed, agent=agent)
        esc_spec, did_escalate = escalate_spec(effective, base_spec)
        proof_id = None
        if did_escalate and record_proof:
            proof_id = record_escalation_proof(
                esc_spec, repo=repo, pr=pr, ticket=ticket, rounds=round_count, home=home
            )
        source = "escalation" if did_escalate else ("override" if role in effective["overrides"] else "preset")
        return {
            "spec": esc_spec,
            "source": source,
            "label": "",
            "slot": None,
            "count": None,
            "escalated": did_escalate,
            "failover_won": False,
            "rounds": round_count,
            "pr": pr,
            "ticket": ticket,
            "proof_id": proof_id,
        }
    if project and not agent and yw_models_pool.trial_active(effective.get("trial"), project=project, role=role):
        with state_lock(home):
            state = load_state(home)
            effective = resolve(catalog, state, today=today)
            trial = effective.get("trial")
            if yw_models_pool.trial_active(trial, project=project, role=role):
                if role in effective["overrides"]:
                    is_fo = yw_models_pool.is_failover_override(catalog, effective, role)
                    return {
                        "spec": dict(effective["roles"][role]),
                        "source": "failover" if is_fo else "override",
                        "label": "failover" if is_fo else "",
                        "slot": None,
                        "count": None,
                        "escalated": False,
                        "failover_won": is_fo,
                        "rounds": int(rounds) if rounds is not None else 0,
                        "pr": pr,
                        "ticket": ticket,
                        "proof_id": None,
                    }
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
                return {
                    "spec": spec,
                    "source": "trial",
                    "label": "trial %d/%d" % (slot, count),
                    "slot": slot,
                    "count": count,
                    "escalated": False,
                    "failover_won": False,
                    "rounds": int(rounds) if rounds is not None else 0,
                    "pr": pr,
                    "ticket": ticket,
                    "proof_id": None,
                }
    spec = pick_role_spec(effective, role, seed=seed, agent=agent)
    source = "override" if role in effective["overrides"] else "preset"
    return {
        "spec": spec,
        "source": source,
        "label": "",
        "slot": None,
        "count": None,
        "escalated": False,
        "failover_won": False,
        "rounds": int(rounds) if rounds is not None else 0,
        "pr": pr,
        "ticket": ticket,
        "proof_id": None,
    }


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
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import yw_models_cli
    sys.exit(yw_models_cli.main())
