#!/usr/bin/env python3
"""Self-test for context-handoff.py: which usage counts, state files, output
shape, bad input and config.

Fixtures and check() live in context_handoff_testkit.py.

Run: ./hooks/context-handoff-input-selftest.py
"""
import json
import os
import time

from context_handoff_testkit import (
    MIN, T0, Env, check, context, deadline, finish, planner_line, silent,
    usage_line, user_line, warned)

# --- which usage counts --------------------------------------------------
e = Env()
e.write(usage_line(300_000), user_line(), usage_line(50_000))
check("the most recent assistant usage is the size", silent(e.run()), True)

e = Env()
e.write(usage_line(310_000), usage_line(900_000, sidechain=True))
r = e.run()
check("a sidechain line is skipped; the main-thread one counts",
      warned(r) and "310k" in context(r[1]), True)

e = Env()
e.write(usage_line(310_000))
check("inside a subagent (agent_id present): silent",
      silent(e.run(extra={"agent_id": "a1"})), True)
check("the subagent call did not use up the step",
      warned(e.run()), True)
check("inside a subagent past the deadline: still silent",
      silent(e.run(extra={"agent_id": "a1"}, now=time.time() + 99 * MIN)), True)

# Claude Code writes synthetic assistant lines (API errors, usage-limit notices,
# "No response requested.") with every usage field 0. Read as a size, one looks
# like a /compact and the same step warns twice.
def synthetic_line(model="<synthetic>"):
    return json.dumps({"type": "assistant", "isSidechain": False, "message": {
        "model": model, "role": "assistant", "usage": {
            "input_tokens": 0, "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0, "output_tokens": 0}}})


e = Env()
check("synthetic: 310k winds down", warned(e.at(310_000)), True)
e.write(usage_line(310_000), synthetic_line())
check("synthetic: a <synthetic> line after it is silent", silent(e.run()), True)
e.write(usage_line(310_000), synthetic_line(), usage_line(315_000))
check("synthetic: 315k after it stays silent, same step", silent(e.run()), True)
e.write(usage_line(315_000), synthetic_line(model="claude-opus-5"))
check("a zero-sum line from a real model is skipped too", silent(e.run()), True)
e.write(usage_line(320_000))
check("after the zero lines, 320k is still the same step", silent(e.run()), True)
e = Env()
e.write(usage_line(310_000), synthetic_line())
r = e.run()
check("synthetic last: the real line before it is the size",
      warned(r) and "310k" in context(r[1]), True)

# --- state cleanup -----------------------------------------------------------
e = Env()
state_dir = e.home / ".claude" / "state" / "context-handoff"
state_dir.mkdir(parents=True)
old, fresh = state_dir / "old-session", state_dir / "fresh-session"
old.write_text("{}")
fresh.write_text("{}")
eight_days = 8 * 24 * 3600
os.utime(old, (os.path.getmtime(old) - eight_days,) * 2)
e.at(310_000)
check("state older than 7 days is removed when state is written", old.exists(), False)
check("recent state from another session is kept", fresh.exists(), True)

e = Env()
state_dir = e.home / ".claude" / "state" / "context-handoff"
state_dir.mkdir(parents=True)
(state_dir / "s1").write_text("not json")
check("an unreadable state file is treated as no state", warned(e.at(310_000)), True)
(state_dir / "s1").write_text('["a list"]')
check("a state file of the wrong shape is treated as no state",
      warned(e.at(310_000)), True)

# --- output shape ---------------------------------------------------------
e = Env()
code, out, _ = e.at(310_000, event="UserPromptSubmit")
check("the notice is exactly the documented shape",
      json.loads(out or "{}"), {"hookSpecificOutput": {
          "hookEventName": "UserPromptSubmit",
          "additionalContext": context(out)}})

# --- never fail the turn ---------------------------------------------------
e = Env()
e.transcript.write_text("{not json\n\x00\x01garbage\n")
check("malformed transcript: exit 0, silent", silent(e.run()), True)
check("malformed transcript on Stop: exit 0, silent", silent(e.run(event="Stop")), True)
e = Env()
check("missing transcript file: exit 0, silent", silent(e.run()), True)
check("malformed stdin: exit 0, silent", silent(e.run(raw="{nope")), True)
e = Env()
e.write(json.dumps({"type": "assistant", "message": {"usage": {"input_tokens": "x"}}}))
check("non-numeric usage: exit 0, silent", silent(e.run()), True)
e = Env()
e.write(usage_line(310_000))
check("no session_id: exit 0, silent",
      silent(e.run(raw=json.dumps({"transcript_path": str(e.transcript)}))), True)

# --- config ------------------------------------------------------------------
e = Env()
(e.home / ".handrail.json").write_text(json.dumps(
    {"context_handoff": {"first_percent": 5, "step_percent": 1, "grace_minutes": 5}}))
check("config first_percent=5: 49,999 on a 1M window is silent",
      silent(e.at(49_999, now=T0 - 1)), True)
r = e.at(50_000, now=T0)
check("config first_percent=5: winds down at 50k", warned(r), True)
check("config threshold is named in the text", "~50k" in context(r[1]), True)
check("config grace_minutes=5 is named, with its timer",
      "at most 5 minutes" in context(r[1]) and "`sleep 300`" in context(r[1]), True)
check("config step_percent=1: 55k silent", silent(e.at(55_000, now=T0 + 1)), True)
check("config grace_minutes=5: silent at 4:59",
      silent(e.at(55_000, now=T0 + 5 * MIN - 1)), True)
check("config grace_minutes=5: deadline notice at 5:00",
      deadline(e.at(55_000, now=T0 + 5 * MIN)), True)
check("config step_percent=1: 60k winds down again",
      warned(e.at(60_000, now=T0 + 6 * MIN)), True)

e = Env()
(e.home / ".handrail.json").write_text(json.dumps({"rules": {"context_handoff": False}}))
check("user config switches it off: silent at 500k", silent(e.at(500_000)), True)
check("user config switches it off: Stop is allowed", silent(e.run(event="Stop")), True)

e = Env()
(e.home / ".handrail.json").write_text(json.dumps(
    {"context_handoff": {"first_percent": "lots", "step_percent": 0,
                         "grace_minutes": -3, "default_window": -1,
                         "windows": {"claude-opus": "big"}}}))
check("nonsense config values fall back to defaults: 299k silent",
      silent(e.at(299_000)), True)
r = e.at(300_000, now=T0)
check("nonsense config values fall back to defaults: 300k winds down", warned(r), True)
check("nonsense grace_minutes falls back to 15",
      "at most 15 minutes" in context(r[1]), True)
check("default grace holds: silent at 14:59",
      silent(e.at(301_000, now=T0 + 15 * MIN - 1)), True)
check("default grace holds: deadline notice at 15:00",
      deadline(e.at(301_000, now=T0 + 15 * MIN)), True)

for bad in (True, 2.5, "15", None):
    e = Env()
    (e.home / ".handrail.json").write_text(json.dumps(
        {"context_handoff": {"grace_minutes": bad}}))
    check("grace_minutes=%r falls back to 15" % (bad,),
          "at most 15 minutes" in context(e.at(300_000)[1]), True)

e = Env()
(e.home / ".handrail.json").write_text(json.dumps(
    {"context_handoff": {"first_percent": 101}}))
check("first_percent over 100 falls back to 30: 300k winds down",
      warned(e.at(300_000)), True)

e = Env()
(e.home / ".handrail.json").write_text(json.dumps(
    {"context_handoff": {"first_percent": 100}}))
check("first_percent=100 is kept: 999,999 on a 1M window is silent",
      silent(e.at(999_999)), True)
check("first_percent=100 is kept: 1M winds down", warned(e.at(1_000_000)), True)

def windows_env():
    e = Env()
    (e.home / ".handrail.json").write_text(json.dumps(
        {"context_handoff": {"windows": {"claude-haiku": 1_000_000,
                                         "claude-haiku-old": 100_000},
                             "default_window": 500_000}}))
    return e


e = windows_env()
check("config windows: a haiku given 1M is silent at 299k",
      silent(e.at(299_000, model="claude-haiku-4-5")), True)
check("config windows: and winds down at 300k",
      warned(e.at(300_000, model="claude-haiku-4-5")), True)
e = windows_env()
check("config windows: the longest matching key wins (100k window): 29,999 silent",
      silent(e.at(29_999, model="claude-haiku-old-1")), True)
check("config windows: the longest matching key wins (100k window): 30k winds down",
      warned(e.at(30_000, model="claude-haiku-old-1")), True)
e = windows_env()
check("config windows add to the default table: opus keeps 1M, 299k silent",
      silent(e.at(299_000)), True)
e = windows_env()
check("config default_window=500k: an unknown model winds down at 150k",
      silent(e.at(149_999, model="gpt-x")) and warned(e.at(150_000, model="gpt-x")),
      True)

# The hook keeps a copy of the defaults for a broken config module.
import importlib.util
import pathlib
import sys
_dir = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(_dir))
import handrail_config
_spec = importlib.util.spec_from_file_location("hook", _dir / "context-handoff.py")
_hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_hook)
check("the hook's fallback defaults match handrail_config",
      _hook.DEFAULTS, handrail_config.VALUE_DEFAULTS["context_handoff"])

e = Env()
(e.home / ".handrail.json").write_text("{broken")
check("unreadable config: defaults still wind down at 300k", warned(e.at(300_000)), True)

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
                  "antigravity-worker", "Gemini 4 Flash (High)"):
    check("window(settings, %r) resolves to 1M" % agy_model,
          _hook.window(_cfg, agy_model), 1_000_000)
check("window(DEFAULTS, 'gemini-flash-worker-agy') resolves to 1M",
      _hook.window(_hook.DEFAULTS, "gemini-flash-worker-agy"), 1_000_000)
for unk_model in ("unknown-agy-model", "gpt-x"):
    check("window(settings, %r) stays at 200k" % unk_model,
          _hook.window(_cfg, unk_model), 200_000)

_saved_env = {k: os.environ.get(k) for k in (
    "YW_MODELS_CATALOG", "YW_AGY_HARNESS_CONFIG", "YW_AGY_DEFAULT_WINDOW")}
try:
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
finally:
    for _k, _v in _saved_env.items():
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v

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
                   "claude-opus-4-5"), 200_000)

# --- issue #421: non-dict context_handoff config and invalid UTF-8 bytes -----
_saved_421 = {k: os.environ.get(k) for k in (
    "YW_MODELS_CATALOG", "YW_AGY_HARNESS_CONFIG", "YW_AGY_DEFAULT_WINDOW")}
try:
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
finally:
    for _k, _v in _saved_421.items():
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v

e = Env()
e.transcript.write_bytes(b"\xff\xfe{not json\n")
check("invalid UTF-8 only transcript: exit 0, silent", silent(e.run()), True)

e = Env()
e.transcript.write_bytes(
    usage_line(310_000).encode("utf-8") + b"\n"
    + b"\xff{not json\n"
    + b'{"type": "PLANNER_RESPONSE", "model": "gemini-4-hydrogen", "input_tokens": 1000, "cache_read_tokens": 299000, "content": "bad\xffbyte"}\n'
)
r = e.run()
check("invalid UTF-8 alongside valid usage line still winds down",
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

finish("input")
