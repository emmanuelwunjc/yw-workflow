#!/usr/bin/env python3
"""Policy settings and model context window lookup for context-handoff.py.

Reads [rules] context_handoff and [context_handoff] overrides from
handrail_config, and merges model window sizes from DEFAULTS, tools/models.json,
and agy/harness.json (longest matching case-insensitive prefix wins).
"""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import handrail_config
except Exception:  # a broken config module still leaves the defaults below
    handrail_config = None

RULE = "context_handoff"
MIN_WINDOW = 10000
# The same values as handrail_config.VALUE_DEFAULTS, for a broken config
# module. The input self-test checks the two match.
DEFAULTS = {"first_percent": 30, "step_percent": 10, "grace_minutes": 15,
            "windows": {"claude-opus": 1000000, "claude-opus-4-5": 200000,
                        "claude-sonnet": 1000000, "claude-fable": 1000000,
                        "claude-mythos-5": 1000000,
                        "claude-haiku": 200000, "claude-haiku-5": 1000000},
            "default_window": 200000}

# Unlisted Antigravity / Gemini execution model prefixes that inherit
# antigravity_default_window when not overridden by catalog or config windows.
AGY_MODEL_PREFIXES = ("gemini-", "gemini ", "antigravity")


def _is_pos_int(val):
    return isinstance(val, int) and not isinstance(val, bool) and val > 0


def _is_valid_window(val):
    return _is_pos_int(val) and val >= MIN_WINDOW


def _safe_key(key):
    if handrail_config is not None:
        return handrail_config.safe_path(key, limit=80)
    return re.sub(r"[^A-Za-z0-9._/-]", "?", str(key))[:80]


def _read_json_quiet(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _agy_default_window():
    """Return antigravity_default_window from env or agy/harness.json, or None."""
    env_win = os.environ.get("YW_AGY_DEFAULT_WINDOW")
    if env_win:
        try:
            parsed = int(env_win)
            if _is_valid_window(parsed):
                return parsed
        except ValueError:
            pass
    root = Path(__file__).resolve().parent.parent
    harness_path = os.environ.get("YW_AGY_HARNESS_CONFIG") or (root / "agy" / "harness.json")
    doc = _read_json_quiet(harness_path)
    cfg = doc.get("context_handoff")
    win = cfg.get("antigravity_default_window") if isinstance(cfg, dict) else None
    return win if _is_valid_window(win) else None


def _merge_windows(target, raw, warn=False):
    """Merge valid {prefix: window} entries (>= MIN_WINDOW) into target lowercased."""
    if not isinstance(raw, dict):
        return
    for k, v in raw.items():
        if not isinstance(k, str) or not k:
            continue
        if _is_valid_window(v):
            target[k.lower()] = v
        elif warn and _is_pos_int(v):
            sys.stderr.write(
                "handrail: [context_handoff] window `%s` (%d) is below %d, "
                "using default\n" % (_safe_key(k), v, MIN_WINDOW)
            )


def _collect_agy_model(role_cfg, agy_models, windows):
    if isinstance(role_cfg, dict) and role_cfg.get("agent") == "antigravity":
        mid = role_cfg.get("model")
        if isinstance(mid, str) and mid:
            agy_models.add(mid)
            if _is_valid_window(role_cfg.get("context_window")):
                windows.setdefault(mid.lower(), role_cfg["context_window"])


def _load_agy_catalog_info():
    """Return (windows_map, display_to_id) from tools/models.json and agy config."""
    root = Path(__file__).resolve().parent.parent
    catalog_path = os.environ.get("YW_MODELS_CATALOG") or (root / "tools" / "models.json")
    catalog = _read_json_quiet(catalog_path)
    windows = {}
    display_to_id = {}
    _merge_windows(windows, catalog.get("context_windows"))

    agy_models = set()
    targets = catalog.get("cli_targets")
    agy_target = targets.get("antigravity") if isinstance(targets, dict) else None
    disp_models = agy_target.get("display_models") if isinstance(agy_target, dict) else None
    if isinstance(disp_models, dict):
        for mid, labels in disp_models.items():
            if not isinstance(mid, str) or not mid:
                continue
            agy_models.add(mid)
            if isinstance(labels, dict):
                for label in labels.values():
                    if isinstance(label, str) and label:
                        display_to_id[label] = mid

    presets = catalog.get("presets")
    if isinstance(presets, dict):
        for preset in presets.values():
            if not isinstance(preset, dict):
                continue
            for group in ("roles", "bots", "subagent_types"):
                mapping = preset.get(group)
                if not isinstance(mapping, dict):
                    continue
                for role_cfg in mapping.values():
                    _collect_agy_model(role_cfg, agy_models, windows)
            pools = preset.get("role_pools")
            if isinstance(pools, dict):
                for entries in pools.values():
                    if isinstance(entries, list):
                        for role_cfg in entries:
                            _collect_agy_model(role_cfg, agy_models, windows)

    agy_default = _agy_default_window()
    if agy_default is not None:
        builtin_prefixes = tuple(k.lower() for k in DEFAULTS["windows"])
        for mid in agy_models:
            low = mid.lower()
            if not low.startswith(builtin_prefixes):
                windows.setdefault(low, agy_default)
        for prefix in AGY_MODEL_PREFIXES:
            windows.setdefault(prefix.lower(), agy_default)
    return windows, display_to_id


def settings():
    """(enabled, values). A config that cannot be read means defaults."""
    agy_windows, _ = _load_agy_catalog_info()
    windows = {k.lower(): v for k, v in DEFAULTS["windows"].items()}
    windows.update(agy_windows)
    try:
        cfg = handrail_config.load()
        enabled = cfg.enabled(RULE)
        values = {key: cfg.value(RULE, key) for key in DEFAULTS}
    except Exception:
        out = dict(DEFAULTS)
        out["windows"] = windows
        return True, out
    _merge_windows(windows, values["windows"], warn=True)
    out = {}
    for key, val in values.items():
        if key == "windows":
            continue
        if key == "default_window":
            if _is_valid_window(val):
                out[key] = val
            else:
                if _is_pos_int(val):
                    sys.stderr.write(
                        "handrail: [context_handoff] default_window (%d) is "
                        "below %d, using default\n" % (val, MIN_WINDOW)
                    )
                out[key] = DEFAULTS[key]
        else:
            out[key] = val if _is_pos_int(val) else DEFAULTS[key]
    for key in ("first_percent", "step_percent"):
        if out[key] > 100:
            out[key] = DEFAULTS[key]
    out["windows"] = windows
    return enabled, out


def window(cfg, model):
    """The context window of this model: the longest matching prefix."""
    agy_windows, display_to_id = _load_agy_catalog_info()
    raw_default = cfg.get("default_window") if isinstance(cfg, dict) else None
    default = (raw_default if _is_valid_window(raw_default)
               else DEFAULTS["default_window"])
    if isinstance(model, str):
        model = display_to_id.get(model, model)
    if not isinstance(model, str):
        return default
    windows = {k.lower(): v for k, v in DEFAULTS["windows"].items()}
    windows.update(agy_windows)
    _merge_windows(windows, cfg.get("windows") if isinstance(cfg, dict) else None)
    lower = model.lower()
    keys = [k for k in windows if lower.startswith(k)]
    if not keys:
        return default
    return windows[max(keys, key=len)]
