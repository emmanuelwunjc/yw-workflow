#!/usr/bin/env python3
"""Scopes 2, 3, and 4 for agy/sync.py: bots, agents, and repos."""
import ast
import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path

from sync_global import valid_skill_frontmatter
from sync_state import (
    REPO_ROOT,
    ValidationError,
    backup_once,
    classify_3way,
    dump_json,
    expand_path,
    load_json_strict,
    make_unit,
    put_file,
    sha256_text,
    validate_safe_name,
)

LEGACY_BOT_HOOK_FUNCS = {
    "load_module",
    "run_claude_guard",
    "translate_pre",
    "check_slack_cjk",
    "final_turn_text",
    "stop_english",
    "pre",
    "main",
}
CLAUDE_REF_PATTERNS = [
    ("AskUserQuestion", re.compile(r"\bAskUserQuestion\b")),
    ("--agent claude", re.compile(r"--agent\s+claude\b")),
    ("Bash tool", re.compile(r"\bBash\s+tool\b")),
    ("mattpocock-skills:", re.compile(r"\bmattpocock-skills:[a-z0-9-]+\b")),
]
HARDCODED_START_RE = re.compile(r"--agent\s+claude\b|--model\s+(?:sonnet|opus)\b")
YW_MODELS_REF_RE = re.compile(r"yw[_-]models")


def _run_orca_json(args, env_override_key):
    """Run `orca <args> --json` or parse JSON from env_override_key for tests."""
    override = os.environ.get(env_override_key)
    if override is not None:
        try:
            return json.loads(override), None
        except ValueError as err:
            return None, f"invalid {env_override_key}: {err}"
    try:
        done = subprocess.run(
            ["orca"] + list(args) + ["--json"],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as err:
        return None, str(err)
    if done.returncode != 0 or not done.stdout.strip():
        return None, (done.stderr.strip() or f"orca exited {done.returncode}")
    try:
        return json.loads(done.stdout), None
    except ValueError as err:
        return None, f"invalid JSON from orca: {err}"


def _extract_list(payload, key):
    if payload is None:
        return None
    if isinstance(payload, list):
        return payload
    inner = payload.get("result", payload)
    if isinstance(inner, list):
        return inner
    if isinstance(inner, dict):
        val = inner.get(key)
        if isinstance(val, list):
            return val
    return None


def _render_bot_notes(bot_name):
    return (
        "---\n"
        "trigger: always_on\n"
        "---\n"
        f"# Antigravity (agy) Runtime Notes for {bot_name}\n\n"
        "You run on Antigravity CLI (`agy`). Orca injects `SOUL.md`, `MEMORY.md`, and "
        "bot rules through the system prompt, and `agy` loads `AGENTS.md`, global "
        "`~/.gemini/config/rules/yw-owner-*.md`, and `.agents/rules/*.md`.\n\n"
        "## Tool and path mapping\n\n"
        "- `Bash` -> `run_command` (use `WaitMsBeforeAsync: 500` for background runs).\n"
        "- `Read` / `Write` / `Edit` -> `read_file` / `write_file` / `edit_file`.\n"
        "- `AskUserQuestion` -> `ask_question`.\n"
        "- `Agent` / subagents -> `invoke_subagent`.\n"
        "- Local bot skills live in `.agents/skills` (mirrored from `.claude/skills`).\n"
        "- Global `yw-harness` runs portable guards (`english-only`, `no-ai-attribution`, "
        "`git-safety-guard`, `no-email-send`, `require-code-review`, `slack-language`, "
        "`github-pause`, `zsh-trap-guard`, `tmp-body-guard`, `issue-template-guard`, `pr-template-guard`, `model-rule`, `pii-env-guard`, Stop guards) "
        "and dynamically dispatches repo/bot `.claude/settings.json` hooks.\n"
        "- Pass `BypassSandbox: true` on `run_command` calls that invoke `orca`, `gh`, "
        "or network CLIs.\n"
    )


def is_uncustomized_legacy_bot_hook(path):
    """True when .agents/bot_hook.py is an uncustomized copy of the legacy adapter."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    if "Run bot-specific Claude Code guard hooks on Antigravity CLI (agy) events." not in text:
        return False
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return False
    funcs = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    return bool(funcs) and funcs <= LEGACY_BOT_HOOK_FUNCS


def _discover_bots(conf, bot_name=None, bot_home=None):
    bots_cfg = conf.get("bots") or {}
    bots_dir = expand_path(bots_cfg.get("dir") or "~/.orca/bots")
    if bot_home is not None:
        bh = expand_path(bot_home)
        if not bh.is_dir():
            raise ValidationError(f"bot home does not exist: {bh}")
        bjson = bh / "bot.json"
        meta = load_json_strict(bjson, allow_empty=True) or {}
        entry = {
            "id": bh.name,
            "name": str(bot_name or meta.get("name") or bh.name),
            "agent": str(meta.get("agent") or meta.get("agentId") or "antigravity"),
            "path": bh,
        }
        return [entry], "bot-home"

    # Map bot UUIDs and folder names from local ~/.orca/bots/*/bot.json.
    id_to_dir = {}
    local_meta = {}
    if bots_dir.is_dir():
        for bjson in sorted(bots_dir.glob("*/bot.json")):
            bdir = bjson.parent
            try:
                meta = json.loads(bjson.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {}
            local_meta[bdir] = meta
            if meta.get("id"):
                id_to_dir[str(meta["id"])] = bdir
            id_to_dir[bdir.name] = bdir

    raw, err = _run_orca_json(["bot", "list"], "ORCA_BOTS_JSON")
    items = _extract_list(raw, "bots")
    discovered = []
    source_note = f"fallback ({err})" if err else "fallback"
    if items is not None:
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_id = str(item.get("id") or item.get("folder") or "").strip()
            bot_label = str(item.get("name") or raw_id).strip()
            path_str = item.get("path") or item.get("dir") or item.get("directory")
            if path_str:
                bot_path = Path(path_str).expanduser()
            elif raw_id in id_to_dir:
                bot_path = id_to_dir[raw_id]
            else:
                bot_path = bots_dir / raw_id
            if not raw_id or not bot_path.is_dir():
                continue
            discovered.append({
                "id": bot_path.name,
                "name": bot_label,
                "agent": str(item.get("agent") or item.get("agentId") or ""),
                "path": bot_path,
            })
        source_note = "orca"
    else:
        # Fallback: scan ~/.orca/bots/*/bot.json
        for bdir, meta in local_meta.items():
            discovered.append({
                "id": bdir.name,
                "name": str(meta.get("name") or bdir.name),
                "agent": str(meta.get("agent") or meta.get("agentId") or "antigravity"),
                "path": bdir,
            })

    if bot_name is not None:
        validate_safe_name(bot_name, kind="bot")
        matched = [
            b for b in discovered
            if b["id"] == bot_name or b["name"] == bot_name or b["path"].name == bot_name
        ]
        if matched:
            return matched, source_note
        cand = bots_dir / bot_name
        if cand.is_dir():
            meta = load_json_strict(cand / "bot.json", allow_empty=True) or {}
            return [{
                "id": cand.name,
                "name": str(meta.get("name") or cand.name),
                "agent": str(meta.get("agent") or meta.get("agentId") or "antigravity"),
                "path": cand,
            }], "bot-dir"
        raise ValidationError(f"bot not found: {bot_name} (under {bots_dir})")

    return discovered, source_note


def _global_harness_active(conf, global_plan=None):
    plugin_dir = expand_path(conf["plugin_dir"])
    if (plugin_dir / "hook.py").is_file() and (plugin_dir / "hooks.json").is_file():
        return True
    if global_plan:
        return any(op.get("kind") == "install_plugin" for op in global_plan.get("ops") or [])
    return False


def _scan_claude_refs(bot_path):
    hits = []
    candidates = []
    for name in ("SOUL.md", "MEMORY.md"):
        p = bot_path / name
        if p.is_file():
            candidates.append(p)
    skills_dir = bot_path / "skills"
    if skills_dir.is_dir():
        candidates.extend(sorted(skills_dir.glob("*/SKILL.md")))
    for path in candidates:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        matched = [label for label, pat in CLAUDE_REF_PATTERNS if pat.search(text)]
        if matched:
            hits.append(f"{path.relative_to(bot_path)} ({', '.join(matched)})")
    return hits


def plan_bots(
    conf,
    state,
    resolve="abort",
    global_plan=None,
    profile="dev-loop",
    selected_skills=None,
    bot_name=None,
    bot_home=None,
):
    """Scope 2 (bots): agy-notes.md, starter skills, symlink parity, legacy bot_hook retirement, ref audit."""
    if selected_skills is not None:
        for sname in selected_skills:
            validate_safe_name(sname, kind="skill")
    bots, source_note = _discover_bots(conf, bot_name=bot_name, bot_home=bot_home)
    bots_cfg = conf.get("bots") or {}
    notes_rel = bots_cfg.get("notes_rel") or ".agents/rules/agy-notes.md"
    repo_skills_raw = (conf.get("skills") or {}).get("auto_discover_repo") or "${REPO_ROOT}/skills"
    repo_skills_dir = expand_path(repo_skills_raw)
    if selected_skills is not None and not repo_skills_dir.is_dir():
        raise ValidationError(f"configured repo skills dir does not exist: {repo_skills_dir}")
    harness_ready = _global_harness_active(conf, global_plan=global_plan)
    units_state = state.get("units") or {}
    plan = {"scope": "bots", "units": [], "ops": [], "state_updates": {}, "discovered": bots}

    if not bots:
        plan["units"].append(make_unit("bots", "discovery", "in_sync", f"0 local bots found ({source_note})"))
        return plan

    templates_mem = REPO_ROOT / "skills" / "orca-bot" / "templates" / "memory"

    for bot in bots:
        bid = bot["id"]
        bpath = bot["path"]
        agent = bot["agent"].lower()

        # 1. .agents/rules/agy-notes.md (for antigravity bots, 3-way hash protected).
        if agent in ("antigravity", "agy", "") or bot_home is not None or bot_name is not None:
            notes_path = bpath / notes_rel
            wanted_notes = _render_bot_notes(bot["name"])
            cc_h = sha256_text(wanted_notes)
            cur_notes = notes_path.read_text(encoding="utf-8") if notes_path.is_file() else None
            agy_h = sha256_text(cur_notes) if cur_notes is not None else None
            ukey = f"bots:{bid}:agy_notes"
            base = units_state.get(ukey) or {}
            c = classify_3way(cc_h, agy_h, base.get("cc_hash"), base.get("agy_hash"), semantic_equal=(cc_h == agy_h))
            if c == "in_sync":
                plan["units"].append(make_unit("bots", f"{bid}:agy-notes", "in_sync", "matches template"))
                plan["state_updates"][ukey] = {"cc_hash": cc_h, "agy_hash": cc_h}
            elif c == "ff_cc_to_agy" or (c == "conflict" and resolve == "prefer-cc"):
                plan["units"].append(make_unit(
                    "bots", f"{bid}:agy-notes", "drift",
                    f"generate {notes_path}", direction="cc->agy",
                ))
                plan["ops"].append({
                    "kind": "write_file",
                    "path": notes_path,
                    "content": wanted_notes,
                    "unit_key": ukey,
                    "state_val": {"cc_hash": cc_h, "agy_hash": cc_h},
                })
            elif c == "ff_agy_to_cc" or (c == "conflict" and resolve == "prefer-agy"):
                plan["units"].append(make_unit(
                    "bots", f"{bid}:agy-notes", "in_sync",
                    "preserving custom edits to agy-notes.md",
                ))
                plan["state_updates"][ukey] = {"cc_hash": cc_h, "agy_hash": agy_h}
            else:
                plan["units"].append(make_unit(
                    "bots", f"{bid}:agy-notes", "conflict",
                    f"{notes_path} differs from template; pass --resolve prefer-cc|prefer-agy",
                ))

        # 1b. Selected starter skill symlinks in .agents/skills/ (non-destructive).
        agy_sdir = bpath / ".agents" / "skills"
        managed_starter = set()
        if selected_skills is not None:
            linked_ok = 0
            missing_starter = []
            for sname in selected_skills:
                src_skill = repo_skills_dir / sname
                skill_md = src_skill / "SKILL.md"
                if not (src_skill.is_dir() and skill_md.is_file() and valid_skill_frontmatter(skill_md)):
                    missing_starter.append(sname)
                    continue
                managed_starter.add(sname)
                dst_link = agy_sdir / sname
                target = src_skill.resolve()
                try:
                    # samefile also follows a Windows junction, which is_symlink() does not report.
                    if dst_link.exists() and os.path.samefile(dst_link, target):
                        linked_ok += 1
                        continue
                except OSError:
                    pass
                if dst_link.is_symlink():
                    plan["units"].append(make_unit(
                        "bots", f"{bid}:skill:{sname}", "drift",
                        f"link .agents/skills/{sname} -> {target}",
                        direction="cc->agy",
                    ))
                    plan["ops"].append({"kind": "repair_symlink", "link": dst_link, "target": target})
                elif dst_link.exists():
                    plan["units"].append(make_unit(
                        "bots", f"{bid}:skill:{sname}", "warning",
                        f"{dst_link} exists as non-symlink; preserved",
                    ))
                else:
                    plan["units"].append(make_unit(
                        "bots", f"{bid}:skill:{sname}", "drift",
                        f"link .agents/skills/{sname} -> {target}",
                        direction="cc->agy",
                    ))
                    plan["ops"].append({"kind": "repair_symlink", "link": dst_link, "target": target})
            if linked_ok:
                plan["units"].append(make_unit(
                    "bots", f"{bid}:starter-skills", "in_sync",
                    f"{linked_ok} starter skill(s) linked",
                ))
            if missing_starter:
                plan["units"].append(make_unit(
                    "bots", f"{bid}:skills-missing", "warning",
                    f"starter skill(s) absent on disk (skipped): {', '.join(missing_starter)}",
                ))

        # 1c. Seed missing starter memory/*.md templates without touching SOUL.md or MEMORY.md.
        if (profile == "core-bot" or bot_name is not None or bot_home is not None) and templates_mem.is_dir():
            bot_mem = bpath / "memory"
            if bot_mem.exists() and not bot_mem.is_dir():
                raise ValidationError(f"{bot_mem} is a plain file; expected directory")
            seeded_ok = 0
            for src_mem in sorted(templates_mem.glob("*.md")):
                dst_mem = bot_mem / src_mem.name
                if dst_mem.exists() or dst_mem.is_symlink():
                    seeded_ok += 1
                    continue
                plan["units"].append(make_unit(
                    "bots", f"{bid}:memory:{src_mem.name}", "drift",
                    f"seed {dst_mem}", direction="cc->agy",
                ))
                plan["ops"].append({
                    "kind": "write_new_file",
                    "path": dst_mem,
                    "content": src_mem.read_text(encoding="utf-8"),
                })
            if seeded_ok:
                plan["units"].append(make_unit(
                    "bots", f"{bid}:memory", "in_sync",
                    f"{seeded_ok} starter memory file(s) present",
                ))

        # 2. Skill symlink parity (.claude/skills <-> .agents/skills) + broken link repair.
        cc_sdir = bpath / ".claude" / "skills"
        local_skills = bpath / "skills"
        cc_names = {p.name: p for p in cc_sdir.iterdir()} if cc_sdir.is_dir() else {}
        agy_names = {p.name: p for p in agy_sdir.iterdir()} if agy_sdir.is_dir() else {}

        for sname in sorted(set(cc_names) | set(agy_names)):
            if sname in managed_starter:
                continue
            cc_p = cc_names.get(sname)
            agy_p = agy_names.get(sname)
            cc_broken = cc_p is not None and cc_p.is_symlink() and not cc_p.exists()
            agy_broken = agy_p is not None and agy_p.is_symlink() and not agy_p.exists()
            local_cand = local_skills / sname if (local_skills / sname / "SKILL.md").is_file() else None

            if agy_broken:
                repair = None
                if cc_p is not None and not cc_broken and cc_p.exists():
                    repair = cc_p.resolve()
                elif local_cand is not None:
                    repair = local_cand.resolve()
                if repair is not None:
                    plan["units"].append(make_unit(
                        "bots", f"{bid}:skill:{sname}", "drift",
                        f"repair broken .agents/skills/{sname} -> {repair}",
                        direction="cc->agy",
                    ))
                    plan["ops"].append({"kind": "repair_symlink", "link": agy_p, "target": repair})
                else:
                    plan["units"].append(make_unit(
                        "bots", f"{bid}:skill:{sname}", "warning",
                        f"broken symlink in {agy_p} (no valid target found)",
                    ))
                continue

            if cc_broken:
                if profile == "core-bot":
                    continue
                if agy_p is not None and agy_p.exists():
                    plan["units"].append(make_unit(
                        "bots", f"{bid}:skill:{sname}", "drift",
                        f"repair broken .claude/skills/{sname} -> {agy_p.resolve()}",
                        direction="agy->cc",
                    ))
                    plan["ops"].append({"kind": "repair_symlink", "link": cc_p, "target": agy_p.resolve()})
                else:
                    plan["units"].append(make_unit(
                        "bots", f"{bid}:skill:{sname}", "warning",
                        f"broken symlink in {cc_p} (no valid target found)",
                    ))
                continue

            if cc_p is not None and agy_p is None and (cc_p / "SKILL.md").is_file():
                plan["units"].append(make_unit(
                    "bots", f"{bid}:skill:{sname}", "drift",
                    f"cc -> agy link .agents/skills/{sname}", direction="cc->agy",
                ))
                plan["ops"].append({
                    "kind": "repair_symlink",
                    "link": agy_sdir / sname,
                    "target": cc_p.resolve(),
                })
            elif profile != "core-bot" and agy_p is not None and cc_p is None and (agy_p / "SKILL.md").is_file():
                plan["units"].append(make_unit(
                    "bots", f"{bid}:skill:{sname}", "drift",
                    f"agy -> cc link .claude/skills/{sname}", direction="agy->cc",
                ))
                plan["ops"].append({
                    "kind": "repair_symlink",
                    "link": cc_sdir / sname,
                    "target": agy_p.resolve(),
                })

        # 3. Retire uncustomized legacy duplicated .agents/bot_hook.py once global yw-harness is active.
        bot_hook = bpath / ".agents" / "bot_hook.py"
        if bot_hook.is_file():
            if is_uncustomized_legacy_bot_hook(bot_hook):
                if harness_ready:
                    plan["units"].append(make_unit(
                        "bots", f"{bid}:legacy-bot-hook", "drift",
                        f"retire uncustomized duplicate {bot_hook} (covered by global yw-harness)",
                        direction="cc->agy",
                    ))
                    plan["ops"].append({
                        "kind": "retire_bot_hook",
                        "bot_hook": bot_hook,
                        "hooks_json": bpath / ".agents" / "hooks.json",
                    })
                else:
                    plan["units"].append(make_unit(
                        "bots", f"{bid}:legacy-bot-hook", "warning",
                        "uncustomized duplicate .agents/bot_hook.py waits for global yw-harness install",
                    ))
            else:
                plan["units"].append(make_unit(
                    "bots", f"{bid}:legacy-bot-hook", "in_sync",
                    "customized .agents/bot_hook.py preserved untouched",
                ))

        # 4. Read-only audit of leftover Claude-only references (never auto-edit SOUL/MEMORY).
        ref_hits = _scan_claude_refs(bpath)
        if ref_hits:
            plan["units"].append(make_unit(
                "bots", f"{bid}:claude-refs", "warning",
                f"read-only audit: Claude-only references in {'; '.join(ref_hits)}",
            ))

    return plan


def _strip_bot_hook_entries(node):
    """Remove only handlers invoking bot_hook.py while preserving sibling hooks."""
    if isinstance(node, list):
        kept = []
        changed = False
        for item in node:
            sub, sub_changed = _strip_bot_hook_entries(item)
            if sub_changed:
                changed = True
            if sub is not None:
                kept.append(sub)
        return kept, changed
    if isinstance(node, dict):
        cmd = node.get("command")
        if isinstance(cmd, str) and "bot_hook.py" in cmd:
            return None, True
        if isinstance(node.get("hooks"), list):
            new_hooks, sub_changed = _strip_bot_hook_entries(node["hooks"])
            if sub_changed and not new_hooks:
                return None, True
            if sub_changed:
                updated = dict(node)
                updated["hooks"] = new_hooks
                return updated, True
            return node, False
        kept_dict = {}
        changed = False
        for k, v in node.items():
            sub, sub_changed = _strip_bot_hook_entries(v)
            if sub_changed:
                changed = True
            if sub is None:
                continue
            if sub_changed and isinstance(sub, (list, dict)) and not sub:
                continue
            kept_dict[k] = sub
        return kept_dict, changed
    return node, False


def apply_bots_plan(plan, state):
    """Apply validated bot sync operations."""
    applied = []
    units_state = state.setdefault("units", {})
    for op in plan["ops"]:
        kind = op["kind"]
        if kind == "write_file":
            changed, bak = put_file(op["path"], op["content"])
            if changed:
                applied.append(f"wrote {op['path']}" + (f" (backup {bak.name})" if bak else ""))
            if op.get("unit_key"):
                units_state[op["unit_key"]] = op["state_val"]
        elif kind == "write_new_file":
            dst = op["path"]
            if not dst.exists() and not dst.is_symlink():
                put_file(dst, op["content"])
                applied.append(f"wrote {dst}")
        elif kind == "repair_symlink":
            link = op["link"]
            link.parent.mkdir(parents=True, exist_ok=True)
            if link.is_symlink() or link.exists():
                link.unlink()
            os.symlink(op["target"], link)
            applied.append(f"symlinked {link} -> {op['target']}")
        elif kind == "retire_bot_hook":
            bh = op["bot_hook"]
            hj = op["hooks_json"]
            if bh.is_file():
                bak = backup_once(bh)
                bh.unlink()
                applied.append(f"retired {bh}" + (f" (backup {bak.name})" if bak else ""))
            if hj.is_file():
                try:
                    doc = json.loads(hj.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    doc = None
                if isinstance(doc, dict):
                    kept, changed = _strip_bot_hook_entries(doc)
                    if changed:
                        if not kept:
                            bak = backup_once(hj)
                            hj.unlink()
                            applied.append(f"removed empty {hj}" + (f" (backup {bak.name})" if bak else ""))
                        else:
                            put_file(hj, dump_json(kept))
                            applied.append(f"cleaned bot_hook entries from {hj}")
    for ukey, val in plan["state_updates"].items():
        units_state[ukey] = val
    return applied


def _load_yw_models():
    """Dynamically load tools/yw_models.py when present; never duplicate tools/models.json."""
    mod_path = REPO_ROOT / "tools" / "yw_models.py"
    if not mod_path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("yw_models", mod_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def _active_preset_summary(yw_models):
    """Extract active preset metadata from yw_models defensively."""
    if yw_models is None:
        return None
    for fn_name in (
        "load_effective",
        "active_preset",
        "get_active_preset",
        "load_active_preset",
        "current_preset",
    ):
        fn = getattr(yw_models, fn_name, None)
        if callable(fn):
            try:
                return fn()
            except Exception:
                pass
    models_json = REPO_ROOT / "tools" / "models.json"
    if models_json.is_file():
        try:
            raw = json.loads(models_json.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                presets_map = raw.get("presets")
                default_name = raw.get("default_preset")
                if isinstance(presets_map, dict) and isinstance(presets_map.get(default_name), dict):
                    return presets_map[default_name]
                return raw
        except (OSError, ValueError):
            pass
    return None


def plan_agents(conf, state, bots_list=None, profile="dev-loop", preset_name=None):
    """Scope 3 (agents): verify start scripts and automations against yw_models when present."""
    plan = {"scope": "agents", "units": [], "ops": [], "state_updates": {}}
    yw_models = _load_yw_models()
    preset = None
    if preset_name and yw_models is not None and hasattr(yw_models, "load_catalog") and hasattr(yw_models, "resolve"):
        try:
            preset = yw_models.resolve(yw_models.load_catalog(), {"preset": preset_name})
        except Exception:
            preset = None
    if preset is None:
        preset = _active_preset_summary(yw_models)
    if yw_models is None:
        plan["units"].append(make_unit(
            "agents", "yw-models", "in_sync",
            "tools/yw_models.py not present in this checkout (optional)",
        ))
    else:
        plan["units"].append(make_unit(
            "agents", "yw-models", "in_sync",
            "loaded tools/yw_models.py dynamically",
        ))

    # Audit start scripts in repo orca/loop/ and discovered bots.
    scripts = []
    loop_dir = REPO_ROOT / "orca" / "loop"
    if loop_dir.is_dir():
        scripts.extend(sorted(loop_dir.glob("start*.sh")))
    if bots_list is None:
        bots_list, _ = _discover_bots(conf)
    for bot in bots_list:
        sdir = bot["path"] / "skills"
        if sdir.is_dir():
            scripts.extend(sorted(sdir.glob("*/start*.sh")))

    drifted_scripts = []
    for script in scripts:
        try:
            text = script.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if HARDCODED_START_RE.search(text) and not YW_MODELS_REF_RE.search(text):
            drifted_scripts.append(str(script))

    if drifted_scripts:
        plan["units"].append(make_unit(
            "agents", "start-scripts", "drift",
            f"{len(drifted_scripts)} start script(s) hardcode Claude agent/model flags: "
            + ", ".join(drifted_scripts),
        ))
    else:
        plan["units"].append(make_unit(
            "agents", "start-scripts", "in_sync",
            f"checked {len(scripts)} start script(s)",
        ))

    # Audit Orca automations against active preset when available.
    raw_auto, auto_err = _run_orca_json(["automations", "list"], "ORCA_AUTOMATIONS_JSON")
    autos = _extract_list(raw_auto, "automations")
    if autos is None:
        plan["units"].append(make_unit(
            "agents", "automations", "warning",
            f"could not query orca automations ({auto_err})",
        ))
    else:
        by_agent = {}
        for item in autos:
            if not isinstance(item, dict):
                continue
            aid = str(item.get("agentId") or item.get("agent") or "unknown")
            by_agent[aid] = by_agent.get(aid, 0) + 1
        summary = ", ".join(f"{k}={v}" for k, v in sorted(by_agent.items())) or "none"
        expected_bot_agent = None
        if isinstance(preset, dict):
            # Support either a resolved effective preset or a raw presets catalog.
            roles = preset.get("roles")
            if not isinstance(roles, dict):
                presets_map = preset.get("presets")
                default_name = preset.get("default_preset")
                if isinstance(presets_map, dict) and isinstance(presets_map.get(default_name), dict):
                    roles = presets_map[default_name].get("roles")
            if isinstance(roles, dict):
                role_cfg = roles.get("automation") if isinstance(roles.get("automation"), dict) else roles.get("bot")
                if isinstance(role_cfg, dict):
                    expected_bot_agent = role_cfg.get("agent")
        pinned_automations = {}
        if isinstance(preset, dict) and isinstance(preset.get("pinned_automations"), dict):
            pinned_automations = {k: v for k, v in preset["pinned_automations"].items() if isinstance(v, dict)}
        else:
            raw_cat = None
            if yw_models is not None and hasattr(yw_models, "load_catalog"):
                try:
                    raw_cat = yw_models.load_catalog()
                except Exception:
                    raw_cat = None
            if raw_cat is None:
                models_json = REPO_ROOT / "tools" / "models.json"
                if models_json.is_file():
                    try:
                        raw_cat = json.loads(models_json.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        raw_cat = None
            if isinstance(raw_cat, dict) and isinstance(raw_cat.get("pinned_automations"), dict):
                pinned_automations = {
                    k: v for k, v in raw_cat["pinned_automations"].items() if isinstance(v, dict)
                }
        mismatched = []
        if expected_bot_agent or pinned_automations:
            for item in autos:
                if isinstance(item, dict) and item.get("enabled", True) and item.get("bot"):
                    item_name = str(item.get("name") or "")
                    aid = str(item.get("agentId") or item.get("agent") or "")
                    pinned_spec = pinned_automations.get(item_name)
                    if pinned_spec:
                        want_agent = str(pinned_spec.get("agent") or "")
                        want_model = str(pinned_spec.get("model") or "")
                        if want_agent and aid and aid != want_agent:
                            mismatched.append(f"{item_name or item.get('id')} ({aid} != {want_agent})")
                            continue
                        bot_obj = item.get("bot") if isinstance(item.get("bot"), dict) else {}
                        setup = bot_obj.get("agentSetup") if isinstance(bot_obj.get("agentSetup"), dict) else {}
                        launch = setup.get("launch") if isinstance(setup.get("launch"), dict) else {}
                        got_model = str(launch.get("model") or item.get("model") or "")
                        if want_model and got_model and got_model != want_model:
                            mismatched.append(f"{item_name or item.get('id')} ({got_model} != {want_model})")
                        elif want_agent and isinstance(bot_obj, dict) and bot_obj.get("runsIn") == "new" and not setup and expected_bot_agent and expected_bot_agent != want_agent:
                            mismatched.append(f"{item_name or item.get('id')} (bot-default != {want_agent})")
                    elif expected_bot_agent and aid and aid != expected_bot_agent:
                        mismatched.append(f"{item_name or item.get('id')} ({aid} != {expected_bot_agent})")
        if mismatched:
            plan["units"].append(make_unit(
                "agents", "automations", "drift",
                f"{len(mismatched)} automation(s) differ from preset ({summary}): {', '.join(mismatched[:5])}",
            ))
        else:
            plan["units"].append(make_unit(
                "agents", "automations", "in_sync",
                f"{len(autos)} automation(s) audited ({summary})",
            ))

    return plan


def _discover_repos(conf):
    repos_cfg = conf.get("repos") or {}
    if isinstance(repos_cfg.get("list"), list):
        return repos_cfg["list"], "config"
    raw, err = _run_orca_json(["repo", "list"], "ORCA_REPOS_JSON")
    items = _extract_list(raw, "repos")
    if items is not None:
        return items, "orca"
    return [], f"unavailable ({err})"


def _is_archived_repo(path):
    parts = set(Path(path).parts)
    return bool(parts & {"_archive", "_vendor"})


def plan_repos(conf, state, global_plan=None):
    """Scope 4 (repos): audit active vs archive repos, bridging coverage, skills, and divergence."""
    items, source_note = _discover_repos(conf)
    harness_ready = _global_harness_active(conf, global_plan=global_plan)
    units_state = state.get("units") or {}
    plan = {"scope": "repos", "units": [], "ops": [], "state_updates": {}}

    if not items:
        plan["units"].append(make_unit("repos", "discovery", "warning", f"0 repos discovered ({source_note})"))
        return plan

    active_count = 0
    archive_count = 0
    missing_disk = []
    claude_md_count = 0
    repo_hooks_count = 0
    unbridged_skills = []
    broken_links = []
    divergent_docs = []
    unmirrored_agy_hooks = []

    for item in items:
        if not isinstance(item, dict):
            continue
        raw_path = item.get("path") or item.get("directory") or item.get("dir")
        if not raw_path:
            continue
        rpath = Path(raw_path).expanduser()
        rname = str(item.get("displayName") or item.get("name") or rpath.name)
        if _is_archived_repo(rpath):
            archive_count += 1
            continue
        active_count += 1
        if not rpath.is_dir():
            missing_disk.append(f"{rname} ({rpath})")
            continue

        claude_md = rpath / "CLAUDE.md"
        agents_md = rpath / "AGENTS.md"
        has_claude_md = claude_md.is_file()
        has_agents_md = agents_md.is_file()
        if has_claude_md:
            claude_md_count += 1

        # Track CLAUDE.md vs AGENTS.md divergence when both exist (excluding @AGENTS.md pointers).
        if has_claude_md and has_agents_md:
            c_txt = claude_md.read_text(encoding="utf-8", errors="replace")
            a_txt = agents_md.read_text(encoding="utf-8", errors="replace")
            if c_txt.strip() not in ("@AGENTS.md", "@./AGENTS.md"):
                ch = sha256_text(c_txt)
                ah = sha256_text(a_txt)
                ukey = f"repos:{rname}:docs"
                base = units_state.get(ukey) or {}
                if base:
                    c_changed = ch != base.get("cc_hash")
                    a_changed = ah != base.get("agy_hash")
                    if c_changed != a_changed:
                        side = "CLAUDE.md" if c_changed else "AGENTS.md"
                        divergent_docs.append(f"{rname} ({side} changed while sibling stayed stale)")
                elif ch != ah:
                    divergent_docs.append(f"{rname} (both CLAUDE.md and AGENTS.md exist with different content)")
                plan["state_updates"][ukey] = {"cc_hash": ch, "agy_hash": ah}

        # Repo .claude/settings.json hooks coverage.
        r_settings = rpath / ".claude" / "settings.json"
        has_cc_hooks = False
        if r_settings.is_file():
            try:
                sdoc = load_json_strict(r_settings, allow_empty=True) or {}
                if sdoc.get("hooks"):
                    has_cc_hooks = True
                    repo_hooks_count += 1
            except Exception:
                pass

        # New repo .agents/hooks.json not reflected in .claude/settings.json.
        if (rpath / ".agents" / "hooks.json").is_file() and not has_cc_hooks:
            unmirrored_agy_hooks.append(rname)

        # Repo .claude/skills/ and broken symlinks.
        for srel in (".claude/skills", ".agents/skills"):
            sdir = rpath / srel
            if not sdir.is_dir():
                continue
            for entry in sorted(sdir.iterdir()):
                if entry.is_symlink() and not entry.exists():
                    broken_links.append(f"{rname}/{srel}/{entry.name}")

        cc_skills = rpath / ".claude" / "skills"
        if cc_skills.is_dir() and not (rpath / ".agents" / "skills.json").is_file():
            valid_repo_skills = [
                e.name for e in sorted(cc_skills.iterdir())
                if (e / "SKILL.md").is_file() and not (rpath / ".agents" / "skills" / e.name / "SKILL.md").is_file()
            ]
            if valid_repo_skills:
                unbridged_skills.append(f"{rname} ({', '.join(valid_repo_skills)})")

    bridge_status = "in_sync" if harness_ready else "drift"
    plan["units"].append(make_unit(
        "repos", "coverage", bridge_status,
        f"{active_count} active repo(s), {archive_count} archive/vendor; "
        f"{claude_md_count} CLAUDE.md file(s); {repo_hooks_count} repo hook config(s) "
        + ("covered by global yw-harness with clean git status"
           if harness_ready else "awaiting global yw-harness install"),
    ))
    if missing_disk:
        plan["units"].append(make_unit(
            "repos", "missing-on-disk", "warning",
            f"{len(missing_disk)} registered repo(s) missing on disk: {', '.join(missing_disk)}",
        ))
    if unbridged_skills:
        plan["units"].append(make_unit(
            "repos", "unbridged-skills", "drift",
            f"{len(unbridged_skills)} repo(s) have .claude/skills/ without .agents/skills.json "
            "(SessionStart index fallback active): " + "; ".join(unbridged_skills),
        ))
    if broken_links:
        plan["units"].append(make_unit(
            "repos", "broken-symlinks", "warning",
            f"{len(broken_links)} broken skill symlink(s): {', '.join(broken_links)}",
        ))
    if divergent_docs:
        plan["units"].append(make_unit(
            "repos", "doc-divergence", "drift",
            f"CLAUDE.md / AGENTS.md divergence: {'; '.join(divergent_docs)}",
        ))
    if unmirrored_agy_hooks:
        plan["units"].append(make_unit(
            "repos", "agy-hooks", "warning",
            f".agents/hooks.json without .claude/settings.json hooks in: {', '.join(unmirrored_agy_hooks)}",
        ))

    return plan
