#!/usr/bin/env python3
"""Self-test for context-handoff.py: model window lookup, catalog overrides,
case-insensitive prefix matching, and PLANNER_RESPONSE token sizing.

Fixtures and check() live in context_handoff_testkit.py.

Run: ./hooks/context-handoff-windows-selftest.py
"""
from contextlib import contextmanager
import json
import os

from context_handoff_testkit import (
    MIN, T0, Env, blocked, check, context, deadline, finish, load_hook,
    planner_line, silent, warned)

_hook = load_hook()


@contextmanager
def isolated_agy_env():
    """Save and restore agy window/catalog env vars around isolated test blocks."""
    keys = ("YW_MODELS_CATALOG", "YW_AGY_HARNESS_CONFIG", "YW_AGY_DEFAULT_WINDOW")
    saved = {k: os.environ.get(k) for k in keys}
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# --- PLANNER_RESPONSE and Antigravity / Gemini 1M windows (#423) -------------
e = Env()
e.write(planner_line(299_999))
check("PLANNER_RESPONSE gemini-flash-worker-agy: 299,999 is silent",
      silent(e.run()), True)
e.write(planner_line(300_000))
r = e.run()
check("PLANNER_RESPONSE gemini-flash-worker-agy: 300k winds down with ~300k",
      warned(r) and "~300k" in context(r[1]), True)

e = Env()
e.write(planner_line(300_000, nested=True))
check("PLANNER_RESPONSE nested usage dict counts", warned(e.run()), True)

e = Env()
e.write(planner_line(310_000), planner_line(0))
r = e.run()
check("PLANNER_RESPONSE zero-sum line is skipped; previous size stands",
      warned(r) and "310k" in context(r[1]), True)

e = Env()
e.write(planner_line(310_000), planner_line(900_000, sidechain=True))
r = e.run()
check("PLANNER_RESPONSE sidechain line is skipped",
      warned(r) and "310k" in context(r[1]), True)

e = Env()
e.write(planner_line(60_000, model=None))
check("PLANNER_RESPONSE without model falls back to payload model_name: 60k silent",
      silent(e.run(extra={"model_name": "gemini-flash-worker-agy"})), True)
e.write(planner_line(300_000, model=None))
check("PLANNER_RESPONSE without model uses payload model_name: 300k winds down",
      warned(e.run(extra={"model_name": "gemini-flash-worker-agy"})), True)

# Direct window() and _load_agy_catalog_info() checks with env isolation.
_, _cfg = _hook.settings()
for agy_model in ("gemini-flash-worker-agy", "gemini-2.5-flash",
                  "antigravity-worker", "Gemini 4 Flash (High)",
                  "Claude Opus 5.5 (High)", "Claude Sonnet 5.5 (High)",
                  "claude-opus-5-5-high", "claude-sonnet-5-5-high"):
    check("window(settings, %r) resolves to 1M" % agy_model,
          _hook.window(_cfg, agy_model), 1_000_000)
_, _disp_to_id = _hook._load_agy_catalog_info()
check("display_to_id maps Claude Opus 5.5 (High) to claude-opus-5-5-high",
      _disp_to_id.get("Claude Opus 5.5 (High)"), "claude-opus-5-5-high")
check("display_to_id maps Claude Sonnet 5.5 (High) to claude-sonnet-5-5-high",
      _disp_to_id.get("Claude Sonnet 5.5 (High)"), "claude-sonnet-5-5-high")
check("user windows override for claude-opus applies to claude-opus-5-5 and Claude Opus 5.5 (High)",
      _hook.window({"windows": {"claude-opus": 200_000}}, "claude-opus-5-5") == 200_000
      and _hook.window({"windows": {"claude-opus": 200_000}}, "Claude Opus 5.5 (High)") == 200_000,
      True)
check("window(DEFAULTS, 'gemini-flash-worker-agy') resolves to 1M",
      _hook.window(_hook.DEFAULTS, "gemini-flash-worker-agy"), 1_000_000)
for unk_model in ("unknown-agy-model", "gpt-x"):
    check("window(settings, %r) stays at 200k" % unk_model,
          _hook.window(_cfg, unk_model), 200_000)

# --- Fable models have a 1M window (#963) ------------------------------------
for fable_model in ("claude-fable-5-2", "claude-fable-5-1", "claude-fable-5"):
    check("window(DEFAULTS, %r) resolves to 1M" % fable_model,
          _hook.window(_hook.DEFAULTS, fable_model), 1_000_000)
for kept_model, kept_window in (("claude-opus-5-6", 1_000_000),
                                ("claude-sonnet-5-6", 1_000_000),
                                ("claude-haiku-4-5", 200_000),
                                ("some-new-model", 200_000)):
    check("window(DEFAULTS, %r) stays at %d" % (kept_model, kept_window),
          _hook.window(_hook.DEFAULTS, kept_model), kept_window)
check("user windows override for claude-fable wins over the 1M default",
      _hook.window({"windows": {"claude-fable": 200_000}}, "claude-fable-5-2"),
      200_000)
e = Env()
check("claude-fable-5-2: 299,999 is silent",
      silent(e.at(299_999, model="claude-fable-5-2")), True)
r = e.at(300_000, model="claude-fable-5-2")
check("claude-fable-5-2: 300k winds down with ~300k",
      warned(r) and "~300k" in context(r[1]), True)

# --- Haiku 5, Mythos 5, and Opus 4.5 window sizes (#982) ---------------------
for m_id, want in (("claude-haiku-5-5", 1_000_000),
                   ("claude-mythos-5-2", 1_000_000),
                   ("claude-mythos-5-1", 1_000_000),
                   ("claude-mythos-5", 1_000_000),
                   ("claude-mythos-preview", 200_000),
                   ("claude-opus-4-5", 200_000),
                   ("claude-opus-4-5-20251101", 200_000),
                   ("claude-haiku-4-5", 200_000),
                   ("claude-opus-4-6", 1_000_000),
                   ("claude-opus-4-8", 1_000_000),
                   ("claude-sonnet-4-6", 1_000_000),
                   ("claude-opus-5-6", 1_000_000),
                   ("claude-sonnet-5-6", 1_000_000),
                   ("some-unknown-model", 200_000)):
    check("window(DEFAULTS, %r) resolves to %d" % (m_id, want),
          _hook.window(_hook.DEFAULTS, m_id), want)
for m_id, silent_tok, warn_tok, tag in (
    ("claude-haiku-5-5", 299_999, 300_000, "~300k"),
    ("claude-mythos-5-2", 299_999, 300_000, "~300k"),
    ("claude-opus-4-5-20251101", 59_999, 60_000, "~60k"),
):
    e = Env()
    check("%s: %d is silent" % (m_id, silent_tok),
          silent(e.at(silent_tok, model=m_id)), True)
    r = e.at(warn_tok, model=m_id)
    check("%s: %s winds down" % (m_id, tag),
          warned(r) and tag in context(r[1]), True)

with isolated_agy_env():
    e = Env()
    custom_cat = e.tmp / "models.json"
    custom_cat.write_text(json.dumps({
        "context_windows": {"gemini-flash-worker-agy": 500_000}}))
    os.environ["YW_MODELS_CATALOG"] = str(custom_cat)
    _, _cat_cfg = _hook.settings()
    check("models.json context_windows overrides specific model",
          _hook.window(_cat_cfg, "gemini-flash-worker-agy"), 500_000)
    check("models.json override leaves other gemini- models on 1M",
          _hook.window(_cat_cfg, "gemini-2.5-flash"), 1_000_000)

    custom_cat.write_text(json.dumps({"context_windows": {"gemini-": 800_000}}))
    _, _cat_cfg = _hook.settings()
    check("models.json context_windows overrides gemini- prefix",
          _hook.window(_cat_cfg, "gemini-flash-worker-agy"), 800_000)

    custom_cat.write_text(json.dumps({"context_windows": {"GEMINI-": 800_000}}))
    _, _cat_cfg = _hook.settings()
    check("models.json uppercase GEMINI- overrides lowercase AGY prefix",
          _hook.window(_cat_cfg, "Gemini-Flash"), 800_000)
    check("models.json uppercase GEMINI- matches lowercase model id",
          _hook.window(_cat_cfg, "gemini-flash-worker"), 800_000)

    os.environ["YW_MODELS_CATALOG"] = str(e.tmp / "missing-models.json")
    _, _no_cat_cfg = _hook.settings()
    check("missing models.json still resolves gemini-flash-worker-agy via harness.json",
          _hook.window(_no_cat_cfg, "gemini-flash-worker-agy"), 1_000_000)

    custom_cat.write_text(json.dumps({"context_windows": {"gemini-": 1_000_000}}))
    os.environ["YW_MODELS_CATALOG"] = str(custom_cat)
    os.environ["YW_AGY_HARNESS_CONFIG"] = str(e.tmp / "missing-harness.json")
    os.environ.pop("YW_AGY_DEFAULT_WINDOW", None)
    _, _cat_only_cfg = _hook.settings()
    check("models.json context_windows works without agy/harness.json",
          _hook.window(_cat_only_cfg, "gemini-flash-worker-agy"), 1_000_000)

    # _load_agy_catalog_info walks role_pools for antigravity models and per-entry context_window
    custom_cat.write_text(json.dumps({
        "presets": {
            "pool-test": {
                "roles": {},
                "role_pools": {
                    "worker": [
                        {"agent": "antigravity", "model": "pool-agy-default", "effort": "high", "surface": "terminal", "weight": 1},
                        {"agent": "antigravity", "model": "pool-agy-custom", "effort": "high", "surface": "terminal", "weight": 1, "context_window": 400_000},
                    ],
                },
            },
        },
    }))
    os.environ["YW_MODELS_CATALOG"] = str(custom_cat)
    os.environ["YW_AGY_DEFAULT_WINDOW"] = "750000"
    pool_windows, _ = _hook._load_agy_catalog_info()
    check("_load_agy_catalog_info walks role_pools for antigravity default window",
          pool_windows.get("pool-agy-default"), 750_000)
    check("_load_agy_catalog_info walks role_pools for per-entry context_window",
          pool_windows.get("pool-agy-custom"), 400_000)

e = Env()
(e.home / ".handrail.toml").write_text(
    '[context_handoff]\nwindows = { "gemini-" = 300000 }\n')
e.write(planner_line(89_999))
check(".handrail.toml gemini- override: 89,999 is silent", silent(e.run()), True)
e.write(planner_line(90_000))
r = e.run()
check(".handrail.toml gemini- override: 90k (30% of 300k) winds down",
      warned(r) and "~90k" in context(r[1]), True)

e = Env()
(e.home / ".handrail.toml").write_text(
    '[context_handoff]\nwindows = { "gemini-flash" = 200000 }\n')
e.write(planner_line(59_999, model="gemini-flash-worker-agy"))
check(".handrail.toml longest-prefix gemini-flash: 59,999 is silent", silent(e.run()), True)
e.write(planner_line(60_000, model="gemini-flash-worker-agy"))
r = e.run()
check(".handrail.toml longest-prefix gemini-flash: 60k winds down",
      warned(r) and "~60k" in context(r[1]), True)
e = Env()
(e.home / ".handrail.toml").write_text(
    '[context_handoff]\nwindows = { "gemini-flash" = 200000 }\n')
e.write(planner_line(60_000, model="gemini-2.5-pro"))
check(".handrail.toml gemini-flash keeps gemini-2.5-pro on 1M: 60k silent",
      silent(e.run()), True)

# --- issue #429: case-insensitive prefix precedence --------------------------
e = Env()
(e.home / ".handrail.toml").write_text(
    '[context_handoff]\nwindows = { "Gemini-Flash" = 200000 }\n')
e.write(planner_line(59_999, model="gemini-flash-worker"))
check(".handrail.toml mixed-case Gemini-Flash beats lowercase gemini-: 59,999 silent",
      silent(e.run()), True)
e.write(planner_line(60_000, model="gemini-flash-worker"))
r = e.run()
check(".handrail.toml mixed-case Gemini-Flash beats lowercase gemini-: 60k winds down",
      warned(r) and "~60k" in context(r[1]), True)

e = Env()
(e.home / ".handrail.toml").write_text(
    '[context_handoff]\nwindows = { "GEMINI-" = 200000 }\n')
e.write(planner_line(59_999, model="Gemini-Flash"))
check(".handrail.toml uppercase GEMINI- beats AGY gemini- for Gemini-Flash: 59,999 silent",
      silent(e.run()), True)
e.write(planner_line(60_000, model="Gemini-Flash"))
r = e.run()
check(".handrail.toml uppercase GEMINI- beats AGY gemini- for Gemini-Flash: 60k winds down",
      warned(r) and "~60k" in context(r[1]), True)

e = Env()
(e.home / ".handrail.toml").write_text(
    '[context_handoff]\nwindows = { "GEMINI-" = 200000 }\n')
e.write(planner_line(59_999, model="gemini-flash-worker"))
check(".handrail.toml uppercase GEMINI- beats AGY gemini- for lowercase model: 59,999 silent",
      silent(e.run()), True)
e.write(planner_line(60_000, model="gemini-flash-worker"))
r = e.run()
check(".handrail.toml uppercase GEMINI- beats AGY gemini- for lowercase model: 60k winds down",
      warned(r) and "~60k" in context(r[1]), True)

check("window() direct call: mixed-case Gemini-Flash beats lowercase AGY prefix",
      _hook.window({"windows": {"Gemini-Flash": 200_000}, "default_window": 200_000},
                   "gemini-flash-worker"), 200_000)
check("window() direct call: uppercase GEMINI- beats lowercase AGY prefix",
      _hook.window({"windows": {"GEMINI-": 200_000}, "default_window": 200_000},
                   "Gemini-Flash"), 200_000)
check("window() direct call: mixed-case Claude-Opus matches lowercase model",
      _hook.window({"windows": {"Claude-Opus": 200_000}, "default_window": 200_000},
                   "claude-opus-5-6"), 200_000)

# --- issue #421: non-dict context_handoff harness config ---------------------
with isolated_agy_env():
    e = Env()
    bad_harness = e.tmp / "bad-harness.json"
    bad_cat = e.tmp / "models.json"
    bad_cat.write_text(json.dumps({"context_windows": {"custom-1m": 1_000_000}}))
    os.environ["YW_MODELS_CATALOG"] = str(bad_cat)
    os.environ["YW_AGY_HARNESS_CONFIG"] = str(bad_harness)
    os.environ.pop("YW_AGY_DEFAULT_WINDOW", None)

    for bad_val in ("bad", ["bad"], 123, True):
        bad_harness.write_text(json.dumps({"context_handoff": bad_val}))
        check("non-dict context_handoff=%r: _agy_default_window returns None" % (bad_val,),
              _hook._agy_default_window(), None)
        _, _bad_cfg = _hook.settings()
        check("non-dict context_handoff=%r: models.json window survives" % (bad_val,),
              _hook.window(_bad_cfg, "custom-1m"), 1_000_000)

    bad_harness.write_text(json.dumps({"context_handoff": "bad"}))
    e.write(planner_line(299_999, model="custom-1m"))
    check("non-dict context_handoff end-to-end: custom-1m 299,999 is silent",
          silent(e.run()), True)
    e.write(planner_line(300_000, model="custom-1m"))
    r = e.run()
    check("non-dict context_handoff end-to-end: custom-1m 300k winds down",
          warned(r) and "~300k" in context(r[1]), True)

# --- issue #439: validate positive-int windows and default_window in window() -
for bad in (False, True, 0, -1, 200_000.5, "200000", None):
    check("window() ignores windows value %r and falls back to default_window" % (bad,),
          _hook.window({"windows": {"x-": bad}, "default_window": 350_000}, "x-1"),
          350_000)
    check("window() ignores invalid longer prefix %r and keeps valid shorter one" % (bad,),
          _hook.window({"windows": {"x-": 500_000, "x-bad": bad}, "default_window": 350_000},
                       "x-bad-1"),
          500_000)
    check("window() falls back to DEFAULTS on invalid default_window=%r (unknown model)" % (bad,),
          _hook.window({"windows": {}, "default_window": bad}, "unknown-model"),
          _hook.DEFAULTS["default_window"])
    check("window() falls back to DEFAULTS on invalid default_window=%r (non-str model)" % (bad,),
          _hook.window({"windows": {}, "default_window": bad}, None),
          _hook.DEFAULTS["default_window"])

check("window() handles empty cfg dict safely",
      _hook.window({}, "unknown-model"), _hook.DEFAULTS["default_window"])

# --- issue #338: alternating models keep wind-down state across switches -----
e = Env()
check("alternating: haiku 250k warns initially",
      warned(e.at(250_000, model="claude-haiku-4-5", now=T0)), True)
check("alternating: opus 250k is silent",
      silent(e.at(250_000, now=T0 + 1)), True)
check("alternating: opus 250k keeps original noticed timestamp",
      e.state().get("noticed"), T0)
check("alternating: haiku 250k on switch back does not re-warn",
      silent(e.at(250_000, model="claude-haiku-4-5", now=T0 + 2)), True)
check("alternating: second opus/haiku cycle stays silent",
      silent(e.at(250_000, now=T0 + 3))
      and silent(e.at(250_000, model="claude-haiku-4-5", now=T0 + 4)), True)
check("alternating: opus 250k stays silent past haiku grace",
      silent(e.at(250_000, now=T0 + 15 * MIN)), True)
check("alternating: Stop on opus below 300k is allowed",
      silent(e.stop(T0 + 15 * MIN)), True)
check("alternating: haiku 250k gets deadline from original T0 grace",
      deadline(e.at(250_000, model="claude-haiku-4-5", now=T0 + 15 * MIN + 1)),
      True)
check("alternating: Stop on haiku blocks once, then stays allowed across switch",
      bool(blocked(e.stop(T0 + 15 * MIN + 2)))
      and silent(e.at(250_000, now=T0 + 15 * MIN + 3))
      and silent(e.at(250_000, model="claude-haiku-4-5", now=T0 + 15 * MIN + 4))
      and silent(e.stop(T0 + 15 * MIN + 5)), True)
check("alternating: haiku 260k (next 20k step) still warns",
      warned(e.at(260_000, model="claude-haiku-4-5", now=T0 + 15 * MIN + 6)),
      True)

e = Env()
check("compact across models: haiku 250k warns",
      warned(e.at(250_000, model="claude-haiku-4-5", now=T0)), True)
check("compact across models: opus 250k silent, opus 40k clears wind-down",
      silent(e.at(250_000, now=T0 + 1))
      and silent(e.at(40_000, now=T0 + 2))
      and e.state().get("noticed") is None, True)
check("compact across models: opus 250k silent, haiku 250k warns again",
      silent(e.at(250_000, now=T0 + 3))
      and warned(e.at(250_000, model="claude-haiku-4-5", now=T0 + 4)), True)

e = Env()
check("partial compact across models: haiku 250k warns",
      warned(e.at(250_000, model="claude-haiku-4-5", now=T0)), True)
check("partial compact across models: opus 150k lowers step without ending wind-down",
      silent(e.at(150_000, now=T0 + 1)) and e.state().get("noticed") == T0, True)
check("partial compact across models: haiku 150k silent, haiku 160k warns",
      silent(e.at(150_000, model="claude-haiku-4-5", now=T0 + 2))
      and warned(e.at(160_000, model="claude-haiku-4-5", now=T0 + 3)), True)

e = Env()
check("larger-to-smaller-to-larger: opus 150k silent, haiku 150k warns once",
      silent(e.at(150_000, now=T0))
      and warned(e.at(150_000, model="claude-haiku-4-5", now=T0 + 1))
      and silent(e.at(150_000, now=T0 + 2))
      and silent(e.at(150_000, model="claude-haiku-4-5", now=T0 + 3)), True)

finish("windows")
